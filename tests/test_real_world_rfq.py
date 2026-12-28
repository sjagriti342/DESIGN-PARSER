"""Tests for real-world RFQ parsing, engineering costing, SQLite persistence, and live HTTP flows."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from focus_on_solving_high.parser import (
    QuoteRepository,
    build_rfq_bundle,
    calculate_engineering_quote,
    export_bundles_csv,
    extract_text_from_uploaded_bytes,
    parse_rfq_text_or_csv,
)


class TestRealWorldTarjousKone(unittest.TestCase):
    def test_csv_and_email_parsing_and_engineering_costing(self) -> None:
        csv_text = (
            "drawing,material,thickness_mm,quantity,surface_treatment,width_mm,length_mm\n"
            "DWG-FI-8842,AISI 316L,12,50,passivation,250,400\n"
            "DWG-PON-204,S355,8,10,powder coat,300,500\n"
        )
        items = parse_rfq_text_or_csv(csv_text)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["material"], "stainless_steel")
        self.assertEqual(items[1]["material"], "steel")
        self.assertEqual(items[1]["surface_treatment"], "powder_coat")

        q = calculate_engineering_quote(
            drawing_reference="DWG-FI-8842",
            material="AISI 316L",
            thickness_mm=12,
            width_mm=250,
            length_mm=400,
            quantity=50,
            surface_treatment="passivation",
        )
        self.assertGreater(q.unit_mass_kg, 9.0)
        self.assertGreater(q.subtotal_net_eur, q.material_cost_eur)
        self.assertAlmostEqual(q.total_gross_eur, round(q.subtotal_net_eur + q.vat_255_eur, 2))

        email_text = (
            "Hello TarjousKone, please quote:\n"
            "DWG-VAL-901 Ti-6Al-4V titanium 28mm 180x240mm qty 15 anodize\n"
        )
        parsed_email = parse_rfq_text_or_csv(email_text)
        self.assertEqual(parsed_email[0]["material"], "titanium")
        self.assertEqual(parsed_email[0]["quantity"], 15)

    def test_sqlite_persistence_csv_export_and_live_webhook(self) -> None:
        received_webhooks: list[dict] = []

        class _WebhookReceiver(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                received_webhooks.append(json.loads(self.rfile.read(length).decode("utf-8")))
                self.send_response(202)
                self.end_headers()
                self.wfile.write(b'{"accepted":true}')

        wh = ThreadingHTTPServer(("127.0.0.1", 0), _WebhookReceiver)
        wh_port = wh.server_address[1]
        threading.Thread(target=wh.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                repo = QuoteRepository(Path(tmp) / "quotes.db")
                items = parse_rfq_text_or_csv("DWG-991 stainless_steel 10mm 200x300mm qty 5 passivation")
                bundle = build_rfq_bundle(
                    tenant_id="valmetsub01",
                    raw_items=items,
                    source_name="email.txt",
                    erp_webhook_url=f"http://127.0.0.1:{wh_port}/erp",
                )
                self.assertEqual(bundle["erp_delivery_status"], "DELIVERED_HTTP_202")
                self.assertEqual(len(received_webhooks), 1)

                repo.save_bundle(bundle)
                loaded = repo.list_bundles(tenant_id="valmetsub01")
                self.assertEqual(len(loaded), 1)
                csv_out = export_bundles_csv(loaded)
                self.assertIn("DWG-991", csv_out)
                self.assertIn("DELIVERED_HTTP_202", csv_out)
                self.assertTrue(repo.delete_bundle(bundle["quote_id"]))
                self.assertEqual(repo.list_bundles(), [])
        finally:
            wh.shutdown()
            wh.server_close()

    def test_web_endpoints_parse_file_quote_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["TARJOUSKONE_DB"] = str(Path(tmp) / "web_quotes.db")
            from focus_on_solving_high import web

            web.repo = QuoteRepository(Path(tmp) / "web_quotes.db")
            srv = web.ReusableThreadingHTTPServer(("127.0.0.1", 0), web.CommercialHTTPRequestHandler)
            port = srv.server_address[1]
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                csv_b64 = base64.b64encode(b"drawing,material,thickness_mm,quantity\nDWG-B1,aluminum,6,12\n").decode("ascii")
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/v1/parse-and-quote",
                    data=json.dumps(
                        {
                            "tenant_id": "shop1",
                            "file_name": "rfq.csv",
                            "file_base64": csv_b64,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(res["status"], "success")
                self.assertEqual(res["bundle"]["erp_delivery_status"], "READY_FOR_EXPORT")
                self.assertEqual(res["bundle"]["lines"][0]["drawing_reference"], "DWG-B1")

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/export.csv", timeout=5) as csv_resp:
                    self.assertIn("DWG-B1", csv_resp.read().decode("utf-8"))
            finally:
                srv.shutdown()
                srv.server_close()
                os.environ.pop("TARJOUSKONE_DB", None)

    def test_extract_text_handles_plain_and_pdf_fallback(self) -> None:
        raw_pdf = b"%PDF-1.4\n(DWG-PDF-01 S355 12mm qty 40) Tj\n"
        text = extract_text_from_uploaded_bytes("drawing.pdf", raw_pdf)
        self.assertIn("DWG-PDF-01", text)

"""Production HTTP server and real-world TarjousKone RFQ & Drawing Parser workspace."""

from __future__ import annotations

import base64
import json
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from focus_on_solving_high.engine import (
    RFUEngine,
    RateLimitError,
    TenantContext,
    TenantIsolationError,
    ValidationError,
)
from focus_on_solving_high.parser import (
    MATERIAL_CATALOG,
    ParseOrERPValidationError,
    QuoteRepository,
    build_rfq_bundle,
    export_bundles_csv,
    extract_text_from_uploaded_bytes,
    parse_rfq_text_or_csv,
)

PORT = int(os.environ.get("PORT", "10000"))
engine = RFUEngine()
repo = QuoteRepository()
TENANTS: dict[str, TenantContext] = {
    "valmetsub01": TenantContext(tenant_id="valmetsub01", organization_name="Ostrobothnia Precision Oy"),
}


def _get_or_create_tenant(tenant_id: str) -> TenantContext:
    clean = (tenant_id or "valmetsub01").strip()
    if not clean or not clean.isalnum():
        raise TenantIsolationError(f"Invalid tenant ID '{clean}'. Use alphanumeric characters only.")
    if clean not in TENANTS:
        TENANTS[clean] = TenantContext(tenant_id=clean, organization_name=f"Workshop {clean}")
    return TENANTS[clean]


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


class CommercialHTTPRequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return

    def _send_bytes(self, status_code: int, raw: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_json(self, status_code: int, data: dict) -> None:
        self._send_bytes(
            status_code,
            json.dumps(data, indent=2).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in {"/", "/health"}:
            self.send_response(200)
            self.send_header(
                "Content-Type",
                "application/json; charset=utf-8" if parsed.path == "/health" else "text/html; charset=utf-8",
            )
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()

    def do_GET(self) -> None:
        parsed_url = urlparse(self.path)
        query = urllib.parse.parse_qs(parsed_url.query)

        if parsed_url.path == "/health":
            self._send_json(
                200,
                {
                    "status": "healthy",
                    "service": "TarjousKone RFQ & Drawing Parser",
                    "region": "northeurope",
                    "storage": "sqlite",
                    "db_path": str(repo.db_path),
                },
            )
            return

        if parsed_url.path == "/api/v1/quotes":
            tenant_filter = (query.get("tenant_id") or [""])[0].strip() or None
            bundles = repo.list_bundles(tenant_id=tenant_filter, limit=100)
            total_parts = sum(sum(int(l.get("quantity", 0)) for l in b.get("lines", [])) for b in bundles)
            total_mass = round(sum(sum(float(l.get("total_mass_kg", 0)) for l in b.get("lines", [])) for b in bundles), 2)
            total_net = round(sum(float(b.get("subtotal_net_eur", 0)) for b in bundles), 2)
            self._send_json(
                200,
                {
                    "bundles": bundles,
                    "stats": {
                        "total_bundles": len(bundles),
                        "total_parts": total_parts,
                        "total_mass_kg": total_mass,
                        "total_net_eur": total_net,
                    },
                    "materials": MATERIAL_CATALOG,
                },
            )
            return

        if parsed_url.path == "/api/v1/export.csv":
            tenant_filter = (query.get("tenant_id") or [""])[0].strip() or None
            bundles = repo.list_bundles(tenant_id=tenant_filter, limit=500)
            csv_text = export_bundles_csv(bundles)
            self._send_bytes(
                200,
                csv_text.encode("utf-8"),
                "text/csv; charset=utf-8",
                {"Content-Disposition": 'attachment; filename="tarjouskone-rfq-quotes.csv"'},
            )
            return

        if parsed_url.path == "/api/v1/export.json":
            tenant_filter = (query.get("tenant_id") or [""])[0].strip() or None
            bundles = repo.list_bundles(tenant_id=tenant_filter, limit=500)
            self._send_bytes(
                200,
                json.dumps(bundles, indent=2).encode("utf-8"),
                "application/json; charset=utf-8",
                {"Content-Disposition": 'attachment; filename="tarjouskone-rfq-quotes.json"'},
            )
            return

        if parsed_url.path == "/":
            page = _INDEX_HTML
            self._send_bytes(200, page.encode("utf-8"), "text/html; charset=utf-8")
            return

        self._send_json(404, {"error": "Not Found"})

    def do_POST(self) -> None:
        parsed_url = urlparse(self.path)
        content_length = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(min(content_length, 4_194_304))
        try:
            data = json.loads(raw_body.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._send_json(400, {"status": "error", "message": "Invalid JSON payload"})
            return

        if parsed_url.path == "/api/v1/parse-and-quote":
            try:
                tenant = _get_or_create_tenant(str(data.get("tenant_id") or "valmetsub01"))
                if not engine.rate_limiter.acquire():
                    raise RateLimitError("Rate limit exceeded. Wait a moment and retry.")
                if tenant.current_usage >= tenant.monthly_quota_limit:
                    raise RateLimitError("Monthly tenant quota exhausted.")

                raw_text = str(data.get("raw_text") or "").strip()
                file_name = str(data.get("file_name") or "").strip()
                file_b64 = str(data.get("file_base64") or "").strip()
                source_name = file_name or "Pasted RFQ / BOM"

                if file_b64:
                    file_bytes = base64.b64decode(file_b64, validate=True)
                    extracted = extract_text_from_uploaded_bytes(file_name, file_bytes)
                    raw_text = f"{extracted}\n{raw_text}".strip() if raw_text else extracted

                parsed_lines = parse_rfq_text_or_csv(raw_text)
                margin_pct = float(data.get("margin_pct", 22.0))
                webhook_url = str(data.get("erp_webhook_url") or "")
                bundle = build_rfq_bundle(
                    tenant_id=tenant.tenant_id,
                    raw_items=parsed_lines,
                    source_name=source_name,
                    margin_pct=margin_pct,
                    erp_webhook_url=webhook_url,
                )
                tenant.current_usage += 1
                repo.save_bundle(bundle)
                self._send_json(200, {"status": "success", "bundle": bundle})
            except (ParseOrERPValidationError, ValidationError, RateLimitError, TenantIsolationError, ValueError) as exc:
                self._send_json(400, {"status": "error", "message": str(exc)})
            except Exception as exc:
                self._send_json(500, {"status": "error", "message": str(exc)})
            return

        if parsed_url.path == "/api/v1/rfq":
            try:
                tenant = _get_or_create_tenant(str(data.get("tenant_id") or "valmetsub01"))
                if not engine.rate_limiter.acquire():
                    raise RateLimitError("Rate limit exceeded. Wait a moment and retry.")
                if tenant.current_usage >= tenant.monthly_quota_limit:
                    raise RateLimitError("Monthly tenant quota exhausted.")

                margin_pct = float(data.get("margin_pct", 22.0))
                webhook_url = str(data.get("erp_webhook_url") or "")
                item = {
                    "drawing_reference": str(data.get("drawing_reference") or ""),
                    "part_name": str(data.get("part_name") or data.get("drawing_reference") or ""),
                    "material": str(data.get("material") or "steel"),
                    "thickness_mm": float(data.get("thickness_mm", 10.0)),
                    "width_mm": float(data.get("width_mm", 200.0)),
                    "length_mm": float(data.get("length_mm", 300.0)),
                    "quantity": int(data.get("quantity", 1)),
                    "surface_treatment": str(data.get("surface_treatment") or "none"),
                }
                bundle = build_rfq_bundle(
                    tenant_id=tenant.tenant_id,
                    raw_items=[item],
                    source_name="Manual Engineering Entry",
                    margin_pct=margin_pct,
                    erp_webhook_url=webhook_url,
                )
                tenant.current_usage += 1
                repo.save_bundle(bundle)
                self._send_json(200, {"status": "success", "bundle": bundle, "data": bundle["lines"][0]})
            except (ParseOrERPValidationError, ValidationError, RateLimitError, TenantIsolationError, ValueError) as exc:
                self._send_json(400, {"status": "error", "message": str(exc)})
            except Exception as exc:
                self._send_json(500, {"status": "error", "message": str(exc)})
            return

        self._send_json(404, {"error": "Not Found"})

    def do_DELETE(self) -> None:
        parsed_url = urlparse(self.path)
        if parsed_url.path.startswith("/api/v1/quotes/"):
            quote_id = urllib.parse.unquote(parsed_url.path[len("/api/v1/quotes/") :].strip("/"))
            if not quote_id or not repo.delete_bundle(quote_id):
                self._send_json(404, {"status": "error", "message": "Quote not found."})
                return
            self._send_json(200, {"status": "deleted", "quote_id": quote_id})
            return
        self._send_json(404, {"error": "Not Found"})


_INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>TarjousKone — Machine Shop RFQ &amp; Drawing Costing</title>
  <style>
    :root {
      --bg: #0b1120;
      --surface: #131c31;
      --surface-muted: #1b2640;
      --border: #273554;
      --ink: #f1f5f9;
      --muted: #94a3b8;
      --accent: #0ea5e9;
      --accent-hover: #0284c7;
      --ok: #10b981;
      --err: #ef4444;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 26px 18px 56px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top right, #172554 0%, var(--bg) 52%);
      color: var(--ink);
      line-height: 1.5;
    }
    .shell { max-width: 1120px; margin: 0 auto; display: flex; flex-direction: column; gap: 18px; }
    .hero {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 20px 24px;
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      flex-wrap: wrap;
      gap: 14px;
    }
    h1 { margin: 0 0 6px; font-size: 1.55rem; color: #38bdf8; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .badge {
      background: rgba(16, 185, 129, 0.16);
      color: #34d399;
      border: 1px solid rgba(16, 185, 129, 0.35);
      padding: 3px 10px;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 700;
    }
    .sub { margin: 0; color: var(--muted); font-size: 0.9rem; max-width: 720px; }
    .hero-actions { display: flex; gap: 8px; flex-wrap: wrap; }
    .kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
    @media (max-width: 760px) { .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 14px 18px; }
    .kpi-label { font-size: 0.73rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.06em; }
    .kpi-value { font-size: 1.38rem; font-weight: 800; margin-top: 4px; color: var(--ink); }
    .card { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 20px 24px; }
    .tabs { display: inline-flex; gap: 4px; background: var(--surface-muted); padding: 4px; border-radius: 10px; border: 1px solid var(--border); margin-bottom: 16px; }
    .tab-btn { background: transparent; border: none; color: var(--muted); padding: 7px 14px; border-radius: 7px; font-weight: 600; font-size: 0.86rem; cursor: pointer; }
    .tab-btn.active { background: var(--accent); color: #fff; }
    .hidden { display: none !important; }
    h2 { margin: 0 0 12px; font-size: 1.05rem; color: #e2e8f0; }
    .grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
    @media (max-width: 880px) { .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    @media (max-width: 520px) { .grid { grid-template-columns: minmax(0, 1fr); } }
    label { display: flex; flex-direction: column; gap: 5px; font-size: 0.78rem; color: var(--muted); font-weight: 600; }
    input, select, textarea {
      background: var(--surface-muted);
      color: var(--ink);
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 9px 11px;
      font: inherit;
      font-size: 0.88rem;
    }
    textarea { width: 100%; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.82rem; }
    input:focus, select:focus, textarea:focus { outline: none; border-color: var(--accent); }
    .actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 14px; }
    .btn { border-radius: 9px; padding: 9px 16px; font-size: 0.88rem; font-weight: 700; cursor: pointer; border: 1px solid transparent; text-decoration: none; display: inline-flex; align-items: center; }
    .btn-primary { background: var(--accent); color: #fff; }
    .btn-primary:hover:not(:disabled) { background: var(--accent-hover); }
    .btn-primary:disabled { opacity: 0.6; cursor: wait; }
    .btn-ghost { background: var(--surface-muted); color: var(--ink); border-color: var(--border); font-weight: 600; }
    .btn-danger { background: rgba(239, 68, 68, 0.14); color: #fca5a5; border-color: rgba(239, 68, 68, 0.35); padding: 4px 10px; font-size: 0.76rem; }
    .banner { margin-top: 12px; padding: 10px 14px; border-radius: 10px; font-size: 0.86rem; display: none; }
    .banner.ok { display: block; background: rgba(16, 185, 129, 0.14); border: 1px solid rgba(16, 185, 129, 0.35); color: #6ee7b7; }
    .banner.err { display: block; background: rgba(239, 68, 68, 0.14); border: 1px solid rgba(239, 68, 68, 0.4); color: #fca5a5; }
    .table-wrap { overflow-x: auto; }
    table { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 0.85rem; }
    th, td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); white-space: nowrap; }
    th { color: var(--muted); font-size: 0.74rem; text-transform: uppercase; letter-spacing: 0.05em; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
    .pill { background: rgba(14, 165, 233, 0.16); color: #7dd3fc; padding: 2px 8px; border-radius: 999px; font-size: 0.73rem; font-weight: 600; }
    .pill-ok { background: rgba(16, 185, 129, 0.18); color: #34d399; }
    .breakdown-box { margin-top: 14px; background: var(--surface-muted); border: 1px solid var(--border); border-radius: 12px; padding: 14px; }
  </style>
</head>
<body>
  <div class="shell">
    <section class="hero">
      <div>
        <h1>TarjousKone <span class="badge">SQLite Persisted &middot; Real Costing</span></h1>
        <p class="sub">Upload customer RFQ emails, CSV/BOM sheets, or PDF/DXF drawing text — extract alloys, plate dimensions, mass (kg), Laser vs CNC routing, finishing, margin, and Finnish 25.5% VAT for Lemonsoft / Monitor ERP.</p>
      </div>
      <div class="hero-actions">
        <a class="btn btn-ghost" href="/api/v1/export.csv">Export CSV</a>
        <a class="btn btn-ghost" href="/api/v1/export.json">Export JSON</a>
        <a class="btn btn-ghost" href="/health" target="_blank" rel="noopener noreferrer">Health &rarr;</a>
      </div>
    </section>

    <section class="kpis">
      <div class="kpi"><div class="kpi-label">Saved Quote Bundles</div><div id="kpi-bundles" class="kpi-value">0</div></div>
      <div class="kpi"><div class="kpi-label">Total Parts Quoted</div><div id="kpi-parts" class="kpi-value">0</div></div>
      <div class="kpi"><div class="kpi-label">Total Raw Mass</div><div id="kpi-mass" class="kpi-value">0 kg</div></div>
      <div class="kpi"><div class="kpi-label">Total Net Value</div><div id="kpi-net" class="kpi-value">&euro;0.00</div></div>
    </section>

    <section class="card">
      <div class="tabs">
        <button type="button" id="mode-batch-btn" class="tab-btn active" onclick="switchMode('batch')">Parse RFQ File / BOM Email</button>
        <button type="button" id="mode-manual-btn" class="tab-btn" onclick="switchMode('manual')">Single Drawing Calculator</button>
      </div>

      <div class="grid" style="margin-bottom:14px;">
        <label>
          Workshop Tenant ID
          <input id="common-tenant" type="text" value="valmetsub01" pattern="[A-Za-z0-9]+" />
        </label>
        <label>
          Target Gross Margin (%)
          <input id="common-margin" type="number" min="0" max="100" step="0.5" value="22" />
        </label>
        <label style="grid-column: span 2;">
          Optional ERP Webhook URL (Lemonsoft / Monitor REST endpoint — leave blank for CSV/JSON export)
          <input id="common-webhook" type="url" placeholder="https://erp.company.fi/api/rfq-import" />
        </label>
      </div>

      <form id="batch-form">
        <div class="grid" style="grid-template-columns: 1fr 1fr; margin-bottom:10px;">
          <label>
            Upload RFQ / BOM / Drawing File (.csv, .tsv, .txt, .dxf, .pdf)
            <input id="rfq-file" type="file" accept=".csv,.tsv,.txt,.dxf,.pdf" />
          </label>
          <div style="display:flex;align-items:flex-end;gap:8px;">
            <button type="button" class="btn btn-ghost" onclick="loadSampleBom()">Insert Sample Finnish RFQ Email / BOM</button>
          </div>
        </div>
        <label>
          Or Paste Customer RFQ Email / CSV BOM Table
          <textarea id="rfq-raw-text" rows="5" placeholder="Paste CSV rows (drawing,material,thickness_mm,quantity,treatment,width_mm,length_mm) or email lines like:&#10;DWG-FI-8842 | AISI 316L stainless | 12mm | 400x250mm | qty 50 | passivation&#10;DWG-VAL-310 | S355 steel frame | 8mm | 600x400mm | qty 120 | powder coat"></textarea>
        </label>
        <div class="actions">
          <button type="submit" id="batch-submit-btn" class="btn btn-primary">Parse Document &amp; Calculate Real Quote</button>
        </div>
      </form>

      <form id="manual-form" class="hidden">
        <div class="grid">
          <label>Drawing Reference *<input id="m-drawing" type="text" required value="DWG-FI-8842" /></label>
          <label>Material / Alloy
            <select id="m-material">
              <option value="stainless_steel">AISI 316L Stainless (7.98 g/cm3)</option>
              <option value="steel">S355 Structural Steel (7.85 g/cm3)</option>
              <option value="aluminum">EN-AW 6061 Aluminum (2.70 g/cm3)</option>
              <option value="copper">Cu-ETP Copper (8.96 g/cm3)</option>
              <option value="titanium">Grade 5 Titanium (4.43 g/cm3)</option>
            </select>
          </label>
          <label>Thickness (mm)<input id="m-thick" type="number" step="0.1" min="0.1" max="200" required value="12" /></label>
          <label>Quantity (pcs)<input id="m-qty" type="number" min="1" max="100000" required value="50" /></label>
          <label>Sheet Width (mm)<input id="m-width" type="number" step="1" min="1" max="6000" required value="250" /></label>
          <label>Sheet Length (mm)<input id="m-length" type="number" step="1" min="1" max="12000" required value="400" /></label>
          <label>Surface Treatment
            <select id="m-treatment">
              <option value="passivation">Passivation / Pickling</option>
              <option value="powder_coat">Powder Coat (RAL)</option>
              <option value="anodize">Anodizing</option>
              <option value="zinc_plate">Zinc Plating</option>
              <option value="none">As-Cut / Raw</option>
            </select>
          </label>
          <div style="display:flex;align-items:flex-end;">
            <button type="submit" id="manual-submit-btn" class="btn btn-primary" style="width:100%;justify-content:center;">Calculate Engineering Quote</button>
          </div>
        </div>
      </form>

      <div id="rfq-banner" class="banner" role="status"></div>
      <div id="latest-breakdown" class="breakdown-box hidden"></div>
    </section>

    <section class="card">
      <h2>Persisted RFQ Quote Bundles (SQLite Database)</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Quote ID</th>
              <th>Source</th>
              <th>Drawings</th>
              <th>Lines</th>
              <th>Net (EUR)</th>
              <th>VAT 25.5%</th>
              <th>Gross (EUR)</th>
              <th>ERP Status</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody id="bundles-body">
            <tr><td colspan="9" style="color:var(--muted);">Loading persisted quotes...</td></tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>

  <script>
    function esc(s) {
      return String(s ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
    }

    function fmtEur(n) {
      return "€" + Number(n || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }

    function switchMode(mode) {
      const isBatch = mode === "batch";
      document.getElementById("mode-batch-btn").classList.toggle("active", isBatch);
      document.getElementById("mode-manual-btn").classList.toggle("active", !isBatch);
      document.getElementById("batch-form").classList.toggle("hidden", !isBatch);
      document.getElementById("manual-form").classList.toggle("hidden", isBatch);
    }

    function loadSampleBom() {
      document.getElementById("rfq-raw-text").value =
        "drawing,material,thickness_mm,quantity,surface_treatment,width_mm,length_mm\\n" +
        "DWG-FI-8842,AISI 316L stainless,12,50,passivation,250,400\\n" +
        "DWG-PON-204,S355 steel,8,120,powder coat,350,600\\n" +
        "DWG-VAL-901,EN-AW 6061 aluminum,28,20,anodize,180,240";
    }

    function renderBreakdown(bundle) {
      const box = document.getElementById("latest-breakdown");
      if (!bundle || !bundle.lines || !bundle.lines.length) {
        box.classList.add("hidden");
        return;
      }
      box.classList.remove("hidden");
      const rows = bundle.lines.map((ln) => `
        <tr>
          <td class="mono">${esc(ln.drawing_reference)}</td>
          <td>${esc(ln.material)}</td>
          <td>${esc(ln.process_route)}</td>
          <td>${esc(ln.thickness_mm)} x ${esc(ln.width_mm)} x ${esc(ln.length_mm)} mm</td>
          <td>${esc(ln.quantity)}</td>
          <td>${esc(ln.total_mass_kg)} kg</td>
          <td>${fmtEur(ln.material_cost_eur)}</td>
          <td>${fmtEur(ln.machining_cost_eur)}</td>
          <td>${fmtEur(ln.treatment_cost_eur)}</td>
          <td><strong>${fmtEur(ln.subtotal_net_eur)}</strong></td>
        </tr>
      `).join("");
      box.innerHTML = `
        <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
          <strong>Latest Quote Breakdown: ${esc(bundle.quote_id)} (${esc(bundle.source_name)})</strong>
          <span>Net: <strong>${fmtEur(bundle.subtotal_net_eur)}</strong> | VAT 25.5%: <strong>${fmtEur(bundle.vat_255_eur)}</strong> | Gross: <strong>${fmtEur(bundle.total_gross_eur)}</strong></span>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Drawing</th><th>Alloy</th><th>Process Route</th><th>Dimensions</th><th>Qty</th><th>Mass</th><th>Material</th><th>Machining</th><th>Finish</th><th>Net Total</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      `;
    }

    async function refreshQuotes() {
      const res = await fetch("/api/v1/quotes");
      const data = await res.json();
      const stats = data.stats || {};
      document.getElementById("kpi-bundles").textContent = String(stats.total_bundles || 0);
      document.getElementById("kpi-parts").textContent = Number(stats.total_parts || 0).toLocaleString("en-US");
      document.getElementById("kpi-mass").textContent = `${Number(stats.total_mass_kg || 0).toLocaleString("en-US")} kg`;
      document.getElementById("kpi-net").textContent = fmtEur(stats.total_net_eur || 0);

      const bundles = data.bundles || [];
      const tbody = document.getElementById("bundles-body");
      if (!bundles.length) {
        tbody.innerHTML = '<tr><td colspan="9" style="color:var(--muted);">No persisted RFQ bundles yet. Upload a BOM/drawing or calculate a part above.</td></tr>';
        return;
      }
      tbody.innerHTML = bundles.map((b) => `
        <tr>
          <td class="mono">${esc(b.quote_id)}</td>
          <td>${esc(b.source_name)}</td>
          <td class="mono">${esc(b.drawing_summary)}</td>
          <td>${(b.lines || []).length} line(s)</td>
          <td>${fmtEur(b.subtotal_net_eur)}</td>
          <td>${fmtEur(b.vat_255_eur)}</td>
          <td><strong>${fmtEur(b.total_gross_eur)}</strong></td>
          <td><span class="pill ${String(b.erp_delivery_status).startsWith("DELIVERED") ? "pill-ok" : ""}">${esc(b.erp_delivery_status)}</span></td>
          <td><button type="button" class="btn btn-danger" onclick="deleteQuote('${esc(b.quote_id)}')">Delete</button></td>
        </tr>
      `).join("");
    }

    async function deleteQuote(id) {
      await fetch(`/api/v1/quotes/${encodeURIComponent(id)}`, { method: "DELETE" });
      await refreshQuotes();
    }

    function readFileAsBase64(file) {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
          const result = String(reader.result || "");
          resolve(result.includes(",") ? result.split(",")[1] : "");
        };
        reader.onerror = () => reject(new Error("Could not read selected file."));
        reader.readAsDataURL(file);
      });
    }

    document.getElementById("batch-form").onsubmit = async (e) => {
      e.preventDefault();
      const btn = document.getElementById("batch-submit-btn");
      const banner = document.getElementById("rfq-banner");
      btn.disabled = true;
      banner.className = "banner ok";
      banner.textContent = "Parsing RFQ drawings & calculating engineering costs...";

      try {
        const fileEl = document.getElementById("rfq-file");
        let fileName = "";
        let fileB64 = "";
        if (fileEl.files && fileEl.files[0]) {
          fileName = fileEl.files[0].name;
          fileB64 = await readFileAsBase64(fileEl.files[0]);
        }
        const res = await fetch("/api/v1/parse-and-quote", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            tenant_id: document.getElementById("common-tenant").value.trim() || "valmetsub01",
            margin_pct: Number(document.getElementById("common-margin").value || 22),
            erp_webhook_url: document.getElementById("common-webhook").value.trim(),
            raw_text: document.getElementById("rfq-raw-text").value,
            file_name: fileName,
            file_base64: fileB64,
          }),
        });
        const data = await res.json();
        if (!res.ok || data.status !== "success") {
          banner.className = "banner err";
          banner.textContent = data.message || "Failed to parse RFQ input.";
        } else {
          const b = data.bundle;
          banner.className = "banner ok";
          banner.textContent = `Parsed ${(b.lines || []).length} line(s) into ${b.quote_id}: Net ${fmtEur(b.subtotal_net_eur)} (${b.erp_delivery_status})`;
          renderBreakdown(b);
          await refreshQuotes();
        }
      } catch (err) {
        banner.className = "banner err";
        banner.textContent = err.message;
      } finally {
        btn.disabled = false;
      }
    };

    document.getElementById("manual-form").onsubmit = async (e) => {
      e.preventDefault();
      const btn = document.getElementById("manual-submit-btn");
      const banner = document.getElementById("rfq-banner");
      btn.disabled = true;
      try {
        const res = await fetch("/api/v1/rfq", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            tenant_id: document.getElementById("common-tenant").value.trim() || "valmetsub01",
            margin_pct: Number(document.getElementById("common-margin").value || 22),
            erp_webhook_url: document.getElementById("common-webhook").value.trim(),
            drawing_reference: document.getElementById("m-drawing").value.trim(),
            material: document.getElementById("m-material").value,
            thickness_mm: Number(document.getElementById("m-thick").value),
            width_mm: Number(document.getElementById("m-width").value),
            length_mm: Number(document.getElementById("m-length").value),
            quantity: Number(document.getElementById("m-qty").value),
            surface_treatment: document.getElementById("m-treatment").value,
          }),
        });
        const data = await res.json();
        if (!res.ok || data.status !== "success") {
          banner.className = "banner err";
          banner.textContent = data.message || "Validation error.";
        } else {
          const b = data.bundle;
          banner.className = "banner ok";
          banner.textContent = `Quote ${b.quote_id} saved: Net ${fmtEur(b.subtotal_net_eur)} | Gross ${fmtEur(b.total_gross_eur)} (${b.erp_delivery_status})`;
          renderBreakdown(b);
          await refreshQuotes();
        }
      } catch (err) {
        banner.className = "banner err";
        banner.textContent = err.message;
      } finally {
        btn.disabled = false;
      }
    };

    refreshQuotes();
  </script>
</body>
</html>"""


def run_server() -> None:
    server_address = ("0.0.0.0", PORT)
    httpd = ReusableThreadingHTTPServer(server_address, CommercialHTTPRequestHandler)
    print(f"Starting TarjousKone web server on 0.0.0.0:{PORT}...", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    run_server()

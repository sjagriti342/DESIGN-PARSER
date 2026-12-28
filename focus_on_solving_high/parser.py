"""Real-world machine-shop RFQ drawing/BOM parser, physics-based costing, SQLite persistence, and ERP webhook/CSV export."""

from __future__ import annotations

from contextlib import closing
import csv
import io
import json
import os
import re
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Real alloy densities (g/cm3) and European sheet/bar stock €/kg baseline + machining €/min
MATERIAL_CATALOG: dict[str, dict[str, Any]] = {
    "steel": {
        "label": "Structural Steel (S355 / Fe510)",
        "density_g_cm3": 7.85,
        "eur_per_kg": 1.65,
        "cut_rate_eur_per_min": 1.35,
        "cut_speed_mm_min": 2400.0,
        "process_default": "Laser Cutting",
    },
    "stainless_steel": {
        "label": "Stainless Steel (AISI 316L / EN 1.4404)",
        "density_g_cm3": 7.98,
        "eur_per_kg": 5.40,
        "cut_rate_eur_per_min": 1.75,
        "cut_speed_mm_min": 1650.0,
        "process_default": "Nitrogen Fiber Laser",
    },
    "aluminum": {
        "label": "Aluminum (EN-AW 6061 / 5083)",
        "density_g_cm3": 2.70,
        "eur_per_kg": 4.20,
        "cut_rate_eur_per_min": 1.50,
        "cut_speed_mm_min": 3100.0,
        "process_default": "CNC Milling / Laser",
    },
    "copper": {
        "label": "Electrolytic Copper (Cu-ETP)",
        "density_g_cm3": 8.96,
        "eur_per_kg": 11.80,
        "cut_rate_eur_per_min": 2.10,
        "cut_speed_mm_min": 950.0,
        "process_default": "Waterjet / CNC Milling",
    },
    "titanium": {
        "label": "Titanium (Grade 5 Ti-6Al-4V)",
        "density_g_cm3": 4.43,
        "eur_per_kg": 42.00,
        "cut_rate_eur_per_min": 2.95,
        "cut_speed_mm_min": 520.0,
        "process_default": "5-Axis CNC Turning/Milling",
    },
}

TREATMENT_COST_PER_KG_OR_UNIT: dict[str, tuple[float, float]] = {
    # (fixed_eur_per_piece, eur_per_kg)
    "none": (0.0, 0.0),
    "passivation": (1.40, 0.65),
    "powder_coat": (2.80, 1.20),
    "anodize": (3.10, 0.90),
    "zinc_plate": (1.10, 0.55),
}

MATERIAL_ALIASES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:aisi\s*304|aisi\s*316l?|1\.4404|1\.4301|stainless(?:\s+steel)?|haponkestävä|ruostumaton|rst|hst)\b", re.I), "stainless_steel"),
    (re.compile(r"\b(?:ti-?6al-?4v|titanium|titaani|grade\s*5)\b", re.I), "titanium"),
    (re.compile(r"\b(?:cu-?etp|copper|kupari)\b", re.I), "copper"),
    (re.compile(r"\b(?:en-?aw|6061|5083|7075|alumiini|aluminum|aluminium)\b", re.I), "aluminum"),
    (re.compile(r"\b(?:s355|s235|st37|fe510|mild\s+steel|carbon\s+steel|teräs|steel)\b", re.I), "steel"),
]

TREATMENT_ALIASES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:passiv|peittaus|pickling)\b", re.I), "passivation"),
    (re.compile(r"\b(?:powder|jauhemaal|ral\s*\d{4})\b", re.I), "powder_coat"),
    (re.compile(r"\b(?:anodiz|anodis)\b", re.I), "anodize"),
    (re.compile(r"\b(?:zinc|galvaniz|sinkit)\b", re.I), "zinc_plate"),
]


class ParseOrERPValidationError(ValueError):
    """Raised when RFQ input/file parsing or validation fails."""


@dataclass
class ParsedRFQLine:
    drawing_reference: str
    part_name: str
    material: str
    thickness_mm: float
    width_mm: float
    length_mm: float
    quantity: int
    surface_treatment: str
    process_route: str
    unit_mass_kg: float
    total_mass_kg: float
    material_cost_eur: float
    machining_cost_eur: float
    treatment_cost_eur: float
    setup_fee_eur: float
    subtotal_net_eur: float
    vat_255_eur: float
    total_gross_eur: float


def normalize_material(raw: str) -> str:
    clean = (raw or "").strip().lower().replace(" ", "_")
    if clean in MATERIAL_CATALOG:
        return clean
    for pat, key in MATERIAL_ALIASES:
        if pat.search(raw or ""):
            return key
    raise ParseOrERPValidationError(
        f"Unsupported material '{raw}'. Supported alloys: {', '.join(MATERIAL_CATALOG.keys())}."
    )


def normalize_treatment(raw: str) -> str:
    clean = (raw or "none").strip().lower().replace(" ", "_")
    if clean in TREATMENT_COST_PER_KG_OR_UNIT:
        return clean
    for pat, key in TREATMENT_ALIASES:
        if pat.search(raw or ""):
            return key
    return "none"


def calculate_engineering_quote(
    *,
    drawing_reference: str,
    material: str,
    thickness_mm: float,
    quantity: int,
    surface_treatment: str = "none",
    width_mm: float = 200.0,
    length_mm: float = 300.0,
    part_name: str = "",
    margin_pct: float = 22.0,
    vat_rate: float = 0.255,
) -> ParsedRFQLine:
    """Compute real physical weight, blank stock material cost, cut/machining time cost, finishing, setup & Finnish VAT."""
    ref = (drawing_reference or "").strip()
    if not ref:
        raise ParseOrERPValidationError("Drawing reference is required.")
    mat_key = normalize_material(material)
    treat_key = normalize_treatment(surface_treatment)

    if thickness_mm <= 0 or thickness_mm > 200:
        raise ParseOrERPValidationError(f"Thickness {thickness_mm} mm must be between 0.1 and 200 mm.")
    if quantity <= 0 or quantity > 100_000:
        raise ParseOrERPValidationError(f"Quantity {quantity} must be between 1 and 100,000.")
    if width_mm <= 0 or width_mm > 6000 or length_mm <= 0 or length_mm > 12000:
        raise ParseOrERPValidationError("Part dimensions must be within standard sheet bounds (1-6000 x 1-12000 mm).")

    spec = MATERIAL_CATALOG[mat_key]
    # Volume in cm3: (mm -> cm = /10 each axis -> /1000)
    volume_cm3 = (width_mm * length_mm * thickness_mm) / 1000.0
    unit_mass_kg = round((volume_cm3 * spec["density_g_cm3"]) / 1000.0, 3)
    # Account for typical 12% nesting scrap factor on sheet/bar stock
    total_mass_kg = round(unit_mass_kg * quantity, 3)
    material_cost = round(total_mass_kg * 1.12 * spec["eur_per_kg"], 2)

    # Cut perimeter estimate (~ 2 * (W + L) + 15% internal cutouts) & thickness slowdown factor
    cut_length_mm = (2.0 * (width_mm + length_mm) * 1.15) * quantity
    thickness_factor = max(1.0, thickness_mm / 6.0)
    cut_minutes = (cut_length_mm * thickness_factor) / spec["cut_speed_mm_min"]
    machining_cost = round(cut_minutes * spec["cut_rate_eur_per_min"] + quantity * 0.45, 2)

    treat_piece, treat_kg = TREATMENT_COST_PER_KG_OR_UNIT[treat_key]
    treatment_cost = round(quantity * treat_piece + total_mass_kg * treat_kg, 2)

    # Standard CAM programming + machine setup fee per unique drawing
    setup_fee = 45.0 if quantity < 25 else 30.0
    direct_cost = material_cost + machining_cost + treatment_cost + setup_fee
    margin_mult = 1.0 + max(0.0, min(100.0, margin_pct)) / 100.0
    subtotal_net = round(direct_cost * margin_mult, 2)
    vat_amount = round(subtotal_net * vat_rate, 2)
    total_gross = round(subtotal_net + vat_amount, 2)

    route = (
        "CNC Turning / Milling"
        if thickness_mm > 25.0 or mat_key == "titanium"
        else spec["process_default"]
    )

    return ParsedRFQLine(
        drawing_reference=ref[:64],
        part_name=(part_name or ref)[:80],
        material=mat_key,
        thickness_mm=round(float(thickness_mm), 2),
        width_mm=round(float(width_mm), 1),
        length_mm=round(float(length_mm), 1),
        quantity=int(quantity),
        surface_treatment=treat_key,
        process_route=route,
        unit_mass_kg=unit_mass_kg,
        total_mass_kg=total_mass_kg,
        material_cost_eur=material_cost,
        machining_cost_eur=machining_cost,
        treatment_cost_eur=treatment_cost,
        setup_fee_eur=setup_fee,
        subtotal_net_eur=subtotal_net,
        vat_255_eur=vat_amount,
        total_gross_eur=total_gross,
    )


def extract_text_from_uploaded_bytes(filename: str, content: bytes) -> str:
    """Extract readable text from .csv/.txt/.dxf/.json or raw PDF text streams without third-party libs."""
    lower = (filename or "").lower()
    if lower.endswith(".pdf") or content[:4] == b"%PDF":
        chunks: list[str] = []
        # Decompress FlateDecode PDF streams when possible and collect parenthesized text tokens
        for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", content, flags=re.DOTALL):
            raw_stream = match.group(1)
            try:
                decoded = zlib.decompress(raw_stream).decode("latin-1", errors="ignore")
            except zlib.error:
                decoded = raw_stream.decode("latin-1", errors="ignore")
            tokens = re.findall(r"\(([^()]{1,200})\)\s*(?:Tj|'|\"|TJ)?", decoded)
            if tokens:
                chunks.append(" ".join(tokens))
        if chunks:
            return "\n".join(chunks)
        # Fallback: printable ASCII lines from raw bytes
        ascii_lines = re.findall(rb"[A-Za-z0-9_.,:;/@#%()+xX*\- ]{6,}", content)
        return "\n".join(line.decode("ascii", errors="ignore") for line in ascii_lines)

    return content.decode("utf-8", errors="replace")


def parse_rfq_text_or_csv(raw_text: str) -> list[dict[str, Any]]:
    """Parse multi-line CSV, TSV, or free-form RFQ email / drawing text into structured part specs."""
    text = (raw_text or "").strip()
    if not text:
        raise ParseOrERPValidationError("Paste RFQ email text / BOM rows or upload a CSV/PDF/DXF drawing file first.")

    # Detect delimited CSV / TSV / semicolon BOM only when structure actually looks tabular
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    detected_delim = None
    for cand in (";", "\t", ","):
        counts = [ln.count(cand) for ln in lines[:5]]
        if counts and counts[0] >= 2 and (len(counts) == 1 or sum(1 for c in counts if c >= 2) >= 2):
            detected_delim = cand
            break
    if lines and detected_delim is not None:
        delimiter = detected_delim
        reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
        rows = [[cell.strip() for cell in row] for row in reader if any(c.strip() for c in row)]
        if rows:
            first_low = " ".join(rows[0]).lower()
            has_header = any(k in first_low for k in ("drawing", "part", "material", "qty", "quantity", "thick"))
            header = [h.lower().replace(" ", "_") for h in rows[0]] if has_header else []
            data_rows = rows[1:] if has_header else rows
            parsed_csv: list[dict[str, Any]] = []
            for idx, r in enumerate(data_rows, start=1):
                if has_header and len(r) >= 2:
                    row_map = {header[i]: r[i] for i in range(min(len(header), len(r)))}
                    dwg = row_map.get("drawing") or row_map.get("drawing_reference") or row_map.get("part_id") or row_map.get("part") or f"DWG-{idx:03d}"
                    mat_raw = row_map.get("material") or row_map.get("alloy") or "steel"
                    thick_raw = row_map.get("thickness_mm") or row_map.get("thickness") or row_map.get("t") or "10"
                    qty_raw = row_map.get("quantity") or row_map.get("qty") or row_map.get("pcs") or "1"
                    treat_raw = row_map.get("surface_treatment") or row_map.get("treatment") or row_map.get("finish") or "none"
                    w_raw = row_map.get("width_mm") or row_map.get("width") or "200"
                    l_raw = row_map.get("length_mm") or row_map.get("length") or "300"
                    name_raw = row_map.get("part_name") or row_map.get("description") or dwg
                else:
                    dwg = r[0] or f"DWG-{idx:03d}"
                    mat_raw = r[1] if len(r) > 1 and r[1] else "steel"
                    thick_raw = r[2] if len(r) > 2 and r[2] else "10"
                    qty_raw = r[3] if len(r) > 3 and r[3] else "1"
                    treat_raw = r[4] if len(r) > 4 and r[4] else "none"
                    w_raw = r[5] if len(r) > 5 and r[5] else "200"
                    l_raw = r[6] if len(r) > 6 and r[6] else "300"
                    name_raw = dwg

                thick_num = float(re.search(r"[\d.]+", thick_raw).group(0)) if re.search(r"[\d.]+", thick_raw) else 10.0
                qty_num = int(float(re.search(r"[\d.]+", qty_raw).group(0))) if re.search(r"[\d.]+", qty_raw) else 1
                w_num = float(re.search(r"[\d.]+", w_raw).group(0)) if re.search(r"[\d.]+", w_raw) else 200.0
                l_num = float(re.search(r"[\d.]+", l_raw).group(0)) if re.search(r"[\d.]+", l_raw) else 300.0
                parsed_csv.append(
                    {
                        "drawing_reference": dwg,
                        "part_name": name_raw,
                        "material": normalize_material(mat_raw),
                        "thickness_mm": thick_num,
                        "quantity": qty_num,
                        "surface_treatment": normalize_treatment(treat_raw),
                        "width_mm": w_num,
                        "length_mm": l_num,
                    }
                )
            if parsed_csv:
                return parsed_csv

    # Free-form email / title-block line extraction
    items: list[dict[str, Any]] = []
    for idx, line in enumerate(lines, start=1):
        dwg_match = re.search(r"\b(?:DWG|DRW|PART|PN|ITEM)[-_#: ]*[A-Z0-9-]{2,20}\b", line, re.I)
        thick_match = re.search(r"(\d+(?:\.\d+)?)\s*mm\b", line, re.I)
        qty_match = re.search(r"(?:\bqty\b|\bkpl\b|\bpcs\b|\bx)\s*[:=]?\s*(\d+)\b|\b(\d+)\s*(?:pcs|kpl|units|ea)\b", line, re.I)
        dim_match = re.search(r"(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)\s*(?:mm)?", line)

        has_signal = bool(dwg_match or thick_match or qty_match or any(p.search(line) for p, _ in MATERIAL_ALIASES))
        if not has_signal:
            continue

        mat_key = "steel"
        for pat, key in MATERIAL_ALIASES:
            if pat.search(line):
                mat_key = key
                break
        treat_key = normalize_treatment(line)
        thick_val = float(thick_match.group(1)) if thick_match else 10.0
        qty_val = int(qty_match.group(1) or qty_match.group(2)) if qty_match else 1
        w_val = float(dim_match.group(1)) if dim_match else 200.0
        l_val = float(dim_match.group(2)) if dim_match else 300.0

        items.append(
            {
                "drawing_reference": dwg_match.group(0).strip() if dwg_match else f"DWG-LINE-{idx:02d}",
                "part_name": line[:60],
                "material": mat_key,
                "thickness_mm": thick_val,
                "quantity": qty_val,
                "surface_treatment": treat_key,
                "width_mm": w_val,
                "length_mm": l_val,
            }
        )

    if not items:
        raise ParseOrERPValidationError(
            "Could not extract any part specifications. Include CSV columns (drawing,material,thickness_mm,quantity,treatment) "
            "or lines like 'DWG-8842 stainless 15mm 300x200mm qty 50 passivation'."
        )
    return items


class QuoteRepository:
    """Thread-safe SQLite store for multi-tenant RFQ bundles and audit logs."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        default_path = Path(os.environ.get("TARJOUSKONE_DB", "/tmp/tarjouskone_quotes.db"))
        self.db_path = Path(db_path) if db_path else default_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rfq_quotes (
                    quote_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    drawing_summary TEXT NOT NULL,
                    lines_json TEXT NOT NULL,
                    subtotal_net_eur REAL NOT NULL,
                    vat_255_eur REAL NOT NULL,
                    total_gross_eur REAL NOT NULL,
                    erp_delivery_status TEXT NOT NULL,
                    erp_webhook_url TEXT NOT NULL DEFAULT '',
                    erp_response_detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def save_bundle(self, bundle: dict[str, Any]) -> None:
        with self._lock, closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO rfq_quotes (
                    quote_id, tenant_id, source_name, drawing_summary, lines_json,
                    subtotal_net_eur, vat_255_eur, total_gross_eur,
                    erp_delivery_status, erp_webhook_url, erp_response_detail, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bundle["quote_id"],
                    bundle["tenant_id"],
                    bundle["source_name"],
                    bundle["drawing_summary"],
                    json.dumps(bundle["lines"]),
                    bundle["subtotal_net_eur"],
                    bundle["vat_255_eur"],
                    bundle["total_gross_eur"],
                    bundle["erp_delivery_status"],
                    bundle.get("erp_webhook_url", ""),
                    bundle.get("erp_response_detail", ""),
                    bundle["created_at"],
                ),
            )
            conn.commit()

    def list_bundles(self, tenant_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, closing(self._connect()) as conn:
            if tenant_id:
                rows = conn.execute(
                    "SELECT * FROM rfq_quotes WHERE tenant_id = ? ORDER BY created_at DESC LIMIT ?",
                    (tenant_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM rfq_quotes ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            out.append(
                {
                    "quote_id": row["quote_id"],
                    "tenant_id": row["tenant_id"],
                    "source_name": row["source_name"],
                    "drawing_summary": row["drawing_summary"],
                    "lines": json.loads(row["lines_json"]),
                    "subtotal_net_eur": row["subtotal_net_eur"],
                    "vat_255_eur": row["vat_255_eur"],
                    "total_gross_eur": row["total_gross_eur"],
                    "erp_delivery_status": row["erp_delivery_status"],
                    "erp_webhook_url": row["erp_webhook_url"],
                    "erp_response_detail": row["erp_response_detail"],
                    "created_at": row["created_at"],
                }
            )
        return out

    def get_bundle(self, quote_id: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM rfq_quotes WHERE quote_id = ?", (quote_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "quote_id": row["quote_id"],
            "tenant_id": row["tenant_id"],
            "source_name": row["source_name"],
            "drawing_summary": row["drawing_summary"],
            "lines": json.loads(row["lines_json"]),
            "subtotal_net_eur": row["subtotal_net_eur"],
            "vat_255_eur": row["vat_255_eur"],
            "total_gross_eur": row["total_gross_eur"],
            "erp_delivery_status": row["erp_delivery_status"],
            "erp_webhook_url": row["erp_webhook_url"],
            "erp_response_detail": row["erp_response_detail"],
            "created_at": row["created_at"],
        }

    def delete_bundle(self, quote_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM rfq_quotes WHERE quote_id = ?", (quote_id,))
            conn.commit()
            return cur.rowcount > 0

    def purge_tenant(self, tenant_id: str) -> int:
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute("DELETE FROM rfq_quotes WHERE tenant_id = ?", (tenant_id,))
            conn.commit()
            return cur.rowcount


def push_quote_to_erp_webhook(webhook_url: str, bundle: dict[str, Any], timeout: int = 8) -> tuple[str, str]:
    """Perform a real HTTP POST to the workshop's ERP / Lemonsoft / Monitor webhook when configured."""
    clean_url = (webhook_url or "").strip()
    if not clean_url:
        return "READY_FOR_EXPORT", "Saved locally; download CSV/JSON or enter an ERP webhook URL to push live."
    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return "ERP_URL_INVALID", "Webhook URL must start with http:// or https://"

    req = urllib.request.Request(
        url=clean_url,
        data=json.dumps(bundle).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "TarjousKone-ERP-Relay/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            snippet = resp.read().decode("utf-8", errors="replace")[:200]
            return f"DELIVERED_HTTP_{resp.status}", snippet or f"HTTP {resp.status} OK"
    except urllib.error.HTTPError as exc:
        return f"DELIVERY_FAILED_HTTP_{exc.code}", exc.read().decode("utf-8", errors="replace")[:200]
    except urllib.error.URLError as exc:
        return "DELIVERY_FAILED_NETWORK", str(exc.reason)


def build_rfq_bundle(
    *,
    tenant_id: str,
    raw_items: list[dict[str, Any]],
    source_name: str = "Manual Entry",
    margin_pct: float = 22.0,
    erp_webhook_url: str = "",
) -> dict[str, Any]:
    """Convert raw parsed items into a complete engineering quote bundle and optionally push to ERP."""
    if not tenant_id or not tenant_id.isalnum():
        raise ParseOrERPValidationError("Tenant ID must be non-empty alphanumeric characters only.")
    lines: list[dict[str, Any]] = []
    for item in raw_items:
        line = calculate_engineering_quote(
            drawing_reference=str(item.get("drawing_reference") or ""),
            material=str(item.get("material") or "steel"),
            thickness_mm=float(item.get("thickness_mm", 10.0)),
            quantity=int(item.get("quantity", 1)),
            surface_treatment=str(item.get("surface_treatment") or "none"),
            width_mm=float(item.get("width_mm", 200.0)),
            length_mm=float(item.get("length_mm", 300.0)),
            part_name=str(item.get("part_name") or ""),
            margin_pct=margin_pct,
        )
        lines.append(asdict(line))

    if not lines:
        raise ParseOrERPValidationError("At least one valid RFQ line item is required.")

    subtotal_net = round(sum(l["subtotal_net_eur"] for l in lines), 2)
    vat_total = round(sum(l["vat_255_eur"] for l in lines), 2)
    gross_total = round(sum(l["total_gross_eur"] for l in lines), 2)
    quote_id = f"QT-{uuid.uuid4().hex[:8].upper()}"
    summary = (
        lines[0]["drawing_reference"]
        if len(lines) == 1
        else f"{lines[0]['drawing_reference']} (+{len(lines) - 1} more)"
    )
    bundle: dict[str, Any] = {
        "quote_id": quote_id,
        "tenant_id": tenant_id,
        "source_name": source_name[:80],
        "drawing_summary": summary,
        "lines": lines,
        "subtotal_net_eur": subtotal_net,
        "vat_255_eur": vat_total,
        "total_gross_eur": gross_total,
        "erp_delivery_status": "PENDING",
        "erp_webhook_url": erp_webhook_url.strip(),
        "erp_response_detail": "",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    status_str, detail = push_quote_to_erp_webhook(erp_webhook_url, bundle)
    bundle["erp_delivery_status"] = status_str
    bundle["erp_response_detail"] = detail
    return bundle


def export_bundles_csv(bundles: list[dict[str, Any]]) -> str:
    """Serialize persisted RFQ quote bundles into an ERP-importable CSV spreadsheet."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "quote_id",
            "created_at",
            "tenant_id",
            "source_name",
            "drawing_reference",
            "material",
            "process_route",
            "thickness_mm",
            "width_mm",
            "length_mm",
            "quantity",
            "unit_mass_kg",
            "total_mass_kg",
            "surface_treatment",
            "material_cost_eur",
            "machining_cost_eur",
            "treatment_cost_eur",
            "setup_fee_eur",
            "subtotal_net_eur",
            "vat_255_eur",
            "total_gross_eur",
            "erp_delivery_status",
        ]
    )
    for b in bundles:
        for ln in b.get("lines", []):
            writer.writerow(
                [
                    b["quote_id"],
                    b["created_at"],
                    b["tenant_id"],
                    b["source_name"],
                    ln["drawing_reference"],
                    ln["material"],
                    ln["process_route"],
                    ln["thickness_mm"],
                    ln["width_mm"],
                    ln["length_mm"],
                    ln["quantity"],
                    ln["unit_mass_kg"],
                    ln["total_mass_kg"],
                    ln["surface_treatment"],
                    ln["material_cost_eur"],
                    ln["machining_cost_eur"],
                    ln["treatment_cost_eur"],
                    ln["setup_fee_eur"],
                    ln["subtotal_net_eur"],
                    ln["vat_255_eur"],
                    ln["total_gross_eur"],
                    b["erp_delivery_status"],
                ]
            )
    return buf.getvalue()

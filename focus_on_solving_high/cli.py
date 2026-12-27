import sys
import json
import argparse
import logging
from focus_on_solving_high.engine import TenantContext, RFUEngine, ValidationError, RateLimitError, TenantIsolationError

# Suppress propagation or set higher log level during CLI execution if needed
logging.getLogger("focus_on_solving_high").setLevel(logging.WARNING)

def main():
    parser = argparse.ArgumentParser(description="TarjousKone CLI - Machine Shop Automated RFQ & Drawing Parser")
    parser.add_argument("--tenant-id", required=True, help="Tenant ID (alphanumeric)")
    parser.add_argument("--org", default="Default Machine Shop Oy", help="Organization name")
    parser.add_argument("--drawing", required=True, help="Drawing reference number (e.g. DWG-2024-001)")
    parser.add_argument("--material", default="steel", help="Material type (steel, stainless_steel, aluminum, etc.)")
    parser.add_argument("--thickness", type=float, default=10.0, help="Thickness in mm")
    parser.add_argument("--quantity", type=int, default=100, help="Part quantity")
    parser.add_argument("--treatment", default="powder_coat", help="Surface treatment")
    parser.add_argument("--json", action="store_true", help="Output result strictly as formatted JSON")

    args = parser.parse_args()

    tenant = TenantContext(tenant_id=args.tenant_id, organization_name=args.org)
    engine = RFUEngine()

    payload = {
        "drawing_reference": args.drawing,
        "material": args.material,
        "thickness_mm": args.thickness,
        "quantity": args.quantity,
        "surface_treatment": args.treatment
    }

    try:
        result = engine.process_rfq(tenant, payload)
        if args.json:
            print(json.dumps({"status": "success", "data": result}))
        else:
            print(f"[SUCCESS] Quote Generated: {result['quote_id']}")
            print(f"  Drawing: {result['drawing_reference']}")
            print(f"  Estimated Cost: €{result['estimated_cost_eur']:.2f}")
            print(f"  ERP Status: {result['erp_payload_status']}")
        sys.exit(0)
    except (ValidationError, RateLimitError, TenantIsolationError) as e:
        error_payload = {"status": "error", "error_type": type(e).__name__, "message": str(e)}
        if args.json:
            print(json.dumps(error_payload), file=sys.stderr)
        else:
            print(f"[ERROR] {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as ex:
        error_payload = {"status": "error", "error_type": "UnexpectedError", "message": str(ex)}
        if args.json:
            print(json.dumps(error_payload), file=sys.stderr)
        else:
            print(f"[FATAL] {ex}", file=sys.stderr)
        sys.exit(2)

if __name__ == "__main__":
    main()

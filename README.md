# TarjousKone - Automated RFQ & Subcontractor Quoting Portal for Finnish Machine Shops

Production-grade SaaS backend and core engine targeting high-cost administrative bottlenecks in Finnish metal workshops (Ostrobothnia, Pirkanmaa, Satakunta).

## Quick Start

### Running Locally
```bash
python3 focus_on_solving_high/web.py
```

### CLI Usage
```bash
python3 -m focus_on_solving_high.cli --tenant-id valmetsub01 --drawing DWG-2024-99 --material stainless_steel --thickness 12.5 --quantity 50 --json
```

### Running Test Suite
```bash
python3 -m unittest discover -s tests
```

### Deployment on Render.com & Azure
- Platform automatically detects `render.yaml` and builds using the `Dockerfile`.
- Binds cleanly to `$PORT` on `0.0.0.0` with `/health` and `/` endpoints.

## Architecture & Security
- **Tenant Isolation**: Strict alphanumeric validation per request context preventing path traversal and IDOR.
- **Rate Limiting & Quotas**: Token bucket rate safety & monthly usage caps with automated overage protection.
- **Structured JSON Logging**: Observability-ready log records with correlation IDs and GDPR audit trails.

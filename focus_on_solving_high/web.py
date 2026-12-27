import os
import json
import http.server
import socketserver
from urllib.parse import urlparse, parse_qs
from focus_on_solving_high.engine import TenantContext, RFUEngine, ValidationError, RateLimitError, TenantIsolationError

PORT = int(os.environ.get("PORT", "10000"))
engine = RFUEngine()
default_tenant = TenantContext(tenant_id="valmetsub01", organization_name="Ostrobothnia Precision Oy")

class CommercialHTTPRequestHandler(http.server.BaseHTTPRequestHandler):
    def _send_json(self, status_code: int, data: dict):
        response_bytes = json.dumps(data).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(response_bytes)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(response_bytes)

    def do_GET(self):
        parsed_url = urlparse(self.path)
        if parsed_url.path == "/health":
            health_data = {
                "status": "healthy",
                "service": "TarjousKone SaaS Core",
                "region": "northeurope",
                "compliance": "EU-GDPR / ESPR Ready"
            }
            self._send_json(200, health_data)
            return

        if parsed_url.path == "/":
            html_content = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>TarjousKone - Finnish Machine Shop RFQ &amp; Drawing Parser</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0f172a; color: #f8fafc; margin: 0; padding: 40px; }
        .container { max-width: 800px; margin: 0 auto; background: #1e293b; padding: 30px; border-radius: 12px; box-shadow: 0 10px 25px rgba(0,0,0,0.5); }
        h1 { color: #38bdf8; margin-top: 0; }
        .badge { background: #0369a1; color: #e0f2fe; padding: 4px 10px; border-radius: 6px; font-size: 0.85rem; font-weight: bold; }
        button { background: #0284c7; color: white; border: none; padding: 10px 20px; font-size: 1rem; border-radius: 6px; cursor: pointer; margin-top: 15px; }
        button:hover { background: #0369a1; }
        pre { background: #0f172a; padding: 15px; border-radius: 6px; overflow-x: auto; color: #34d399; }
    </style>
</head>
<body>
    <div class="container">
        <h1>TarjousKone <span class="badge">Production Ready</span></h1>
        <p>Automated RFQ &amp; Subcontractor Quoting Portal for Finnish Machine Shops (Ostrobothnia, Pirkanmaa, Satakunta).</p>
        <h3>Test API Endpoint</h3>
        <p>Submit a test RFQ bundle calculation instantly:</p>
        <button onclick="submitRFQ()">Simulate Incoming RFQ Bundle</button>
        <pre id="result">Click button above to execute simulation...</pre>
    </div>
    <script>
        async function submitRFQ() {
            document.getElementById('result').innerText = 'Processing CAD vision &amp; pushing to ERP...';
            try {
                const response = await fetch('/api/v1/rfq', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({
                        drawing_reference: 'DWG-FI-8842',
                        material: 'stainless_steel',
                        thickness_mm: 15.0,
                        quantity: 250,
                        surface_treatment: 'passivation'
                    })
                });
                const data = await response.json();
                document.getElementById('result').innerText = JSON.stringify(data, null, 2);
            } catch (err) {
                document.getElementById('result').innerText = 'Error: ' + err;
            }
        }
    </script>
</body>
</html>
"""
            response_bytes = html_content.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(response_bytes)))
            self.end_headers()
            self.wfile.write(response_bytes)
            return

        self._send_json(404, {"error": "Not Found"})

    def do_POST(self):
        parsed_url = urlparse(self.path)
        if parsed_url.path == "/api/v1/rfq":
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length)
            try:
                data = json.loads(body.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json(400, {"error": "Invalid JSON payload"})
                return

            try:
                result = engine.process_rfq(default_tenant, data)
                self._send_json(200, {"status": "success", "data": result})
            except (ValidationError, RateLimitError, TenantIsolationError) as e:
                self._send_json(400, {"status": "error", "error_type": type(e).__name__, "message": str(e)})
            except Exception as ex:
                self._send_json(500, {"status": "error", "error_type": "InternalServerError", "message": str(ex)})
            return

        self._send_json(404, {"error": "Not Found"})

def run_server():
    server_address = ("0.0.0.0", PORT)
    httpd = socketserver.TCPServer(server_address, CommercialHTTPRequestHandler)
    print(f"Starting TarjousKone web server on 0.0.0.0:{PORT}...")
    httpd.serve_forever()

if __name__ == "__main__":
    run_server()

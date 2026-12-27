# Use Cases

**Idea:** Focus on solving high-cost administrative, compliance, or documentation bottlenecks in Finland's strongest real-world industries: construction, forestry, municipal energy, and B2B subcontracting. Finland has a small domestic market (~5.6 million people), so successful Finnish tech startups target B2B workflows with strict Nordic regulations, high labor costs, and an easy expansion path to Sweden, Norway, and the EU. Here are four practical, realistic product ideas you can build solo or with a small team using high-demand cloud and AI tools (Python, Azure, React/TypeScript): 1. Construction & HVAC As-Built Drawing Tracker ("PiirustusVahti") - The Real-World Problem: Under Finland's updated Building Act (Rakentamislaki), digital building twins, BIM/CAD compliance, and accurate as-built documentation are legally required for permits and handovers. On construction sites in Espoo, Helsinki, and Tampere, subcontractors constantly mark up 2D PDF floor plans (electrical, HVAC, plumbing) on tablets, creating version chaos and costly disputes during final building inspections (käyttöönottokatselmus). - The Product: A lightweight web and mobile tool where site engineers upload 2D floor plans (PDF/DWG). An ML vision pipeline automatically detects revision clouds, compares old vs. new drawing versions pixel-by-pixel, extracts updated component counts (valves, fire dampers, sockets), and generates a legally compliant Finnish/English audit log for the main contractor. - Why It Sells in Finland: Construction and property maintenance companies face strict regulatory fines for missing handover docs. Even a €150–€400/month SaaS subscription per construction site pays for itself if it saves one engineer four hours a week. 2. Automated RFQ & Subcontractor Quoting Portal for Finnish Machine Shops ("TarjousKone") - The Real-World Problem: Finland has hundreds of small-to-medium metal workshops (konepajat) in regions like Ostrobothnia, Pirkanmaa, and Satakunta that supply parts to giants like Valmet, Ponsse, and Wärtsilä. When a workshop receives a Request for Quote (RFQ) email containing 30 PDF engineering drawings and an Excel sheet, an estimator spends half a day manually typing part numbers, materials, surface treatments, and quantities into their ERP system just to calculate a quote. - The Product: An email-integrated SaaS tool (rfq@yourcompany.fi) that ingests incoming RFQ bundles, uses vision + OCR to parse every attached 2D drawing's title block and tolerances, groups parts by material and thickness (e.g., laser cutting vs. CNC turning), and pushes a pre-filled quote draft directly into Finnish ERP systems (like Lemonsoft, Oscar, or Monitor ERP). - Why It Sells in Finland: Finnish machine shops suffer from an aging workforce and acute estimator shortages. Pricing this at €300–€800/month based on quote volume gives workshops an immediate, measurable ROI. 3. EU Sustainability & Material Passport Generator for Manufacturers ("MateriaaliPassi") - The Real-World Problem: Under the EU's Ecodesign for Sustainable Products Regulation (ESPR) and Digital Product Passport (DPP) mandates rolling out across Europe, Nordic manufacturers and furniture/building-product makers must track and prove the exact material composition, recyclability, and carbon footprint of every physical product they sell. Most SMEs still store this data scattered across 2D assembly drawings, supplier PDFs, and legacy spreadsheets. - The Product: An AI compliance platform that ingests a manufacturer's assembly drawings, Bill of Materials (BOM), and supplier material certificates, maps every sub-component to EU emission databases, and automatically generates a scannable QR-code Digital Product Passport and ESG compliance report. - Why It Sells in Finland: Finnish B2B companies export heavily to Germany and Sweden, where buyers strictly enforce EU sustainability documentation before signing supply contracts. 4. Municipal Utility & District Heating Schematic Digitizer ("VerkkoKartoittaja") - The Real-World Problem: Finland relies heavily on municipal district heating (kaukolämpö), water utilities, and local electrical grids. Many smaller Finnish municipalities and energy cooperatives still maintain thousands of legacy scanned paper or raster PDF schematics (P&IDs and piping diagrams) for substations and underground networks that aren't searchable in modern GIS/CAD platforms. - The Product: A specialized digitization service + SaaS platform tuned for Nordic utility symbols (valves, heat exchangers, pressure sensors, pipe diameters) that converts scanned legacy schematics into structured, searchable JSON/GIS assets with human-in-the-loop verification. - Why It Sells in Finland: Municipal utilities have stable budgets, strong mandates to modernize aging infrastructure, and strict data-residency preferences (hosting on EU/Nordic Azure regions gives you a major trust advantage). Comparison: Which One Should You Build First? My Recommendation: Start with Idea #2 (Machine Shop RFQ & Drawing Parser). Unlike municipalities or giant corporations, Finnish SME machine shops have flat hierarchies—you can message the Managing Director (Toimitusjohtaja) directly on LinkedIn, process 10 of their real PDF drawings in 60 seconds during a demo, and close your first paying customer within a month.

## UC-01: Successful Inbound RFQ Bundle Parsing & ERP Quote Generation
- **Actor:** Machine Shop Estimator (Toimitusjohtaja / Sales Engineer)
- **Category:** `happy_path` | **Priority:** `P0`
- **Preconditions:**
  - Tenant context is active and valid with sufficient monthly quota remaining
  - Incoming RFQ payload contains valid drawing references, materials, and quantities
- **Steps:**
  1. 1. Submit valid RFQ JSON payload via API endpoint POST /api/v1/rfq or CLI tool.
  2. 2. Engine validates tenant isolation parameters and verifies token rate limits.
  3. 3. System executes precise cost calculation model based on material thickness and multiplier rates.
  4. 4. System increments tenant monthly usage counter and dispatches pre-filled quote draft to ERP sync queue.
  5. 5. System returns structured JSON response containing quote ID, calculated cost, and execution duration.
- **Expected Outcome:** An exact quote is calculated in under 200ms, tenant quota is safely incremented, and an audit-ready JSON payload is returned.
- **Acceptance Criteria:**
  - [ ] HTTP 200 OK or CLI exit status 0 returned
  - [ ] Calculated cost matches formula: quantity * thickness * material_multiplier * 1.15
  - [ ] Structured JSON log emitted with correlation_id and tenant_id
- **Non-Functional Constraints:**
  - Latency < 200ms
  - Structured audit log emitted
  - Zero memory leaks

## UC-02: Boundary Validation for Extreme Thickness and Zero Quantities
- **Actor:** API Integrator / External Subcontractor
- **Category:** `edge_case` | **Priority:** `P1`
- **Preconditions:**
  - Tenant context is authenticated
  - Incoming payload contains boundary or invalid numeric values (e.g. thickness 0mm or 500mm)
- **Steps:**
  1. 1. Submit RFQ payload with thickness = 0.0 or thickness = 250.0mm.
  2. 2. Engine input parser inspects numeric boundaries (0 to 200mm allowable).
  3. 3. Pydantic-style validation guard catches out-of-bounds parameter instantly.
  4. 4. System aborts processing before calculation or ERP dispatch.
- **Expected Outcome:** Request is gracefully rejected with ValidationError explaining allowable numerical bounds.
- **Acceptance Criteria:**
  - [ ] HTTP 400 Bad Request or CLI exit status 1 returned
  - [ ] Error response clearly states boundary violation without exposing internal stack traces
  - [ ] Warning log recorded with correlation ID
- **Non-Functional Constraints:**
  - Fail-safe input rejection
  - No internal stack trace exposure

## UC-03: Graceful Handling of Malformed JSON and Unsupported Materials
- **Actor:** API Integrator / Automated Webhook Service
- **Category:** `error_handling` | **Priority:** `P1`
- **Preconditions:**
  - HTTP server is running and reachable
  - Client sends malformed JSON or unsupported material string (e.g. 'unobtanium')
- **Steps:**
  1. 1. Client transmits HTTP POST with corrupted JSON syntax or unsupported material type.
  2. 2. Web handler catches json.JSONDecodeError or engine catches material ValidationError.
  3. 3. System prevents unhandled exceptions from crashing the server worker process.
  4. 4. System formats a standardized JSON error envelope containing error type and descriptive message.
- **Expected Outcome:** Server remains fully operational and responds with HTTP 400 containing clear error classification.
- **Acceptance Criteria:**
  - [ ] HTTP 400 Bad Request returned for malformed JSON
  - [ ] Error payload contains 'status': 'error', 'error_type', and 'message'
  - [ ] Server process remains alive and healthy for subsequent requests
- **Non-Functional Constraints:**
  - High availability resilience
  - Zero server downtime on malformed input

## UC-04: Tenant Isolation Enforcement & Anti-IDOR Security Validation
- **Actor:** Security Auditor / Malicious Tenant
- **Category:** `security` | **Priority:** `P0`
- **Preconditions:**
  - Tenant ID parameter contains illegal characters, path traversal strings, or SQL injection vectors
- **Steps:**
  1. 1. Submit API request or CLI command with malicious tenant ID (e.g. '../../etc/passwd' or 'tenant;drop table users;').
  2. 2. TenantContext.validate_tenant() executes alphanumeric strictness checks.
  3. 3. System intercepts cross-tenant access attempt before database query or file read.
  4. 4. System rejects request with TenantIsolationError and logs security incident.
- **Expected Outcome:** Request is blocked immediately with TenantIsolationError, protecting multi-tenant data boundary.
- **Acceptance Criteria:**
  - [ ] Tenant ID must satisfy isalnum() check
  - [ ] HTTP 400 Bad Request or exit status 1 returned
  - [ ] Security audit log records potential intrusion attempt with correlation ID
- **Non-Functional Constraints:**
  - Strict tenant isolation via RLS principles
  - OWASP Top 10 compliance against injection & IDOR

## UC-05: Rate Limiting and Token Bucket Quota Enforcement
- **Actor:** High-Volume Automated Bot / Rapid Client
- **Category:** `performance` | **Priority:** `P1`
- **Preconditions:**
  - Rate limiter capacity is configured (e.g. 20 tokens, refill rate 2.0/sec)
  - Tenant monthly quota limit is reached or rapid burst requests are sent
- **Steps:**
  1. 1. Client executes rapid sequence of concurrent RFQ processing requests exceeding token capacity.
  2. 2. RateLimiter.acquire() checks elapsed time and available token balance.
  3. 3. When tokens or monthly quota are exhausted, engine raises RateLimitError.
  4. 4. System rejects request with HTTP 400 / RateLimitError and logs warning.
- **Expected Outcome:** Excessive requests are throttled instantly, preventing denial-of-service (DoS) and cost runaway on AI inference.
- **Acceptance Criteria:**
  - [ ] Rate limit triggers within 1-2 excess requests
  - [ ] Error message clearly indicates rate limit or quota exhaustion
  - [ ] System recovers automatically once refill interval elapses
- **Non-Functional Constraints:**
  - Token bucket rate safety
  - Protected compute resources under high load

## UC-06: Accessible CLI and JSON Output Formatting for Screen Readers & CI Pipelines
- **Actor:** DevOps Engineer / Screen Reader User
- **Category:** `accessibility` | **Priority:** `P2`
- **Preconditions:**
  - CLI execution requires structured machine-readable output or human-readable text
- **Steps:**
  1. 1. Execute CLI with `--json` flag or standard text display mode.
  2. 2. Verify all outputs use clear, descriptive plain-text or valid JSON without relying strictly on color formatting.
  3. 3. Verify error messages are printed to stderr while success outputs print to stdout.
- **Expected Outcome:** Outputs are fully accessible to automated parsers, CI/CD runners, and assistive technologies.
- **Acceptance Criteria:**
  - [ ] Valid JSON structure emitted when `--json` flag is provided
  - [ ] Errors directed to stderr with clear text descriptions
  - [ ] No reliance on color codes for critical status communication
- **Non-Functional Constraints:**
  - WCAG / CLI accessibility compliance
  - Clean stdout/stderr separation

## UC-07: GDPR / CCPA Data Subject Access Request (DSAR) & Right-to-Be-Forgotten Purge
- **Actor:** Data Protection Officer (DPO) / Tenant Admin
- **Category:** `compliance` | **Priority:** `P0`
- **Preconditions:**
  - Tenant requests complete export or permanent deletion of all stored RFQ logs and quote history under GDPR Article 17
- **Steps:**
  1. 1. DPO initiates tenant data export or purge command referencing `tenant_id`.
  2. 2. System queries all tenant-scoped records using strictly validated tenant isolation filters.
  3. 3. System generates cryptographically verified export archive or securely purges tenant records from storage.
  4. 4. System emits immutable compliance audit log recording the DSAR fulfillment timestamp.
- **Expected Outcome:** All tenant data is exported or purged completely without leaking cross-tenant information, satisfying GDPR mandates.
- **Acceptance Criteria:**
  - [ ] Zero data leakage across tenant boundaries during export
  - [ ] Complete purging of tenant identifiers and quote history upon deletion request
  - [ ] Audit log generated for regulatory compliance verification
- **Non-Functional Constraints:**
  - EU GDPR & CCPA compliance
  - Cryptographic audit trail

## UC-08: Commercial Operations Health Check & Usage Metering Telemetry
- **Actor:** SaaS Platform Operations / Azure Application Insights
- **Category:** `commercial_ops` | **Priority:** `P0`
- **Preconditions:**
  - HTTP server is running and healthy
  - Operations monitoring agent polls health endpoint
- **Steps:**
  1. 1. Send HTTP GET request to `/health` endpoint.
  2. 2. System inspects internal service dependencies and regional configuration (North Europe Azure).
  3. 3. System returns structured JSON health status with service name, region, and compliance readiness.
  4. 4. Structured telemetry logs record request latency and tenant usage metrics.
- **Expected Outcome:** Health check returns HTTP 200 OK with detailed service metadata and zero downtime indicators.
- **Acceptance Criteria:**
  - [ ] HTTP 200 OK returned on `/health`
  - [ ] Response includes service name, region ('northeurope'), and compliance status
  - [ ] Structured JSON logging records operational telemetry
- **Non-Functional Constraints:**
  - Latency < 50ms for health checks
  - Commercial Azure enterprise telemetry readiness

# Product Blueprint & Commercial Feasibility Assessment

## 1. PRODUCT VISION, MARKET & SCOPE

### Core Value Proposition
* **Problem:** Finnish SME machine shops (*konepajat*) face an acute shortage of human estimators. Processing incoming RFQs requires manually parsing complex 2D engineering PDFs, matching material specs, and keying data into legacy ERPs (Lemonsoft, Oscar, Monitor). This costs half a day per RFQ bundle.
* **Solution ("TarjousKone"):** An automated, email-integrated ingestion and parsing engine that extracts title block data, tolerances, and material types from technical drawings via multi-modal AI vision, categorizes machining operations, and populates draft quotes directly into local ERP systems.
* **Differentiation:** Unlike generic global OCR or document AI tools, TarjousKone is explicitly optimized for Nordic manufacturing conventions, Finnish/Swedish technical vocabulary, and integration hooks into regional ERPs.

### Commercial Model & Unit Economics
* **Pricing Tiers:**
  * *Starter:* €300/month (up to 50 RFQ bundles/month, single user).
  * *Pro:* €650/month (up to 200 RFQ bundles/month, multi-user, ERP sync integrations).
  * *Enterprise:* Custom pricing (€1,200+/month) for custom ERP webhooks, dedicated EU-region VPC, and SLA guarantees.
* **Token/Usage Metering:** Metering based on processed PDF pages and drawing sheet extractions, with hard rate limits and automated overage blocks.
* **Cost Safeguards:** Strict input token caps, prompt-injection sanitization guards, and local caching of repetitive part numbers to minimize LLM inference costs.

### Minimum Viable Product (MVP)
* Inbound email webhook parser (`rfq@company.fi`).
* PDF splitting and visual drawing extraction.
* Multi-modal LLM pipeline parsing title blocks (material, thickness, quantity, tolerances).
* Web dashboard allowing human-in-the-loop validation, correction, and CSV/JSON export.

### Future Scope (v2.0)
* Direct bi-directional API connectors for Lemonsoft and Monitor ERP.
* Automated nesting/laser-cutting time estimation algorithms.
* Supplier auto-bidding portals for raw material sourcing.

---

## 2. TECHNICAL FEASIBILITY & ENTERPRISE ARCHITECTURE

### Recommended Tech Stack
* **Frontend:** React, TypeScript, Tailwind CSS, Vite (hosted on Azure Static Web Apps).
* **Backend:** Python (FastAPI) for asynchronous ingestion, celery task queues, and AI orchestration (hosted on Azure Container Apps).
* **Database:** PostgreSQL (Azure Database for PostgreSQL) featuring Row-Level Security (RLS) for absolute tenant isolation.
* **Cloud/Hosting:** Microsoft Azure (North Europe / West Europe regions to guarantee strict EU data residency).

### Key Technical Challenges & Bottlenecks
* **Non-Standard Engineering Drawings:** Poorly scanned or hand-annotated PDFs requiring advanced preprocessing (deskewing, contrast adjustment).
* **AI Hallucinations on Tolerances:** Strict validation rules required using Pydantic schemas to prevent invalid dimension outputs.
* **Latency SLAs:** Processing a 30-drawing bundle must complete under 120 seconds to maintain an interactive user experience.

### High-Level Architecture & Data Flow
```
[Inbound Email/Upload] --> Azure Blob Storage --> FastAPI Webhook Handler
                                                      |
                                           (Async Celery Worker)
                                                      |
                                            [Vision/OCR Pipeline]
                                                      |
                                            [Pydantic Validator]
                                                      |
                                          PostgreSQL (Tenant RLS)
                                                      |
                                         [Web UI / Human Validation]
```

---

## 3. FULL FEASIBILITY & COMPLIANCE ASSESSMENT

### Technical Feasibility
* Highly feasible. Mainstream multi-modal LLMs combined with traditional computer vision libraries (`pdf2image`, OpenCV) can achieve >90% extraction accuracy on standardized engineering title blocks.

### Operational Feasibility
* **Engineering:** Solo developer or small team (1 Full-stack, 1 AI/Python engineer).
* **Monitoring:** Datadog or Azure Application Insights tracking API response times, LLM error rates, and queue backlogs.
* **Environments:** Strict separation across Development, Staging, and Production Azure resource groups.

### Legal, Security & Compliance Feasibility
* **GDPR & Privacy:** Full compliance with EU GDPR (right to be forgotten, data portability, DPA agreements with cloud vendors). No training on customer intellectual property.
* **Security (OWASP Top 10):** Strong RBAC, tenant isolation via PostgreSQL RLS, input sanitization against prompt injection, and OAuth2/OIDC authentication.
* **Accessibility:** WCAG 2.1 AA compliance across the React web dashboard.

---

## 4. RISK ANALYSIS & MITIGATION

1. **Risk (AI Quality):** LLM hallucinates part tolerances or dimensions.
   * *Mitigation:* Mandatory human-in-the-loop validation UI with confidence-score color coding before quote generation.
2. **Risk (Security/Data Leak):** Sensitive engineering schematics exposed across tenants.
   * *Mitigation:* Strict tenant segregation via database RLS and encryption at rest/in transit using Azure Key Vault.
3. **Risk (API Cost Runaway):** Malicious upload of oversized PDF payloads driving up vision API costs.
   * *Mitigation:* Strict file-size limits (max 50MB), page count caps, and rate-limiting per tenant.
4. **Risk (Market Adoption):** Resistance from legacy machine shop owners.
   * *Mitigation:* Focus on immediate, measurable time-to-value (process their exact PDF live on a 5-minute sales call).
5. **Risk (Legal/IP):** Liability errors in automated quoting leading to financial losses for the machine shop.
   * *Mitigation:* Clear Terms of Service establishing TarjousKone as a decision-support tool, requiring final human sign-off on all quotes.

---

## 5. OBSERVABILITY, CI/CD & NEXT STEPS ACTION PLAN

### Telemetry & CI/CD Gates
* **Structured Logging:** JSON-formatted logs with correlation IDs tracing requests from email ingestion to database commit.
* **LLM Metrics:** Real-time dashboards tracking token usage, latency per document, and extraction failure rates.
* **CI/CD Pipeline:** GitHub Actions running automated unit tests, linting, security vulnerability scans (Snyk/Trivy), and automated deployment to staging.

### Sequential Roadmap
* **Step 1 (Concept & Outreach):** Build a basic click-dummy and cold-email 20 Finnish machine shop owners for validation.
* **Step 2 (MVP Build):** Develop core PDF ingestion and LLM title-block extraction over 4–6 weeks.
* **Step 3 (Pilot Phase):** Onboard 2 pilot machine shops in Ostrobothnia for free testing and feedback.
* **Step 4 (Commercial Launch):** Introduce paid SaaS tiers, apply for Business Finland startup grants, and scale outbound sales.
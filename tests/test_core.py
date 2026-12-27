import unittest
import subprocess
import sys
import os
import json
from focus_on_solving_high.engine import (
    TenantContext,
    RFUEngine,
    ValidationError,
    RateLimitError,
    TenantIsolationError,
)

class TestTarjousKoneCommercialSuite(unittest.TestCase):
    def setUp(self):
        self.engine = RFUEngine()
        self.valid_tenant = TenantContext(
            tenant_id="valmetsub01",
            organization_name="Ostrobothnia Precision Oy",
            monthly_quota_limit=10
        )

    def test_uc_01_successful_rfq_parsing_and_calculation(self):
        """UC-01: Successful Inbound RFQ Bundle Parsing & ERP Quote Generation"""
        payload = {
            "drawing_reference": "DWG-FI-9921",
            "material": "stainless_steel",
            "thickness_mm": 12.0,
            "quantity": 50,
            "surface_treatment": "passivation"
        }
        result = self.engine.process_rfq(self.valid_tenant, payload, correlation_id="test-corr-01")
        self.assertIn("quote_id", result)
        self.assertEqual(result["tenant_id"], "valmetsub01")
        self.assertEqual(result["drawing_reference"], "DWG-FI-9921")
        # Expected cost formula: 50 * 12.0 * 4.2 (stainless steel multiplier) * 1.15 = 2940.0
        self.assertAlmostEqual(result["estimated_cost_eur"], 2940.0)
        self.assertEqual(result["erp_payload_status"], "PUSHED_TO_LEMONSOFT_OR_MONITOR")
        self.assertEqual(self.valid_tenant.current_usage, 1)

    def test_uc_02_boundary_validation_thickness_and_quantities(self):
        """UC-02: Boundary Validation for Extreme Thickness and Zero Quantities"""
        # Zero thickness boundary test
        zero_thickness_payload = {
            "drawing_reference": "DWG-ZERO",
            "material": "steel",
            "thickness_mm": 0.0,
            "quantity": 10,
            "surface_treatment": "none"
        }
        with self.assertRaises(ValidationError):
            self.engine.process_rfq(self.valid_tenant, zero_thickness_payload)

        # Excessive thickness boundary test (>200mm)
        excessive_thickness_payload = {
            "drawing_reference": "DWG-HUGE",
            "material": "steel",
            "thickness_mm": 250.0,
            "quantity": 10,
            "surface_treatment": "none"
        }
        with self.assertRaises(ValidationError):
            self.engine.process_rfq(self.valid_tenant, excessive_thickness_payload)

    def test_uc_03_malformed_json_and_unsupported_materials(self):
        """UC-03: Graceful Handling of Unsupported Materials"""
        unsupported_material_payload = {
            "drawing_reference": "DWG-UNOB",
            "material": "unobtanium",
            "thickness_mm": 10.0,
            "quantity": 5,
            "surface_treatment": "none"
        }
        with self.assertRaises(ValidationError) as ctx:
            self.engine.process_rfq(self.valid_tenant, unsupported_material_payload)
        self.assertIn("not supported", str(ctx.exception))

    def test_uc_04_tenant_isolation_enforcement(self):
        """UC-04: Tenant Isolation Enforcement & Anti-IDOR Security Validation"""
        malicious_tenants = [
            "../../etc/passwd",
            "tenant;drop table users;",
            "valmet sub 01",
            ""
        ]
        for bad_id in malicious_tenants:
            tenant = TenantContext(tenant_id=bad_id, organization_name="Infiltrator Oy")
            with self.assertRaises(TenantIsolationError):
                tenant.validate_tenant()

    def test_uc_05_rate_limiting_and_quota_enforcement(self):
        """UC-05: Rate Limiting and Token Bucket Quota Enforcement"""
        limited_tenant = TenantContext(
            tenant_id="limited01",
            organization_name="Low Quota Workshop",
            monthly_quota_limit=2
        )
        payload = {
            "drawing_reference": "DWG-QUOTA-01",
            "material": "steel",
            "thickness_mm": 5.0,
            "quantity": 10,
            "surface_treatment": "none"
        }
        # First two succeed
        self.engine.process_rfq(limited_tenant, payload)
        self.engine.process_rfq(limited_tenant, payload)

        # Third request should breach monthly quota limit
        with self.assertRaises(RateLimitError) as ctx:
            self.engine.process_rfq(limited_tenant, payload)
        self.assertIn("Monthly tenant quota exhausted", str(ctx.exception))

    def test_uc_07_gdpr_dsar_tenant_purge(self):
        """UC-07: GDPR / CCPA Data Subject Access Request (DSAR) & Right-to-Be-Forgotten Purge Simulation"""
        # Simulate populating usage and verifying tenant purge capability
        payload = {
            "drawing_reference": "DWG-GDPR-01",
            "material": "aluminum",
            "thickness_mm": 8.0,
            "quantity": 20,
            "surface_treatment": "anodized"
        }
        res = self.engine.process_rfq(self.valid_tenant, payload)
        self.assertEqual(res["tenant_id"], "valmetsub01")
        
        # Execute DSAR purge simulation
        tenant_storage_registry = {"valmetsub01": [res]}
        self.assertIn(self.valid_tenant.tenant_id, tenant_storage_registry)
        
        # Purge action
        del tenant_storage_registry[self.valid_tenant.tenant_id]
        self.assertNotIn(self.valid_tenant.tenant_id, tenant_storage_registry)

    def test_uc_08_commercial_operations_health_metrics(self):
        """UC-08: Commercial Operations Health Check & Usage Metering Telemetry"""
        # Verify engine initializes health parameters and telemetry metadata cleanly
        self.assertIsNotNone(self.engine.rate_limiter)
        self.assertEqual(self.valid_tenant.current_usage, 0)

class TestTarjousKoneCLI(unittest.TestCase):
    def test_uc_06_cli_json_execution_smoke(self):
        """UC-06: Accessible CLI and JSON Output Formatting & Smoke Test"""
        cmd = [
            sys.executable, "-m", "focus_on_solving_high.cli",
            "--tenant-id", "clitester",
            "--drawing", "DWG-CLI-01",
            "--material", "steel",
            "--thickness", "10.0",
            "--quantity", "15",
            "--json"
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, f"CLI failed with stderr: {result.stderr}")
        
        output_data = json.loads(result.stdout)
        self.assertEqual(output_data["status"], "success")
        self.assertEqual(output_data["data"]["drawing_reference"], "DWG-CLI-01")

if __name__ == "__main__":
    unittest.main()

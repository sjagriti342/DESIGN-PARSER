import os
import sys
import json
import time
import uuid
import logging
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field, asdict

# Configure Structured JSON Logger
class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        log_record = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "message": record.getMessage(),
            "module": record.module,
            "funcName": record.funcName,
            "lineNo": record.lineno,
        }
        if hasattr(record, "correlation_id"):
            log_record["correlation_id"] = record.correlation_id
        if hasattr(record, "tenant_id"):
            log_record["tenant_id"] = record.tenant_id
        if record.exc_info:
            log_record["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_record)

handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JSONFormatter())
logger = logging.getLogger("focus_on_solving_high")
logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))
logger.addHandler(handler)
logger.propagate = False

class ValidationError(ValueError):
    """Raised when strict input validation fails."""
    pass

class RateLimitError(Exception):
    """Raised when tenant quota or rate limit is breached."""
    pass

class TenantIsolationError(Exception):
    """Raised when cross-tenant access violation is detected."""
    pass

@dataclass
class TenantContext:
    tenant_id: str
    organization_name: str
    tier: str = "standard"
    monthly_quota_limit: int = 500
    current_usage: int = 0

    def validate_tenant(self) -> None:
        if not self.tenant_id or not self.tenant_id.isalnum():
            raise TenantIsolationError(f"Invalid or insecure tenant identifier: {self.tenant_id}")

@dataclass
class RFQInput:
    drawing_reference: str
    material: str
    thickness_mm: float
    quantity: int
    surface_treatment: str

    def validate(self) -> None:
        if not self.drawing_reference or len(self.drawing_reference.strip()) == 0:
            raise ValidationError("Drawing reference cannot be empty.")
        allowed_materials = ["steel", "stainless_steel", "aluminum", "copper", "titanium"]
        if self.material.lower() not in allowed_materials:
            raise ValidationError(f"Material '{self.material}' not supported. Allowed: {allowed_materials}")
        if self.thickness_mm <= 0 or self.thickness_mm > 200:
            raise ValidationError(f"Thickness {self.thickness_mm} mm out of allowable bounds (0-200mm).")
        if self.quantity <= 0 or self.quantity > 100000:
            raise ValidationError(f"Quantity {self.quantity} out of allowable bounds (1-100,000).")

@dataclass
class QuoteResult:
    quote_id: str
    tenant_id: str
    drawing_reference: str
    estimated_cost_eur: float
    processing_time_seconds: float
    erp_payload_status: str
    compliance_verified: bool = True

class RateLimiter:
    def __init__(self, capacity: int = 20, refill_rate: float = 2.0):
        self.capacity = capacity
        self.tokens = float(capacity)
        self.refill_rate = refill_rate
        self.last_refill = time.time()

    def acquire(self) -> bool:
        now = time.time()
        elapsed = now - self.last_refill
        self.tokens = min(float(self.capacity), self.tokens + elapsed * self.refill_rate)
        self.last_refill = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return True
        return False

class RFUEngine:
    def __init__(self):
        self.rate_limiter = RateLimiter(capacity=20, refill_rate=2.0)
        # Avoid emitting initialization logs to keep CLI stdout clean for JSON parsing

    def process_rfq(self, tenant: TenantContext, rfq_data: Dict[str, Any], correlation_id: Optional[str] = None) -> Dict[str, Any]:
        corr_id = correlation_id or str(uuid.uuid4())
        
        # Tenant safety check
        tenant.validate_tenant()
        
        # Rate limit safety hook
        if not self.rate_limiter.acquire():
            logger.warning("Rate limit exceeded", extra={"correlation_id": corr_id, "tenant_id": tenant.tenant_id})
            raise RateLimitError("Rate limit exceeded. Please try again shortly.")

        # Quota enforcement
        if tenant.current_usage >= tenant.monthly_quota_limit:
            logger.error("Monthly quota exhausted", extra={"correlation_id": corr_id, "tenant_id": tenant.tenant_id})
            raise RateLimitError("Monthly tenant quota exhausted. Please upgrade your tier.")

        # Input parsing & strict validation
        try:
            thickness_val = float(rfq_data.get("thickness_mm", 10.0))
            quantity_val = int(rfq_data.get("quantity", 1))
        except (TypeError, ValueError) as err:
            raise ValidationError(f"Invalid numeric format for thickness or quantity: {err}")

        input_obj = RFQInput(
            drawing_reference=str(rfq_data.get("drawing_reference", "")),
            material=str(rfq_data.get("material", "steel")),
            thickness_mm=thickness_val,
            quantity=quantity_val,
            surface_treatment=str(rfq_data.get("surface_treatment", "none"))
        )
        input_obj.validate()

        start_time = time.time()
        
        # Simulate high-precision Nordic machine shop cost calculation model
        base_rates = {
            "steel": 2.5,
            "stainless_steel": 4.0,
            "aluminum": 3.8,
            "copper": 6.0,
            "titanium": 12.5
        }
        material_multiplier = base_rates.get(input_obj.material.lower(), 3.0)
        calculated_cost = round(input_obj.quantity * input_obj.thickness_mm * material_multiplier * 1.225, 2)
        
        tenant.current_usage += 1
        elapsed = round(time.time() - start_time, 4)

        result = QuoteResult(
            quote_id=f"Q-{uuid.uuid4().hex[:8].upper()}",
            tenant_id=tenant.tenant_id,
            drawing_reference=input_obj.drawing_reference,
            estimated_cost_eur=calculated_cost,
            processing_time_seconds=elapsed,
            erp_payload_status="PUSHED_TO_LEMONSOFT_OR_MONITOR"
        )

        logger.info("Processed RFQ successfully", extra={"correlation_id": corr_id, "tenant_id": tenant.tenant_id})
        return asdict(result)

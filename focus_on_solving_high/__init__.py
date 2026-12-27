"""
Focus on Solving High - Commercial B2B SaaS Core Package.
Designed for Finnish industrial automation (TarjousKone / Machine Shop RFQ Parser).
"""

__version__ = "1.0.0"
__author__ = "Principal Enterprise Architect"

from focus_on_solving_high.engine import (
    TenantContext,
    RFUEngine,
    ValidationError,
    RateLimitError,
    TenantIsolationError,
)

__all__ = [
    "TenantContext",
    "RFUEngine",
    "ValidationError",
    "RateLimitError",
    "TenantIsolationError",
]

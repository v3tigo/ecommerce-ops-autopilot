"""Ops metrics snapshot, computed from processed sample data.

These describe the *sample run only* — they are not client results.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Metrics:
    orders_processed: int
    auto_fulfil_rate: float
    exception_rate: float
    at_risk_revenue_held: Decimal
    recovery_pipeline_value: Decimal
    average_risk_score: float
    split_shipments: int


def compute_metrics(order_results: list, recovery_plans: list) -> Metrics:
    """Aggregate engine order results + recovery plans."""
    n = len(order_results)
    if n == 0:
        return Metrics(0, 0.0, 0.0, Decimal("0"), Decimal("0"), 0.0, 0)
    auto = sum(1 for r in order_results if r.risk.decision == "auto_fulfil")
    exceptions = sum(1 for r in order_results
                     if r.risk.decision != "auto_fulfil" or r.allocation.exceptions)
    held = sum((r.order.total for r in order_results
                if r.risk.decision in {"manual_review", "hold"}), Decimal("0"))
    pipeline = sum((p.pipeline_value for p in recovery_plans), Decimal("0"))
    return Metrics(
        orders_processed=n,
        auto_fulfil_rate=round(auto / n, 3),
        exception_rate=round(exceptions / n, 3),
        at_risk_revenue_held=held,
        recovery_pipeline_value=pipeline,
        average_risk_score=round(sum(r.risk.score for r in order_results) / n, 1),
        split_shipments=sum(1 for r in order_results if r.allocation.split_shipment),
    )

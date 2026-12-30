"""Returns engine: eligibility, resolution, restocking fee, RMA record.

Policy (all thresholds in OpsConfig):
- Within ``return_window_days`` of delivery: refund / exchange / store credit.
- Up to ``store_credit_window_days``: store credit only.
- After that: rejected, with the reason recorded.
- Hygiene / final-sale / gift-card categories are excluded — *unless* the
  item arrived damaged/defective, which is always the store's problem.
- Restocking fee applies to opened / changed-mind returns, never to damaged.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from .config import OpsConfig
from .models import Order


@dataclass(frozen=True)
class ReturnRequest:
    order_id: str
    sku: str
    category: str
    quantity: int
    unit_price: Decimal
    reason: str  # damaged | defective | wrong_size | changed_mind | wrong_item
    requested: str  # refund | exchange | store_credit
    condition: str = "unopened"  # unopened | opened


@dataclass(frozen=True)
class ReturnDecision:
    eligible: bool
    resolution: str  # refund | exchange | store_credit | rejected
    refund_amount: Decimal
    restocking_fee: Decimal
    rma_id: str | None
    reasons: tuple[str, ...]
    days_since_delivery: int


def evaluate_return(
    order: Order,
    request: ReturnRequest,
    requested_at: datetime,
    config: OpsConfig,
) -> ReturnDecision:
    reasons: list[str] = []
    if order.delivered_at is None:
        return ReturnDecision(False, "rejected", Decimal("0"), Decimal("0"), None,
                              ("order has no delivery date — cannot verify eligibility",), -1)
    days = (requested_at.date() - order.delivered_at.date()).days
    gross = request.unit_price * request.quantity
    store_fault = request.reason in {"damaged", "defective", "wrong_item"}

    if request.category.lower() in config.excluded_categories and not store_fault:
        reasons.append(f"category '{request.category}' is excluded from returns")
        return ReturnDecision(False, "rejected", Decimal("0"), Decimal("0"), None,
                              tuple(reasons), days)
    if days > config.store_credit_window_days and not store_fault:
        reasons.append(f"{days} days since delivery exceeds the "
                       f"{config.store_credit_window_days}-day limit")
        return ReturnDecision(False, "rejected", Decimal("0"), Decimal("0"), None,
                              tuple(reasons), days)

    if days > config.return_window_days and not store_fault:
        resolution = "store_credit"
        reasons.append(f"{days} days since delivery: past the {config.return_window_days}-day "
                       "refund window, store credit offered instead")
    else:
        resolution = request.requested if request.requested in {
            "refund", "exchange", "store_credit"} else "refund"
        reasons.append(f"within the {config.return_window_days}-day window ({days} days)")

    fee = Decimal("0")
    if not store_fault and (request.condition == "opened" or request.reason == "changed_mind"):
        fee = (gross * config.restocking_fee_pct).quantize(Decimal("0.01"))
        reasons.append(f"restocking fee {config.restocking_fee_pct:.0%} applied ({fee})")
    if store_fault:
        reasons.append("store-fault return: no restocking fee, prepaid label")

    amount = (gross - fee) if resolution in {"refund", "store_credit"} else Decimal("0")
    digest = hashlib.sha256(
        f"{order.id}:{request.sku}:{requested_at.date().isoformat()}".encode()
    ).hexdigest()[:8].upper()
    return ReturnDecision(
        eligible=True, resolution=resolution, refund_amount=amount,
        restocking_fee=fee, rma_id=f"RMA-{order.id}-{digest}",
        reasons=tuple(reasons), days_since_delivery=days,
    )

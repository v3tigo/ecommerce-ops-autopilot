"""Abandoned-checkout recovery with discount guardrails.

Sequence: +1h reminder (no discount — most recoveries need none), +24h small
discount, +72h final offer. Guardrails, checked on every step:
- never discount the first touch;
- percentage cap *and* absolute-amount cap;
- margin floor: a discount may not push gross margin below the floor, even
  if the percentage cap would allow it;
- stop immediately on purchase or opt-out.
Drafts only — nothing is sent.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from .config import OpsConfig
from .models import Checkout

# (delay after abandonment, headline discount fraction before guardrails)
_SEQUENCE: tuple[tuple[timedelta, Decimal], ...] = (
    (timedelta(hours=1), Decimal("0")),
    (timedelta(hours=24), Decimal("0.05")),
    (timedelta(hours=72), Decimal("0.10")),
)


@dataclass(frozen=True)
class RecoveryStep:
    step: int
    scheduled_at: datetime
    status: str  # due | upcoming
    discount_pct: Decimal
    discount_amount: Decimal
    guardrail_notes: tuple[str, ...]
    message: dict


@dataclass(frozen=True)
class RecoveryPlan:
    checkout_id: str
    status: str  # active | stopped_purchased | stopped_opted_out
    steps: tuple[RecoveryStep, ...]
    pipeline_value: Decimal


def _max_discount_for_margin(gross_margin: Decimal, floor: Decimal) -> Decimal:
    """Largest discount fraction keeping margin >= floor.

    Price 1, cost (1-g). After discount d: margin = (1-d-(1-g))/(1-d) = (g-d)/(1-d).
    Solving (g-d)/(1-d) >= floor  ->  d <= (g-floor)/(1-floor).
    """
    if gross_margin <= floor:
        return Decimal("0")
    return (gross_margin - floor) / (Decimal("1") - floor)


def plan_recovery(checkout: Checkout, now: datetime, config: OpsConfig) -> RecoveryPlan:
    if checkout.completed_at is not None:
        return RecoveryPlan(checkout.id, "stopped_purchased", (), Decimal("0"))
    if checkout.opted_out:
        return RecoveryPlan(checkout.id, "stopped_opted_out", (), Decimal("0"))

    margin = checkout.gross_margin_pct or config.default_gross_margin_pct
    margin_cap = _max_discount_for_margin(margin, config.margin_floor_pct)
    steps: list[RecoveryStep] = []
    for idx, (delay, headline) in enumerate(_SEQUENCE, start=1):
        notes: list[str] = []
        pct = headline
        if idx == 1 and pct != 0:
            pct = Decimal("0")
            notes.append("first touch never discounts")
        if pct > config.max_discount_pct:
            pct = config.max_discount_pct
            notes.append(f"capped at {config.max_discount_pct:.0%} policy maximum")
        if pct > margin_cap:
            pct = margin_cap
            notes.append(f"reduced to {pct:.1%} to protect the "
                         f"{config.margin_floor_pct:.0%} margin floor")
        amount = (checkout.total * pct).quantize(Decimal("0.01"))
        if amount > config.max_discount_amount:
            amount = config.max_discount_amount
            pct = (amount / checkout.total) if checkout.total else Decimal("0")
            notes.append(f"amount capped at {config.max_discount_amount} {checkout.currency}")
        scheduled = checkout.updated_at + delay
        items = ", ".join(i.title for i in checkout.line_items)
        offer = f" Here's {pct:.0%} off to finish your order." if pct > 0 else ""
        steps.append(RecoveryStep(
            step=idx, scheduled_at=scheduled,
            status="due" if scheduled <= now else "upcoming",
            discount_pct=pct.quantize(Decimal("0.0001")), discount_amount=amount,
            guardrail_notes=tuple(notes),
            message={
                "channel": "email_or_whatsapp_draft", "to": checkout.email,
                "template": f"abandoned_checkout_{idx}",
                "text": f"You left {items} in your basket ({checkout.total} "
                        f"{checkout.currency}).{offer} {checkout.recovery_url}".strip(),
                "send": False,
            },
        ))
    return RecoveryPlan(checkout.id, "active", tuple(steps), checkout.total)

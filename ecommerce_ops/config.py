"""Tunable thresholds. Every decision rule reads from here, not magic numbers
scattered through the code, so a store can adapt policy without code changes."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class OpsConfig:
    store_country: str = "NG"
    # Risk decision bands (score 0-100)
    review_threshold: int = 30
    hold_threshold: int = 60
    high_value_threshold: Decimal = Decimal("500")
    first_order_high_value: Decimal = Decimal("200")
    velocity_window_hours: int = 24
    disposable_domains: frozenset[str] = frozenset({
        "mailinator.com", "tempmail.com", "10minutemail.com",
        "guerrillamail.com", "yopmail.com", "throwaway.email",
    })
    # Fulfilment
    signature_threshold: Decimal = Decimal("300")
    default_reorder_point: int = 5
    # Returns
    return_window_days: int = 30
    store_credit_window_days: int = 45
    restocking_fee_pct: Decimal = Decimal("0.10")
    excluded_categories: frozenset[str] = frozenset({"hygiene", "final_sale", "gift_card"})
    # Recovery guardrails
    max_discount_pct: Decimal = Decimal("0.15")
    max_discount_amount: Decimal = Decimal("25")
    margin_floor_pct: Decimal = Decimal("0.20")
    default_gross_margin_pct: Decimal = Decimal("0.35")
    regional_countries: frozenset[str] = frozenset({"GH", "KE", "ZA", "CI", "CM"})

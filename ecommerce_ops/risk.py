"""Explainable order-risk scoring.

Every point is attached to a named factor with a human-readable reason, so a
reviewer (or a hiring manager reading the audit log) can see *why* an order
was held — never a bare black-box score.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from .config import OpsConfig
from .models import Order


@dataclass(frozen=True)
class RiskFactor:
    code: str
    points: int
    reason: str


@dataclass(frozen=True)
class RiskAssessment:
    order_id: str
    score: int
    decision: str  # auto_fulfil | manual_review | hold
    factors: tuple[RiskFactor, ...]

    @property
    def reasons(self) -> list[str]:
        return [f"{f.code} (+{f.points}): {f.reason}" for f in self.factors]


def assess_order(
    order: Order,
    config: OpsConfig,
    recent_orders: tuple[Order, ...] = (),
) -> RiskAssessment:
    """Score one order. ``recent_orders`` supplies velocity context."""
    factors: list[RiskFactor] = []
    customer = order.customer

    # Value vs. this customer's own history (more telling than absolute value)
    aov = customer.average_order_value
    if aov and aov > 0:
        ratio = order.total / aov
        if ratio >= 3:
            factors.append(RiskFactor("value_vs_history", 25,
                f"order is {ratio:.1f}x the customer's average ({aov:.2f})"))
        elif ratio >= 2:
            factors.append(RiskFactor("value_vs_history", 15,
                f"order is {ratio:.1f}x the customer's average ({aov:.2f})"))

    if customer.orders_count == 0 and order.total >= config.first_order_high_value:
        factors.append(RiskFactor("first_order_high_value", 25,
            f"first order worth {order.total:.2f} (>= {config.first_order_high_value})"))

    if order.total >= config.high_value_threshold:
        factors.append(RiskFactor("high_value", 15,
            f"order value {order.total:.2f} >= {config.high_value_threshold}"))

    # Velocity: same email / IP inside the window (excluding this order)
    window_start = order.created_at - timedelta(hours=config.velocity_window_hours)
    peers = [o for o in recent_orders
             if o.id != order.id and window_start <= o.created_at <= order.created_at]
    same_email = sum(1 for o in peers if o.email == order.email)
    if same_email >= 3:
        factors.append(RiskFactor("velocity_email", 30,
            f"{same_email} other orders from this email in {config.velocity_window_hours}h"))
    elif same_email == 2:
        factors.append(RiskFactor("velocity_email", 15,
            f"2 other orders from this email in {config.velocity_window_hours}h"))
    if order.browser_ip:
        same_ip = sum(1 for o in peers if o.browser_ip == order.browser_ip and o.email != order.email)
        if same_ip >= 2:
            factors.append(RiskFactor("velocity_ip", 20,
                f"{same_ip} orders from other emails on the same IP in {config.velocity_window_hours}h"))

    # Billing vs shipping mismatch
    if order.billing.country and order.shipping.country and order.billing.country != order.shipping.country:
        factors.append(RiskFactor("address_country_mismatch", 20,
            f"billing country {order.billing.country} != shipping country {order.shipping.country}"))
    elif (order.billing.city and order.shipping.city
          and order.billing.city.lower() != order.shipping.city.lower()):
        factors.append(RiskFactor("address_city_mismatch", 10,
            f"billing city {order.billing.city} != shipping city {order.shipping.city}"))

    if order.is_cod:
        factors.append(RiskFactor("cash_on_delivery", 10,
            "COD order: refusal-at-door risk, confirm before dispatch"))

    domain = order.email.rsplit("@", 1)[-1]
    if domain in config.disposable_domains:
        factors.append(RiskFactor("disposable_email", 20,
            f"disposable email domain {domain}"))

    score = min(100, sum(f.points for f in factors))
    if score >= config.hold_threshold:
        decision = "hold"
    elif score >= config.review_threshold:
        decision = "manual_review"
    else:
        decision = "auto_fulfil"
    return RiskAssessment(order.id, score, decision, tuple(factors))

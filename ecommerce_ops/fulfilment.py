"""Fulfilment plan: pick/pack tasks, carrier selection, message drafts.

Drafts only — this module produces payloads a workflow (n8n/Make) would hand
to WhatsApp/SMS/email. It sends nothing itself.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .config import OpsConfig
from .inventory import AllocationResult
from .models import Order


@dataclass(frozen=True)
class PickTask:
    warehouse_id: str
    lines: tuple[str, ...]  # "SKU x qty"


@dataclass(frozen=True)
class FulfilmentPlan:
    order_id: str
    pick_tasks: tuple[PickTask, ...]
    carrier: str
    service: str
    zone: str
    weight_kg: Decimal
    signature_required: bool
    split_shipment: bool
    customer_message: dict


def _zone(order: Order, config: OpsConfig) -> str:
    country = order.shipping.country
    if country == config.store_country:
        return "domestic"
    if country in config.regional_countries:
        return "regional"
    return "international"


def _carrier(zone: str, weight_kg: Decimal) -> tuple[str, str]:
    if zone == "domestic":
        return ("Local Express", "standard" if weight_kg <= 5 else "heavy")
    if zone == "regional":
        return ("Regional Courier", "standard" if weight_kg <= 10 else "freight")
    return ("International Courier", "express" if weight_kg <= 2 else "standard")


def plan_fulfilment(order: Order, allocation: AllocationResult, config: OpsConfig) -> FulfilmentPlan:
    by_warehouse: dict[str, list[str]] = {}
    for a in allocation.assignments:
        by_warehouse.setdefault(a.warehouse_id, []).append(f"{a.sku} x{a.quantity}")
    pick_tasks = tuple(
        PickTask(wh, tuple(sorted(lines))) for wh, lines in sorted(by_warehouse.items())
    )
    weight_kg = (Decimal(order.total_grams) / Decimal(1000)).quantize(Decimal("0.01"))
    zone = _zone(order, config)
    carrier, service = _carrier(zone, weight_kg)
    signature = order.total >= config.signature_threshold

    if not allocation.fully_allocated:
        template, text = "exception", (
            f"Hi! Order #{order.id}: part of your order is delayed while we restock. "
            "We'll update you within 24 hours — reply here if you'd like a refund instead."
        )
    elif allocation.split_shipment:
        template, text = "shipped_split", (
            f"Good news — order #{order.id} is on its way in two parcels via {carrier}. "
            "Tracking for both follows shortly."
        )
    else:
        template, text = "shipped", (
            f"Good news — order #{order.id} has shipped via {carrier} ({service}). "
            "Tracking follows shortly."
        )
    message = {
        "channel": "whatsapp_or_email_draft",
        "to": order.email,
        "template": template,
        "text": text,
        "send": False,  # draft payload only; the workflow decides
    }
    return FulfilmentPlan(
        order_id=order.id, pick_tasks=pick_tasks, carrier=carrier, service=service,
        zone=zone, weight_kg=weight_kg, signature_required=signature,
        split_shipment=allocation.split_shipment, customer_message=message,
    )

"""Validation + normalisation of Shopify-style webhook payloads.

Accepts ``orders/create`` and ``checkouts/update`` shapes (the fields this
engine uses). Raises :class:`ValidationError` with *all* problems found, so a
bad payload lands in an error queue with a useful message instead of crashing
the workflow halfway through.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from .models import Address, Checkout, Customer, LineItem, Order, Warehouse


class ValidationError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("; ".join(problems))


def _money(value: Any, field_name: str, problems: list[str]) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        problems.append(f"{field_name} is not a valid amount: {value!r}")
        return Decimal("0")
    if amount < 0:
        problems.append(f"{field_name} must not be negative")
    return amount


def _parse_dt(value: Any, field_name: str, problems: list[str]) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        problems.append(f"{field_name} is not ISO-8601: {value!r}")
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _address(raw: Any) -> Address:
    raw = raw or {}
    return Address(
        city=str(raw.get("city", "")).strip(),
        province=str(raw.get("province", "")).strip(),
        zip_code=str(raw.get("zip", "")).strip(),
        country=str(raw.get("country_code") or raw.get("country", "")).strip().upper(),
    )


def _line_items(raw: Any, problems: list[str]) -> tuple[LineItem, ...]:
    if not isinstance(raw, list) or not raw:
        problems.append("line_items must be a non-empty list")
        return ()
    items: list[LineItem] = []
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict):
            problems.append(f"line_items[{i}] is not an object")
            continue
        sku = str(entry.get("sku") or "").strip()
        if not sku:
            problems.append(f"line_items[{i}] is missing sku")
        qty = entry.get("quantity", 1)
        if not isinstance(qty, int) or qty <= 0:
            problems.append(f"line_items[{i}].quantity must be a positive integer")
            qty = 1
        items.append(LineItem(
            sku=sku,
            title=str(entry.get("title") or sku),
            quantity=qty,
            unit_price=_money(entry.get("price", "0"), f"line_items[{i}].price", problems),
            grams=int(entry.get("grams") or 0),
            category=str(entry.get("category") or entry.get("product_type") or "general").strip().lower(),
        ))
    return tuple(items)


def normalise_order(payload: dict[str, Any]) -> Order:
    """Validate an ``orders/create`` payload into an :class:`Order`."""
    if not isinstance(payload, dict):
        raise ValidationError(["payload is not a JSON object"])
    problems: list[str] = []
    order_id = str(payload.get("id") or "").strip()
    if not order_id:
        problems.append("id is required")
    customer_raw = payload.get("customer") or {}
    email = str(payload.get("email") or customer_raw.get("email") or "").strip().lower()
    if "@" not in email:
        problems.append("a valid email is required")
    total = _money(payload.get("total_price", "0"), "total_price", problems)
    created = _parse_dt(payload.get("created_at"), "created_at", problems)
    if created is None and not any("created_at" in p for p in problems):
        problems.append("created_at is required")
    items = _line_items(payload.get("line_items"), problems)
    if problems:
        raise ValidationError(problems)
    return Order(
        id=order_id,
        email=email,
        total=total,
        currency=str(payload.get("currency") or "USD").upper(),
        created_at=created,  # type: ignore[arg-type]
        line_items=items,
        customer=Customer(
            email=email,
            orders_count=int(customer_raw.get("orders_count") or 0),
            total_spent=_money(customer_raw.get("total_spent", "0"), "customer.total_spent", []),
        ),
        billing=_address(payload.get("billing_address")),
        shipping=_address(payload.get("shipping_address")),
        payment_methods=tuple(str(p) for p in (payload.get("payment_gateway_names") or [])),
        browser_ip=str(payload.get("browser_ip") or ""),
        financial_status=str(payload.get("financial_status") or ""),
        delivered_at=_parse_dt(payload.get("delivered_at"), "delivered_at", []),
    )


def normalise_checkout(payload: dict[str, Any]) -> Checkout:
    """Validate a ``checkouts/update`` payload into a :class:`Checkout`."""
    if not isinstance(payload, dict):
        raise ValidationError(["payload is not a JSON object"])
    problems: list[str] = []
    checkout_id = str(payload.get("id") or payload.get("token") or "").strip()
    if not checkout_id:
        problems.append("id/token is required")
    email = str(payload.get("email") or "").strip().lower()
    if "@" not in email:
        problems.append("a valid email is required")
    created = _parse_dt(payload.get("created_at"), "created_at", problems)
    updated = _parse_dt(payload.get("updated_at"), "updated_at", problems) or created
    if created is None and not any("created_at" in p for p in problems):
        problems.append("created_at is required")
    items = _line_items(payload.get("line_items"), problems)
    total = _money(payload.get("total_price", "0"), "total_price", problems)
    if problems:
        raise ValidationError(problems)
    margin = payload.get("gross_margin_pct")
    return Checkout(
        id=checkout_id,
        email=email,
        total=total,
        currency=str(payload.get("currency") or "USD").upper(),
        created_at=created,  # type: ignore[arg-type]
        updated_at=updated,  # type: ignore[arg-type]
        line_items=items,
        recovery_url=str(payload.get("abandoned_checkout_url") or ""),
        completed_at=_parse_dt(payload.get("completed_at"), "completed_at", []),
        opted_out=bool(payload.get("opted_out", False)),
        gross_margin_pct=Decimal(str(margin)) if margin is not None else None,
    )


def load_warehouses(payload: list[dict[str, Any]]) -> list[Warehouse]:
    """Normalise the sample inventory file into warehouses."""
    warehouses = []
    for entry in payload:
        warehouses.append(Warehouse(
            id=str(entry["id"]),
            name=str(entry.get("name") or entry["id"]),
            country=str(entry.get("country", "")).upper(),
            priority=int(entry.get("priority", 99)),
            stock={str(k): int(v) for k, v in (entry.get("stock") or {}).items()},
            reorder_points={str(k): int(v) for k, v in (entry.get("reorder_points") or {}).items()},
        ))
    return warehouses

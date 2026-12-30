"""Normalised domain models. Raw Shopify/WooCommerce payloads never leak past
the ingestion layer; everything downstream works on these dataclasses."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class Address:
    city: str = ""
    province: str = ""
    zip_code: str = ""
    country: str = ""


@dataclass(frozen=True)
class LineItem:
    sku: str
    title: str
    quantity: int
    unit_price: Decimal
    grams: int = 0
    category: str = "general"

    @property
    def line_total(self) -> Decimal:
        return self.unit_price * self.quantity


@dataclass(frozen=True)
class Customer:
    email: str
    orders_count: int = 0
    total_spent: Decimal = Decimal("0")

    @property
    def average_order_value(self) -> Decimal | None:
        if self.orders_count <= 0:
            return None
        return self.total_spent / self.orders_count


@dataclass(frozen=True)
class Order:
    id: str
    email: str
    total: Decimal
    currency: str
    created_at: datetime
    line_items: tuple[LineItem, ...]
    customer: Customer
    billing: Address
    shipping: Address
    payment_methods: tuple[str, ...] = ()
    browser_ip: str = ""
    financial_status: str = ""
    delivered_at: datetime | None = None

    @property
    def is_cod(self) -> bool:
        joined = " ".join(self.payment_methods).lower()
        return "cash_on_delivery" in joined or "cod" in joined.split() or "cash on delivery" in joined

    @property
    def total_grams(self) -> int:
        return sum(i.grams * i.quantity for i in self.line_items)


@dataclass(frozen=True)
class Checkout:
    id: str
    email: str
    total: Decimal
    currency: str
    created_at: datetime
    updated_at: datetime
    line_items: tuple[LineItem, ...]
    recovery_url: str = ""
    completed_at: datetime | None = None
    opted_out: bool = False
    gross_margin_pct: Decimal | None = None


@dataclass
class Warehouse:
    id: str
    name: str
    country: str
    priority: int  # lower = preferred
    stock: dict[str, int] = field(default_factory=dict)
    reorder_points: dict[str, int] = field(default_factory=dict)

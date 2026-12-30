"""Warehouse allocation + inventory exception queue.

Allocation prefers a warehouse in the shipping country (distance proxy),
then configured priority. Stock is *reserved* in-memory on the Warehouse
objects so a batch run cannot double-sell the last unit.
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import OpsConfig
from .models import Order, Warehouse


@dataclass(frozen=True)
class Assignment:
    sku: str
    warehouse_id: str
    quantity: int


@dataclass(frozen=True)
class InventoryException:
    kind: str  # out_of_stock | low_stock
    sku: str
    detail: str
    unfulfilled: int = 0


@dataclass(frozen=True)
class AllocationResult:
    order_id: str
    assignments: tuple[Assignment, ...]
    exceptions: tuple[InventoryException, ...]
    split_shipment: bool

    @property
    def fully_allocated(self) -> bool:
        return not any(e.kind == "out_of_stock" for e in self.exceptions)

    @property
    def warehouse_ids(self) -> list[str]:
        return sorted({a.warehouse_id for a in self.assignments})


def allocate(order: Order, warehouses: list[Warehouse], config: OpsConfig) -> AllocationResult:
    """Reserve stock for an order; report splits and exceptions."""
    ranked = sorted(
        warehouses,
        key=lambda w: (0 if w.country == order.shipping.country else 1, w.priority),
    )
    assignments: list[Assignment] = []
    exceptions: list[InventoryException] = []

    for item in order.line_items:
        remaining = item.quantity
        for wh in ranked:
            if remaining == 0:
                break
            available = wh.stock.get(item.sku, 0)
            take = min(available, remaining)
            if take > 0:
                wh.stock[item.sku] = available - take
                assignments.append(Assignment(item.sku, wh.id, take))
                remaining -= take
        if remaining > 0:
            exceptions.append(InventoryException(
                "out_of_stock", item.sku,
                f"{remaining} x {item.sku} cannot be fulfilled from any warehouse",
                unfulfilled=remaining,
            ))
        # Reorder-point alert on total remaining stock for this SKU
        total_left = sum(w.stock.get(item.sku, 0) for w in warehouses)
        reorder = max(
            (w.reorder_points.get(item.sku, config.default_reorder_point) for w in warehouses),
            default=config.default_reorder_point,
        )
        if 0 < total_left <= reorder:
            exceptions.append(InventoryException(
                "low_stock", item.sku,
                f"{item.sku} down to {total_left} units (reorder point {reorder}) — raise a PO",
            ))

    return AllocationResult(
        order_id=order.id,
        assignments=tuple(assignments),
        exceptions=tuple(exceptions),
        split_shipment=len({a.warehouse_id for a in assignments}) > 1,
    )

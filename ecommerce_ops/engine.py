"""Orchestration: webhook payload in -> risk, allocation, fulfilment plan out.

Held / review orders are *not* allocated stock until a human clears them —
that is the point of the hold. Everything is audit-logged.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .config import OpsConfig
from .fulfilment import FulfilmentPlan, plan_fulfilment
from .ingest import normalise_checkout, normalise_order
from .inventory import AllocationResult, allocate
from .models import Checkout, Order, Warehouse
from .recovery import RecoveryPlan, plan_recovery
from .risk import RiskAssessment, assess_order
from .store import EventStore


@dataclass(frozen=True)
class OrderResult:
    order: Order
    risk: RiskAssessment
    allocation: AllocationResult
    fulfilment: FulfilmentPlan | None
    duplicate: bool = False


_EMPTY_ALLOCATION = lambda oid: AllocationResult(oid, (), (), False)  # noqa: E731


class OpsEngine:
    def __init__(self, warehouses: list[Warehouse],
                 config: OpsConfig | None = None,
                 store: EventStore | None = None) -> None:
        self.warehouses = warehouses
        self.config = config or OpsConfig()
        self.store = store or EventStore()
        self._history: list[Order] = []

    def process_order(self, payload: dict[str, Any], event_id: str) -> OrderResult:
        """Process one ``orders/create`` webhook. Replay-safe on ``event_id``."""
        order = normalise_order(payload)
        if not self.store.claim(event_id):
            risk = assess_order(order, self.config, tuple(self._history))
            return OrderResult(order, risk, _EMPTY_ALLOCATION(order.id), None, duplicate=True)

        risk = assess_order(order, self.config, tuple(self._history))
        self._history.append(order)
        self.store.audit(event_id, "risk_scored",
                         f"order {order.id} score={risk.score} decision={risk.decision}",
                         at=order.created_at)

        if risk.decision != "auto_fulfil":
            self.store.queue_review({
                "order_id": order.id, "decision": risk.decision,
                "score": risk.score, "reasons": risk.reasons,
                "total": str(order.total), "currency": order.currency,
            })
            self.store.audit(event_id, "queued_for_review",
                             f"order {order.id} held for a human; no stock reserved",
                             at=order.created_at)
            return OrderResult(order, risk, _EMPTY_ALLOCATION(order.id), None)

        allocation = allocate(order, self.warehouses, self.config)
        plan = plan_fulfilment(order, allocation, self.config)
        self.store.audit(event_id, "allocated",
                         f"order {order.id} warehouses={allocation.warehouse_ids} "
                         f"split={allocation.split_shipment} "
                         f"exceptions={[e.kind for e in allocation.exceptions]}",
                         at=order.created_at)
        if allocation.exceptions:
            self.store.queue_review({
                "order_id": order.id, "decision": "inventory_exception",
                "reasons": [e.detail for e in allocation.exceptions],
            })
        return OrderResult(order, risk, allocation, plan)

    def process_checkout(self, payload: dict[str, Any], event_id: str,
                         now: datetime) -> RecoveryPlan | None:
        """Process one ``checkouts/update`` webhook into a recovery plan."""
        checkout: Checkout = normalise_checkout(payload)
        if not self.store.claim(event_id):
            return None
        plan = plan_recovery(checkout, now, self.config)
        self.store.audit(event_id, "recovery_planned",
                         f"checkout {checkout.id} status={plan.status} "
                         f"pipeline={plan.pipeline_value}", at=now)
        return plan

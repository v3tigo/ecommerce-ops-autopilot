"""CLI demo: run the bundled sample data through the engine, offline.

    python -m ecommerce_ops demo

No API keys, no network, nothing is sent anywhere. The clock is fixed to the
sample data so the output is reproducible.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .config import OpsConfig
from .engine import OpsEngine
from .ingest import load_warehouses, normalise_order
from .metrics import compute_metrics
from .returns import ReturnRequest, evaluate_return

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
DEMO_NOW = datetime(2025, 6, 15, 14, 0, tzinfo=timezone.utc)


def _load(name: str):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def run_demo() -> str:
    config = OpsConfig()
    engine = OpsEngine(load_warehouses(_load("inventory.json")), config)
    lines: list[str] = []
    add = lines.append
    add("=" * 72)
    add("ECOMMERCE OPS AUTOPILOT — sample-data demo (prototype, sends nothing)")
    add("=" * 72)

    results = []
    for payload in sorted(_load("orders.json"), key=lambda p: p["created_at"]):
        result = engine.process_order(payload, event_id=f"evt_order_{payload['id']}")
        results.append(result)
        o, r = result.order, result.risk
        add(f"\nOrder #{o.id}  {o.email}  {o.total} {o.currency}  "
            f"risk={r.score}  decision={r.decision.upper()}")
        for reason in r.reasons:
            add(f"  - {reason}")
        if result.fulfilment:
            f = result.fulfilment
            picks = "; ".join(f"{t.warehouse_id}: {', '.join(t.lines)}" for t in f.pick_tasks)
            add(f"  pick/pack: {picks}")
            add(f"  carrier: {f.carrier} ({f.service}, {f.zone}, {f.weight_kg} kg"
                f"{', signature required' if f.signature_required else ''}"
                f"{', SPLIT shipment' if f.split_shipment else ''})")
            add(f"  customer draft [{f.customer_message['template']}]: "
                f"{f.customer_message['text']}")
        for exc in result.allocation.exceptions:
            add(f"  ! inventory exception [{exc.kind}]: {exc.detail}")
        if r.decision != "auto_fulfil":
            add("  -> queued for human review; no stock reserved")

    # Replay one webhook to prove idempotency
    first = sorted(_load("orders.json"), key=lambda p: p["created_at"])[0]
    replay = engine.process_order(first, event_id=f"evt_order_{first['id']}")
    add(f"\nWebhook replay of order #{first['id']}: duplicate={replay.duplicate} "
        "(ignored, no double stock reservation)")

    add("\n" + "-" * 72)
    add("ABANDONED CHECKOUT RECOVERY (drafts only)")
    plans = []
    for payload in _load("checkouts.json"):
        plan = engine.process_checkout(payload, event_id=f"evt_{payload['id']}", now=DEMO_NOW)
        if plan is None:
            continue
        plans.append(plan)
        add(f"\nCheckout {plan.checkout_id}: status={plan.status} "
            f"pipeline={plan.pipeline_value}")
        for step in plan.steps:
            notes = f"  [{'; '.join(step.guardrail_notes)}]" if step.guardrail_notes else ""
            add(f"  step {step.step} at {step.scheduled_at:%Y-%m-%d %H:%M} UTC "
                f"({step.status}): discount {step.discount_pct:.1%} "
                f"= {step.discount_amount}{notes}")

    add("\n" + "-" * 72)
    add("RETURNS")
    for entry in _load("returns.json"):
        order_payload = dict(entry["order"], delivered_at=entry["delivered_at"])
        order = normalise_order(order_payload)
        req = entry["request"]
        decision = evaluate_return(
            order,
            ReturnRequest(order_id=order.id, sku=req["sku"], category=req["category"],
                          quantity=req["quantity"], unit_price=Decimal(req["unit_price"]),
                          reason=req["reason"], requested=req["requested"],
                          condition=req["condition"]),
            requested_at=datetime.fromisoformat(entry["requested_at"].replace("Z", "+00:00")),
            config=config,
        )
        add(f"\nOrder #{order.id} return {req['sku']}: eligible={decision.eligible} "
            f"resolution={decision.resolution} amount={decision.refund_amount} "
            f"fee={decision.restocking_fee} rma={decision.rma_id} "
            f"({decision.days_since_delivery} days since delivery)")
        for reason in decision.reasons:
            add(f"  - {reason}")

    metrics = compute_metrics(results, plans)
    add("\n" + "-" * 72)
    add("METRICS SNAPSHOT (computed from the sample data above — not client results)")
    add(f"  orders processed:        {metrics.orders_processed}")
    add(f"  auto-fulfil rate:        {metrics.auto_fulfil_rate:.0%}")
    add(f"  exception rate:          {metrics.exception_rate:.0%}")
    add(f"  at-risk revenue held:    {metrics.at_risk_revenue_held}")
    add(f"  recovery pipeline value: {metrics.recovery_pipeline_value}")
    add(f"  average risk score:      {metrics.average_risk_score}")
    add(f"  split shipments:         {metrics.split_shipments}")
    add(f"  review queue size:       {len(engine.store.review_queue)}")
    add(f"  audit log entries:       {len(engine.store.audit_log)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ecommerce_ops")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="run the offline sample-data demo")
    args = parser.parse_args(argv)
    if args.command == "demo":
        print(run_demo())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

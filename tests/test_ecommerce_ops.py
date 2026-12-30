"""Unit tests. Run: python -m unittest discover -s tests -v"""
import copy
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from ecommerce_ops.config import OpsConfig
from ecommerce_ops.engine import OpsEngine
from ecommerce_ops.fulfilment import plan_fulfilment
from ecommerce_ops.ingest import ValidationError, normalise_checkout, normalise_order
from ecommerce_ops.inventory import allocate
from ecommerce_ops.models import Warehouse
from ecommerce_ops.recovery import plan_recovery
from ecommerce_ops.returns import ReturnRequest, evaluate_return
from ecommerce_ops.risk import assess_order
from ecommerce_ops.security import compute_signature, verify_webhook

UTC = timezone.utc
BASE = {
    "id": 1, "email": "ada@example.com", "total_price": "85.00", "currency": "USD",
    "created_at": "2025-06-15T08:00:00Z", "financial_status": "paid",
    "payment_gateway_names": ["shopify_payments"], "browser_ip": "197.210.1.1",
    "customer": {"email": "ada@example.com", "orders_count": 6, "total_spent": "480.00"},
    "billing_address": {"city": "Lagos", "zip": "100001", "country_code": "NG"},
    "shipping_address": {"city": "Lagos", "zip": "100001", "country_code": "NG"},
    "line_items": [{"sku": "SKU-TEE", "title": "Logo Tee", "quantity": 2,
                    "price": "35.00", "grams": 250, "category": "apparel"}],
}


def make_order(**overrides):
    payload = copy.deepcopy(BASE)
    payload.update(overrides)
    return normalise_order(payload)


def warehouses():
    return [
        Warehouse("WH-LAGOS", "Lagos", "NG", 1, {"SKU-TEE": 20, "SKU-HEAD": 2},
                  {"SKU-TEE": 5, "SKU-HEAD": 5}),
        Warehouse("WH-ABUJA", "Abuja", "NG", 2, {"SKU-TEE": 5, "SKU-HEAD": 4},
                  {"SKU-TEE": 5, "SKU-HEAD": 5}),
    ]


class TestSecurity(unittest.TestCase):
    def test_valid_signature_passes(self):
        body = b'{"id": 1001}'
        self.assertTrue(verify_webhook(body, compute_signature(body, "s3cret"), "s3cret"))

    def test_tampered_body_fails(self):
        sig = compute_signature(b'{"id": 1001}', "s3cret")
        self.assertFalse(verify_webhook(b'{"id": 9999}', sig, "s3cret"))

    def test_missing_signature_or_secret_fails_closed(self):
        self.assertFalse(verify_webhook(b"{}", None, "s3cret"))
        self.assertFalse(verify_webhook(b"{}", "anything", ""))


class TestIngest(unittest.TestCase):
    def test_normalises_shopify_order(self):
        order = make_order()
        self.assertEqual(order.id, "1")
        self.assertEqual(order.total, Decimal("85.00"))
        self.assertEqual(order.customer.average_order_value, Decimal("80"))

    def test_validation_collects_all_problems(self):
        with self.assertRaises(ValidationError) as ctx:
            normalise_order({"id": "", "email": "nope", "line_items": []})
        self.assertGreaterEqual(len(ctx.exception.problems), 3)

    def test_checkout_normalisation(self):
        checkout = normalise_checkout({
            "id": "chk_1", "email": "a@example.com", "total_price": "50.00",
            "created_at": "2025-06-15T08:00:00Z", "updated_at": "2025-06-15T08:30:00Z",
            "line_items": BASE["line_items"],
        })
        self.assertEqual(checkout.total, Decimal("50.00"))


class TestRisk(unittest.TestCase):
    def setUp(self):
        self.config = OpsConfig()

    def test_loyal_normal_order_auto_fulfils(self):
        result = assess_order(make_order(), self.config)
        self.assertEqual((result.score, result.decision), (0, "auto_fulfil"))

    def test_fraud_pattern_is_held_with_reasons(self):
        order = make_order(
            email="buyer@mailinator.com", total_price="640.00",
            payment_gateway_names=["cash_on_delivery"],
            customer={"email": "buyer@mailinator.com", "orders_count": 0, "total_spent": "0"},
            billing_address={"city": "Houston", "zip": "77001", "country_code": "US"},
        )
        result = assess_order(order, self.config)
        self.assertEqual(result.decision, "hold")
        codes = {f.code for f in result.factors}
        self.assertTrue({"first_order_high_value", "disposable_email",
                         "cash_on_delivery", "address_country_mismatch"} <= codes)

    def test_value_spike_goes_to_review(self):
        order = make_order(total_price="300.00",
                           customer={"email": "ada@example.com", "orders_count": 4,
                                     "total_spent": "200.00"})
        result = assess_order(order, self.config)
        self.assertIn("value_vs_history", {f.code for f in result.factors})
        self.assertGreaterEqual(result.score, 25)

    def test_velocity_counts_recent_orders_in_window(self):
        peers = tuple(make_order(id=i, created_at=f"2025-06-15T0{5+i}:00:00Z")
                      for i in (2, 3, 4))
        result = assess_order(make_order(id=5), self.config, peers)
        self.assertIn("velocity_email", {f.code for f in result.factors})

    def test_velocity_ignores_old_orders(self):
        old = make_order(id=2, created_at="2025-06-10T08:00:00Z")
        result = assess_order(make_order(id=5), self.config, (old,))
        self.assertNotIn("velocity_email", {f.code for f in result.factors})


class TestInventoryAndFulfilment(unittest.TestCase):
    def setUp(self):
        self.config = OpsConfig()

    def test_prefers_same_country_then_priority(self):
        result = allocate(make_order(), warehouses(), self.config)
        self.assertEqual(result.warehouse_ids, ["WH-LAGOS"])
        self.assertFalse(result.split_shipment)

    def test_split_shipment_detected(self):
        order = make_order(line_items=[{"sku": "SKU-HEAD", "title": "Headphones",
                                        "quantity": 3, "price": "90.00", "grams": 350,
                                        "category": "electronics"}])
        result = allocate(order, warehouses(), self.config)
        self.assertTrue(result.split_shipment)
        self.assertTrue(result.fully_allocated)

    def test_out_of_stock_exception_and_no_oversell(self):
        wh = warehouses()
        order = make_order(line_items=[{"sku": "SKU-HEAD", "title": "Headphones",
                                        "quantity": 10, "price": "90.00", "grams": 350,
                                        "category": "electronics"}])
        result = allocate(order, wh, self.config)
        oos = [e for e in result.exceptions if e.kind == "out_of_stock"]
        self.assertEqual(oos[0].unfulfilled, 4)
        self.assertTrue(all(w.stock["SKU-HEAD"] >= 0 for w in wh))

    def test_low_stock_reorder_alert(self):
        order = make_order(line_items=[{"sku": "SKU-HEAD", "title": "Headphones",
                                        "quantity": 3, "price": "90.00", "grams": 350,
                                        "category": "electronics"}])
        result = allocate(order, warehouses(), self.config)
        self.assertIn("low_stock", {e.kind for e in result.exceptions})

    def test_signature_required_above_threshold(self):
        order = make_order(total_price="300.00")
        plan = plan_fulfilment(order, allocate(order, warehouses(), self.config), self.config)
        self.assertTrue(plan.signature_required)
        self.assertFalse(plan.customer_message["send"])  # draft only


class TestReturns(unittest.TestCase):
    def setUp(self):
        self.config = OpsConfig()
        self.delivered = datetime(2025, 5, 25, 10, tzinfo=UTC)
        self.order = make_order(delivered_at=self.delivered.isoformat())

    def _request(self, **kw):
        defaults = dict(order_id="1", sku="SKU-TEE", category="apparel", quantity=1,
                        unit_price=Decimal("35.00"), reason="changed_mind",
                        requested="refund", condition="opened")
        defaults.update(kw)
        return ReturnRequest(**defaults)

    def test_within_window_refund_minus_restocking_fee(self):
        d = evaluate_return(self.order, self._request(),
                            self.delivered + timedelta(days=16), self.config)
        self.assertTrue(d.eligible)
        self.assertEqual(d.resolution, "refund")
        self.assertEqual(d.refund_amount, Decimal("31.50"))
        self.assertTrue(d.rma_id.startswith("RMA-1-"))

    def test_exactly_on_window_edge_is_eligible(self):
        d = evaluate_return(self.order, self._request(condition="unopened",
                                                       reason="wrong_size"),
                            self.delivered + timedelta(days=30), self.config)
        self.assertEqual(d.resolution, "refund")

    def test_day_after_window_becomes_store_credit(self):
        d = evaluate_return(self.order, self._request(condition="unopened",
                                                       reason="wrong_size"),
                            self.delivered + timedelta(days=31), self.config)
        self.assertEqual(d.resolution, "store_credit")

    def test_beyond_store_credit_window_rejected(self):
        d = evaluate_return(self.order, self._request(),
                            self.delivered + timedelta(days=46), self.config)
        self.assertFalse(d.eligible)

    def test_hygiene_excluded_unless_damaged(self):
        req = self._request(category="hygiene")
        d = evaluate_return(self.order, req, self.delivered + timedelta(days=5), self.config)
        self.assertFalse(d.eligible)
        damaged = evaluate_return(self.order, self._request(category="hygiene",
                                                            reason="damaged"),
                                  self.delivered + timedelta(days=5), self.config)
        self.assertTrue(damaged.eligible)
        self.assertEqual(damaged.restocking_fee, Decimal("0"))


class TestRecovery(unittest.TestCase):
    def setUp(self):
        self.config = OpsConfig()
        self.now = datetime(2025, 6, 15, 14, tzinfo=UTC)

    def _checkout(self, **overrides):
        payload = {
            "id": "chk_1", "email": "grace@example.com", "total_price": "120.00",
            "currency": "USD", "created_at": "2025-06-15T12:20:00Z",
            "updated_at": "2025-06-15T12:30:00Z",
            "abandoned_checkout_url": "https://example.test/recover",
            "gross_margin_pct": "0.40", "line_items": BASE["line_items"],
        }
        payload.update(overrides)
        return normalise_checkout(payload)

    def test_first_touch_never_discounts(self):
        plan = plan_recovery(self._checkout(), self.now, self.config)
        self.assertEqual(plan.steps[0].discount_pct, Decimal("0"))
        self.assertEqual(plan.steps[1].discount_pct, Decimal("0.0500"))
        self.assertEqual(plan.status, "active")

    def test_margin_floor_cuts_discount(self):
        plan = plan_recovery(self._checkout(gross_margin_pct="0.22"), self.now, self.config)
        # (0.22-0.20)/(1-0.20) = 2.5% max
        self.assertEqual(plan.steps[2].discount_pct, Decimal("0.0250"))
        self.assertTrue(plan.steps[2].guardrail_notes)

    def test_absolute_amount_cap(self):
        plan = plan_recovery(self._checkout(total_price="1000.00",
                                            gross_margin_pct="0.60"),
                             self.now, self.config)
        self.assertEqual(plan.steps[2].discount_amount, Decimal("25"))

    def test_stops_on_purchase_and_opt_out(self):
        bought = plan_recovery(self._checkout(completed_at="2025-06-15T13:00:00Z"),
                               self.now, self.config)
        opted = plan_recovery(self._checkout(opted_out=True), self.now, self.config)
        self.assertEqual(bought.status, "stopped_purchased")
        self.assertEqual(opted.status, "stopped_opted_out")
        self.assertEqual(bought.pipeline_value, Decimal("0"))


class TestEngineIdempotency(unittest.TestCase):
    def test_replayed_webhook_changes_no_state(self):
        wh = warehouses()
        engine = OpsEngine(wh)
        first = engine.process_order(copy.deepcopy(BASE), event_id="evt_1")
        stock_after_first = wh[0].stock["SKU-TEE"]
        replay = engine.process_order(copy.deepcopy(BASE), event_id="evt_1")
        self.assertFalse(first.duplicate)
        self.assertTrue(replay.duplicate)
        self.assertEqual(wh[0].stock["SKU-TEE"], stock_after_first)
        self.assertIn("duplicate_ignored",
                      {e.action for e in engine.store.audit_log})

    def test_held_order_reserves_no_stock_and_queues_review(self):
        wh = warehouses()
        engine = OpsEngine(wh)
        payload = copy.deepcopy(BASE)
        payload.update(email="buyer@mailinator.com", total_price="640.00",
                       payment_gateway_names=["cash_on_delivery"],
                       customer={"email": "buyer@mailinator.com", "orders_count": 0,
                                 "total_spent": "0"})
        result = engine.process_order(payload, event_id="evt_hold")
        self.assertEqual(result.risk.decision, "hold")
        self.assertEqual(wh[0].stock["SKU-TEE"], 20)
        self.assertEqual(len(engine.store.review_queue), 1)


if __name__ == "__main__":
    unittest.main()

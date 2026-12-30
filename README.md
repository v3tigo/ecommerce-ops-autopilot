# E-commerce Ops Autopilot

Order-risk scoring, fulfilment routing, inventory exceptions, returns and
abandoned-checkout recovery for Shopify/WooCommerce-style stores — as one
explainable, replay-safe automation engine.

> **Honest status:** this is a working prototype running on bundled sample
> data. It is not a deployed client system, it sends nothing, and the metrics
> below describe the sample run only — no client results or ROI are claimed.
> It is built to show exactly how the production version would be wired
> (see [Deployment mapping](#deployment-mapping)).

Built by Daniel Kienabere-Kalada ([@v3tigo](https://github.com/v3tigo)) —
final-year MBBS student and AI automation builder (n8n / Make / Zapier /
Python). Python 3.11+ **standard library only**: no dependencies to install,
no API keys, fully offline demo.

## The problem

A growing store drowns in small operational decisions: *Is this order safe to
ship? Which warehouse should pick it? We're out of stock — who tells the
customer? This return is 38 days old and opened — refund, credit, or reject?
That abandoned checkout is worth chasing, but not at a margin-killing
discount.* Done manually, these are slow, inconsistent, and where money leaks
(fraud shipped, COD refusals, oversold stock, over-generous discounts).
This engine makes each decision with explicit rules, records *why*, and only
escalates the genuinely ambiguous cases to a human.

## Architecture

```mermaid
flowchart TD
    A[Shopify / WooCommerce webhook<br/>orders/create · checkouts/update] --> B[HMAC signature verify<br/>raw body, constant-time]
    B -->|invalid| E[Error queue + alert<br/>raw event preserved]
    B -->|valid| C[Validate + normalise<br/>all problems reported at once]
    C --> D{Event ID seen before?}
    D -->|replay| F[Ignore — no double<br/>stock reservation]
    D -->|new| G[Explainable risk score<br/>value vs history · velocity ·<br/>address mismatch · COD ·<br/>disposable email · first-order value]
    G -->|hold / manual review| H[Human-review queue<br/>no stock reserved]
    G -->|auto-fulfil| I[Warehouse allocation<br/>country + priority,<br/>split-shipment detection]
    I --> J[Pick/pack tasks + carrier<br/>by weight / zone / value,<br/>signature above threshold]
    I --> K[Inventory exceptions<br/>out-of-stock · low-stock<br/>reorder alerts]
    J --> L[Customer message drafts<br/>shipped / split / delayed]
    C --> M[Abandoned-checkout recovery<br/>+1h / +24h / +72h,<br/>discount + margin guardrails]
    N[Returns engine<br/>window · category rules ·<br/>restocking fee · RMA] --> O[Refund / exchange /<br/>store credit / reject]
    H --> P[(Append-only audit log)]
    J --> P
    M --> P
```

## Features

- **Webhook ingestion** — Shopify-style `orders/create` and
  `checkouts/update` payloads, validated and normalised into typed models;
  validation collects *all* problems so bad payloads land in an error queue
  with a useful message. HMAC-SHA256 signature verification over the raw
  body with constant-time comparison (`ecommerce_ops/security.py`).
- **Explainable order risk** — every point is a named factor with a reason:
  order value vs the customer's own average, velocity (same email/IP in a
  24h window), billing/shipping mismatch, cash-on-delivery, disposable email
  domains, first-order high value. Decisions: `auto_fulfil` /
  `manual_review` / `hold`. Held orders reserve **no** stock.
- **Inventory allocation** — prefers a warehouse in the shipping country,
  then priority; reserves stock so a batch can't oversell; detects split
  shipments; emits out-of-stock and low-stock (reorder-point) exceptions.
- **Fulfilment plan** — per-warehouse pick/pack tasks, carrier/service by
  weight + zone + value, signature required above a threshold, and customer
  update **drafts** (shipped / split / delayed-exception). Drafts only —
  nothing is sent.
- **Returns engine** — eligibility by days since delivery (full resolution
  ≤30 days, store-credit-only ≤45, then reject), category exclusions
  (hygiene/final-sale/gift-card) with a damaged/defective override,
  restocking fee for opened/changed-mind returns (never for store fault),
  deterministic RMA IDs.
- **Abandoned-checkout recovery** — +1h / +24h / +72h sequence with
  guardrails: no discount on the first touch, percentage *and* absolute caps,
  and a **margin floor** that cuts the discount before it can make the order
  unprofitable. Stops immediately on purchase or opt-out.
- **Ops safety** — idempotency on webhook event IDs (replay-safe),
  append-only audit log, human-review queue, metrics snapshot (auto-fulfil
  rate, exception rate, at-risk revenue held, recovery pipeline value).

All thresholds live in one `OpsConfig` dataclass — a store adapts policy
without touching logic.

## Quickstart

```bash
git clone https://github.com/v3tigo/ecommerce-ops-autopilot.git
cd ecommerce-ops-autopilot

# Offline demo on the bundled sample data (no install, no API keys)
python -m ecommerce_ops demo

# Test suite (27 tests)
python -m unittest discover -s tests -v
```

Requires Python 3.11+. There is nothing to `pip install`.

## Sample demo output

Real output from `python -m ecommerce_ops demo` (trimmed with `…`):

```text
Order #1001  ada@example.com  85.00 USD  risk=0  decision=AUTO_FULFIL
  pick/pack: WH-LAGOS: SKU-MUG x1, SKU-TEE x2
  carrier: Local Express (standard, domestic, 0.90 kg)
  customer draft [shipped]: Good news — order #1001 has shipped via Local Express (standard). Tracking follows shortly.
…
Order #1005  chidi@example.com  70.00 USD  risk=45  decision=MANUAL_REVIEW
  - value_vs_history (+15): order is 2.0x the customer's average (35.00)
  - velocity_email (+30): 3 other orders from this email in 24h
  -> queued for human review; no stock reserved
…
Order #1007  emeka@example.com  270.00 USD  risk=0  decision=AUTO_FULFIL
  pick/pack: WH-ABUJA: SKU-HEAD x1; WH-LAGOS: SKU-HEAD x2
  carrier: Local Express (standard, domestic, 1.05 kg, SPLIT shipment)
  ! inventory exception [low_stock]: SKU-HEAD down to 4 units (reorder point 5) — raise a PO
…
Order #1009  buyer@mailinator.com  640.00 USD  risk=90  decision=HOLD
  - first_order_high_value (+25): first order worth 640.00 (>= 200)
  - high_value (+15): order value 640.00 >= 500
  - address_country_mismatch (+20): billing country US != shipping country NG
  - cash_on_delivery (+10): COD order: refusal-at-door risk, confirm before dispatch
  - disposable_email (+20): disposable email domain mailinator.com
  -> queued for human review; no stock reserved

Webhook replay of order #1001: duplicate=True (ignored, no double stock reservation)
…
Checkout chk_002: status=active pipeline=80.00
  step 1 at 2025-06-14 11:00 UTC (due): discount 0.0% = 0.00
  step 2 at 2025-06-15 10:00 UTC (due): discount 2.5% = 2.00  [reduced to 2.5% to protect the 20% margin floor]
  step 3 at 2025-06-17 10:00 UTC (upcoming): discount 2.5% = 2.00  [reduced to 2.5% to protect the 20% margin floor]
…
Order #2001 return SKU-TEE: eligible=True resolution=refund amount=31.50 fee=3.50 rma=RMA-2001-2FDF0EA4 (16 days since delivery)
…
METRICS SNAPSHOT (computed from the sample data above — not client results)
  orders processed:        9
  auto-fulfil rate:        67%
  exception rate:          56%
  at-risk revenue held:    890.00
  recovery pipeline value: 200.00
  average risk score:      20.6
  split shipments:         2
  review queue size:       5
  audit log entries:       23
```

The sample data (`examples/`) is designed to exercise every path: a loyal
auto-fulfilled order, a velocity review, a value-spike review, a split
shipment, an out-of-stock exception, a fraud-pattern hold, margin-floor
discount cuts, opt-out/purchase recovery stops, and three return outcomes.

## Project layout

```text
ecommerce_ops/
  security.py    HMAC webhook verification (raw body, constant-time)
  ingest.py      validation + normalisation of Shopify-style payloads
  risk.py        explainable risk scoring + decisions
  inventory.py   warehouse allocation, splits, exception queue
  fulfilment.py  pick/pack tasks, carrier selection, message drafts
  returns.py     eligibility, resolution, restocking fee, RMA
  recovery.py    abandoned-checkout sequence + discount guardrails
  store.py       idempotency, audit log, human-review queue
  metrics.py     ops metrics snapshot
  engine.py      orchestration
  cli.py         offline demo
examples/        sample orders, inventory, checkouts, returns (JSON)
n8n/workflow.json  importable n8n workflow (placeholder credentials)
tests/           27 unittest tests
```

## Deployment mapping

How this prototype becomes a production automation for a real store:

| Piece | Prototype here | Production wiring |
|---|---|---|
| Intake | Sample JSON files | Shopify/WooCommerce webhooks → n8n Webhook node (`n8n/workflow.json`) or Make custom webhook |
| Signature check | `security.verify_webhook` | n8n Code node with the secret in credentials/env (never in the workflow) |
| Engine | Python package, in-memory store | Same package behind a small HTTP endpoint, or ported to n8n Code nodes; event store → Postgres/Sheets with a unique `event_id` |
| Review queue | In-memory list | Slack/WhatsApp alert with approve/hold buttons; decision written back to the audit log |
| Inventory | `examples/inventory.json` | Shopify inventory levels API / WooCommerce stock, synced per warehouse |
| Customer updates | Draft payloads (`send: false`) | WhatsApp Business / SMS / email node, sent only after the fulfilment step confirms |
| Recovery | Draft sequence + guardrails | Scheduled n8n/Make scenario checking purchase/opt-out before each step |
| Audit/metrics | In-memory log + snapshot | Google Sheets / Airtable / Postgres + a daily summary message |

The bundled `n8n/workflow.json` shows the intake side: Webhook → HMAC verify
→ engine call → IF review branch (Slack alert) → audit log to Sheets →
customer-draft step, with an error branch that preserves the raw event for
replay. All credentials in it are placeholders.

## Guardrails

- **Fail closed:** missing/invalid webhook signature is rejected; validation
  errors go to an error queue, never half-processed.
- **No silent money movement:** refunds, discounts and messages are computed
  as drafts/decisions for a human or a downstream system to execute.
- **Held means held:** review/hold orders reserve no stock until cleared.
- **Replay-safe:** duplicate webhook deliveries change no state.
- **Margin protection:** recovery discounts can never breach the margin
  floor, the percentage cap, or the absolute cap.
- **Explainable:** every risk point, exception and return decision carries a
  human-readable reason in the audit log.

## Limitations (prototype scope)

- In-memory event store and inventory — production needs a database with a
  unique constraint on event IDs and transactional stock reservation.
- Risk rules are transparent heuristics, not a trained fraud model; thresholds
  should be tuned per store on real order history.
- Carrier selection is rule-based by zone/weight/value, not live rate shopping.
- No live Shopify/WooCommerce/Slack/WhatsApp calls are made anywhere.

## Roadmap

- [ ] HTTP endpoint wrapper + Postgres-backed event/audit store
- [ ] Shopify Admin API inventory sync and fulfilment creation
- [ ] Review-queue actions (approve/release) via Slack interactive buttons
- [ ] Per-store threshold tuning report from historical orders
- [ ] WooCommerce payload adapter alongside the Shopify shapes

## License

MIT — see [LICENSE](LICENSE).

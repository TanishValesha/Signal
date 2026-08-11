from datetime import datetime

import stripe

from app.config import get_settings
from app.integrations.base import BaseIntegrationClient


class StripeClient(BaseIntegrationClient):
    """Fetches billing and subscription events from Stripe.

    Pulls invoices, payment intents, and subscriptions for a given
    Stripe customer ID. Uses Stripe's auto_paging_iter to handle
    pagination automatically — no manual cursor management needed.

    Why Stripe first: Billing data is the strongest churn signal.
    Failed payments, subscription cancellations, and plan downgrades
    are leading indicators that other signals (usage, support) confirm.
    """

    source = "stripe"

    def __init__(self) -> None:
        settings = get_settings()
        stripe.api_key = settings.stripe_secret_key
        self._stripe = stripe

    async def validate_connection(self) -> bool:
        """Verify the Stripe API key works by listing 1 customer."""
        try:
            self._stripe.Customer.list(limit=1)
            return True
        except stripe.error.StripeError:
            return False

    async def fetch_events(
        self, account_id: str, since: datetime | None = None
    ) -> list[dict]:
        """Fetch all billing events for a Stripe customer.

        account_id here is the Stripe customer ID (e.g., "cus_xxx").
        Fetches three types of events:
          1. Invoices — created, paid, payment_failed, voided
          2. Payment Intents — succeeded, failed, requires_action
          3. Subscriptions — active, past_due, canceled, trialing
        """
        events: list[dict] = []
        customer_id = account_id
        since_ts = int(since.timestamp()) if since else None

        # ── Invoices ──────────────────────────────────────
        try:
            invoice_kwargs: dict = {"customer": customer_id, "limit": 100}
            if since_ts:
                invoice_kwargs["created"] = {"gte": since_ts}

            invoices = self._stripe.Invoice.list(**invoice_kwargs)
            for inv in invoices.auto_paging_iter():
                events.append({
                    "external_id": inv.id,
                    "event_type": f"invoice.{inv.status}",
                    "timestamp": datetime.fromtimestamp(inv.created),
                    "payload": {
                        "amount_due": inv.amount_due,
                        "amount_paid": inv.amount_paid,
                        "status": inv.status,
                        "due_date": getattr(inv, "due_date", None),
                        "paid": getattr(inv, "paid", None),
                    },
                })
        except stripe.error.StripeError:
            pass

        # ── Payment Intents ───────────────────────────────
        try:
            pi_kwargs: dict = {"customer": customer_id, "limit": 100}
            if since_ts:
                pi_kwargs["created"] = {"gte": since_ts}

            payments = self._stripe.PaymentIntent.list(**pi_kwargs)
            for pi in payments.auto_paging_iter():
                events.append({
                    "external_id": pi.id,
                    "event_type": f"payment_intent.{pi.status}",
                    "timestamp": datetime.fromtimestamp(pi.created),
                    "payload": {
                        "amount": getattr(pi, "amount", None),
                        "status": pi.status,
                        "currency": pi.currency,
                    },
                })
        except stripe.error.StripeError:
            pass

        # ── Subscriptions ─────────────────────────────────
        try:
            subscriptions = self._stripe.Subscription.list(
                customer=customer_id, limit=10
            )
            for sub in subscriptions.auto_paging_iter():
                plan_name = None
                plan_amount = None
                items = getattr(sub, "items", None)
                if items and items.data:
                    price = items.data[0].price
                    if price:
                        plan_name = getattr(price, "nickname", None)
                        plan_amount = getattr(price, "unit_amount", None)

                period_start = getattr(sub, "current_period_start", None)
                events.append({
                    "external_id": sub.id,
                    "event_type": f"subscription.{getattr(sub, 'status', 'unknown')}",
                    "timestamp": datetime.fromtimestamp(period_start) if period_start else datetime.utcnow(),
                    "payload": {
                        "status": getattr(sub, "status", None),
                        "plan_name": plan_name,
                        "plan_amount": plan_amount,
                        "current_period_start": period_start,
                        "current_period_end": getattr(sub, "current_period_end", None),
                        "cancel_at_period_end": getattr(sub, "cancel_at_period_end", None),
                    },
                })
        except stripe.error.StripeError:
            pass

        return events
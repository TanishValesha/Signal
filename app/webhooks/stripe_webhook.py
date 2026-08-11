from datetime import datetime

import stripe
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Event, EventSource

settings = get_settings()


async def process_stripe_webhook(
    payload: bytes, signature: str, db: AsyncSession
) -> bool:
    """Process an incoming Stripe webhook event.

    Verifies the webhook signature using Stripe's signing secret,
    extracts the customer ID from the event, and inserts it into
    the events table.

    Why webhooks matter: Polling Stripe daily means you miss
    real-time payment failures. A webhook fires the moment a
    payment fails, so the graph can react within seconds, not
    hours. This is the difference between "detected churn risk"
    and "detected churn risk before the customer left."

    Args:
        payload: Raw request body bytes from Stripe.
        signature: The Stripe-Signature header value.
        db: Async database session.

    Returns:
        True if the event was processed successfully,
        False if the signature was invalid.
    """
    # Step 1: Verify the webhook signature
    try:
        event = stripe.Webhook.construct_event(
            payload, signature, settings.stripe_webhook_secret
        )
    except (stripe.error.SignatureVerificationError, ValueError):
        return False

    # Step 2: Extract the customer ID from the event object
    stripe_obj = event.data.object
    customer_id: str | None = None

    # Different Stripe object types store the customer ID differently
    if hasattr(stripe_obj, "customer") and stripe_obj.customer:
        customer_id = stripe_obj.customer
    elif isinstance(stripe_obj, dict) and stripe_obj.get("customer"):
        customer_id = stripe_obj["customer"]

    if not customer_id:
        # Not a customer-scoped event (e.g., account-level webhook)
        # This isn't an error — we just don't process it
        return True

    # Step 3: Check for duplicate (idempotency)
    existing = await db.execute(
        select(Event).where(Event.external_id == event.id)
    )
    if existing.scalar_one_or_none():
        return True  # Already processed, skip

    # Step 4: Insert the event
    db_event = Event(
        account_id=customer_id,
        source=EventSource.STRIPE,
        event_type=f"webhook.{event.type}",
        external_id=event.id,
        timestamp=datetime.fromtimestamp(event.created),
        payload={
            "type": event.type,
            "object_type": stripe_obj.object if hasattr(stripe_obj, "object") else "unknown",
        },
    )
    db.add(db_event)
    await db.commit()

    return True
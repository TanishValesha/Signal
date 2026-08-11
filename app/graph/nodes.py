from datetime import datetime, timedelta

from sqlalchemy import select

from app.db.engine import AsyncSessionLocal
from app.db.models import Account, Event, EventSource, Profile
from app.graph.state import SignalState
from app.integrations import INTEGRATION_CLIENTS


# ── Ingest Node ────────────────────────────────────────

async def ingest_node(state: SignalState) -> dict:
    """Pull new events from all registered integrations.

    Iterates over INTEGRATION_CLIENTS, instantiates each one,
    and calls fetch_events() concurrently. Deduplicates by
    external_id before inserting into the events table.

    Why a registry pattern: Adding a new integration (GitHub,
    PostHog, etc.) only requires adding the class to
    INTEGRATION_CLIENTS in app/integrations/__init__.py.
    This node never needs to change.

    Short-circuit: If no new events are found across all
    integrations, returns empty events list — the conditional
    edge will route to END.
    """
    account_id = state["account_id"]
    since_str = state.get("since")
    since = datetime.fromisoformat(since_str) if since_str else None

    all_events: list[dict] = []

    async with AsyncSessionLocal() as db:
        # Ensure the account exists (auto-create if needed)
        existing = await db.execute(
            select(Account).where(Account.id == account_id)
        )
        if not existing.scalar_one_or_none():
            db.add(Account(
                id=account_id,
                name=account_id,  # placeholder — updated by profile_builder
                external_ids={},
            ))
            await db.commit()

        for client_class in INTEGRATION_CLIENTS:
            client = client_class()
            try:
                raw_events = await client.fetch_events(account_id, since)
            except Exception:
                # One integration failing shouldn't block the others
                continue

            for re in raw_events:
                # Deduplicate by external_id
                existing_event = await db.execute(
                    select(Event).where(Event.external_id == re["external_id"])
                )
                if existing_event.scalar_one_or_none():
                    continue

                event = Event(
                    account_id=account_id,
                    source=EventSource(client.source),
                    event_type=re["event_type"],
                    external_id=re["external_id"],
                    timestamp=re["timestamp"],
                    payload=re["payload"],
                )
                db.add(event)
                all_events.append({
                    "external_id": re["external_id"],
                    "source": client.source,
                    "event_type": re["event_type"],
                    "timestamp": re["timestamp"].isoformat() if isinstance(re["timestamp"], datetime) else str(re["timestamp"]),
                    "payload": re["payload"],
                })

        await db.commit()

    return {"events": all_events}


# ── Profile Builder Node ───────────────────────────────

async def profile_builder_node(state: SignalState) -> dict:
    """Build or update the customer profile from all events.

    Loads the existing profile from the profiles table (or creates
    an empty one), then updates it with new events. Maintains
    rolling 90-day histories for each event category.

    The profile is the single source of truth that all signal
    extraction nodes read from. It aggregates raw events into
    structured histories:
      - payment_history (Stripe)
      - message_history (Slack)
      - login_history, usage_history (PostHog — future)
      - ticket_history (GitHub — future)
      - deal_history (HubSpot — future)
      - error_history (Sentry — future)
    """
    account_id = state["account_id"]
    new_events = state.get("events", [])

    async with AsyncSessionLocal() as db:
        # Load existing profile or create empty one
        result = await db.execute(
            select(Profile).where(Profile.account_id == account_id)
        )
        profile_row = result.scalar_one_or_none()

        if profile_row:
            profile = profile_row.profile_data
        else:
            profile = {
                "account_id": account_id,
                "first_seen": datetime.utcnow().isoformat(),
                "event_counts_by_source": {},
                "event_counts_by_type": {},
                "login_history": [],
                "ticket_history": [],
                "payment_history": [],
                "usage_history": [],
                "deal_history": [],
                "error_history": [],
                "message_history": [],
            }

        # Update profile with new events
        for event in new_events:
            source = event.get("source", "unknown")
            etype = event.get("event_type", "unknown")

            # Increment counters
            profile["event_counts_by_source"][source] = (
                profile["event_counts_by_source"].get(source, 0) + 1
            )
            profile["event_counts_by_type"][etype] = (
                profile["event_counts_by_type"].get(etype, 0) + 1
            )

            # Route to the appropriate history based on source and event type
            ts = event.get("timestamp", "")
            payload = event.get("payload", {})

            if source == "stripe":
                profile["payment_history"].append({
                    "ts": ts, "type": etype, "payload": payload,
                })
            elif source == "slack":
                profile["message_history"].append({
                    "ts": ts, "type": etype, "payload": payload,
                })
            elif source == "posthog":
                if "login" in etype.lower() or "session" in etype.lower():
                    profile["login_history"].append({"ts": ts, "type": etype})
                profile["usage_history"].append({"ts": ts, "type": etype})
            elif source == "github":
                profile["ticket_history"].append({
                    "ts": ts, "type": etype, "payload": payload,
                })
            elif source == "hubspot":
                profile["deal_history"].append({
                    "ts": ts, "type": etype, "payload": payload,
                })
            elif source == "sentry":
                profile["error_history"].append({
                    "ts": ts, "type": etype, "payload": payload,
                })

        # Trim histories to last 90 days
        cutoff = (datetime.utcnow() - timedelta(days=90)).isoformat()
        for key in [
            "login_history", "ticket_history", "payment_history",
            "usage_history", "deal_history", "error_history", "message_history",
        ]:
            profile[key] = [e for e in profile[key] if e["ts"] > cutoff]

        # Upsert profile
        if profile_row:
            profile_row.profile_data = profile
            profile_row.last_updated = datetime.utcnow()
        else:
            db.add(Profile(
                account_id=account_id,
                profile_data=profile,
                last_updated=datetime.utcnow(),
            ))
        await db.commit()

    return {"profile": profile}


# ── Stub Nodes ─────────────────────────────────────────

async def signal_extraction_node(state: SignalState) -> dict:
    """Stub — computes trend signals from profile data."""
    return {"signals": {}}


async def reasoning_node(state: SignalState) -> dict:
    """Stub — evaluates combination rules and generates LLM reasoning."""
    return {
        "hypotheses": [],
        "recommended_action": None,
        "reasoning": "",
        "evidence": [],
    }


async def action_recommender_node(state: SignalState) -> dict:
    """Stub — formats recommendation with evidence citations."""
    return {}


async def guardrail_node(state: SignalState) -> dict:
    """Stub — checks cooldown period for duplicate recommendations."""
    return {"guardrail_passed": True}


async def human_approval_node(state: SignalState) -> dict:
    """Stub — pauses graph execution for human review."""
    return {"approval_granted": True}


async def execute_node(state: SignalState) -> dict:
    """Stub — inserts recommendation into database."""
    return {}

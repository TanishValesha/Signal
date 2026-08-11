from datetime import datetime, timedelta

import httpx

from app.config import get_settings
from app.integrations.base import BaseIntegrationClient


class IntercomClient(BaseIntegrationClient):
    """Fetches conversations and contacts from Intercom.

    Pulls recently updated conversations and contact profiles from an
    Intercom workspace. Used later by the "support health" signal —
    unresolved conversations, response time trends, and contact
    engagement are churn indicators.

    Why Intercom matters for churn: A customer with a growing backlog
    of open support conversations, or whose contacts have gone silent
    (no recent activity), is at risk. Combined with payment issues
    (Stripe) and declining product usage (PostHog), support friction
    is a strong signal.

    Why polling, not webhooks: Intercom webhooks require a public URL
    and app configuration. For a single-tenant system, daily polling
    via the scheduler (Phase 15) is simpler and sufficient.
    """

    source = "intercom"

    def __init__(self) -> None:
        settings = get_settings()
        self.access_token = settings.intercom_access_token
        self.base_url = "https://api.intercom.io"
        # httpx.AsyncClient is created per-call in fetch_events() so
        # that each request gets a fresh connection. For a polling
        # client that runs once daily, connection pooling isn't needed.
        self._headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Accept": "application/json",
            "Intercom-Version": "2.10",
        }

    async def validate_connection(self) -> bool:
        """Verify the access token works by fetching 1 contact.

        GET /contacts?per_page=1 is Intercom's lightest read — it
        doesn't modify data, just checks auth and that the workspace
        is accessible.
        """
        if not self.access_token:
            return False
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(
                    f"{self.base_url}/contacts",
                    headers=self._headers,
                    params={"per_page": 1},
                )
                return response.status_code == 200
        except httpx.HTTPError:
            return False

    async def fetch_events(
        self, account_id: str, since: datetime | None = None
    ) -> list[dict]:
        """Fetch conversations and contacts from an Intercom workspace.

        account_id here is the Intercom contact ID or external_id
        (e.g., "5f8d1a2b3c4d5e6f7a8b9c0d" or "user_123").
        Fetches conversations and contact data since the given timestamp.

        Each conversation becomes an event with:
          - conversation state (open/closed), created_at, updated_at
          - waiting_since (how long the customer has been waiting)
          - total count of conversation parts

        Each contact becomes an event with:
          - email, name, role, last_seen_at, signed_up_at
          - custom attributes

        Returns:
            List of event dicts with external_id, event_type, timestamp,
            and payload keys.
        """
        events: list[dict] = []

        # Default to last 7 days if no "since" provided
        if since is None:
            since = datetime.utcnow() - timedelta(days=7)

        if not self.access_token:
            return events

        async with httpx.AsyncClient(timeout=30.0) as client:
            # ── Fetch conversations ─────────────────────
            conversation_events = await self._fetch_conversations(
                client, account_id, since
            )
            events.extend(conversation_events)

            # ── Fetch contact data ──────────────────────
            contact_events = await self._fetch_contact(
                client, account_id
            )
            events.extend(contact_events)

        return events

    async def _fetch_conversations(
        self,
        client: httpx.AsyncClient,
        account_id: str,
        since: datetime,
    ) -> list[dict]:
        """Fetch conversations for a contact from Intercom.

        Uses POST /conversations/search to find conversations where
        the contact is a participant, updated since the given timestamp.
        Intercom's search endpoint supports filtering by updated_at
        and contact_id.

        Args:
            client: Shared httpx async client.
            account_id: The Intercom contact ID to fetch conversations for.
            since: Only return conversations updated after this timestamp.

        Returns:
            List of conversation event dicts.
        """
        events: list[dict] = []

        # Intercom expects Unix timestamp for date filters
        since_unix = int(since.timestamp())

        try:
            response = await client.post(
                f"{self.base_url}/conversations/search",
                headers=self._headers,
                json={
                    "query": {
                        "operator": "AND",
                        "operands": [
                            {
                                "field": "contact_ids",
                                "operator": "=",
                                "value": account_id,
                            },
                            {
                                "field": "updated_at",
                                "operator": ">",
                                "value": since_unix,
                            },
                        ],
                    },
                    "pagination": {"per_page": 50},
                },
            )

            if response.status_code != 200:
                return events

            data = response.json()
            for conversation in data.get("data", []):
                # Parse updated_at — Intercom returns Unix timestamp
                updated_at = conversation.get("updated_at")
                try:
                    timestamp = datetime.utcfromtimestamp(int(updated_at))
                except (ValueError, TypeError):
                    timestamp = datetime.utcnow()

                # Determine conversation state
                is_open = conversation.get("open", True)
                state = "open" if is_open else "closed"

                # waiting_since: how long the customer has been waiting
                # for a reply (only meaningful for open conversations)
                waiting_since = conversation.get("waiting_since")

                events.append({
                    "external_id": conversation.get("id", ""),
                    "event_type": f"intercom.conversation.{state}",
                    "timestamp": timestamp,
                    "payload": {
                        "state": state,
                        "created_at": conversation.get("created_at"),
                        "updated_at": updated_at,
                        "waiting_since": waiting_since,
                        "total_parts": len(
                            conversation.get(
                                "conversation_parts",
                                {},
                            ).get("conversation_parts", [])
                        ),
                        "source_type": conversation.get("source", {}).get(
                            "type", ""
                        ),
                        "title": conversation.get("title", ""),
                    },
                })

        except httpx.HTTPError:
            pass

        return events

    async def _fetch_contact(
        self,
        client: httpx.AsyncClient,
        account_id: str,
    ) -> list[dict]:
        """Fetch contact profile from Intercom.

        Uses GET /contacts/{id} to fetch a single contact's profile.
        Contact data includes email, name, role, last_seen_at, and
        any custom attributes set in Intercom.

        Contact profiles are useful for enrichment — they tell us who
        the user is and when they were last active in the product
        (via Intercom's last_seen_at tracking).

        Args:
            client: Shared httpx async client.
            account_id: The Intercom contact ID to fetch.

        Returns:
            List containing a single contact event dict, or empty list
            if no contact found.
        """
        events: list[dict] = []

        try:
            response = await client.get(
                f"{self.base_url}/contacts/{account_id}",
                headers=self._headers,
            )

            if response.status_code != 200:
                return events

            contact = response.json()

            # Parse signed_up_at — Intercom returns Unix timestamp
            signed_up = contact.get("signed_up_at")
            try:
                timestamp = datetime.utcfromtimestamp(int(signed_up))
            except (ValueError, TypeError):
                timestamp = datetime.utcnow()

            # Parse last_seen_at
            last_seen = contact.get("last_seen_at")
            try:
                last_seen_dt = (
                    datetime.utcfromtimestamp(int(last_seen))
                    if last_seen
                    else None
                )
            except (ValueError, TypeError):
                last_seen_dt = None

            # Extract custom attributes from Intercom's nested format
            custom_attrs = contact.get("custom_attributes", {})
            custom_flat = {}
            for attr_name, attr_value in custom_attrs.items():
                # Intercom wraps values in {value: ..., type: ...}
                if isinstance(attr_value, dict):
                    custom_flat[attr_name] = attr_value.get("value", attr_value)
                else:
                    custom_flat[attr_name] = attr_value

            events.append({
                "external_id": contact.get("id", ""),
                "event_type": "intercom.contact.updated",
                "timestamp": timestamp,
                "payload": {
                    "email": contact.get("email", ""),
                    "name": contact.get("name", ""),
                    "role": contact.get("role", ""),
                    "phone": contact.get("phone", ""),
                    "last_seen_at": (
                        last_seen_dt.isoformat()
                        if last_seen_dt
                        else None
                    ),
                    "signed_up_at": signed_up,
                    "unsubscribed_from_emails": contact.get(
                        "unsubscribed_from_emails", False
                    ),
                    "custom_attributes": custom_flat,
                },
            })

        except httpx.HTTPError:
            pass

        return events
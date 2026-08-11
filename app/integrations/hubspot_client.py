from datetime import datetime, timedelta

import httpx

from app.config import get_settings
from app.integrations.base import BaseIntegrationClient


class HubSpotClient(BaseIntegrationClient):
    """Fetches CRM contacts and deals from HubSpot.

    Pulls recently created/modified contacts and deals from a HubSpot
    portal. Used later by the "CRM health" signal — stale deals, low
    contact engagement, and pipeline velocity are churn indicators.

    Why HubSpot matters for churn: A customer whose deals are stuck in
    early stages for weeks, or whose contacts haven't been engaged
    recently, is at risk. Combined with payment issues (Stripe) and
    dropping product usage (PostHog), CRM stagnation is a strong signal.

    Why polling, not webhooks: HubSpot webhooks require a public URL
    and app registration. For a single-tenant system, daily polling
    via the scheduler (Phase 15) is simpler and sufficient.
    """

    source = "hubspot"

    def __init__(self) -> None:
        settings = get_settings()
        self.access_token = settings.hubspot_access_token
        self.base_url = "https://api.hubapi.com"
        # httpx.AsyncClient is created per-call in fetch_events() so
        # that each request gets a fresh connection. For a polling
        # client that runs once daily, connection pooling isn't needed.
        self._headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

    async def validate_connection(self) -> bool:
        """Verify the access token works by fetching 1 contact.

        GET /crm/v3/objects/contacts?limit=1 is HubSpot's lightest
        CRM read — it doesn't modify data, just checks auth.
        """
        if not self.access_token:
            return False
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(
                    f"{self.base_url}/crm/v3/objects/contacts",
                    headers=self._headers,
                    params={"limit": 1},
                )
                return response.status_code == 200
        except httpx.HTTPError:
            return False

    async def fetch_events(
        self, account_id: str, since: datetime | None = None
    ) -> list[dict]:
        """Fetch contacts and deals from a HubSpot portal.

        account_id here is the HubSpot portal ID (e.g., "12345678").
        Fetches contacts and deals updated since the given timestamp.

        Each contact becomes an event with:
          - email, firstname, lastname, lifecyclestage
          - createdate, lastmodifieddate

        Each deal becomes an event with:
          - dealname, dealstage, amount, closedate
          - createdate, hs_lastmodifieddate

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
            # ── Fetch contacts ──────────────────────────
            contact_events = await self._fetch_contacts(
                client, since
            )
            events.extend(contact_events)

            # ── Fetch deals ─────────────────────────────
            deal_events = await self._fetch_deals(
                client, since
            )
            events.extend(deal_events)

        return events

    async def _fetch_contacts(
        self, client: httpx.AsyncClient, since: datetime
    ) -> list[dict]:
        """Fetch recently modified contacts from HubSpot.

        Uses the search endpoint (POST /crm/v3/objects/contacts/search)
        because the list endpoint doesn't support filtering by
        lastmodifieddate. The search endpoint lets us filter to only
        contacts modified since our last poll.

        Args:
            client: Shared httpx async client.
            since: Only return contacts modified after this timestamp.

        Returns:
            List of contact event dicts.
        """
        events: list[dict] = []

        # HubSpot expects ISO 8601 format for date filters
        since_iso = since.strftime("%Y-%m-%dT%H:%M:%S.000Z")

        try:
            response = await client.post(
                f"{self.base_url}/crm/v3/objects/contacts/search",
                headers=self._headers,
                json={
                    "filterGroups": [
                        {
                            "filters": [
                                {
                                    "propertyName": "lastmodifieddate",
                                    "operator": "GT",
                                    "value": since_iso,
                                }
                            ]
                        }
                    ],
                    "properties": [
                        "email",
                        "firstname",
                        "lastname",
                        "lifecyclestage",
                        "createdate",
                        "lastmodifieddate",
                    ],
                    "limit": 100,
                },
            )

            if response.status_code != 200:
                return events

            data = response.json()
            for contact in data.get("results", []):
                properties = contact.get("properties", {})

                # Parse lastmodifieddate — HubSpot returns it as
                # a string like "2024-01-15T10:30:00.000Z"
                modified_str = properties.get("lastmodifieddate", "")
                try:
                    timestamp = datetime.strptime(
                        modified_str, "%Y-%m-%dT%H:%M:%S.%fZ"
                    )
                except (ValueError, TypeError):
                    timestamp = datetime.utcnow()

                events.append({
                    "external_id": contact.get("id", ""),
                    "event_type": "contact.modified",
                    "timestamp": timestamp,
                    "payload": {
                        "email": properties.get("email", ""),
                        "firstname": properties.get("firstname", ""),
                        "lastname": properties.get("lastname", ""),
                        "lifecyclestage": properties.get(
                            "lifecyclestage", ""
                        ),
                        "createdate": properties.get("createdate", ""),
                    },
                })

        except httpx.HTTPError:
            pass

        return events

    async def _fetch_deals(
        self, client: httpx.AsyncClient, since: datetime
    ) -> list[dict]:
        """Fetch recently modified deals from HubSpot.

        Uses the search endpoint (POST /crm/v3/objects/deals/search)
        to filter deals by hs_lastmodifieddate. Deal stage changes,
        amount updates, and close date shifts are all captured.

        Args:
            client: Shared httpx async client.
            since: Only return deals modified after this timestamp.

        Returns:
            List of deal event dicts.
        """
        events: list[dict] = []

        since_iso = since.strftime("%Y-%m-%dT%H:%M:%S.000Z")

        try:
            response = await client.post(
                f"{self.base_url}/crm/v3/objects/deals/search",
                headers=self._headers,
                json={
                    "filterGroups": [
                        {
                            "filters": [
                                {
                                    "propertyName": "hs_lastmodifieddate",
                                    "operator": "GT",
                                    "value": since_iso,
                                }
                            ]
                        }
                    ],
                    "properties": [
                        "dealname",
                        "dealstage",
                        "amount",
                        "closedate",
                        "pipeline",
                        "createdate",
                        "hs_lastmodifieddate",
                    ],
                    "limit": 100,
                },
            )

            if response.status_code != 200:
                return events

            data = response.json()
            for deal in data.get("results", []):
                properties = deal.get("properties", {})

                modified_str = properties.get("hs_lastmodifieddate", "")
                try:
                    timestamp = datetime.strptime(
                        modified_str, "%Y-%m-%dT%H:%M:%S.%fZ"
                    )
                except (ValueError, TypeError):
                    timestamp = datetime.utcnow()

                # Parse amount as float if present
                amount_str = properties.get("amount", "")
                try:
                    amount = float(amount_str) if amount_str else None
                except (ValueError, TypeError):
                    amount = None

                events.append({
                    "external_id": deal.get("id", ""),
                    "event_type": "deal.modified",
                    "timestamp": timestamp,
                    "payload": {
                        "dealname": properties.get("dealname", ""),
                        "dealstage": properties.get("dealstage", ""),
                        "amount": amount,
                        "closedate": properties.get("closedate", ""),
                        "pipeline": properties.get("pipeline", ""),
                    },
                })

        except httpx.HTTPError:
            pass

        return events
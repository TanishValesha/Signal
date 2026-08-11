from datetime import datetime, timedelta

import httpx

from app.config import get_settings
from app.integrations.base import BaseIntegrationClient


class PostHogClient(BaseIntegrationClient):
    """Fetches product analytics events and persons from PostHog.

    Pulls recently captured events and person profiles from a PostHog
    project. Used later by the "product usage" signal — declining event
    frequency, feature abandonment, and session drop-off are strong
    churn indicators.

    Why PostHog matters for churn: A customer whose event volume is
    dropping week-over-week, or who has stopped using key features,
    is at high risk. Combined with payment issues (Stripe) and CRM
    stagnation (HubSpot), declining product usage is one of the
    earliest and most reliable churn signals.

    """

    source = "posthog"

    def __init__(self) -> None:
        settings = get_settings()
        self.api_key = settings.posthog_api_key
        self.project_id = settings.posthog_project_id
        # PostHog's US cloud. For EU, use https://eu.posthog.com
        self.base_url = "https://app.posthog.com"
        # httpx.AsyncClient is created per-call in fetch_events() so
        # that each request gets a fresh connection. For a polling
        # client that runs once daily, connection pooling isn't needed.
        self._headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def validate_connection(self) -> bool:
        """Verify the API key works by fetching 1 event.

        GET /api/projects/{project_id}/events/?limit=1 is PostHog's
        lightest read — it doesn't modify data, just checks auth and
        that the project exists.
        """
        if not self.api_key or not self.project_id:
            return False
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(
                    f"{self.base_url}/api/projects/{self.project_id}/events/",
                    headers=self._headers,
                    params={"limit": 1},
                )
                return response.status_code == 200
        except httpx.HTTPError:
            return False

    async def fetch_events(
        self, account_id: str, since: datetime | None = None
    ) -> list[dict]:
        """Fetch events and persons from a PostHog project.

        account_id here is the PostHog distinct_id for the user/account
        (e.g., "user_abc123" or "org_xyz"). Fetches events and person
        data since the given timestamp.

        Each PostHog event becomes an event dict with:
          - event name, distinct_id, properties, session_id
          - timestamp from PostHog's server timestamp

        Each PostHog person becomes an event dict with:
          - person properties (email, name, browser, etc.)
          - created_at timestamp

        Returns:
            List of event dicts with external_id, event_type, timestamp,
            and payload keys.
        """
        events: list[dict] = []

        # Default to last 7 days if no "since" provided
        if since is None:
            since = datetime.utcnow() - timedelta(days=7)

        if not self.api_key or not self.project_id:
            return events

        async with httpx.AsyncClient(timeout=30.0) as client:
            # ── Fetch events ────────────────────────────
            event_list = await self._fetch_events(
                client, account_id, since
            )
            events.extend(event_list)

            # ── Fetch person data ───────────────────────
            person_events = await self._fetch_person(
                client, account_id
            )
            events.extend(person_events)

        return events

    async def _fetch_events(
        self,
        client: httpx.AsyncClient,
        account_id: str,
        since: datetime,
    ) -> list[dict]:
        """Fetch events for a specific distinct_id from PostHog.

        Uses GET /api/projects/{project_id}/events/ with query params
        to filter by distinct_id and timestamp. PostHog returns events
        ordered by timestamp descending by default.

        The distinct_id filter uses PostHog's property filtering:
        distinct_id is a top-level field on events, so we pass it as
        a query parameter directly.

        Args:
            client: Shared httpx async client.
            account_id: The PostHog distinct_id to fetch events for.
            since: Only return events after this timestamp.

        Returns:
            List of event dicts.
        """
        events: list[dict] = []

        # PostHog expects ISO 8601 format for the "after" parameter
        since_iso = since.strftime("%Y-%m-%dT%H:%M:%S")

        try:
            response = await client.get(
                f"{self.base_url}/api/projects/{self.project_id}/events/",
                headers=self._headers,
                params={
                    "distinct_id": account_id,
                    "after": since_iso,
                    "limit": 100,
                },
            )

            if response.status_code != 200:
                return events

            data = response.json()
            for event in data.get("results", []):
                # PostHog returns timestamp as ISO 8601 string
                timestamp_str = event.get("timestamp", "")
                try:
                    timestamp = datetime.fromisoformat(
                        timestamp_str.replace("Z", "+00:00")
                    )
                except (ValueError, TypeError):
                    timestamp = datetime.utcnow()

                events.append({
                    "external_id": str(event.get("id", "")),
                    "event_type": f"posthog.{event.get('event', 'unknown')}",
                    "timestamp": timestamp,
                    "payload": {
                        "event": event.get("event", ""),
                        "distinct_id": event.get("distinct_id", ""),
                        "properties": event.get("properties", {}),
                        "session_id": event.get("properties", {}).get(
                            "$session_id", ""
                        ),
                    },
                })

        except httpx.HTTPError:
            pass

        return events

    async def _fetch_person(
        self,
        client: httpx.AsyncClient,
        account_id: str,
    ) -> list[dict]:
        """Fetch person profile for a distinct_id from PostHog.

        Uses GET /api/projects/{project_id}/persons/ with a distinct_id
        filter. Person data includes properties like email, name, browser,
        and any custom properties set via identify() calls.

        Person profiles are useful for enrichment — they tell us who the
        user is (email, name) and what context they're in (browser, OS,
        referral source).

        Args:
            client: Shared httpx async client.
            account_id: The PostHog distinct_id to fetch person data for.

        Returns:
            List containing a single person event dict, or empty list
            if no person found.
        """
        events: list[dict] = []

        try:
            response = await client.get(
                f"{self.base_url}/api/projects/{self.project_id}/persons/",
                headers=self._headers,
                params={
                    "distinct_id": account_id,
                },
            )

            if response.status_code != 200:
                return events

            data = response.json()
            results = data.get("results", [])
            if not results:
                return events

            person = results[0]

            # Parse created_at from person properties
            created_str = person.get("created_at", "")
            try:
                timestamp = datetime.fromisoformat(
                    created_str.replace("Z", "+00:00")
                )
            except (ValueError, TypeError):
                timestamp = datetime.utcnow()

            person_props = person.get("properties", {})

            events.append({
                "external_id": str(person.get("id", "")),
                "event_type": "posthog.person_identified",
                "timestamp": timestamp,
                "payload": {
                    "distinct_id": account_id,
                    "email": person_props.get("email", ""),
                    "name": person_props.get("name", ""),
                    "browser": person_props.get("$browser", ""),
                    "os": person_props.get("$os", ""),
                    "initial_referring_domain": person_props.get(
                        "$initial_referring_domain", ""
                    ),
                    "properties": person_props,
                },
            })

        except httpx.HTTPError:
            pass

        return events
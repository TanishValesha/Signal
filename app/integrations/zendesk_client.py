from base64 import b64encode
from datetime import datetime, timedelta

import httpx

from app.config import get_settings
from app.integrations.base import BaseIntegrationClient


class ZendeskClient(BaseIntegrationClient):
    """Fetches support tickets and users from Zendesk.

    Pulls recently updated tickets and user profiles from a Zendesk
    instance. Used later by the "support health" signal — open ticket
    volume, resolution time, and ticket priority trends are churn
    indicators.

    Why Zendesk matters for churn: A customer with a growing backlog
    of open high-priority tickets, or whose tickets are taking longer
    to resolve, is at risk. Combined with payment issues (Stripe) and
    declining product usage (PostHog), support friction is a strong
    signal.

    Why polling, not webhooks: Zendesk webhooks (triggers/targets)
    require admin configuration and a public URL. For a single-tenant
    system, daily polling via the scheduler (Phase 15) is simpler and
    sufficient. The webhook path is deferred to a later phase.

    Auth: Zendesk uses HTTP Basic Auth with {email}/token:{api_token}
    rather than Bearer tokens. The token is base64-encoded in the
    Authorization header.
    """

    source = "zendesk"

    def __init__(self) -> None:
        settings = get_settings()
        self.email = settings.zendesk_email
        self.api_token = settings.zendesk_api_token
        self.subdomain = settings.zendesk_subdomain
        self.base_url = f"https://{self.subdomain}.zendesk.com/api/v2"

        # Zendesk uses Basic Auth: base64("{email}/token:{api_token}")
        credentials = f"{self.email}/token:{self.api_token}"
        encoded = b64encode(credentials.encode("utf-8")).decode("utf-8")
        self._headers = {
            "Authorization": f"Basic {encoded}",
            "Content-Type": "application/json",
        }

    async def validate_connection(self) -> bool:
        """Verify credentials work by fetching 1 ticket.

        GET /api/v2/tickets.json?per_page=1 is Zendesk's lightest read
        — it doesn't modify data, just checks auth and that the
        subdomain is reachable.
        """
        if not self.email or not self.api_token or not self.subdomain:
            return False
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(
                    f"{self.base_url}/tickets.json",
                    headers=self._headers,
                    params={"per_page": 1},
                )
                return response.status_code == 200
        except httpx.HTTPError:
            return False

    async def fetch_events(
        self, account_id: str, since: datetime | None = None
    ) -> list[dict]:
        """Fetch tickets and user data from a Zendesk instance.

        account_id here is the Zendesk user ID (e.g., "1234567890")
        or email address. Fetches tickets where the user is the
        requester, and the user's profile data.

        Each ticket becomes an event with:
          - subject, status (new/open/pending/solved/closed)
          - priority (urgent/high/normal/low)
          - created_at, updated_at
          - assignee_id, group_id, tags

        Each user becomes an event with:
          - email, name, role, last_login_at, created_at
          - time zone, locale, suspended status

        Returns:
            List of event dicts with external_id, event_type, timestamp,
            and payload keys.
        """
        events: list[dict] = []

        # Default to last 7 days if no "since" provided
        if since is None:
            since = datetime.utcnow() - timedelta(days=7)

        if not self.email or not self.api_token or not self.subdomain:
            return events

        async with httpx.AsyncClient(timeout=30.0) as client:
            # ── Fetch tickets ───────────────────────────
            ticket_events = await self._fetch_tickets(
                client, account_id, since
            )
            events.extend(ticket_events)

            # ── Fetch user data ─────────────────────────
            user_events = await self._fetch_user(
                client, account_id
            )
            events.extend(user_events)

        return events

    async def _fetch_tickets(
        self,
        client: httpx.AsyncClient,
        account_id: str,
        since: datetime,
    ) -> list[dict]:
        """Fetch tickets for a requester from Zendesk.

        Uses GET /api/v2/search.json with query parameter to find
        tickets where the requester matches account_id, updated since
        the given timestamp. Zendesk's search API supports filtering
        by requester, updated_at, and type.

        The search query uses Zendesk's query language:
          type:ticket requester:{id} updated>{iso_date}

        Args:
            client: Shared httpx async client.
            account_id: The Zendesk user ID or email to fetch tickets for.
            since: Only return tickets updated after this timestamp.

        Returns:
            List of ticket event dicts.
        """
        events: list[dict] = []

        # Zendesk search expects ISO 8601 date format
        since_iso = since.strftime("%Y-%m-%d")

        # Build search query: tickets where this user is the requester
        # and updated after the since date
        query = (
            f"type:ticket requester:{account_id} updated>{since_iso}"
        )

        try:
            response = await client.get(
                f"{self.base_url}/search.json",
                headers=self._headers,
                params={
                    "query": query,
                    "sort_by": "updated_at",
                    "sort_order": "desc",
                    "per_page": 100,
                },
            )

            if response.status_code != 200:
                return events

            data = response.json()
            for ticket in data.get("results", []):
                # Parse updated_at — Zendesk returns ISO 8601 string
                updated_str = ticket.get("updated_at", "")
                try:
                    timestamp = datetime.fromisoformat(
                        updated_str.replace("Z", "+00:00")
                    )
                except (ValueError, TypeError):
                    timestamp = datetime.utcnow()

                # Parse created_at for resolution time calculation
                created_str = ticket.get("created_at", "")
                try:
                    created_at = datetime.fromisoformat(
                        created_str.replace("Z", "+00:00")
                    )
                except (ValueError, TypeError):
                    created_at = None

                events.append({
                    "external_id": str(ticket.get("id", "")),
                    "event_type": f"zendesk.ticket.{ticket.get('status', 'unknown')}",
                    "timestamp": timestamp,
                    "payload": {
                        "subject": ticket.get("subject", ""),
                        "description": ticket.get("description", ""),
                        "status": ticket.get("status", ""),
                        "priority": ticket.get("priority", ""),
                        "ticket_type": ticket.get("type", ""),
                        "created_at": created_str,
                        "updated_at": updated_str,
                        "assignee_id": ticket.get("assignee_id"),
                        "group_id": ticket.get("group_id"),
                        "organization_id": ticket.get("organization_id"),
                        "tags": ticket.get("tags", []),
                        "via_channel": ticket.get("via", {}).get(
                            "channel", ""
                        ),
                    },
                })

        except httpx.HTTPError:
            pass

        return events

    async def _fetch_user(
        self,
        client: httpx.AsyncClient,
        account_id: str,
    ) -> list[dict]:
        """Fetch user profile from Zendesk.

        Uses GET /api/v2/users/{id}.json to fetch a single user's
        profile. User data includes email, name, role, last_login_at,
        and organization membership.

        User profiles are useful for enrichment — they tell us who
        the user is, their role (end-user vs admin), and when they
        last logged in.

        Args:
            client: Shared httpx async client.
            account_id: The Zendesk user ID to fetch.

        Returns:
            List containing a single user event dict, or empty list
            if no user found.
        """
        events: list[dict] = []

        try:
            response = await client.get(
                f"{self.base_url}/users/{account_id}.json",
                headers=self._headers,
            )

            if response.status_code != 200:
                return events

            data = response.json()
            user = data.get("user", {})
            if not user:
                return events

            # Parse created_at
            created_str = user.get("created_at", "")
            try:
                timestamp = datetime.fromisoformat(
                    created_str.replace("Z", "+00:00")
                )
            except (ValueError, TypeError):
                timestamp = datetime.utcnow()

            # Parse last_login_at
            last_login_str = user.get("last_login_at", "")
            try:
                last_login_dt = (
                    datetime.fromisoformat(
                        last_login_str.replace("Z", "+00:00")
                    )
                    if last_login_str
                    else None
                )
            except (ValueError, TypeError):
                last_login_dt = None

            events.append({
                "external_id": str(user.get("id", "")),
                "event_type": "zendesk.user.updated",
                "timestamp": timestamp,
                "payload": {
                    "email": user.get("email", ""),
                    "name": user.get("name", ""),
                    "role": user.get("role", ""),
                    "time_zone": user.get("time_zone", ""),
                    "locale": user.get("locale", ""),
                    "last_login_at": (
                        last_login_dt.isoformat()
                        if last_login_dt
                        else None
                    ),
                    "created_at": created_str,
                    "suspended": user.get("suspended", False),
                    "organization_id": user.get("organization_id"),
                    "tags": user.get("tags", []),
                    "user_fields": user.get("user_fields", {}),
                },
            })

        except httpx.HTTPError:
            pass

        return events
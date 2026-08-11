from abc import ABC, abstractmethod
from datetime import datetime


class BaseIntegrationClient(ABC):
    """Abstract base for all integration clients.

    Each integration (Stripe, GitHub, PostHog, etc.) inherits from this
    and implements fetch_events() and validate_connection().

    Why this exists: Every integration has the same contract — given an
    account_id and a "since" timestamp, return a list of event dicts.
    This base class enforces that contract so the ingest node can call
    any client polymorphically without knowing which source it is.
    """

    source: str  # Set by subclass — matches EventSource enum values

    @abstractmethod
    async def fetch_events(
        self, account_id: str, since: datetime | None = None
    ) -> list[dict]:
        """Fetch events for an account since a given timestamp.

        Args:
            account_id: The external ID in the source system
                        (e.g., Stripe customer ID, GitHub org/repo).
            since: Only return events after this timestamp.
                   If None, fetch the last 7 days.

        Returns:
            List of event dicts, each with keys:
                - external_id: str — unique ID from the source system
                - event_type: str — e.g. "invoice.paid", "issue.opened"
                - timestamp: datetime — when the event occurred
                - payload: dict — source-specific event data
        """
        ...

    @abstractmethod
    async def validate_connection(self) -> bool:
        """Test that API credentials work.

        Makes a minimal API call (e.g., list 1 record) to verify
        the API key is valid and the service is reachable.

        Returns:
            True if the connection is valid, False otherwise.
        """
        ...
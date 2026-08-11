"""Integration clients for external data sources.

To add a new integration:
1. Create the client class inheriting from BaseIntegrationClient
2. Import it here and add it to INTEGRATION_CLIENTS
3. That's it — the ingest node picks it up automatically.
"""

from app.integrations.base import BaseIntegrationClient
from app.integrations.hubspot_client import HubSpotClient
from app.integrations.intercom_client import IntercomClient
from app.integrations.posthog_client import PostHogClient
from app.integrations.slack_client import SlackClient
from app.integrations.stripe_client import StripeClient
from app.integrations.zendesk_client import ZendeskClient

# Registry of all available integration clients.
# The ingest node iterates this list, instantiates each client,
# and calls fetch_events() — no graph code changes needed when
# adding new integrations.
INTEGRATION_CLIENTS: list[type[BaseIntegrationClient]] = [
    StripeClient,
    SlackClient,
    HubSpotClient,
    PostHogClient,
    IntercomClient,
    ZendeskClient,
]

__all__ = [
    "BaseIntegrationClient",
    "HubSpotClient",
    "IntercomClient",
    "INTEGRATION_CLIENTS",
    "PostHogClient",
    "SlackClient",
    "StripeClient",
    "ZendeskClient",
]

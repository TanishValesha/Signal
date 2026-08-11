from datetime import datetime, timedelta

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from app.config import get_settings
from app.integrations.base import BaseIntegrationClient


class SlackClient(BaseIntegrationClient):
    """Fetches messages from shared Slack channels.

    Pulls human messages (not bot messages) from a given channel.
    Used later by the "communication health" signal — message frequency,
    reply times, and keyword sentiment.

    Why Slack matters for churn: When a customer goes silent in shared
    channels, it's a leading indicator of disengagement. Combined with
    payment failures (Stripe) or dropping usage (PostHog), silence is
    a strong churn signal. Conversely, active communication + stable
    usage = healthy account.

    Why polling, not webhooks: The Slack Events API requires Socket Mode
    (persistent WebSocket), which is overkill for a single-tenant system.
    The scheduler (Phase 15) will poll daily.
    """

    source = "slack"

    def __init__(self) -> None:
        settings = get_settings()
        self.client = WebClient(token=settings.slack_bot_token)

    async def validate_connection(self) -> bool:
        """Verify the bot token works by calling auth.test().

        auth.test() is Slack's no-op endpoint — it doesn't read any data,
        just checks that the token is valid and returns the bot's identity.
        """
        try:
            self.client.auth_test()
            return True
        except SlackApiError:
            return False

    async def fetch_events(
        self, account_id: str, since: datetime | None = None
    ) -> list[dict]:
        """Fetch messages from a Slack channel.

        account_id here is the Slack channel ID (e.g., "C123456").
        Fetches up to 100 messages, skipping bot messages since
        automated notifications aren't human communication and
        would skew the sentiment signal.

        Each message becomes an event with:
          - text: first 1000 characters (enough for keyword sentiment)
          - user: Slack user ID
          - reactions: list of reaction names (e.g., ["thumbsup", "disappointed"])
                       for sentiment classification in the signal node
          - reply_count: number of threaded replies (indicates engagement)
        """
        events: list[dict] = []
        channel_id = account_id

        # Default to last 7 days if no "since" provided
        oldest = since.timestamp() if since else (datetime.now(datetime.timezone.utc) - timedelta(days=7)).timestamp()

        try:
            result = self.client.conversations_history(
                channel=channel_id,
                oldest=str(oldest),
                limit=100,
            )

            for msg in result.get("messages", []):
                # Skip bot messages — automated notifications (CI/CD,
                # app mentions, etc.) aren't human communication
                if msg.get("subtype") == "bot_message":
                    continue

                # Slack timestamps are strings like "1691678400.123456"
                # Convert to float (Unix timestamp) then to datetime
                ts_str = msg.get("ts", "0")
                msg_timestamp = datetime.fromtimestamp(float(ts_str))

                # Extract reaction names for sentiment classification.
                # Slack returns reactions as: [{"name": "thumbsup", "count": 3, "users": [...]}, ...]
                # We only need the names — the signal node will classify them as
                # positive (👍, 🎉, ✅, +1), negative (😞, 🚨, 👎, -1), or neutral.
                reaction_names: list[str] = []
                for r in msg.get("reactions", []):
                    reaction_names.append(r.get("name", ""))

                events.append({
                    "external_id": ts_str,
                    "event_type": "message",
                    "timestamp": msg_timestamp,
                    "payload": {
                        "text": msg.get("text", "")[:1000],
                        "user": msg.get("user", "unknown"),
                        "reactions": reaction_names,
                        "reply_count": msg.get("reply_count", 0),
                    },
                })

        except SlackApiError:
            pass

        return events

    async def fetch_channel_list(self) -> list[dict]:
        """Get list of channels the bot has access to.

        Useful for account discovery — each shared channel with a
        customer becomes an "account" in our system.

        Returns:
            List of dicts with "id" and "name" keys.
        """
        channels: list[dict] = []
        try:
            result = self.client.conversations_list(
                types="public_channel,private_channel"
            )
            for ch in result.get("channels", []):
                channels.append({
                    "id": ch["id"],
                    "name": ch["name"],
                })
        except SlackApiError:
            pass
        return channels
import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# ── Enums ──────────────────────────────────────────────

class EventSource(str, enum.Enum):
    STRIPE = "stripe"
    POSTHOG = "posthog"
    HUBSPOT = "hubspot"
    SLACK = "slack"
    INTERCOM = "intercom"
    ZENDESK = "zendesk"


class ActionType(str, enum.Enum):
    CHURN_RISK_ALERT = "churn_risk_alert"
    EXPANSION_NUDGE = "expansion_nudge"


class RecommendationStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ACTION_TAKEN = "action_taken"
    OUTCOME_OBSERVED = "outcome_observed"


# ── Tables ─────────────────────────────────────────────

class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    google_id: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    accounts: Mapped[list["Account"]] = relationship(back_populates="tenant")


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(255))
    external_ids: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    tenant: Mapped["Tenant | None"] = relationship(back_populates="accounts")
    events: Mapped[list["Event"]] = relationship(back_populates="account")
    recommendations: Mapped[list["Recommendation"]] = relationship(back_populates="account")


class Event(Base):
    __tablename__ = "events"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    account_id: Mapped[str] = mapped_column(
        String(255), ForeignKey("accounts.id"), index=True
    )
    source: Mapped[EventSource] = mapped_column(SAEnum(EventSource))
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    external_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, index=True)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    ingested_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    account: Mapped["Account"] = relationship(back_populates="events")


class Profile(Base):
    __tablename__ = "profiles"

    account_id: Mapped[str] = mapped_column(
        String(255), ForeignKey("accounts.id"), primary_key=True
    )
    profile_data: Mapped[dict] = mapped_column(JSONB, default=dict)
    last_updated: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SignalRule(Base):
    __tablename__ = "signal_rules"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id")
    )
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    condition_json: Mapped[dict] = mapped_column(JSONB)
    action_type: Mapped[ActionType] = mapped_column(SAEnum(ActionType))
    priority: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    cooldown_days: Mapped[int] = mapped_column(Integer, default=14)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Recommendation(Base):
    __tablename__ = "recommendations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    account_id: Mapped[str] = mapped_column(
        String(255), ForeignKey("accounts.id"), index=True
    )
    action_type: Mapped[ActionType] = mapped_column(SAEnum(ActionType))
    reasoning_summary: Mapped[str] = mapped_column(Text)
    evidence_event_ids: Mapped[list] = mapped_column(JSONB, default=list)
    signals_snapshot: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[RecommendationStatus] = mapped_column(
        SAEnum(RecommendationStatus), default=RecommendationStatus.PENDING
    )
    approved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    outcome_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome_observed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    account: Mapped["Account"] = relationship(back_populates="recommendations")

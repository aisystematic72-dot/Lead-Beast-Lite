"""All tables (doc 2, section 4). Evidence and do_not_contact are append only."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from leadbeast.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


TS = DateTime(timezone=True)


class User(Base):
    __tablename__ = "user"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))  # owner | caller
    password_hash: Mapped[str] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class Campaign(Base):
    __tablename__ = "campaign"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    industry: Mapped[str] = mapped_column(String(100))
    area: Mapped[str] = mapped_column(String(255))
    cap: Mapped[int] = mapped_column(Integer)
    services: Mapped[list[str]] = mapped_column(JSONB, default=list)
    target_by: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class Run(Base):
    __tablename__ = "run"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaign.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued running done failed
    step: Mapped[int] = mapped_column(Integer, default=0)  # 0..6
    notes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # warnings per step
    paid_approved: Mapped[list[str]] = mapped_column(JSONB, default=list)
    approved_cost: Mapped[float] = mapped_column(Float, default=0.0)
    ranked_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)


class RunSourceStats(Base):
    __tablename__ = "run_source_stats"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("run.id"), index=True)
    source_id: Mapped[str] = mapped_column(String(80))
    requested: Mapped[int] = mapped_column(Integer, default=0)
    returned: Mapped[int] = mapped_column(Integer, default=0)
    new_records: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    with_email: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    skipped_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    cost: Mapped[float] = mapped_column(Float, default=0.0)
    at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class SourceRegistry(Base):
    __tablename__ = "source_registry"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    note: Mapped[str] = mapped_column(Text, default="")
    layer: Mapped[str] = mapped_column(String(20))  # unpaid paid blocked
    method: Mapped[str] = mapped_column(String(20))  # direct crawl scrape hand ai_bot
    industry_scope: Mapped[str] = mapped_column(String(100), default="all")
    terms_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_on: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cost_per_request: Mapped[float] = mapped_column(Float, default=0.0)
    starts_on: Mapped[bool] = mapped_column(Boolean, default=False)


class SourceSetting(Base):
    __tablename__ = "source_setting"
    source_id: Mapped[str] = mapped_column(ForeignKey("source_registry.id"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    added: Mapped[bool] = mapped_column(Boolean, default=False)  # paid only
    key_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)  # NAME of the secret only
    updated_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class Business(Base):
    __tablename__ = "business"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    name_key: Mapped[str] = mapped_column(String(255), index=True)
    industry: Mapped[str] = mapped_column(String(100))
    city: Mapped[str] = mapped_column(String(120), default="")
    city_key: Mapped[str] = mapped_column(String(120), default="")
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    website: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain: Mapped[str | None] = mapped_column(String(255), index=True, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    phone_key: Mapped[str | None] = mapped_column(String(20), index=True, nullable=True)
    closed_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class BusinessSource(Base):
    """Every source a business came from is kept after a merge."""

    __tablename__ = "business_source"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("business.id"), index=True)
    source_id: Mapped[str] = mapped_column(String(80))
    external_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("run.id"), nullable=True)
    seen_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    __table_args__ = (UniqueConstraint("business_id", "source_id", "external_ref", name="uq_business_source"),)


class CampaignBusiness(Base):
    __tablename__ = "campaign_business"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaign.id"), index=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("business.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("run.id"), nullable=True)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    __table_args__ = (UniqueConstraint("campaign_id", "business_id", name="uq_campaign_business"),)


class Contact(Base):
    __tablename__ = "contact"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("business.id"), index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str | None] = mapped_column(String(120), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_evidence_id: Mapped[int | None] = mapped_column(ForeignKey("evidence.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class Evidence(Base):
    """Append only. The app role cannot UPDATE or DELETE (migration 0003)."""

    __tablename__ = "evidence"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("business.id"), index=True)
    signal: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(30))
    value: Mapped[Any] = mapped_column(JSONB, nullable=True)
    source_id: Mapped[str] = mapped_column(String(80))
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("run.id"), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    __table_args__ = (Index("ix_evidence_business_signal", "business_id", "signal"),)


class Business360Snapshot(Base):
    __tablename__ = "business360"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("business.id"), index=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaign.id"), index=True)
    lights: Mapped[dict[str, Any]] = mapped_column(JSONB)
    opportunity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    priority: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[str | None] = mapped_column(String(10), nullable=True)
    known_count: Mapped[int] = mapped_column(Integer)
    model_version: Mapped[str] = mapped_column(String(60))
    computed_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class CallActivity(Base):
    __tablename__ = "call_activity"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("business.id"), index=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaign.id"), nullable=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"), nullable=True)
    outcome: Mapped[str] = mapped_column(String(30))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class DoNotContact(Base):
    """Never deleted by the tool. The app role has no UPDATE/DELETE on it."""

    __tablename__ = "do_not_contact"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int | None] = mapped_column(ForeignKey("business.id"), nullable=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)  # normalised
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)  # lower case
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    reason: Mapped[str] = mapped_column(Text)
    added_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"), nullable=True)
    added_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class EmailDraft(Base):
    __tablename__ = "email_draft"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("business.id"), index=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaign.id"), nullable=True)
    to_email: Mapped[str] = mapped_column(String(255))
    contact_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending approved rejected
    created_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)


class Handoff(Base):
    __tablename__ = "handoff"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("email_draft.id"), unique=True)  # approve-once
    format: Mapped[str] = mapped_column(String(10), default="csv")
    file_ref: Mapped[str] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)  # the CSV itself (migration 0005)
    created_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class SuggestionLog(Base):
    __tablename__ = "suggestion_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("business.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # standard | ai
    prompt_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    checker_result: Mapped[str | None] = mapped_column(Text, nullable=True)
    text: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class HandEntry(Base):
    """Businesses typed in or uploaded by a person (method: hand)."""

    __tablename__ = "hand_entry"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    industry: Mapped[str] = mapped_column(String(100))
    city: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    website: Mapped[str | None] = mapped_column(Text, nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_role: Mapped[str | None] = mapped_column(String(120), nullable=True)
    added_by: Mapped[int | None] = mapped_column(ForeignKey("user.id"), nullable=True)
    added_at: Mapped[datetime] = mapped_column(TS, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor: Mapped[str] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(80))
    entity: Mapped[str] = mapped_column(String(120))
    before: Mapped[Any] = mapped_column(JSONB, nullable=True)
    after: Mapped[Any] = mapped_column(JSONB, nullable=True)
    at: Mapped[datetime] = mapped_column(TS, default=utcnow)

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, JSON, String, Text, Float, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Person(Base):
    """A team member. Each person has an agent and appears in the knowledge graph."""
    __tablename__ = "people"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    team: Mapped[str | None] = mapped_column(String(255), nullable=True)
    expertise_tags: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # ["auth", "redis", "frontend"]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    commits = relationship("CommitEntry", back_populates="author")
    knowledge_entries = relationship("KnowledgeEntry", back_populates="person")


class CommitEntry(Base):
    """A commit from git history, enriched with analysis."""
    __tablename__ = "commits"
    __table_args__ = (
        UniqueConstraint("repo_path", "commit_hash", name="uq_commits_repo_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    repo_path: Mapped[str] = mapped_column(Text, index=True)
    commit_hash: Mapped[str] = mapped_column(String(40), index=True)
    person_id: Mapped[str | None] = mapped_column(ForeignKey("people.id"), nullable=True, index=True)
    author_name: Mapped[str] = mapped_column(String(255))
    author_email: Mapped[str] = mapped_column(String(255))
    message: Mapped[str] = mapped_column(Text)
    files_changed: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # ["path1", "path2"]
    insertions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)
    commit_type: Mapped[str | None] = mapped_column(String(50), nullable=True)  # feat, fix, refactor, etc.
    scope: Mapped[str | None] = mapped_column(String(255), nullable=True)  # module/subsystem affected
    timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    embedding: Mapped[bytes | None] = mapped_column(nullable=True)  # Vector embedding of message

    author = relationship("Person", back_populates="commits")


class KnowledgeEntry(Base):
    """A piece of extracted knowledge — a problem-solution pair, decision, or pattern."""
    __tablename__ = "knowledge"

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[str | None] = mapped_column(ForeignKey("people.id"), nullable=True, index=True)
    repo_path: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    entry_type: Mapped[str] = mapped_column(String(50), index=True)  # "problem_solution", "decision", "pattern", "expertise"
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    context: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # files, commits, tags
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    embedding: Mapped[bytes | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    person = relationship("Person", back_populates="knowledge_entries")


class AgentMessage(Base):
    """A message between agents in the mesh network."""
    __tablename__ = "agent_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    from_agent: Mapped[str] = mapped_column(String(255), index=True)
    to_agent: Mapped[str] = mapped_column(String(255), index=True)
    intent: Mapped[str] = mapped_column(String(50))  # "notification", "query", "response", "broadcast"
    content: Mapped[str] = mapped_column(Text)
    context: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    urgency: Mapped[str] = mapped_column(String(20), default="normal")  # "low", "normal", "high", "critical"
    status: Mapped[str] = mapped_column(String(20), default="pending")  # "pending", "delivered", "acknowledged"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    """Append-only audit trail for enterprise operations."""
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(255), index=True)
    action: Mapped[str] = mapped_column(String(100), index=True)
    resource_type: Mapped[str] = mapped_column(String(100), index=True)
    resource_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

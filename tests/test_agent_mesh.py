"""Tests for Agent Mesh."""

import os
import subprocess
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Use temp database for tests
os.environ["DATABASE_URL"] = "sqlite:///./test_agent_mesh.db"

from agent_mesh.db import init_db, get_session
from agent_mesh.models import AuditLog, Base, Person, CommitEntry, KnowledgeEntry
from agent_mesh.git_analyzer import GitAnalyzer, parse_commit_message, classify_commit, extract_problem_solution
from agent_mesh.knowledge import EmbeddingEngine
from agent_mesh.knowledge.graph import KnowledgeGraph
from agent_mesh.communication import AgentProtocol


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _init_git_repo(repo_path: Path) -> None:
    """Create a git repo with some commits for testing."""
    subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "alice@example.com"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Alice"], cwd=repo_path, check=True, capture_output=True)

    # Commit 1: feature
    (repo_path / "app.py").write_text("def hello():\n    return 'world'\n")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "feat: add hello function"], cwd=repo_path, check=True, capture_output=True)

    # Commit 2: bug fix
    (repo_path / "app.py").write_text("def hello():\n    return 'world'\n\ndef greet(name):\n    if name is None:\n        return ''\n    return f'Hello {name}'\n")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "fix: handle None in greet function\n\nFixes #42. The greet function crashed when name was None."], cwd=repo_path, check=True, capture_output=True)

    # Commit 3: by different author
    subprocess.run(["git", "config", "user.email", "bob@example.com"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Bob"], cwd=repo_path, check=True, capture_output=True)
    (repo_path / "tests.py").write_text("from app import greet\n\ndef test_greet_none():\n    assert greet(None) == ''\n")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "test: add tests for None handling"], cwd=repo_path, check=True, capture_output=True)


@pytest.fixture(autouse=True)
def reset_db():
    import agent_mesh.db as db_module
    from agent_mesh.config import get_settings
    # Reset cached engine/session so each test uses the test database
    db_module._engine = None
    db_module._SessionLocal = None
    get_settings.cache_clear()

    from agent_mesh.db import get_engine, init_db
    engine = get_engine()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)
    get_settings.cache_clear()


@pytest.fixture
def test_repo(tmp_path):
    repo_path = tmp_path / "test_repo"
    repo_path.mkdir()
    _init_git_repo(repo_path)
    return repo_path


# ---------------------------------------------------------------------------
# Commit message parsing
# ---------------------------------------------------------------------------

def test_parse_conventional_commit():
    type_, scope, desc, refs = parse_commit_message("feat(auth): add JWT support")
    assert type_ == "feat"
    assert scope == "auth"
    assert desc == "add JWT support"
    assert refs == []


def test_parse_commit_with_issue_ref():
    type_, scope, desc, refs = parse_commit_message("fix: handle None crash\n\nFixes #42")
    assert type_ == "fix"
    assert "42" in refs


def test_parse_non_conventional_commit():
    type_, scope, desc, refs = parse_commit_message("update readme")
    assert type_ is None
    assert scope is None
    assert desc == "update readme"


def test_classify_fix_commit():
    assert classify_commit("fix", "fix crash on None") == "problem_fix"


def test_classify_feat_commit():
    assert classify_commit("feat", "add new feature") == "feature"


# ---------------------------------------------------------------------------
# Git analyzer
# ---------------------------------------------------------------------------

def test_git_analyzer_scans_commits(test_repo):
    analyzer = GitAnalyzer(str(test_repo))
    stats = analyzer.scan()

    assert stats["commits_processed"] == 3
    assert stats["commits_skipped"] == 0
    assert stats["people_created"] >= 1
    assert stats["problem_solution_pairs"] >= 1


def test_git_analyzer_skips_existing_commits(test_repo):
    analyzer = GitAnalyzer(str(test_repo))
    first = analyzer.scan()
    second = analyzer.scan()

    assert first["commits_processed"] == 3
    assert second["commits_processed"] == 0
    assert second["commits_skipped"] == 3

    db = get_session()
    try:
        assert db.query(CommitEntry).count() == 3
    finally:
        db.close()


def test_git_analyzer_creates_people(test_repo):
    analyzer = GitAnalyzer(str(test_repo))
    analyzer.scan()

    db = get_session()
    try:
        people = db.query(Person).all()
        emails = {p.email for p in people}
        assert "alice@example.com" in emails
        assert "bob@example.com" in emails
    finally:
        db.close()


def test_git_analyzer_extracts_problem_solutions(test_repo):
    analyzer = GitAnalyzer(str(test_repo))
    stats = analyzer.scan()

    assert stats["problem_solution_pairs"] >= 1

    db = get_session()
    try:
        entries = db.query(KnowledgeEntry).filter(KnowledgeEntry.entry_type == "problem_solution").all()
        assert len(entries) >= 1
        assert "None" in entries[0].description or "none" in entries[0].description.lower()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Embedding engine
# ---------------------------------------------------------------------------

def test_tfidf_embedding_produces_vector():
    engine = EmbeddingEngine(mode="tfidf")
    vec = engine.embed("rate limiting with redis")
    assert vec.shape == (384,)
    assert abs(sum(vec ** 2) - 1.0) < 0.01  # Should be normalized


def test_tfidf_similarity():
    engine = EmbeddingEngine(mode="tfidf")
    vec1 = engine.embed("rate limiting with redis")
    vec2 = engine.embed("redis rate limiter implementation")
    vec3 = engine.embed("user authentication with JWT")

    sim_related = engine.cosine_similarity(vec1, vec2)
    sim_unrelated = engine.cosine_similarity(vec1, vec3)

    assert sim_related > sim_unrelated


def test_embedding_serialize_deserialize():
    engine = EmbeddingEngine(mode="tfidf")
    vec = engine.embed("test text")
    serialized = engine.serialize(vec)
    deserialized = engine.deserialize(serialized)
    assert all(abs(a - b) < 1e-6 for a, b in zip(vec, deserialized))


# ---------------------------------------------------------------------------
# Knowledge graph search
# ---------------------------------------------------------------------------

def test_knowledge_graph_search(test_repo):
    # First, scan the repo to populate the graph
    analyzer = GitAnalyzer(str(test_repo))
    analyzer.scan()

    # Now search
    kg = KnowledgeGraph()
    results = kg.search("None crash error fix")

    assert len(results) >= 1
    # The fix commit should be relevant
    assert any("None" in r.description or "none" in r.title.lower() for r in results)


def test_knowledge_graph_find_experts(test_repo):
    analyzer = GitAnalyzer(str(test_repo))
    analyzer.scan()

    kg = KnowledgeGraph()
    experts = kg.find_experts("None handling bug fix")

    # Should find at least one expert
    assert len(experts) >= 1


def test_knowledge_graph_analyze_impact_finds_file_owner(test_repo):
    analyzer = GitAnalyzer(str(test_repo))
    analyzer.scan()

    kg = KnowledgeGraph()
    impacted = kg.analyze_impact(["app.py"], repo_path=str(test_repo))

    assert len(impacted) >= 1
    assert impacted[0].email == "alice@example.com"
    assert impacted[0].score > 0
    assert any("app.py" in reason for reason in impacted[0].reasons)


def test_knowledge_graph_stats(test_repo):
    analyzer = GitAnalyzer(str(test_repo))
    analyzer.scan()

    kg = KnowledgeGraph()
    data = kg.stats()

    assert data["people"] >= 2
    assert data["commits"] == 3
    assert data["knowledge_entries"] >= 1


# ---------------------------------------------------------------------------
# Agent communication
# ---------------------------------------------------------------------------

def test_agent_send_and_receive():
    alice = AgentProtocol("alice@example.com")
    bob = AgentProtocol("bob@example.com")

    # Alice sends a message to Bob
    msg_id = alice.send("bob@example.com", "notification", "I'm changing the API")
    assert msg_id > 0

    # Bob checks his inbox
    messages = bob.get_pending()
    assert len(messages) == 1
    assert messages[0]["from"] == "alice@example.com"
    assert messages[0]["content"] == "I'm changing the API"

    db = get_session()
    try:
        actions = {row.action for row in db.query(AuditLog).all()}
        assert "message.sent" in actions
        assert "message.delivered" in actions
    finally:
        db.close()


def test_agent_broadcast():
    alice = AgentProtocol("alice@example.com")

    # First create some people so there are agents to broadcast to
    db = get_session()
    db.add(Person(name="Bob", email="bob@example.com"))
    db.add(Person(name="Carol", email="carol@example.com"))
    db.commit()
    db.close()

    message_ids = alice.broadcast("announcement", "New coding standards")
    assert len(message_ids) == 2  # Bob and Carol
    assert all(mid > 0 for mid in message_ids)


def test_agent_acknowledge():
    alice = AgentProtocol("alice@example.com")
    bob = AgentProtocol("bob@example.com")

    msg_id = alice.send("bob@example.com", "query", "What's the API format?")
    bob_messages = bob.get_pending()
    assert len(bob_messages) == 1

    # Acknowledge
    success = bob.acknowledge(bob_messages[0]["id"])
    assert success is True

    # Should be gone from pending
    assert len(bob.get_pending()) == 0

    db = get_session()
    try:
        assert db.query(AuditLog).filter(AuditLog.action == "message.acknowledged").count() == 1
    finally:
        db.close()


def test_agent_share_knowledge():
    alice = AgentProtocol("alice@example.com")

    msg_id = alice.share_knowledge(
        to_agent="bob@example.com",
        entry_type="decision",
        title="Use Redis for caching",
        description="Decided to use Redis instead of Memcached for session caching",
    )
    assert msg_id > 0

    # Check knowledge was created
    db = get_session()
    try:
        entries = db.query(KnowledgeEntry).filter(KnowledgeEntry.entry_type == "decision").all()
        assert len(entries) >= 1
        assert "Redis" in entries[0].title
    finally:
        db.close()


def test_agent_notify_change():
    alice = AgentProtocol("alice@example.com")

    message_ids = alice.notify_change(
        file_path="api/users.py",
        change_description="Modified user API response format",
        affected_agents=["bob@example.com", "carol@example.com"],
    )
    assert len(message_ids) == 2


# ---------------------------------------------------------------------------
# API / enterprise service behavior
# ---------------------------------------------------------------------------

def test_api_requires_token_and_agent_identity(monkeypatch):
    from agent_mesh.config import get_settings
    from agent_mesh.api import app

    monkeypatch.setenv("MESH_API_TOKEN", "secret-token")
    get_settings.cache_clear()

    client = TestClient(app)
    payload = {"to_agent": "bob@example.com", "intent": "notification", "content": "hello"}

    missing = client.post("/messages/send?agent_name=alice@example.com", json=payload)
    assert missing.status_code == 401

    mismatch = client.post(
        "/messages/send?agent_name=alice@example.com",
        headers={"Authorization": "Bearer secret-token", "X-Agent-Name": "mallory@example.com"},
        json=payload,
    )
    assert mismatch.status_code == 403

    ok = client.post(
        "/messages/send?agent_name=alice@example.com",
        headers={"Authorization": "Bearer secret-token", "X-Agent-Name": "alice@example.com"},
        json=payload,
    )
    assert ok.status_code == 200
    assert ok.json()["message_id"] > 0


def test_github_pr_webhook_returns_impact_comment(test_repo):
    from agent_mesh.api import app

    analyzer = GitAnalyzer(str(test_repo))
    analyzer.scan()

    client = TestClient(app)
    payload = {
        "action": "opened",
        "pull_request": {
            "title": "Change app API",
            "body": "Updates greet behavior",
            "changed_files": ["app.py"],
            "comments_url": "",
        },
    }
    response = client.post(
        "/webhooks/github",
        headers={"X-GitHub-Event": "pull_request"},
        json=payload,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["files"] == ["app.py"]
    assert "Agent Mesh Impact Analysis" in data["comment"]
    assert any(agent["email"] == "alice@example.com" for agent in data["impacted_agents"])

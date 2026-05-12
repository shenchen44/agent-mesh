"""Knowledge graph — semantic search over organizational knowledge."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from agent_mesh.db import get_session, init_db
from agent_mesh.knowledge import EmbeddingEngine
from agent_mesh.models import CommitEntry, KnowledgeEntry, Person


@dataclass
class SearchResult:
    entry_type: str
    title: str
    description: str
    person_name: str | None
    person_email: str | None
    context: dict | None
    score: float
    commit_hash: str | None = None


@dataclass
class ImpactedAgent:
    name: str
    email: str
    score: float
    reasons: list[str]
    recent_commits: list[str]
    expertise: dict | None = None


def _resolve_repo_path(repo_path: str | None) -> str | None:
    """Normalize repo path to absolute string, or None for 'all'."""
    if repo_path is None:
        return None
    return str(Path(repo_path).resolve())


def _normalize_file_path(file_path: str) -> str:
    """Normalize file paths stored by git to a comparable POSIX form."""
    return str(Path(file_path).as_posix()).strip("/")


def _same_module(left: str, right: str) -> bool:
    left_parts = Path(left).parts
    right_parts = Path(right).parts
    return bool(left_parts and right_parts and left_parts[0] == right_parts[0])


class KnowledgeGraph:
    """Semantic search over the organizational knowledge base.

    Supports:
    - Searching for who solved a similar problem
    - Finding experts on a topic
    - Discovering related commits and decisions
    - Filtering by repository
    """

    def __init__(self, openai_api_key: str = "", base_url: str | None = None, embedding_model: str = "text-embedding-3-small", embedding_api_key: str = "", embedding_base_url: str | None = None):
        init_db()
        self.embedding_engine = EmbeddingEngine(
            openai_api_key=openai_api_key, base_url=base_url,
            embedding_model=embedding_model,
            embedding_api_key=embedding_api_key, embedding_base_url=embedding_base_url,
        )

    def search(self, query: str, limit: int = 5, entry_type: str | None = None, repo_path: str | None = None) -> list[SearchResult]:
        """Semantic search across knowledge entries and commits.

        Args:
            query: Search query text
            limit: Max results to return
            entry_type: Filter by entry type (problem_solution, feature, etc.)
            repo_path: Filter by repo path. None = current scope, "all" = everything.
        """
        repo = _resolve_repo_path(repo_path)
        db = get_session()
        try:
            query_embedding = self.embedding_engine.embed(query)
            results: list[SearchResult] = []

            # Search knowledge entries
            knowledge_query = db.query(KnowledgeEntry)
            if entry_type:
                knowledge_query = knowledge_query.filter(KnowledgeEntry.entry_type == entry_type)
            if repo:
                knowledge_query = knowledge_query.filter(KnowledgeEntry.repo_path == repo)

            for entry in knowledge_query.all():
                if entry.embedding is None:
                    text = f"{entry.title} {entry.description}"
                    entry.embedding = self.embedding_engine.serialize(self.embedding_engine.embed(text))
                    db.add(entry)

                entry_embedding = self.embedding_engine.deserialize(entry.embedding)
                score = self.embedding_engine.cosine_similarity(query_embedding, entry_embedding)

                person = db.query(Person).filter(Person.id == entry.person_id).first() if entry.person_id else None

                results.append(SearchResult(
                    entry_type=entry.entry_type,
                    title=entry.title,
                    description=entry.description[:300],
                    person_name=person.name if person else None,
                    person_email=person.email if person else None,
                    context=entry.context,
                    score=score,
                    commit_hash=entry.context.get("commit_hash") if entry.context else None,
                ))

            # Also search commit messages
            commit_query = db.query(CommitEntry)
            if repo:
                commit_query = commit_query.filter(CommitEntry.repo_path == repo)

            for commit in commit_query.limit(1000).all():
                if commit.embedding is None:
                    commit.embedding = self.embedding_engine.serialize(self.embedding_engine.embed(commit.message))
                    db.add(commit)

                commit_embedding = self.embedding_engine.deserialize(commit.embedding)
                score = self.embedding_engine.cosine_similarity(query_embedding, commit_embedding)

                if score > 0.3:
                    results.append(SearchResult(
                        entry_type="commit",
                        title=commit.message.split("\n")[0][:200],
                        description=commit.message[:300],
                        person_name=commit.author_name,
                        person_email=commit.author_email,
                        context={"files": (commit.files_changed or [])[:5], "scope": commit.scope},
                        score=score,
                        commit_hash=commit.commit_hash,
                    ))

            db.commit()

            results.sort(key=lambda r: r.score, reverse=True)
            return results[:limit]

        finally:
            db.close()

    def find_experts(self, topic: str, limit: int = 3, repo_path: str | None = None) -> list[dict]:
        """Find people who are most knowledgeable about a topic."""
        repo = _resolve_repo_path(repo_path)
        db = get_session()
        try:
            topic_embedding = self.embedding_engine.embed(topic)
            person_scores: dict[str, float] = {}
            person_info: dict[str, dict] = {}

            # Score people based on their knowledge entries
            entry_query = db.query(KnowledgeEntry)
            if repo:
                entry_query = entry_query.filter(KnowledgeEntry.repo_path == repo)

            for entry in entry_query.all():
                if not entry.person_id:
                    continue
                if entry.embedding is None:
                    text = f"{entry.title} {entry.description}"
                    entry.embedding = self.embedding_engine.serialize(self.embedding_engine.embed(text))
                    db.add(entry)
                entry_embedding = self.embedding_engine.deserialize(entry.embedding)
                score = self.embedding_engine.cosine_similarity(topic_embedding, entry_embedding)
                if score > 0.1:
                    person_scores[entry.person_id] = person_scores.get(entry.person_id, 0) + score

            # Score people based on their commits
            commit_query = db.query(CommitEntry)
            if repo:
                commit_query = commit_query.filter(CommitEntry.repo_path == repo)

            for commit in commit_query.all():
                if not commit.person_id:
                    continue
                if commit.embedding is None:
                    commit.embedding = self.embedding_engine.serialize(self.embedding_engine.embed(commit.message))
                    db.add(commit)
                commit_embedding = self.embedding_engine.deserialize(commit.embedding)
                score = self.embedding_engine.cosine_similarity(topic_embedding, commit_embedding)
                if score > 0.1:
                    person_scores[commit.person_id] = person_scores.get(commit.person_id, 0) + score * 0.5

            db.commit()

            for person_id, total_score in sorted(person_scores.items(), key=lambda x: x[1], reverse=True)[:limit]:
                person = db.query(Person).filter(Person.id == person_id).first()
                if person:
                    person_info[person_id] = {
                        "name": person.name,
                        "email": person.email,
                        "team": person.team,
                        "expertise": person.expertise_tags,
                        "relevance_score": round(total_score, 3),
                    }

            return list(person_info.values())

        finally:
            db.close()

    def get_person_timeline(self, email: str, limit: int = 20, repo_path: str | None = None) -> list[dict]:
        """Get a person's recent activity timeline."""
        repo = _resolve_repo_path(repo_path)
        db = get_session()
        try:
            person = db.query(Person).filter(Person.email == email).first()
            if not person:
                return []

            commit_query = (
                db.query(CommitEntry)
                .filter(CommitEntry.person_id == person.id)
            )
            if repo:
                commit_query = commit_query.filter(CommitEntry.repo_path == repo)

            commits = (
                commit_query
                .order_by(CommitEntry.timestamp.desc())
                .limit(limit)
                .all()
            )

            knowledge_query = (
                db.query(KnowledgeEntry)
                .filter(KnowledgeEntry.person_id == person.id)
            )
            if repo:
                knowledge_query = knowledge_query.filter(KnowledgeEntry.repo_path == repo)

            knowledge = (
                knowledge_query
                .order_by(KnowledgeEntry.created_at.desc())
                .limit(limit)
                .all()
            )

            timeline = []
            for commit in commits:
                timeline.append({
                    "type": "commit",
                    "date": commit.timestamp.isoformat() if commit.timestamp else None,
                    "title": commit.message.split("\n")[0][:200],
                    "files": (commit.files_changed or [])[:5],
                    "commit_hash": commit.commit_hash,
                })

            for entry in knowledge:
                timeline.append({
                    "type": entry.entry_type,
                    "date": entry.created_at.isoformat(),
                    "title": entry.title,
                    "description": entry.description[:200],
                })

            timeline.sort(key=lambda x: x.get("date", ""), reverse=True)
            return timeline[:limit]

        finally:
            db.close()

    def analyze_impact(
        self,
        files: list[str],
        description: str | None = None,
        limit: int = 5,
        repo_path: str | None = None,
    ) -> list[ImpactedAgent]:
        """Find agents likely to be affected by a set of changed files.

        The score is intentionally explainable: exact file history matters most,
        same-module work contributes weaker evidence, and semantic knowledge hits
        from the change description add supporting signal.
        """
        repo = _resolve_repo_path(repo_path)
        normalized_files = [_normalize_file_path(f) for f in files if f.strip()]
        if not normalized_files:
            return []

        db = get_session()
        try:
            scores: dict[str, float] = {}
            reasons: dict[str, list[str]] = {}
            recent_commits: dict[str, list[str]] = {}
            people: dict[str, Person] = {}

            commit_query = db.query(CommitEntry)
            if repo:
                commit_query = commit_query.filter(CommitEntry.repo_path == repo)

            commits = (
                commit_query
                .order_by(CommitEntry.timestamp.desc())
                .limit(5000)
                .all()
            )

            for commit in commits:
                if not commit.person_id:
                    continue

                changed_files = [_normalize_file_path(f) for f in (commit.files_changed or [])]
                if not changed_files:
                    continue

                match_score = 0.0
                matched_reason = None
                for target in normalized_files:
                    if target in changed_files:
                        match_score = max(match_score, 3.0)
                        matched_reason = f"changed {target} before"
                    elif any(_same_module(target, changed) for changed in changed_files):
                        match_score = max(match_score, 0.8)
                        matched_reason = f"worked in module {Path(target).parts[0]}"

                if match_score <= 0:
                    continue

                person = db.query(Person).filter(Person.id == commit.person_id).first()
                if not person:
                    continue

                scores[person.id] = scores.get(person.id, 0.0) + match_score
                people[person.id] = person
                if matched_reason and matched_reason not in reasons.setdefault(person.id, []):
                    reasons[person.id].append(matched_reason)
                commits_for_person = recent_commits.setdefault(person.id, [])
                if len(commits_for_person) < 3:
                    commits_for_person.append(commit.message.split("\n")[0][:120])

            entry_query = db.query(KnowledgeEntry)
            if repo:
                entry_query = entry_query.filter(KnowledgeEntry.repo_path == repo)

            for entry in entry_query.limit(5000).all():
                if not entry.person_id or not entry.context:
                    continue
                context_files = [_normalize_file_path(f) for f in entry.context.get("files", [])]
                if not context_files:
                    continue

                if any(target in context_files for target in normalized_files):
                    score = 1.5
                elif any(_same_module(target, context_file) for target in normalized_files for context_file in context_files):
                    score = 0.5
                else:
                    continue

                person = db.query(Person).filter(Person.id == entry.person_id).first()
                if not person:
                    continue
                scores[person.id] = scores.get(person.id, 0.0) + score
                people[person.id] = person
                reason = f"owns related knowledge: {entry.title[:80]}"
                if reason not in reasons.setdefault(person.id, []):
                    reasons[person.id].append(reason)

            if description:
                topic_embedding = self.embedding_engine.embed(description)
                knowledge_query = db.query(KnowledgeEntry)
                if repo:
                    knowledge_query = knowledge_query.filter(KnowledgeEntry.repo_path == repo)
                for entry in knowledge_query.limit(2000).all():
                    if not entry.person_id:
                        continue
                    if entry.embedding is None:
                        text = f"{entry.title} {entry.description}"
                        entry.embedding = self.embedding_engine.serialize(self.embedding_engine.embed(text))
                        db.add(entry)
                    score = self.embedding_engine.cosine_similarity(
                        topic_embedding,
                        self.embedding_engine.deserialize(entry.embedding),
                    )
                    if score < 0.35:
                        continue
                    person = db.query(Person).filter(Person.id == entry.person_id).first()
                    if not person:
                        continue
                    scores[person.id] = scores.get(person.id, 0.0) + score
                    people[person.id] = person
                    reason = f"semantically related to: {entry.title[:80]}"
                    if reason not in reasons.setdefault(person.id, []):
                        reasons[person.id].append(reason)

            db.commit()

            impacted = []
            for person_id, score in sorted(scores.items(), key=lambda item: item[1], reverse=True)[:limit]:
                person = people[person_id]
                impacted.append(ImpactedAgent(
                    name=person.name,
                    email=person.email,
                    score=round(score, 3),
                    reasons=reasons.get(person_id, [])[:5],
                    recent_commits=recent_commits.get(person_id, [])[:3],
                    expertise=person.expertise_tags,
                ))
            return impacted

        finally:
            db.close()

    def stats(self, repo_path: str | None = None) -> dict:
        """Get knowledge graph statistics."""
        repo = _resolve_repo_path(repo_path)
        db = get_session()
        try:
            if repo:
                people_count = (
                    db.query(Person)
                    .join(CommitEntry, CommitEntry.person_id == Person.id)
                    .filter(CommitEntry.repo_path == repo)
                    .distinct()
                    .count()
                )
                return {
                    "people": people_count,
                    "commits": db.query(CommitEntry).filter(CommitEntry.repo_path == repo).count(),
                    "knowledge_entries": db.query(KnowledgeEntry).filter(KnowledgeEntry.repo_path == repo).count(),
                    "problem_solutions": db.query(KnowledgeEntry).filter(KnowledgeEntry.repo_path == repo, KnowledgeEntry.entry_type == "problem_solution").count(),
                }
            else:
                return {
                    "people": db.query(Person).count(),
                    "commits": db.query(CommitEntry).count(),
                    "knowledge_entries": db.query(KnowledgeEntry).count(),
                    "problem_solutions": db.query(KnowledgeEntry).filter(KnowledgeEntry.entry_type == "problem_solution").count(),
                }
        finally:
            db.close()

    def list_repos(self) -> list[dict]:
        """List all repos that have been scanned."""
        from sqlalchemy import func
        db = get_session()
        try:
            repos = (
                db.query(CommitEntry.repo_path, func.count(CommitEntry.id))
                .group_by(CommitEntry.repo_path)
                .all()
            )
            return [{"path": r[0], "commits": r[1]} for r in repos if r[0]]
        finally:
            db.close()

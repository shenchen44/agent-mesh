"""Git history analyzer — extracts knowledge from repository commit history."""

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import git

from agent_mesh.db import get_session, init_db
from agent_mesh.models import CommitEntry, KnowledgeEntry, Person


@dataclass
class CommitInfo:
    hash: str
    author_name: str
    author_email: str
    message: str
    files_changed: list[str]
    insertions: int
    deletions: int
    commit_type: str | None
    scope: str | None
    timestamp: datetime


# Conventional commit pattern: type(scope): description
CONVENTIONAL_COMMIT_RE = re.compile(
    r"^(?P<type>feat|fix|refactor|docs|test|chore|perf|style|ci|build|revert)"
    r"(?:\((?P<scope>[^)]+)\))?"
    r"!?:\s*(?P<description>.+)",
    re.IGNORECASE,
)

# Issue reference pattern: #123, fixes #123, closes #123
ISSUE_REF_RE = re.compile(r"(?:fix(?:es|ed)?|close[sd]?|resolve[sd]?)?\s*#(\d+)", re.IGNORECASE)

# Problem indicators in commit messages
PROBLEM_INDICATORS = [
    "bug", "error", "crash", "fail", "issue", "broken", "fix", "patch",
    "workaround", "hotfix", "regression", "race condition", "memory leak",
    "timeout", "null", "none", "undefined", "exception", "traceback",
]

SOLUTION_INDICATORS = [
    "add", "implement", "introduce", "create", "use", "switch", "migrate",
    "refactor", "optimize", "improve", "handle", "support", "enable",
]


def parse_commit_message(message: str) -> tuple[str | None, str | None, str, list[str]]:
    """Parse a commit message into (type, scope, description, issue_refs)."""
    first_line = message.split("\n")[0].strip()

    match = CONVENTIONAL_COMMIT_RE.match(first_line)
    if match:
        commit_type = match.group("type").lower()
        scope = match.group("scope")
        description = match.group("description").strip()
    else:
        commit_type = None
        scope = None
        description = first_line

    issue_refs = ISSUE_REF_RE.findall(message)
    return commit_type, scope, description, issue_refs


def classify_commit(commit_type: str | None, message: str) -> str:
    """Classify a commit as problem-solving, feature, maintenance, etc."""
    lower_msg = message.lower()

    if commit_type == "fix" or any(word in lower_msg for word in PROBLEM_INDICATORS):
        return "problem_fix"
    if commit_type in ("feat", "feature"):
        return "feature"
    if commit_type == "refactor":
        return "refactor"
    if commit_type == "docs":
        return "documentation"
    if commit_type == "test":
        return "testing"
    if commit_type == "perf":
        return "optimization"
    return "other"


def extract_problem_solution(commit: CommitInfo) -> tuple[str | None, str | None]:
    """Try to extract problem and solution descriptions from a commit."""
    lower_msg = commit.message.lower()
    first_line = commit.message.split("\n")[0]

    # Detect problem
    problem = None
    for indicator in PROBLEM_INDICATORS:
        if indicator in lower_msg:
            # Try to extract the problem description from the commit message
            lines = commit.message.split("\n")
            for line in lines:
                if any(ind in line.lower() for ind in PROBLEM_INDICATORS):
                    problem = line.strip()
                    break
            break

    # Detect solution
    solution = None
    if commit.commit_type in ("fix", "feat"):
        solution = first_line
    elif any(word in lower_msg for word in SOLUTION_INDICATORS):
        solution = first_line

    return problem, solution


class GitAnalyzer:
    """Analyzes git history and extracts knowledge entries."""

    def __init__(self, repo_path: str):
        self.repo_path = Path(repo_path).resolve()
        self.repo = git.Repo(self.repo_path)

    def scan(self, max_commits: int = 500, branch: str | None = None) -> dict:
        """Scan git history and build knowledge graph.

        Returns summary statistics.
        """
        init_db()
        db = get_session()

        try:
            # Ensure the repo path exists as a person (repo owner)
            stats = {
                "commits_processed": 0,
                "commits_skipped": 0,
                "people_created": 0,
                "knowledge_entries_created": 0,
                "problem_solution_pairs": 0,
            }

            # Track people we've seen
            people_cache: dict[str, Person] = {}
            people_created_emails: set[str] = set()

            # Get commits
            ref = branch or "HEAD"
            commits = list(self.repo.iter_commits(ref, max_count=max_commits))
            existing_hashes = {
                row[0]
                for row in db.query(CommitEntry.commit_hash)
                .filter(CommitEntry.repo_path == str(self.repo_path))
                .all()
            }

            for git_commit in commits:
                commit_info = self._extract_commit_info(git_commit)
                if commit_info.hash in existing_hashes:
                    stats["commits_skipped"] += 1
                    continue

                # Find or create person
                person, created = self._get_or_create_person(db, commit_info.author_name, commit_info.author_email, people_cache)
                if created and commit_info.author_email not in people_created_emails:
                    people_created_emails.add(commit_info.author_email)
                    stats["people_created"] += 1

                # Create commit entry
                commit_entry = CommitEntry(
                    repo_path=str(self.repo_path),
                    commit_hash=commit_info.hash,
                    person_id=person.id if person else None,
                    author_name=commit_info.author_name,
                    author_email=commit_info.author_email,
                    message=commit_info.message,
                    files_changed=commit_info.files_changed,
                    insertions=commit_info.insertions,
                    deletions=commit_info.deletions,
                    commit_type=commit_info.commit_type,
                    scope=commit_info.scope,
                    timestamp=commit_info.timestamp,
                )
                db.add(commit_entry)
                existing_hashes.add(commit_info.hash)
                stats["commits_processed"] += 1

                # Extract knowledge
                classification = classify_commit(commit_info.commit_type, commit_info.message)
                problem, solution = extract_problem_solution(commit_info)

                if problem and solution:
                    entry = KnowledgeEntry(
                        person_id=person.id if person else None,
                        repo_path=str(self.repo_path),
                        entry_type="problem_solution",
                        title=solution[:200],
                        description=f"Problem: {problem}\nSolution: {solution}",
                        context={
                            "commit_hash": commit_info.hash,
                            "files": commit_info.files_changed[:10],
                            "timestamp": commit_info.timestamp.isoformat() if commit_info.timestamp else None,
                        },
                        confidence=0.7,
                    )
                    db.add(entry)
                    stats["knowledge_entries_created"] += 1
                    stats["problem_solution_pairs"] += 1

                elif classification == "feature":
                    entry = KnowledgeEntry(
                        person_id=person.id if person else None,
                        repo_path=str(self.repo_path),
                        entry_type="feature",
                        title=commit_info.message.split("\n")[0][:200],
                        description=commit_info.message[:500],
                        context={
                            "commit_hash": commit_info.hash,
                            "files": commit_info.files_changed[:10],
                            "scope": commit_info.scope,
                        },
                        confidence=0.5,
                    )
                    db.add(entry)
                    stats["knowledge_entries_created"] += 1

            # Update expertise tags for each person
            self._update_expertise(db, people_cache)

            db.commit()
            return stats

        finally:
            db.close()

    def _extract_commit_info(self, git_commit) -> CommitInfo:
        """Extract structured info from a git.Commit."""
        # Get files changed
        files_changed = []
        insertions = 0
        deletions = 0
        try:
            if git_commit.parents:
                diffs = git_commit.parents[0].diff(git_commit, create_patch=False)
                for diff_item in diffs:
                    path = diff_item.b_path or diff_item.a_path
                    if path:
                        files_changed.append(path)
            # Get stats
            stats = git_commit.stats
            insertions = stats.get("total", {}).get("insertions", 0)
            deletions = stats.get("total", {}).get("deletions", 0)
        except Exception:
            pass

        # Parse commit message
        commit_type, scope, description, issue_refs = parse_commit_message(git_commit.message)

        return CommitInfo(
            hash=git_commit.hexsha,
            author_name=str(git_commit.author.name or "unknown"),
            author_email=str(git_commit.author.email or "unknown"),
            message=git_commit.message,
            files_changed=files_changed,
            insertions=insertions,
            deletions=deletions,
            commit_type=commit_type,
            scope=scope,
            timestamp=datetime.fromtimestamp(git_commit.committed_date) if git_commit.committed_date else None,
        )

    def _get_or_create_person(self, db, name: str, email: str, cache: dict) -> tuple[Person | None, bool]:
        """Find or create a Person record."""
        if email in cache:
            return cache[email], False

        person = db.query(Person).filter(Person.email == email).first()
        created = False
        if person is None:
            person = Person(name=name, email=email)
            db.add(person)
            db.flush()
            created = True

        cache[email] = person
        return person, created

    def _update_expertise(self, db, people_cache: dict):
        """Analyze each person's commits to determine their expertise areas."""
        for email, person in people_cache.items():
            commits = db.query(CommitEntry).filter(CommitEntry.person_id == person.id).all()
            scope_counts: dict[str, int] = {}
            file_pattern_counts: dict[str, int] = {}

            for commit in commits:
                if commit.scope:
                    scope_counts[commit.scope] = scope_counts.get(commit.scope, 0) + 1
                for file_path in (commit.files_changed or []):
                    # Extract directory/module pattern
                    parts = Path(file_path).parts
                    if len(parts) > 1:
                        module = parts[0]
                        file_pattern_counts[module] = file_pattern_counts.get(module, 0) + 1

            # Top expertise areas
            top_scopes = sorted(scope_counts.items(), key=lambda x: x[1], reverse=True)[:5]
            top_modules = sorted(file_pattern_counts.items(), key=lambda x: x[1], reverse=True)[:5]

            person.expertise_tags = {
                "scopes": [s[0] for s in top_scopes],
                "modules": [m[0] for m in top_modules],
                "total_commits": len(commits),
            }

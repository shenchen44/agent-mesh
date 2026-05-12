"""Personal agent loop for Agent Mesh."""

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from agent_mesh.communication import AgentProtocol
from agent_mesh.knowledge.graph import ImpactedAgent, KnowledgeGraph

IGNORED_WORKTREE_PREFIXES = (
    ".git/",
    ".pytest_cache/",
    ".venv/",
    "agent_mesh.egg-info/",
)
IGNORED_WORKTREE_SUFFIXES = (
    ".db",
    ".pyc",
    ".pyo",
)
IGNORED_WORKTREE_NAMES = {
    ".env",
    "__pycache__",
}


def _is_noise_file(file_path: str) -> bool:
    normalized = file_path.replace("\\", "/").strip("/")
    if normalized in IGNORED_WORKTREE_NAMES:
        return True
    if any(part in IGNORED_WORKTREE_NAMES for part in normalized.split("/")):
        return True
    if normalized.startswith(IGNORED_WORKTREE_PREFIXES):
        return True
    return normalized.endswith(IGNORED_WORKTREE_SUFFIXES)


def _git_changed_files(repo_path: str) -> list[str]:
    """Return tracked and untracked changed files relative to a git repo."""
    repo = str(Path(repo_path).resolve())
    tracked = subprocess.run(
        ["git", "diff", "--name-only", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    staged = subprocess.run(
        ["git", "diff", "--name-only", "--cached"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )

    files = set()
    for result in (tracked, staged, untracked):
        if result.returncode == 0:
            files.update(line.strip() for line in result.stdout.splitlines() if line.strip())
    return sorted(f for f in files if not _is_noise_file(f))


@dataclass
class AgentTick:
    messages: list[dict]
    changed_files: list[str]
    impacted_agents: list[ImpactedAgent]
    notifications_sent: list[int]


class PersonalAgent:
    """A small autonomous loop around inbox polling and impact analysis."""

    def __init__(
        self,
        name: str,
        kg: KnowledgeGraph,
        repo_path: str | None = None,
        auto_notify: bool = False,
    ):
        self.name = name
        self.kg = kg
        self.repo_path = str(Path(repo_path).resolve()) if repo_path else None
        self.auto_notify = auto_notify
        self.protocol = AgentProtocol(name)
        self._sent_change_keys: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()

    def tick(self) -> AgentTick:
        """Run one agent iteration."""
        messages = self.protocol.get_pending()
        changed_files = _git_changed_files(self.repo_path) if self.repo_path else []
        impacted_agents: list[ImpactedAgent] = []
        notifications_sent: list[int] = []

        if changed_files:
            impacted_agents = self.kg.analyze_impact(
                files=changed_files,
                description="Local working tree change",
                repo_path=self.repo_path,
            )

        recipients = tuple(agent.email for agent in impacted_agents if agent.email != self.name)
        change_key = (tuple(changed_files), recipients)
        if self.auto_notify and changed_files and recipients and change_key not in self._sent_change_keys:
            notifications_sent = self.protocol.notify_change(
                file_path=", ".join(changed_files[:8]),
                change_description="Local working tree changed; impact analysis suggests you may be affected.",
                affected_agents=list(recipients),
            )
            self._sent_change_keys.add(change_key)

        return AgentTick(
            messages=messages,
            changed_files=changed_files,
            impacted_agents=impacted_agents,
            notifications_sent=notifications_sent,
        )

    def run(self, interval: float = 10.0, once: bool = False, on_tick=None):
        """Run until interrupted, optionally invoking a callback after each tick."""
        while True:
            tick = self.tick()
            if on_tick:
                on_tick(tick)
            if once:
                return tick
            time.sleep(interval)

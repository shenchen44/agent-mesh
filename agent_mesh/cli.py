"""CLI interface for Agent Mesh."""

import json
import subprocess
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

console = Console()


def _current_repo() -> str | None:
    """Detect the git repo root of the current working directory."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        )
        return result.stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def _make_kg():
    """Create a KnowledgeGraph with settings from .env."""
    from agent_mesh.config import get_settings
    from agent_mesh.knowledge.graph import KnowledgeGraph
    s = get_settings()
    return KnowledgeGraph(
        openai_api_key=s.openai_api_key, base_url=s.openai_base_url,
        embedding_model=s.embedding_model,
        embedding_api_key=s.embedding_api_key, embedding_base_url=s.embedding_base_url,
    )


def _make_client(agent_name: str | None = None):
    """Create a remote MeshClient when MESH_SERVER_URL is configured."""
    from agent_mesh.client import MeshClient
    from agent_mesh.config import get_settings

    settings = get_settings()
    if not settings.mesh_server_url:
        return None
    return MeshClient(
        base_url=settings.mesh_server_url,
        token=settings.mesh_api_token,
        agent_name=agent_name,
    )


@click.group()
@click.version_option(version="0.1.0")
def cli():
    """Agent Mesh — agent-driven organizational collaboration network."""
    pass


# ---------------------------------------------------------------------------
# scan — Build knowledge from git history
# ---------------------------------------------------------------------------

@cli.command()
@click.argument("repo_path", default=".", type=click.Path(exists=True))
@click.option("--max-commits", default=500, help="Max commits to analyze")
@click.option("--branch", default=None, help="Branch to scan (default: HEAD)")
def scan(repo_path: str, max_commits: int, branch: str | None):
    """Scan a git repository and build the knowledge graph.

    Defaults to the current directory if no path is given.
    """
    from agent_mesh.git_analyzer import GitAnalyzer

    resolved = str(Path(repo_path).resolve())
    console.print(f"\n[bold blue]Scanning repository:[/] {resolved}\n")

    analyzer = GitAnalyzer(resolved)
    stats = analyzer.scan(max_commits=max_commits, branch=branch)

    # Display results
    table = Table(title="Scan Results", show_header=False)
    table.add_column("Metric", style="bold")
    table.add_column("Value", style="green")
    table.add_row("Commits Processed", str(stats["commits_processed"]))
    if "commits_skipped" in stats:
        table.add_row("Commits Skipped", str(stats["commits_skipped"]))
    table.add_row("People Created", str(stats["people_created"]))
    table.add_row("Knowledge Entries", str(stats["knowledge_entries_created"]))
    table.add_row("Problem-Solution Pairs", str(stats["problem_solution_pairs"]))

    console.print(table)
    console.print(f"\n[dim]Repo: {resolved}[/]")
    console.print("\n[bold green]Knowledge graph built successfully![/]\n")


# ---------------------------------------------------------------------------
# search — Semantic search over knowledge
# ---------------------------------------------------------------------------

@cli.command()
@click.argument("query")
@click.option("--limit", default=5, help="Max results")
@click.option("--type", "entry_type", default=None, help="Filter by entry type")
@click.option("--all", "search_all", is_flag=True, help="Search across all repos (default: current repo only)")
def search(query: str, limit: int, entry_type: str | None, search_all: bool):
    """Search for who solved a similar problem.

    By default, searches only the current git repository.
    Use --all to search across every scanned repo.
    """
    kg = _make_kg()

    repo = None if search_all else _current_repo()
    scope_label = "all repos" if search_all else (repo or "all repos")
    console.print(f"\n[bold]Searching:[/] {query}  [dim](scope: {scope_label})[/]\n")

    results = kg.search(query, limit=limit, entry_type=entry_type, repo_path=repo)

    if not results:
        console.print("[yellow]No results found.[/]\n")
        return

    for i, result in enumerate(results, 1):
        score_color = "green" if result.score > 0.7 else "yellow" if result.score > 0.5 else "red"
        person_info = f"{result.person_name} <{result.person_email}>" if result.person_name else "Unknown"

        panel_content = Text()
        panel_content.append(f"Type: ", style="bold")
        panel_content.append(f"{result.entry_type}\n")
        panel_content.append(f"Person: ", style="bold")
        panel_content.append(f"{person_info}\n")
        panel_content.append(f"Relevance: ", style="bold")
        panel_content.append(f"{result.score:.3f}", style=score_color)
        panel_content.append(f"\n\n{result.description}")

        if result.commit_hash:
            panel_content.append(f"\n\nCommit: {result.commit_hash[:12]}")
        if result.context and result.context.get("files"):
            panel_content.append(f"\nFiles: {', '.join(result.context['files'][:5])}")

        console.print(Panel(panel_content, title=f"[{i}] {result.title[:80]}", border_style=score_color))

    console.print()


# ---------------------------------------------------------------------------
# experts — Find topic experts
# ---------------------------------------------------------------------------

@cli.command()
@click.argument("topic")
@click.option("--limit", default=3, help="Max experts to show")
@click.option("--all", "search_all", is_flag=True, help="Search across all repos")
def experts(topic: str, limit: int, search_all: bool):
    """Find people who are most knowledgeable about a topic.

    By default, searches only the current git repository.
    """
    kg = _make_kg()

    repo = None if search_all else _current_repo()
    scope_label = "all repos" if search_all else (repo or "all repos")
    console.print(f"\n[bold]Finding experts on:[/] {topic}  [dim](scope: {scope_label})[/]\n")

    results = kg.find_experts(topic, limit=limit, repo_path=repo)

    if not results:
        console.print("[yellow]No experts found.[/]\n")
        return

    table = Table(title=f"Experts on: {topic}")
    table.add_column("Name", style="bold")
    table.add_column("Email")
    table.add_column("Team")
    table.add_column("Relevance", style="green")

    for expert in results:
        table.add_row(
            expert["name"],
            expert["email"],
            expert.get("team") or "-",
            f"{expert['relevance_score']:.3f}",
        )

    console.print(table)
    console.print()


# ---------------------------------------------------------------------------
# timeline — View person's activity
# ---------------------------------------------------------------------------

@cli.command()
@click.argument("email")
@click.option("--limit", default=20, help="Max entries")
@click.option("--all", "search_all", is_flag=True, help="Show activity across all repos")
def timeline(email: str, limit: int, search_all: bool):
    """View a person's activity timeline.

    By default, shows only activity in the current git repository.
    """
    kg = _make_kg()

    repo = None if search_all else _current_repo()
    scope_label = "all repos" if search_all else (repo or "all repos")
    console.print(f"\n[bold]Timeline for:[/] {email}  [dim](scope: {scope_label})[/]\n")

    entries = kg.get_person_timeline(email, limit=limit, repo_path=repo)

    if not entries:
        console.print("[yellow]No activity found.[/]\n")
        return

    for entry in entries:
        entry_type = entry.get("type", "unknown")
        date = entry.get("date", "?")[:10] if entry.get("date") else "?"
        title = entry.get("title", "")

        icon = {"commit": "📝", "problem_solution": "🔧", "feature": "✨", "documentation": "📚"}.get(entry_type, "•")
        console.print(f"  {icon} [{date}] {title}")

    console.print()


# ---------------------------------------------------------------------------
# impact — Analyze who is affected by a change
# ---------------------------------------------------------------------------

@cli.command()
@click.option("--file", "files", multiple=True, required=True, help="Changed file path. Can be provided multiple times.")
@click.option("--description", default=None, help="Optional change description for semantic matching")
@click.option("--limit", default=5, help="Max impacted agents to show")
@click.option("--all", "search_all", is_flag=True, help="Analyze across all repos")
def impact(files: tuple[str, ...], description: str | None, limit: int, search_all: bool):
    """Analyze which agents are likely affected by changed files."""
    client = _make_client()
    if client:
        data = client.impact(files=list(files), description=description, limit=limit)
        results = data.get("impacted_agents", [])
        console.print("\n[bold]Impact analysis[/]  [dim](remote)[/]\n")
        if not results:
            console.print("[yellow]No impacted agents found.[/]\n")
            return
        table = Table(title="Likely Impacted Agents")
        table.add_column("Agent", style="bold")
        table.add_column("Score", style="green")
        table.add_column("Evidence")
        for agent in results:
            evidence = "; ".join(agent.get("reasons", [])[:3])
            table.add_row(f"{agent['name']} <{agent['email']}>", f"{agent['score']:.3f}", evidence)
        console.print(table)
        console.print()
        return

    kg = _make_kg()

    repo = None if search_all else _current_repo()
    scope_label = "all repos" if search_all else (repo or "all repos")
    console.print(f"\n[bold]Impact analysis[/]  [dim](scope: {scope_label})[/]\n")

    results = kg.analyze_impact(
        files=list(files),
        description=description,
        limit=limit,
        repo_path=repo,
    )

    if not results:
        console.print("[yellow]No impacted agents found.[/]\n")
        return

    table = Table(title="Likely Impacted Agents")
    table.add_column("Agent", style="bold")
    table.add_column("Score", style="green")
    table.add_column("Evidence")

    for agent in results:
        evidence = "; ".join(agent.reasons[:3])
        table.add_row(f"{agent.name} <{agent.email}>", f"{agent.score:.3f}", evidence)

    console.print(table)

    for agent in results:
        if agent.recent_commits:
            console.print(f"\n[bold]{agent.email} recent related commits:[/]")
            for commit in agent.recent_commits:
                console.print(f"  - {commit}")

    console.print()


# ---------------------------------------------------------------------------
# send — Send a message to another agent
# ---------------------------------------------------------------------------

@cli.command()
@click.option("--from", "from_agent", required=True, help="Your agent name/email")
@click.option("--to", "to_agent", required=True, help="Target agent name/email")
@click.option("--intent", default="notification", help="Message intent")
@click.option("--content", required=True, help="Message content")
@click.option("--urgency", default="normal", help="Urgency level")
def send(from_agent: str, to_agent: str, intent: str, content: str, urgency: str):
    """Send a message to another agent."""
    client = _make_client(from_agent)
    if client:
        result = client.send(from_agent, to_agent, intent, content, urgency=urgency)
        console.print(f"\n[green]Message sent through remote mesh![/] ID: {result['message_id']}")
        console.print(f"  From: {from_agent}")
        console.print(f"  To: {to_agent}")
        console.print(f"  Intent: {intent}")
        console.print()
        return

    from agent_mesh.communication import AgentProtocol

    protocol = AgentProtocol(from_agent)
    message_id = protocol.send(to_agent, intent, content, urgency=urgency)

    console.print(f"\n[green]Message sent![/] ID: {message_id}")
    console.print(f"  From: {from_agent}")
    console.print(f"  To: {to_agent}")
    console.print(f"  Intent: {intent}")
    console.print()


# ---------------------------------------------------------------------------
# inbox — Check pending messages
# ---------------------------------------------------------------------------

@cli.command()
@click.option("--agent", required=True, help="Your agent name/email")
def inbox(agent: str):
    """Check pending messages for an agent."""
    client = _make_client(agent)
    if client:
        data = client.inbox(agent)
        messages = data.get("messages", [])
        if not messages:
            console.print(f"\n[yellow]No pending messages for {agent}.[/]\n")
            return
        console.print(f"\n[bold]Inbox for {agent}:[/] {len(messages)} messages [dim](remote)[/]\n")
        for msg in messages:
            panel_content = Text()
            panel_content.append("From: ", style="bold")
            panel_content.append(f"{msg['from']}\n")
            panel_content.append("Intent: ", style="bold")
            panel_content.append(f"{msg['intent']}\n")
            panel_content.append("Urgency: ", style="bold")
            panel_content.append(f"{msg['urgency']}\n\n")
            panel_content.append(msg["content"])
            border_color = "red" if msg["urgency"] in ("critical", "high") else "blue"
            console.print(Panel(panel_content, title=f"Message #{msg['id']}", border_style=border_color))
        console.print()
        return

    from agent_mesh.communication import AgentProtocol

    protocol = AgentProtocol(agent)
    messages = protocol.get_pending()

    if not messages:
        console.print(f"\n[yellow]No pending messages for {agent}.[/]\n")
        return

    console.print(f"\n[bold]Inbox for {agent}:[/] {len(messages)} messages\n")

    for msg in messages:
        urgency_style = {"critical": "red bold", "high": "red", "normal": "white", "low": "dim"}.get(msg["urgency"], "white")

        panel_content = Text()
        panel_content.append(f"From: ", style="bold")
        panel_content.append(f"{msg['from']}\n")
        panel_content.append(f"Intent: ", style="bold")
        panel_content.append(f"{msg['intent']}\n")
        panel_content.append(f"Urgency: ", style="bold")
        panel_content.append(f"{msg['urgency']}\n\n")
        panel_content.append(msg["content"])

        border_color = "red" if msg["urgency"] in ("critical", "high") else "blue"
        console.print(Panel(panel_content, title=f"Message #{msg['id']}", border_style=border_color))

    console.print()


# ---------------------------------------------------------------------------
# notify — Notify affected agents about a change
# ---------------------------------------------------------------------------

@cli.command()
@click.option("--from", "from_agent", required=True, help="Your agent name/email")
@click.option("--file", "file_path", required=True, help="Changed file path")
@click.option("--description", required=True, help="Change description")
@click.option("--to", "affected_agents", multiple=True, required=True, help="Agents to notify")
def notify(from_agent: str, file_path: str, description: str, affected_agents: tuple):
    """Notify affected agents about a code change."""
    client = _make_client(from_agent)
    if client:
        result = client.notify_change(from_agent, file_path, description, list(affected_agents))
        console.print(f"\n[green]Remote notifications sent![/] ({result['notified']} agents)")
        console.print(f"  File: {file_path}")
        console.print(f"  Notified: {', '.join(affected_agents)}")
        console.print()
        return

    from agent_mesh.communication import AgentProtocol

    protocol = AgentProtocol(from_agent)
    message_ids = protocol.notify_change(file_path, description, list(affected_agents))

    console.print(f"\n[green]Notifications sent![/] ({len(message_ids)} agents)")
    console.print(f"  File: {file_path}")
    console.print(f"  Notified: {', '.join(affected_agents)}")
    console.print()


# ---------------------------------------------------------------------------
# stats — Show knowledge graph statistics
# ---------------------------------------------------------------------------

@cli.command()
@click.option("--all", "show_all", is_flag=True, help="Show stats across all repos")
def stats(show_all: bool):
    """Show knowledge graph statistics.

    By default, shows stats for the current git repository.
    """
    kg = _make_kg()

    repo = None if show_all else _current_repo()
    scope_label = "all repos" if show_all else (repo or "all repos")
    data = kg.stats(repo_path=repo)

    title = f"Agent Mesh Statistics — {scope_label}"
    table = Table(title=title)
    table.add_column("Metric", style="bold")
    table.add_column("Value", style="green")
    table.add_row("People", str(data["people"]))
    table.add_row("Commits Indexed", str(data["commits"]))
    table.add_row("Knowledge Entries", str(data["knowledge_entries"]))
    table.add_row("Problem-Solution Pairs", str(data["problem_solutions"]))

    console.print()
    console.print(table)
    console.print()


# ---------------------------------------------------------------------------
# repos — List all scanned repos
# ---------------------------------------------------------------------------

@cli.command()
def repos():
    """List all scanned repositories."""
    kg = _make_kg()
    repo_list = kg.list_repos()

    if not repo_list:
        console.print("\n[yellow]No repositories scanned yet.[/]\n")
        console.print("  Run [bold]agent-mesh scan[/] in a git repo to get started.\n")
        return

    table = Table(title="Scanned Repositories")
    table.add_column("Path", style="bold")
    table.add_column("Commits", style="green")

    for r in repo_list:
        table.add_row(r["path"], str(r["commits"]))

    console.print()
    console.print(table)
    console.print()


# ---------------------------------------------------------------------------
# agent — Run a personal agent loop
# ---------------------------------------------------------------------------

@cli.group()
def agent():
    """Run personal agent processes."""
    pass


@agent.command("start")
@click.option("--name", required=True, help="Agent name/email")
@click.option("--repo", "repo_path", default=None, type=click.Path(exists=True), help="Git repo to observe")
@click.option("--interval", default=10.0, help="Polling interval in seconds")
@click.option("--once", is_flag=True, help="Run one iteration and exit")
@click.option("--auto-notify", is_flag=True, help="Automatically notify impacted agents")
def agent_start(name: str, repo_path: str | None, interval: float, once: bool, auto_notify: bool):
    """Start a lightweight personal agent loop."""
    from agent_mesh.agent import PersonalAgent

    repo = str(Path(repo_path).resolve()) if repo_path else _current_repo()
    mesh_agent = PersonalAgent(
        name=name,
        kg=_make_kg(),
        repo_path=repo,
        auto_notify=auto_notify,
    )

    console.print(f"\n[bold blue]Starting agent:[/] {name}")
    if repo:
        console.print(f"[dim]Watching repo: {repo}[/]")
    if auto_notify:
        console.print("[yellow]Auto-notify enabled.[/]")
    console.print()

    def render_tick(tick):
        if tick.messages:
            console.print(f"[bold]Inbox:[/] {len(tick.messages)} new message(s)")
            for msg in tick.messages:
                console.print(f"  - from {msg['from']}: {msg['content'][:160]}")

        if tick.changed_files:
            console.print(f"[bold]Changed files:[/] {', '.join(tick.changed_files[:8])}")
            if tick.impacted_agents:
                table = Table(title="Suggested Coordination")
                table.add_column("Agent", style="bold")
                table.add_column("Score", style="green")
                table.add_column("Why")
                for impacted in tick.impacted_agents:
                    table.add_row(
                        f"{impacted.name} <{impacted.email}>",
                        f"{impacted.score:.3f}",
                        "; ".join(impacted.reasons[:2]),
                    )
                console.print(table)
            else:
                console.print("[dim]No impacted agents detected for current changes.[/]")

        if tick.notifications_sent:
            console.print(f"[green]Notifications sent:[/] {len(tick.notifications_sent)}")

        if not tick.messages and not tick.changed_files:
            console.print("[dim]No new messages or local changes.[/]")

        if not once:
            console.print(f"[dim]Next check in {interval:g}s. Press Ctrl+C to stop.[/]\n")

    try:
        mesh_agent.run(interval=interval, once=once, on_tick=render_tick)
    except KeyboardInterrupt:
        console.print("\n[yellow]Agent stopped.[/]\n")


# ---------------------------------------------------------------------------
# serve — Start the API server
# ---------------------------------------------------------------------------

@cli.command()
@click.option("--port", default=8100, help="Port to listen on")
@click.option("--host", default="0.0.0.0", help="Host to bind to")
def serve(port: int, host: str):
    """Start the Agent Mesh API server."""
    import uvicorn
    console.print(f"\n[bold blue]Starting Agent Mesh API on {host}:{port}[/]\n")
    uvicorn.run("agent_mesh.api:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    cli()

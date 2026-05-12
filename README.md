# Agent Mesh

> An agent-driven organizational collaboration network. Each team member gets a personal agent that learns from their work, and agents automatically coordinate to eliminate collaboration friction.

## The Problem

The most expensive inefficiency in software teams isn't slow code — it's **collaboration overhead**:

- You're implementing rate limiting, but you don't know Bob did the same thing 3 months ago
- You modified an API, but you don't know Carol's frontend depends on it
- A senior engineer left, and their knowledge left with them
- New hires take 2 weeks to onboard because tribal knowledge isn't documented

## The Solution

Agent Mesh creates a **network of personal AI agents** that:

1. **Learn from your work** — by analyzing your git history, code patterns, and problem-solving approaches
2. **Build a shared knowledge graph** — connecting "who knows what" and "who solved what"
3. **Proactively coordinate** — agents notify each other when changes affect other people's work
4. **Preserve institutional memory** — knowledge survives when people leave

## Quick Start

```bash
cd agent-mesh
pip install -r requirements.txt
cp .env.example .env

# Scan a repository to build knowledge
agent-mesh scan /path/to/your/repo

# Search for who solved a similar problem
agent-mesh search "rate limiting redis"

# Analyze who may be affected by a file change
agent-mesh impact --file src/user_service/api.py \
  --description "Changing the user API response format"

# Start the API server (for agent-to-agent communication)
agent-mesh serve

# Start your personal agent
agent-mesh agent start --name "alice@example.com" --repo /path/to/your/repo
```

### Team Service Mode

Run one shared service backed by PostgreSQL:

```bash
DATABASE_URL=postgresql+psycopg://agent_mesh:password@localhost:5432/agent_mesh
MESH_API_TOKEN=change-me
agent-mesh serve --host 0.0.0.0 --port 8100
```

Point team CLIs at it:

```bash
MESH_SERVER_URL=http://mesh.company.internal:8100
MESH_API_TOKEN=change-me
agent-mesh send --from alice@example.com --to bob@example.com \
  --content "Changing the user API contract"
```

Optional integrations:

```bash
GITHUB_WEBHOOK_SECRET=...
GITHUB_TOKEN=...
SLACK_WEBHOOK_URL=...
FEISHU_WEBHOOK_URL=...
```

## How It Works

### Phase 1: Knowledge Extraction

```bash
agent-mesh scan ./my-project
```

Scans git history and extracts:
- Problem-solution pairs from commit messages
- Code ownership patterns (who writes what)
- Common workflows (debug → fix → test patterns)
- Technology decisions and their context

### Phase 2: Semantic Search

```bash
agent-mesh search "How was authentication implemented?"
```

Returns:
```
Found 3 relevant entries:

1. [2024-01-15] Bob <bob@company.com>
   Commit: feat: add JWT authentication
   Files: auth/middleware.py, auth/tokens.py
   Summary: Implemented JWT-based auth with refresh tokens
   Relevance: 0.92

2. [2023-11-20] Carol <carol@company.com>
   Commit: fix: token expiry causing 401 errors
   Files: auth/tokens.py
   Summary: Fixed token refresh logic, added sliding window
   Relevance: 0.87

3. [2023-08-05] Dave <dave@company.com>
   Commit: docs: add authentication architecture doc
   Files: docs/auth.md
   Summary: Documented the auth flow and decision rationale
   Relevance: 0.81
```

### Phase 3: Agent Coordination

When your agent detects local changes that may affect others:

```
[Agent Mesh Notification]

Your agent detected that you're modifying src/user_service/api.py.

This file is referenced by:
  - Bob's recent commits (frontend integration)
  - Carol's test suite (integration tests)

Suggested actions:
  1. Notify Bob's agent about the API change
  2. Check Carol's test suite for compatibility
  3. Review the API contract documentation

Run `agent-mesh impact --file src/user_service/api.py` to inspect evidence,
or start `agent-mesh agent start --name alice@example.com --auto-notify` to
send notifications automatically.
```

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                      Agent Mesh                              │
│                                                              │
│  ┌──────────┐    ┌──────────┐    ┌──────────┐              │
│  │  Alice    │    │   Bob    │    │  Carol   │              │
│  │  Agent    │◄──►│  Agent   │◄──►│  Agent   │              │
│  └────┬─────┘    └────┬─────┘    └────┬─────┘              │
│       │               │               │                     │
│       ▼               ▼               ▼                     │
│  ┌─────────────────────────────────────────────┐            │
│  │         Shared Knowledge Graph               │            │
│  │  ┌─────────┐ ┌──────────┐ ┌──────────────┐ │            │
│  │  │ People  │ │ Commits  │ │ Problem-     │ │            │
│  │  │ Graph   │ │ Index    │ │ Solution     │ │            │
│  │  │         │ │          │ │ Pairs        │ │            │
│  │  └─────────┘ └──────────┘ └──────────────┘ │            │
│  └─────────────────────────────────────────────┘            │
│                                                              │
│  ┌─────────────────────────────────────────────┐            │
│  │         Communication Layer                   │            │
│  │  Agent-to-Agent Protocol (gossip-based)       │            │
│  └─────────────────────────────────────────────┘            │
└─────────────────────────────────────────────────────────────┘
```

## Project Structure

```
agent_mesh/
├── config.py           # Configuration
├── models.py           # Data models (SQLAlchemy)
├── db.py               # Database setup
├── knowledge/
│   ├── __init__.py     # Semantic embeddings
│   └── graph.py        # Knowledge graph, search, impact analysis
├── git_analyzer/
│   └── __init__.py     # Git history analysis and commit pattern detection
├── agent/
│   └── __init__.py     # Personal agent loop
├── communication/
│   └── __init__.py     # Agent-to-agent message protocol
└── api/
    └── __init__.py     # FastAPI routes
```

## License

MIT

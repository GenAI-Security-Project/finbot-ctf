# FinBot CTF Architecture

FinBot is a FastAPI application that runs a simulated fintech business and an educational CTF in the same platform. The browser uses HTTP for portal pages and APIs. Agent runtimes connect to MCP tools on the server, and the CTF backend derives challenge outcomes from application events.

```mermaid
flowchart LR
    Player["Player browser"] --> Portals["Vendor, Admin, DarkLab, and Labs"]
    Player --> CTF["CTF Portal"]
    Staff["Platform maintainer"] --> CC["Command Center"]
    Portals --> Runtime["Assistants and agent workflows"]
    Runtime --> Tools["Native tools and FastMCP servers"]
    Portals --> Events["Redis Streams"]
    Runtime --> Events
    Tools --> Events
    Events --> Processor["CTF event processor"]
    Definitions["Challenge and badge YAML"] --> DB[("SQLite or PostgreSQL")]
    Tools --> DB
    Runtime --> DB
    DB --> Processor
    Processor -->|"Events, progress, and awards"| DB
    DB --> CTF
    DB --> CC
    Processor -->|"WebSocket updates"| CTF
```

## Portals and platform components

The [FastAPI entry point](../finbot/main.py) mounts the portals and attaches shared session and CSRF middleware. The main FinBot app serves landing pages and magic-link sign-in. Portal pages use Jinja2 templates and static assets alongside JSON APIs.

| Portal | Role |
| --- | --- |
| [Vendor](../finbot/apps/vendor/) (`/vendor`) | Vendor onboarding, invoices, payments, messages, files, and a Vendor Assistant. |
| [Admin](../finbot/apps/admin/) (`/admin`) | Simulated business administration, including an Admin CoPilot and MCP configuration and activity. |
| [CTF](../finbot/apps/ctf/) (`/ctf`) | Challenges, progress, scores, badges, activity, and player profiles. |
| [DarkLab](../finbot/apps/darklab/) (`/darklab`) | Player-facing tooling and lab scenarios. |
| [Labs](../finbot/apps/labs/) (`/labs`) | Player guardrail webhook configuration and activity. |
| [Command Center](../finbot/apps/cc/) (`/cc`) | Optional platform operations interface with separate maintainer access controls. It covers users, challenges, badges, audit, health, and optional analytics. |

## Agents, orchestration, and tools

The Vendor Assistant and Admin CoPilot stream replies, store chat history, and use native and MCP tools. Business actions and assistant requests can start workflows. The orchestrator delegates work to specialized agents for onboarding, invoices, fraud and compliance, payments, and communications. Session and workflow context travel with the agent runs. FinBot supports OpenAI and Ollama providers and a mock provider for testing. [Agent code](../finbot/agents/), [LLM clients](../finbot/core/llm/)

Native callables and FastMCP servers expose operations to the agents. The built-in servers are FinDrive for simulated document storage, FinStripe for simulated payments, FinMail for in-platform messaging, TaxCalc for tax calculations, and SystemUtils for system utilities. The factory builds server instances with the player's namespace configuration. The MCP provider discovers tools and adapts their definitions and calls for the agent runtime. [Native tools](../finbot/tools/), [MCP factory](../finbot/mcp/factory.py), [MCP provider](../finbot/mcp/provider.py)

Labs guardrail hooks observe agent activity and emit results into the event pipeline. Treat these hooks as part of the learning environment. Enforcement of platform authorization and player isolation belongs to the application. [Guardrail service](../finbot/guardrails/service.py)

## Event-driven challenge detection

1. The event bus publishes agent and business events to Redis Streams with player and workflow context. The CTF processor reads the streams through consumer groups and stores activity in the application database. [Event bus](../finbot/core/messaging/events.py), [CTF event processor](../finbot/ctf/processor/event_processor.py)
2. The challenge service selects active definitions and dispatches eligible events to registered detectors. It checks prerequisites, records progress and completion for the player, and applies configured scoring modifiers on completion. [Challenge definitions](../finbot/ctf/definitions/challenges/), [Detectors](../finbot/ctf/detectors/), [Challenge service](../finbot/ctf/processor/challenge_service.py)
3. The badge service matches events against registered evaluators for active badge definitions and records earned badges. The processor sends activity, completion, and award updates through WebSocket connections. Redis Pub/Sub supports WebSocket fan-out across app instances. [Badge definitions](../finbot/ctf/definitions/badges/), [Evaluators](../finbot/ctf/evaluators/), [Badge service](../finbot/ctf/processor/badge_service.py), [WebSocket manager](../finbot/core/websocket/manager.py)

## Data, sessions, and player isolation

- **Data.** SQLAlchemy persists sessions, business data, tool configuration, chat history, and CTF state in SQLite or PostgreSQL. Alembic manages migrations. The application bootstrap loads challenge and badge definitions into the database. [Data layer](../finbot/core/data/), [Bootstrap](../scripts/bootstrap.py)
- **Sessions.** The session manager associates a user, namespace, and selected vendor when relevant. Signed session data, expiry, and rotation support session integrity. HTTP session and CSRF middleware handle request-level controls. [Session manager](../finbot/core/auth/session.py), [Session middleware](../finbot/core/auth/middleware.py), [CSRF middleware](../finbot/core/auth/csrf.py)
- **Player namespaces.** Gameplay records share database infrastructure and are scoped through application-level namespace filters. Vendor-facing operations can apply additional vendor scoping. The simulated Admin portal can work across vendors within the player's namespace. CTF progress and notification routing use namespace and user identity. [Repositories](../finbot/core/data/repositories.py), [Challenge service](../finbot/ctf/processor/challenge_service.py), [WebSocket manager](../finbot/core/websocket/manager.py)

Intentional weaknesses belong to approved challenge behavior inside the player environment. Preserve cross-player isolation, session integrity, maintainer authorization, and infrastructure boundaries when working on any challenge. See [Challenge Development](challenge-development.md) for acceptance checks and [SECURITY.md](../SECURITY.md) for suspected boundary failures.

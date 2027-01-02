# Architecture

Relay has a small core that every investigation uses and a set of optional connectors that a deployment can switch on. The core runs with the Python standard library alone.

## Core

| Module | Responsibility |
| --- | --- |
| `supportops/agent.py` | The bounded tool loop (16 calls, 180 s), Gemini and OpenAI adapters and the scripted demo planner |
| `supportops/tools.py` | Tool schemas, argument validation, scoped read-only tools and `verify_case` |
| `supportops/claims.py` | Structured claims: schema, field-by-field checks and undeclared-fact detection |
| `supportops/verification.py` | English rule backstop, action policy, credential, link and prompt-disclosure checks |
| `supportops/safety.py` | Injection signals on customer issues and workspace policies |
| `supportops/retrieval.py`, `embeddings.py` | BM25, optional semantic and hybrid retrieval, low-confidence fallback |
| `supportops/jobs.py`, `checkpoints.py` | Background queue, leases, cancellation, resumable live conversations |
| `supportops/storage/` | Persistence mixins: history, policies, queue, reviews and the delivery outbox (SQLite locally, PostgreSQL hosted) |
| `supportops/api.py` | One route table and request handling, used by both HTTP adapters |
| `supportops/auth.py`, `google_login.py` | Password, Google and guest workspaces with revocable sessions |
| `supportops/evaluation.py`, `groundedness.py` | Quality suite grading and groundedness judges |
| `app.py` / `server.py` | Hosted Flask adapter (Vercel) / local stdlib adapter |
| `web/` | The reviewer workspace: ES modules, no build step |

## Optional connectors (`supportops/connectors/`)

| Module | What it adds | Switched on by |
| --- | --- | --- |
| `stripe_sandbox.py` | Read-only Stripe Sandbox invoice evidence | `RELAY_STRIPE_*` settings |
| `pilot.py` | Single-workspace Zendesk ticket import and private-note delivery | `RELAY_PILOT_*`, `RELAY_ZENDESK_*` |
| `ticketing.py`, `deliveries.py` | Approved-ticket outbox with retries and idempotency keys | `RELAY_TICKET_*` or the hosted sandbox |
| `ticket_sandbox.py` | Local HTTP and hosted database ticket receivers | `scripts/run_sandbox.py` or the hosted app |

Without any connector, approval records a local review ticket and nothing leaves Relay.

## Request flow

1. `POST /api/runs` validates the request and enqueues it (idempotent per `request_id`).
2. A worker, or the browser's process request on Vercel, claims the job and runs `investigate()`; every tool call is checkpointed.
3. Every proposal must pass the checks against the current evidence. `complete_case` runs them itself if the draft differs from the one `verify_case` passed.
4. The reviewer's decision is saved in one transaction with the case version it was based on; an approval creates the ticket and, if a connector is configured, queues one delivery.
5. Recovery passes (daily, best effort) finish abandoned jobs and deliveries.

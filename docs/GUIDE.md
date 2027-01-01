# Relay guide

Full setup, configuration, API and operating notes. The [README](../README.md) is the short overview.


An evidence-driven support investigation agent built with **Python, Gemini/OpenAI tool calling, BM25/hybrid retrieval, SQLite locally, and PostgreSQL in hosted workspaces**. Relay plans an investigation, chooses scoped tools, checks its draft against evidence requirements, and proposes a review ticket for human approval. Reviewers can revise the reply and approve delivery to a help-desk sandbox.

Example: a customer reports a duplicate charge. Relay retrieves the billing policy, inspects the payment ledger, drafts a cited answer, verifies its proposal, and waits for approval. Approval records the review ticket and queues the configured handoff.

## Features

- Model-selected tools with a **plan → observe → revise → verify → review** loop.
- Gemini and OpenAI adapters; Gemini is the live launcher's default.
- Offline BM25 plus optional Gemini semantic/hybrid retrieval with inspectable citations and explicit fallback.
- Server-scoped account lookup and service-status tools using fictional fixtures.
- Verification bound to the exact proposal; new evidence or plan changes invalidate it.
- Transactional, idempotent approval and rejection in SQLite.
- Charcoal and burnt-orange UI with saved runs, plans, evidence, traces, and JSON export.
- Persistent background queue, configurable workers, per-step checkpoints, duplicate-submission protection, and explicit retry.
- Paginated history, browser progress polling, reload recovery, and local queue health metrics.
- Scripted demo mode, provider contract tests, evaluation CLI, and GitHub Actions.
- Bounded transient-error retries and distinct connection, authentication, and quota errors.
- Injection signals on customer issues and workspace policies, shown to reviewers, plus verification that rejects replies requesting credentials, adding uncited links or emails, or disclosing prompts.

## Quick start

Requires **Python 3.10+**. Demo mode uses the standard library only: no dependency installation or API key required.

```sh
git clone https://github.com/Ninjax26/relay-support-agent.git
cd relay-support-agent
python3 server.py
```

Open **http://127.0.0.1:8000**, pick a scenario, and select **Investigate**. Inspect the sources and trace before approving or rejecting.

| Scenario | Investigation |
| --- | --- |
| Duplicate charge | Billing policy and settled payments for the same invoice |
| API timeouts | Incident status, affected region, and response playbook |
| Locked account | Account lock state and identity-review policy |
| Failed export | Plan eligibility and export service status |
| Unknown issue | Missing information and human support escalation |

## Workspace UI

- **Review flow:** a Plan → Retrieve → Inspect → Verify → Review progress bar, colour-coded status labels, an untrusted-instructions banner, and an evidence drawer showing full cited records.
- **Editing:** reviewer edits show a live word-level diff against the agent draft; approved cases keep the comparison.
- **Keyboard:** <kbd>⌘/Ctrl K</kbd> opens a command palette for cases, scenarios and actions. <kbd>J</kbd>/<kbd>K</kbd> move through the queue, <kbd>E</kbd> edits, <kbd>A</kbd>/<kbd>R</kbd> approve or reject after confirmation, <kbd>C</kbd> copies the reply, <kbd>T</kbd> changes theme and <kbd>?</kbd> lists all shortcuts.
- **Sharing:** copy the reply or download a Markdown case report or the full JSON.
- **Recorded AI runs:** four read-only Gemini runs (`web/saved-runs.json`) that anyone can open without a key, including one weak answer. They were chosen from the 41-case run on commit `02ec61c`, so they show how it works, not how often it succeeds.
- **Editing `web/`:** restart the server afterwards. Scripts and styles are served under a path built from their content at startup, so browsers can cache them.
- **Themes:** light, dark or system, remembered per browser.

## Hosted workspaces

Visitors can open a **guest workspace** without signing up (the **Try it now as a guest** button, or a link to `/?guest=1`). Guests get an isolated case history for 24 hours and the scripted demo agent only; live AI and pilot integrations need an account. When a guest session ends or expires, the workspace and its cases, policies and sandbox tickets are permanently deleted, either when later guests arrive or by the daily recovery pass. Counters for the shared daily limits hold no case content and expire after 24 hours. Guest creation is rate-limited to 30 workspaces per 10 minutes, and usernames starting with `guest-` or `google-` are reserved.

The hosted app uses Vercel for the Python API and a dedicated PostgreSQL database for user accounts, sessions and investigation history. Users sign in with Google or create a Relay username and password, then run investigations, inspect evidence and approve or reject their own proposals. The sign-in account is separate from the fictional customer account selected for investigation.

Provide `DATABASE_URL` (or `POSTGRES_URL`) through the hosting environment and set `RELAY_PUBLIC_ORIGIN` to the exact HTTPS URL if using a custom domain. Set `GEMINI_API_KEY` as a server-side hosting secret and choose an available `GEMINI_MODEL` to enable live investigations. Each workspace can start up to three live investigations in 24 hours, subject to the shared `RELAY_DAILY_LIVE_LIMIT` (default 8). Demo mode works without a provider key.

Enable Google sign-in by setting `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in the production environment. Register `/api/session/google/callback` on the deployment origin as the Web client’s exact redirect URI. Relay uses Google’s stable account ID to open the associated workspace. Google sign-in creates a separate workspace from an existing username-and-password account.

Open **Workspace policies** to upload a UTF-8 text or Markdown file or paste a policy. Each workspace can save up to 12 policies of 3,000 characters each. Choose **Use my workspace policies** to include that library in the investigation. Demo mode attaches a matching policy as a citation. In Live AI mode, the model can use matching policy text in its proposed reply. Only retrieved policy text is sent to the model. Use synthetic policies on the public instance.

Relay snapshots the selected policy library when a run is queued. Removing a policy affects future runs. Saved traces, retries, and resumed runs retain the original evidence.

The browser starts processing each queued run and polls for saved progress. Reopening a case can restart a pending request. See [hosted recovery](SCALING.md#hosted-recovery) for background processing. Review decisions and help-desk receipts are saved with the case.

Hosted recovery runs on a best-effort basis through GitHub Actions once a day at 04:37 UTC. GitHub does not guarantee cron timing. For production, run `scripts/recovery_worker.py` on a persistent host or use a platform scheduler.

## Live AI mode

### Gemini

Create a key in [Google AI Studio](https://aistudio.google.com/apikey), then run:

```sh
PORT=8001 python3 run_live.py
```

Enter the key at the **hidden terminal prompt**. Open **http://127.0.0.1:8001** and select **Live LLM**. The key stays in the process environment and is not written to disk. Never put credentials in issues or source files.

The default model is `gemini-3.8-flash`; override it with `GEMINI_MODEL`. Eligibility and quota depend on your account; check [Google's current pricing](https://ai.google.dev/gemini-api/docs/pricing). Live requests send issue text and tool observations to Google. Use fictional data, particularly when testing the free tier.

For a small authenticated tool-call connection check:

```sh
python3 run_live.py --check
```

### OpenAI

```sh
PORT=8001 python3 run_live.py --provider openai
```

Enter the OpenAI key privately. `OPENAI_MODEL` overrides the default `gpt-4.1-mini`. Provider pricing and quota apply.

### Configuration

| Variable | Purpose |
| --- | --- |
| `AGENT_PROVIDER` | `gemini` or `openai`; set by the launcher from `--provider` |
| `GEMINI_API_KEY` / `OPENAI_API_KEY` | Alternative to the hidden prompt |
| `GEMINI_MODEL` / `OPENAI_MODEL` | Model override |
| `GEMINI_TIMEOUT_SECONDS` | Request timeout, 5–60 seconds; default 60 |
| `PORT` | Local HTTP port; default 8000 |
| `RELAY_WORKERS` | Worker threads per process, 1–16; default 2 |
| `RELAY_QUEUE_CAPACITY` | Queued plus running jobs, 1–5000; default 100 |
| `RELAY_DB_PATH` | Optional separate SQLite workspace path |
| `RELAY_PRICE_INPUT_PER_MTOK` / `RELAY_PRICE_OUTPUT_PER_MTOK` | Optional USD prices per million tokens for the cost estimate in the trace; without them Relay shows tokens only |

`.env.example` contains empty key placeholders and **is not automatically loaded**. A separate evaluation terminal needs its own environment credentials.

## Send an approved case to the help-desk sandbox

In the hosted app, select **Approve review ticket** to save the review decision and queue a sandbox ticket with the suggested reply, rationale, and cited evidence excerpts. The case shows a **Help-desk ticket** receipt once delivery finishes. If delivery fails, use **Retry ticket delivery** on the saved case.

The hosted sandbox uses a separate ticket table in Relay’s PostgreSQL database. It returns the same receipt if the same approved case is delivered again. Local development also supports the standalone HTTP sandbox described in [ticket delivery](TICKETING.md).

## Read Stripe Sandbox invoices

To load external billing evidence, configure `RELAY_STRIPE_SANDBOX_KEY` on the server and set `RELAY_STRIPE_INVOICE_A` and `RELAY_STRIPE_INVOICE_B` to distinct USD test invoice IDs from that sandbox. A restricted test key with read access to invoices and invoice payments is preferred. Export the settings before starting Relay. The app shows each configured invoice in the account picker.

Select a Stripe sandbox invoice and ask Relay to investigate a possible double charge. Exactly two distinct full payments, including when Stripe records the second payment as a full-invoice overpayment, route to billing review. A single full payment or an inconclusive payment pattern routes to support review. Inspect the **Stripe Sandbox invoice evidence** and the billing playbook or workspace-policy citation before approving.

Relay reads the configured invoice and its invoice payment list through Stripe's API. It exposes normalized invoice and payment evidence with USD amounts. This connector accepts sandbox invoices with a complete payment list of up to 20 records. Public users share the administrator-selected synthetic invoices. Workspace policies and saved cases remain scoped to the signed-in account.

## Architecture and workflow

```mermaid
flowchart TD
    Issue[Customer issue] --> Queue[Persistent job queue]
    Queue --> Worker[Background worker]
    Worker --> Plan[Record investigation plan]
    Plan --> Model[Model selects next tool]
    Model --> Read[Search policies / inspect scoped facts]
    Read --> Observe[Return observations to model]
    Observe --> Model
    Model --> Verify[Verify draft proposal]
    Verify -->|Missing evidence or policy failure| Model
    Verify -->|Exact draft passes| Save[Save investigation and trace]
    Save --> Human[Human review]
    Human -->|Approve| Ticket[Create one local review ticket]
    Human -->|Reject| Stop[Record rejection]
```

The model chooses tools based on observations. Python validates and executes requests. The model cannot select another customer account or invoke arbitrary shell, SQL, payment, or account-write tools.

`verify_case` checks both the reply and review reason against cited evidence: invoice amounts and counts, account plan and lock state, export eligibility, service status and region, identifiers, and recognized prohibited action claims. Failed checks return specific feedback to the model. These deterministic English rules do not establish full semantic correctness. See [Evidence verification](VERIFICATION.md) for coverage and limits. `complete_case` accepts only the exact verified draft after the latest evidence or plan change.

The loop permits **16 tool calls**, checks a **180-second** wall-clock budget between calls, and uses configurable workers (**two by default**) behind a persistent queue. The wall-clock check is not a hard cancellation deadline for an in-flight provider request. Transient Gemini HTTP 500/502/503/504 errors receive up to three total attempts with bounded backoff. Retries do not replay local tool actions.

## Tests and evaluation

```sh
ruff check .
python3 -m unittest discover -s tests -v
python3 scripts/benchmark_injection.py
# Browser and accessibility checks
npm install --no-save --no-package-lock playwright@1.58.2 axe-core@4.11.1
npx playwright install chromium firefox webkit
python3 scripts/serve_qa.py &
qa_pid=$!
for engine in chromium firefox webkit; do
  RELAY_QA_BROWSER=$engine node tests/browser_regressions.cjs
done
kill "$qa_pid"
python3 evals.py
python3 scripts/check_publish.py
python3 scripts/benchmark_jobs.py --jobs 50 --workers 4
```

Tests cover routing, input validation, tool boundaries, verification feedback and invalidation, provider metadata replay, connection failures, and approval transactions. The demo evaluator includes **10 cases**, checking routing, required citations, verification, and absence of unapproved tickets.

With provider credentials configured in the evaluation process:

```sh
python3 evals.py --live --limit 1
```

Live evaluation consumes quota. These checks **do not measure full semantic answer accuracy** or establish prompt-injection resistance. A user-reported Gemini tool-call connection check succeeded; a complete live quality benchmark has not been independently verified.

## Agent quality evaluation

A separate quality suite contains 82 synthetic cases, including poisoned workspace policies and contradictory customer claims, with fixed development and test splits. It reports action/tool checks, evidence coverage, injection-signal counts, clarification and abstention text proxies, latency, and returned tokens. Companion CSV files support human review of groundedness and response usefulness.

```sh
python3 evals.py --validate
python3 evals.py --suite quality --split dev --output reports/demo-dev.json
python3 evals.py --suite quality --live --provider gemini --prompt-key --split test --output reports/live-test.json
```

Use development cases for tuning and reserve test cases for a frozen configuration. Automatic scores are not semantic answer accuracy. Generated reports remain local in the ignored reports directory. See [evaluation reference](EVALUATION.md).

## Project structure

```text
supportops/       Agent loop, providers, tools, verification, safety signals, HTTP API (api.py)
  storage/        Store mixins: history, policies, job queue, reviews and delivery outbox
  connectors/     Optional integrations: Stripe Sandbox, Zendesk pilot, ticket outbox and sandboxes
web/             HTML, CSS and the ES-module workspace (web/js)
data/            Fictional policies, accounts, service status
tests/           Unit and mocked-provider tests
scripts/         Publication checks
docs/            Workflow, setup, retrieval, verification and recovery
server.py        Local stdlib adapter over supportops/api.py
app.py           Hosted Flask app registering the same routes natively
run_live.py      Hidden key prompt and connection check
evals.py         Demo/live evaluation CLI
```

## HTTP API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/config` | Provider availability and fixture accounts; no credentials |
| GET | `/api/runs?limit=20&before=<id>` | Paginated summaries and next cursor |
| GET | `/api/health` | Worker configuration, queue counts, and local ticket count |
| GET | `/api/stats` | Case counts by status for the signed-in workspace |
| GET | `/api/runs/{id}` | Saved investigation, evidence, plan, trace |
| POST | `/api/runs` | Queue an investigation; returns 202. Include a unique `request_id` for duplicate protection |
| POST | `/api/runs/{id}/retry` | Start a new linked run for a failed/interrupted investigation |
| POST | `/api/runs/{id}/decision` | Submit an approve or reject decision. An approval can include an optional `edited_summary` |

## Scope and limitations

- **Demo mode is scripted.** Only live mode uses LLM-selected tools.
- The public examples use synthetic data. An authorized pilot can connect a workspace Stripe sandbox and a Zendesk test queue.
- Hosted approval delivers to the built-in help-desk sandbox by default. For imported pilot tickets, approval writes a private note to the original Zendesk ticket. Payment tools are read-only.
- BM25 is the offline default. Optional semantic/hybrid retrieval uses Gemini embeddings; comparative live relevance is not yet measured. See [retrieval strategies](RETRIEVAL.md).
- Verification is **mechanical**, not proof that every claim is supported.
- Completed live exchanges are saved privately and can resume on the same run after failure or interruption when configuration and budgets match. Fresh-run retry remains separate; see [conversation recovery](RECOVERY.md).
- Loopback mode supports a single local user. The hosted workspace requires sign-in for saved cases and approvals. The fixed two-invoice comparison is public.

Credentials, runtime databases, local screenshots, caches, and private configuration are excluded from publication. A tracked-file allowlist and credential-pattern scan run in CI. Pattern scanning is defense in depth, not a guarantee of detecting every possible secret.

## Improvement roadmap

This iteration adds persistent queued jobs, saved progress, retry, and paginated history. See [scaling and API migration](SCALING.md).

Remaining priorities include a frozen live run on the full test split and an independently written injection benchmark.

See the [execution workflow](WORKFLOW.md) and [external setup guide](EXTERNAL_SETUP.md).

Optional approved-ticket delivery uses a durable outbox, bounded retries, and an idempotent local HTTP service. Start it with `python3 scripts/run_sandbox.py`; see [ticket delivery](TICKETING.md) for setup, approval behavior and recovery.

Live conversations can resume from private, atomic checkpoints without re-running committed tools. Original budgets, exact-proposal verification and human approval remain enforced; see [conversation recovery](RECOVERY.md).

## Try the invoice comparison

[Open the two-invoice demo](https://relay-support-desk-ruby.vercel.app/demo). The same complaint runs through the scripted investigation against two synthetic ledgers. Expand the records to see why the cases take different routes. The public comparison works without an account or provider key.

Signed-in reviewers can inspect findings, uncertainty and the proposed next step. **Edit reply** preserves the original model draft and records the reviewer’s approved wording in the delivery. Recognized factual contradictions are checked against the cited evidence. The single-workspace billing and Zendesk pilot is configured separately in [ticket delivery](TICKETING.md). See the [paired evaluation](EVALUATION.md) to reproduce the comparison locally.

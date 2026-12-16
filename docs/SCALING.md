# Persistent background investigations

The local server submits work to a SQLite-backed queue and returns HTTP 202 immediately. Configurable workers investigate in the background. Browser progress polling does not keep the submission request open, and the most recently selected run is restored after a page reload.

## Run locally

```sh
RELAY_WORKERS=4 RELAY_QUEUE_CAPACITY=100 PORT=8001 python3 run_live.py
```

- `RELAY_WORKERS`: 1–16 per server process, default 2. Increasing workers also increases provider request concurrency; it does not increase your model quota.
- `RELAY_QUEUE_CAPACITY`: 1–5000 queued plus running jobs, default 100. Full queues reject new submissions with HTTP 429.
- `RELAY_DB_PATH`: optional SQLite path, default `data/supportops.sqlite3`. Use a separate path for independent local workspaces.

SQLite WAL and indexed queue/history queries reduce contention and avoid loading every completed trace for history lists. Transactions claim one job at a time. Claims use a worker owner and a 90-second lease renewed every 10 seconds. A stale owner cannot save a completed proposal after losing its lease.

## Failure recovery

- Queued jobs are persistent and can be picked up after a restart.
- Every completed tool call saves its trace, evidence, plan, verification, token totals, and duration.
- A normal provider failure marks the run `failed`; saved steps remain inspectable.
- A crashed worker's job becomes `interrupted` after its lease expires and a worker scans the queue. This may take around 90 seconds. Heartbeats do not revive expired leases.
- **Retry starts a new run** linked by `retry_of`. It begins a fresh conversation and does not replay a previous approval; the separate resume endpoint continues compatible saved live work on the same ID. The previous trace is retained.
- Live provider exchanges and tool state are saved in a private checkpoint table. Explicit resume continues a compatible failed/interrupted live run; no automatic crash replay or approval replay is performed. See [conversation recovery](RECOVERY.md).

Approval is possible only for `awaiting_approval` runs. Existing repeated approvals still return the same local ticket. Queued, running, failed, and interrupted runs cannot create tickets.

## API changes

### Submit

`POST /api/runs` now returns **202** with a queued run instead of 201 with a finished answer.

```json
{"message":"API timeout","account_id":"acct_demo","mode":"demo","request_id":"client-generated-unique-id"}
```

Use the same `request_id` when retrying the same HTTP submission. The server returns the same run. Reusing the key for different input returns 400. If omitted, the server generates a key and cannot deduplicate a later client retry.

### Observe

`GET /api/runs/{id}` returns the current snapshot. Check `status` and `version`; the answer is null until completion. The UI polls every 1.5 seconds, or 5 seconds in a hidden tab. This is polling, not SSE streaming.

### History

`GET /api/runs?limit=20&before=<run-id>` returns `{ "items": [...], "next_cursor": "..." }`. Items contain compact metadata. Fetch an individual run for full evidence and trace. Limits are 1–100; ordering uses timestamp and ID for stable cursor pagination.

### Retry

`POST /api/runs/{id}/retry` with a new `request_id` creates a fresh investigation only for a failed/interrupted parent. Repeating that retry key returns the same child.

### Health

`GET /api/health` provides queue-state counts, configured worker count/capacity, and ticket count without customer messages or credentials. It is a local diagnostics endpoint, not an authenticated production monitoring service.

## Load check

```sh
python3 scripts/benchmark_jobs.py --jobs 50 --workers 4
```

One local deterministic run completed 50/50 jobs with four workers, all step traces saved, and zero unapproved tickets. Wall time was 0.454 seconds and enqueue p95 was 3.213 ms on the development machine. These figures exclude model and HTTP latency and are not a production capacity or live-AI throughput claim. Run the script on your own machine to reproduce the measurement.

## Remaining production requirements

This improves concurrency on a local machine. It does not turn the standard-library HTTP server or SQLite into a distributed multi-tenant service. Before internet deployment: add a production server, authentication and tenant authorization, provider-aware rate limits, hard request deadlines, log/trace retention, and a managed database/queue. Do not share SQLite over network filesystems. Different server processes sharing a database share queued work. Live jobs record their selected provider and are claimed only by workers with credentials configured for that provider; demo-only workers leave live work queued. Independent workspaces should still use separate databases.

### Resume a live conversation

`POST /api/runs/{id}/resume` with a stable `request_id` requeues compatible failed/interrupted live work on its existing ID. Original tool/model-request/time budgets apply, and every worker claim has a distinct lease owner. Private conversation state and public progress commit atomically; only public progress is returned by the API. See [recovery](RECOVERY.md) for compatibility, privacy and ambiguous in-flight behavior.

## Hosted recovery

The hosted Flask service uses PostgreSQL. The browser requests immediate processing and allows small process requests to finish during navigation. As a fallback, GitHub Actions requests a recovery pass at minutes 13 and 43 UTC each hour. GitHub can delay or skip scheduled jobs, so this interval is a target. The workflow uses a short-lived OIDC token with the production endpoint as its audience. Set `RELAY_RECOVERY_REPOSITORY_ID` to the numeric GitHub repository ID and configure the production origin. The server also checks the workflow path and main branch. Other deployments must change the pinned workflow identity and URL before enabling the worker.

### Independent worker

On a persistent host, install `requirements.txt` and run `python scripts/recovery_worker.py` under a process supervisor. Supply the same `DATABASE_URL`, `RELAY_PUBLIC_ORIGIN`, provider and delivery settings as the hosted application through the host's secret manager. The worker processes real queued work in the configured database. Start with a separate staging database and synthetic cases. Deploying the web application alone does not start this process.

The worker runs immediately and waits 60 seconds between passes. An external timer can instead invoke it with `--once`. Exit code 1 indicates a completed pass with a delay of at least 45 minutes. Exit code 2 indicates an execution error. Scheduled GitHub runs also report a late pass as a failure after processing work.

Monitor `GET /api/recovery/health` from an independent uptime service. It returns 503 before the first successful pass, when checks fail, or when the heartbeat, oldest queued investigation or pending delivery reaches 45 minutes. Otherwise it returns 200. The public response omits case details and metrics. Use `python scripts/recovery_worker.py --check` for aggregate timings and the maximum completed gap over the past 48 hours. A successful check describes current health only. The database retains four days of pass timing data.

Before relying on the schedule, monitor for 48 hours from the first successful pass. Check for gaps of 45 minutes or more, including the time since the last pass. Close the originating tab after submitting a synthetic investigation, confirm it reaches review, approve it and close the tab again. Verify that the sandbox receives exactly one ticket across subsequent passes.

### Processing limits

Each pass attempts up to 12 due deliveries and 12 queued investigations. It stops claiming new deliveries after 30 seconds and new investigations after 35 seconds. An active job may take longer. Interactive and scheduled requests share lease and concurrency limits. An expired investigation becomes interrupted and requires explicit recovery. Delivery retries require prior approval and reuse the receipt key. No review decision is made by the scheduler.

Manual workflow runs exercise a single synthetic investigation and its sandbox delivery in temporary SQLite storage. The reported duration measures processing only. It excludes scheduler latency and never uses customer cases or live models.

CI exercises Unicode search, ownership, competing claims, lease expiry and delivery retries on SQLite and PostgreSQL 18. Set `RELAY_TEST_DATABASE_URL` only to a disposable PostgreSQL instance. Each test creates and removes its own schema. Set `RELAY_PREVIOUS_SOURCE` to a trusted prior checkout to test reopening an older SQLite store. CI pins the previous public revision. PostgreSQL 18 supports Unicode case folding with the built-in `pg_unicode_fast` collation. Earlier PostgreSQL versions use normalized lowercase and can differ on characters such as ß.

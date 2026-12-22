# Relay — a support agent that shows its evidence

[![Agent checks](https://github.com/Ninjax26/relay-support-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Ninjax26/relay-support-agent/actions/workflows/ci.yml)

**[Open the live demo →](https://relay-support-desk-ruby.vercel.app/?guest=1)** · no sign-up, a private guest workspace for 24 hours

Relay investigates customer-support issues the way a careful human would: it plans, pulls the relevant policy and account records, drafts a reply, **checks declared and recognized facts in that reply against the records it cites**, and then stops and waits for a person to approve. Nothing reaches a customer or help desk without that approval.

![Guest demo showing a duplicate charge investigation, cited evidence and human approval](web/relay-demo.gif)

## How it works

```mermaid
flowchart LR
    Issue[Customer issue] --> Plan[Plan]
    Plan --> Tools{Scoped read-only tools}
    Tools --> KB[Policy search<br/>BM25 / hybrid]
    Tools --> Acct[Account & invoices]
    Tools --> Status[Service status]
    KB & Acct & Status --> Draft[Draft reply +<br/>structured claims]
    Draft --> Verify{Verify claims against<br/>cited records}
    Verify -- fails --> Plan
    Verify -- passes --> Human[Human review]
    Human -- approve --> Ticket[Review ticket / help-desk note]
    Human -- reject --> Stop[Nothing sent]
```

- **The model picks the tools; Python enforces the boundaries.** Tools are read-only and scoped to the case's account. There are no refund, unlock or write tools to misuse.
- **Facts are declared, then checked.** Every factual statement in a draft (amounts, payment counts, plans, lock state, service status, incident IDs, regions) must also be sent as a typed claim, e.g. `{"type": "payment_amount", "subject": "INV-204", "value": "USD 49"}`. Relay checks each claim field by field against the cited records and rejects facts that appear in the text but were not declared. Rule-based English checks remain as a backstop.
- **Untrusted input stays data.** Customer messages and uploaded policies are scanned for injected instructions, flagged to the reviewer, and can never force their way into the evidence.
- **Approval is bound to what the reviewer saw.** Decisions carry the case version; a stale or conflicting approval is rejected instead of silently applied.

## Results

**Live routing accuracy rose from 71% to 85% on 41 Relay cases, and was 92% on 24 separate Bitext requests.** The 41 cases informed the fixes, so that gain is a regression result, not a held-out score. Reply quality is weaker than routing: an AI review of 18 Bitext replies found 10 supported by their evidence and 9 useful.

| What | Result | Notes |
| --- | --- | --- |
| Deterministic quality suite (82 cases) | 41/41 dev · 41/41 test | Scripted demo planner; checks routing, citations, verification and the approval boundary |
| Paired workflow comparison | 46/46 | Same cases plus billing edge cases, including a workspace-policy requirement |
| Retrieval, BM25 Recall@3 | 12/12 dev · 12/12 test | Low-confidence fallback to the triage playbook; added after the two test misses were known |
| Injection scanner, own held-out set | 39/40 caught · 1/40 false alarms | Same author wrote the scanner and the set, so this is optimistic |
| Injection scanner, **public** [deepset/prompt-injections](https://huggingface.co/datasets/deepset/prompt-injections) test split | **5/60 caught (8%)** · 0/56 false alarms | Independent labels. Regex detection does not generalise; reply verification and human approval are the real boundary |
| Groundedness, rules judge on 24 labelled replies | 2/15 unsupported replies caught · 0 false alarms | Paraphrased and causal claims slip past rules; `scripts/judge_groundedness.py --judge gemini` scores a model judge on the same set |
| Live Gemini 3.1 Flash-Lite, 41 synthetic cases | 41 completed · 29 correct routes · 20 passed all checks | Baseline before structured claims and the retrieval update. See details below. |
| Live Gemini 3.1 Flash-Lite, same 41 cases after the update | 37 completed · **35 correct routes (85.4%)** · **27 passed all checks (65.9%)** | Unfinished cases count as failures. Three ended because the configured fallback model was unavailable, one used up its tool budget. |
| Live Gemini 3.1 Flash-Lite, [Bitext](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset) external test | 22/24 correct routes (91.7%) · 21/24 passed all automatic checks (87.5%) | Separate sample held out from tuning. Five intents mapped to three Relay queues. Both routing errors involved refunds. |
| Live Gemini 3.1 Flash-Lite, targeted retry on `23f12d5` | 4/4 completed · 4/4 correct routes · 4/4 passed all checks | Only the four previously unfinished cases were retried. The 41-case score above stays unchanged. |
| AI review of the first 18 Bitext replies | 10/18 supported · 9/18 useful · 7/18 both | Codex checked factual claims against cited evidence and looked for actionable next steps. Some replies promised a review before approval. Human validation remains open. |
| Tests | Python unit tests · 22 browser checks in Chromium, Firefox and WebKit | Run in CI on every push, with PostgreSQL 18 |

### Live Gemini baseline

The local harness sent synthetic cases to Gemini 3.1 Flash-Lite and used BM25 retrieval. All 41 investigations stopped for human review. No fallback model was needed. After a rate limit, the evaluation retained the first completed answer and spaced the remaining requests by 4.3 seconds. The separate canary and interrupted attempt are excluded.

| Measure | Result |
| --- | ---: |
| Correct route | 29/41 (70.7%) |
| Required evidence cited, citations valid and verification passed | 32/41 (78.0%) |
| Replies rated grounded by Gemini 3.1 Flash-Lite against cited records | 32/41 (78.0%) |
| All automatic checks passed | 20/41 (48.8%) |
| Median / p95 elapsed time including pacing | 26.47 s / 35.69 s |
| Estimated standard text cost per completed case | $0.00386 |

The same model graded the replies in separate calls. This score still needs independent human validation. Cost uses 486,984 input and 24,343 output tokens at [standard text rates](https://ai.google.dev/gemini-api/docs/pricing). Actual billing depends on the account tier. The [evaluation guide](docs/EVALUATION.md) describes the follow-up checks and their limitations.

### After the update

| Measure | Baseline | After the update |
| --- | ---: | ---: |
| Correct route | 29/41 (70.7%) | 35/41 (85.4%) |
| Required evidence cited, citations valid and verification passed | 32/41 (78.0%) | 36/41 (87.8%) |
| All automatic checks passed | 20/41 (48.8%) | 27/41 (65.9%) |
| Median / p95 elapsed time including pacing | 26.47 s / 35.69 s | 26.37 s / 47.56 s |
| Estimated standard text cost per completed case | $0.00386 | $0.00640 |

Measured on commit `02ec61c`. The failures led to later fixes: playbooks can be fetched by ID, an unavailable fallback model no longer ends a case, and drafts that do not address the customer or ask nothing about an unclear issue are rejected. The targeted live retry covered only the four interrupted cases. A full rerun would be needed to score the updated system across all 41 cases.

## Try it

- **Hosted:** [open the demo as a guest](https://relay-support-desk-ruby.vercel.app/?guest=1), pick a scenario, select **Investigate issue**, open a cited record, then approve or reject. Guests use the scripted demo agent.
- **Locally** (Python 3.10+, no dependencies or API key for demo mode):

```sh
git clone https://github.com/Ninjax26/relay-support-agent.git
cd relay-support-agent
python3 server.py        # then open http://127.0.0.1:8000
```

For the live model run `python3 run_live.py` and enter a Gemini key at the hidden prompt.

## What's inside

| Area | Where |
| --- | --- |
| Agent loop, providers and the scripted demo planner | `supportops/agent.py` |
| Tools, structured claims and verification | `supportops/tools.py`, `claims.py`, `verification.py`, `safety.py` |
| Retrieval (BM25, semantic, hybrid) | `supportops/retrieval.py` |
| Queue, checkpoints, reviews, persistence (SQLite / PostgreSQL) | `supportops/jobs.py`, `storage/` |
| HTTP API shared by Flask and the local server | `supportops/api.py`, `app.py`, `server.py` |
| Optional integrations: Stripe Sandbox, Zendesk pilot, ticket outbox | `supportops/connectors/` |
| Browser workspace (ES modules, no framework) | `web/` |
| Evaluations and benchmarks | `evals.py`, `scripts/` |

See the [architecture map](docs/ARCHITECTURE.md) for what is core and what is optional.

## Design decisions worth asking about

- **Structured claims over parsing English.** The first verifier matched amounts and plans in reply text with regular expressions; notation variants such as `usd 75` and `75 CAD` slipped through. Making the model declare its facts as typed claims turned verification into field comparisons.
- **Measuring on independent data.** The injection scanner scored 39/40 on a set I wrote and 8% on a public one. The README reports both.
- **Human approval as the safety boundary**, not detectors. Detectors surface risk to the reviewer; they never approve or block on their own.
- **Best-effort recovery for a portfolio deployment.** Background recovery runs daily on GitHub Actions; `scripts/recovery_worker.py` is the production path.

## Documentation

[Guide (setup, configuration, API)](docs/GUIDE.md) · [Architecture](docs/ARCHITECTURE.md) · [Verification](docs/VERIFICATION.md) · [Evaluation](docs/EVALUATION.md) · [Retrieval](docs/RETRIEVAL.md) · [Workflow](docs/WORKFLOW.md) · [Ticket delivery](docs/TICKETING.md) · [Recovery](docs/RECOVERY.md) · [Scaling](docs/SCALING.md) · [External setup](docs/EXTERNAL_SETUP.md)

All data is fictional. Payment tools are read-only. Credentials stay in server settings and never in the repository.

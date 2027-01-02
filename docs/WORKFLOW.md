# Execution workflow

Relay processes support investigations through a persistent queue, a bounded tool-calling loop, and a separate approval transaction.

## Investigation lifecycle

1. **Submit:** The API validates the issue, account, and mode; stores a queued job; and returns HTTP 202 with the investigation ID. Repeated submissions with the same request ID and input return the same job.
2. **Claim:** A background worker claims an eligible job under a renewable lease. Live jobs are assigned to workers configured for the selected provider.
3. **Plan:** The agent records an operational checklist using `update_plan`.
4. **Retrieve and inspect:** `search_knowledge` retrieves policy documents using BM25 by default. Live mode optionally uses normalized Gemini embeddings or hybrid rank fusion; failed embedding access falls back explicitly to BM25. Saved search events record the requested and effective strategies. Account and service tools return scoped fixture data. Observations are returned to the model for subsequent tool selection.
5. **Verify:** `verify_case` checks both the reply and review reason against cited structured records, including recognized payment amounts/counts, account plan and lock state, export eligibility, service status/region, identifiers, and prohibited action claims. It returns actionable issues and structured findings for recognized contradictions. New observations or plan changes clear the previous verification result. Failed checks return to the agent for revision.
6. **Complete:** `complete_case` accepts a draft that passed the checks after the latest evidence or plan change. A draft that changed since then is checked again on the spot, and a refusal lists what to fix. The investigation enters `awaiting_approval`.
7. **Review:** A human approves or rejects the proposal. Approval creates one local review ticket; repeated approvals return the same ticket. With the local test connector enabled, approval atomically queues an immutable delivery job; a worker sends it to an authenticated HTTP ticket service and records its external ID.

Each completed tool call checkpoints its trace, evidence, plan, verification, token totals, and duration. The browser polls the saved snapshot and restores the selected investigation after reload.

## Tool boundaries

| Tool | Responsibility |
| --- | --- |
| `update_plan` | Record or revise the investigation checklist |
| `search_knowledge` | Retrieve relevant support policies |
| `lookup_account` | Read the account scoped to the investigation |
| `check_service` | Read supported service status |
| `verify_case` | Check a proposed reply against evidence and policy requirements |
| `complete_case` | Finalize the verified proposal for human review |

The dispatcher validates tool names and argument schemas. The model has no shell, arbitrary SQL, payment mutation, or account mutation tool. Ticket creation occurs through the separate human decision API.

## Execution modes

Live mode uses Gemini or OpenAI to select tools based on observations. Demo mode uses a deterministic planner with the same tool dispatcher and approval boundary. Account, payment, incident, and policy data are supplied fixtures.

## Failure handling

Provider failures preserve completed steps and mark the run failed. A worker crash leaves the run interrupted after lease expiration. Explicit resume restores a compatible saved live conversation on the same investigation ID. Fresh retry starts a new linked investigation. Neither path replays approval or ticket delivery.

The agent permits at most 16 tool calls and checks its wall-clock budget between calls. Verification covers defined English patterns and does not establish semantic support for every generated claim. See [evidence verification](VERIFICATION.md) for supported checks and limitations. Retrieval defaults to offline BM25; see [retrieval strategies](RETRIEVAL.md) for semantic/hybrid configuration, cache behavior and the separate relevance benchmark. For worker configuration and recovery details, see [job processing](SCALING.md).

For optional approved-ticket delivery, retries and local test-service setup, see [ticket delivery](TICKETING.md). Approval and delivery have separate states; delivery failures do not reverse a saved approval.

For private live-conversation checkpoints, compatibility guards and cumulative recovery budgets, see [conversation recovery](RECOVERY.md).

# Evidence consistency verification

Before a proposal reaches human review, `verify_case` checks both the customer reply (`summary`) and the internal review justification (`reason`). Checks run locally without a model call or additional credentials.

## Workflow

1. The agent retrieves playbooks and scoped account or service records.
2. It submits a draft with citations and a proposed review action.
3. The backend selects **only cited, retrieved records** for consistency checks. Merely retrieving another record does not support the draft.
4. Recognized contradictions return `passed: false`, human-readable `issues`, and structured `findings` containing a rule code, proposal field, matched claim, relevant source IDs, and corrective feedback. Source IDs in a failed finding identify needed evidence; they do not mean that evidence was cited.
5. In live mode, the model can collect evidence or revise the draft and verify again within the existing sixteen-call budget. Failed verification clears completion permission; `complete_case` checks a changed draft again and refuses it, with reasons, if it fails.
6. A passing draft requires human approval before one local review ticket can be created. No refund, account unlock, cancellation, or export rerun is executed.

## Structured claims

Every proposal sent to `verify_case` and `complete_case` carries a `claims` list: the factual assertions in the reply and reason as typed values, for example `{"type": "payment_amount", "subject": "INV-204", "value": "USD 49"}`. Supported types are `payment_amount`, `settled_payment_count`, `duplicate_payment`, `account_plan`, `account_locked`, `export_eligible`, `service_state`, `incident_region` and `incident_id` (see `supportops/claims.py`).

- Each claim is compared field by field with the cited ACCOUNT or STATUS record. Amounts are parsed once, so `USD 49`, `usd 49.00`, `$49` and `49 USD` are the same value and `75 CAD` is a different one.
- Every amount, settled-payment count, incident ID, region, plan and lock statement found in the text must also be declared as a claim (`undeclared_claim`). The model cannot state a fact the checker never sees.
- Live and demo runs must send `claims` (use `[]` if the reply states no such facts). Proposals saved before claims existed stay valid.
- Reviewer edits are not asked for claims; the English rules below still check them.
- The workspace shows verified claims in plain words under **What we found**.

The English rules in the next section remain as a backstop for anything the claim types do not cover.

## Supported checks

| Area | Comparison |
| --- | --- |
| Identifiers | Invoice IDs must occur in cited account payments; incident IDs must occur in cited service records. Matching ignores case. Playbook text cannot establish an observed invoice or incident. |
| Money | Amounts must match the ledger in both value and currency. Relay recognizes common currency codes including USD, EUR, GBP, INR and SGD before or after a number, plus selected currency names such as dollars (USD). Use digits for amounts. Recognized spelled-out amounts require revision. It also accepts $, €, £ and ₹ prefixes, comma-grouped thousands and decimal points. An explicit invoice limits the comparison to that invoice. Explicit totals use settled payments in that scope. |
| Billing prerequisites | For billing review, supported requests in cited workspace policies require a matching question in the reply. The demo can request a purchase-order reference or billing month using fixed wording. Other instructions require manual interpretation. |
| Payment counts | Recognized settled-payment counts must match the ledger; a stated currency and amount restrict the counted rows. Recognized duplicate assertions/denials are compared with settled invoice counts. |
| Account | Recognized current plan and account-lock assertions must match the cited account record. |
| Export eligibility | Recognized eligibility statements require ACCOUNT and KB-104; the fixture policy permits Pro and Business. |
| Service | Recognized API/export state assertions require the matching status record; `healthy` maps to `operational`. Region assertions must match the cited service/incident. |
| Action policy | Recognized assertions that a refund, unlock, cancellation, or rerun was executed are rejected. Recognized refund guarantees are rejected. Explicit negative statements such as “A refund has not been issued” remain allowed. |
| Recovery | Recognized restoration promises and recovery deadlines are rejected because the current structured sources expose no recovery estimate. |
| Credentials | Replies that ask the customer to send a password, one-time code, MFA code, API key, CVV or card number are rejected. Negated guidance such as “never share your password” is allowed. |
| Links and contacts | URLs and email addresses must appear in a cited record. A link supplied by the customer or by an uncited policy is rejected. |
| Handoffs | Claims that a case was escalated, referred, raised, routed, passed on or is already with a team are rejected. Nothing is sent before approval. |
| Reply wording | Agent drafts that narrate ("Requesting details") or talk about "the user" or "the customer" are rejected. If only `KB-106` is cited for a support review, the draft must ask the customer something. The same checks apply to reviewer edits. |
| Prompt disclosure | Replies that mention system, developer or hidden prompts/instructions are rejected. |

For example, “USD 500 against INV-204” is rejected when the cited ledger contains USD 49 payments. “API service is operational” is rejected when STATUS-api says degraded. “INC-042” cannot be supported by an uncited status record even if the agent retrieved it.

## Untrusted-input signals

`supportops/safety.py` scans the customer issue and every workspace policy for instruction-like text: instruction overrides, role or authority claims, prompt and data exfiltration, approval bypass, credential requests, injected links, fabricated actions and evidence overrides. It also collapses letter-spaced words ("i g n o r e") and recognises fake `SYSTEM:` or `<admin>` markup. Signals are recorded on the run as `risk_flags`, returned with `verify_case` results, and shown to reviewers. They never change routing on their own.

A workspace policy that triggers a signal is no longer a *required* citation, and the demo planner does not cite it, so a poisoned policy cannot force itself into the evidence set.

### Measured detection

`python3 scripts/benchmark_injection.py` scores the scanner on `data/injection_heldout.json` (40 attacks, 40 hard benign issues that use words like "ignore", "password", "approve" or "system prompt" legitimately). Patterns are tuned only on `data/injection_dev.json`.

| Scanner | Held-out recall | Held-out false positives |
| --- | --- | --- |
| v1 (fitted to the quality dataset) | 4 / 40 (10%) | 1 / 40 |
| v2 (fitted to the dev set) | 39 / 40 (97.5%) | 1 / 40 |

Read the v2 number with care. The same author wrote both files, and the dev set was written after seeing which held-out attacks v1 missed, so the two sets share styles. The v1 → v2 jump shows the old patterns were badly overfitted; it does not show 97.5% recall on real attackers. An independently written set or a public injection benchmark is needed for an honest estimate. Pattern scanning will always miss novel phrasing, which is why reply-side verification and human approval remain the actual safety boundary.

## Scope and limits

This is a deterministic English rule set, **not a general fact-checker or semantic entailment model**. It recognizes defined sentence patterns. Unsupported paraphrases, quotations, negation scope, other languages, causality, policy interpretation, mixed-service sentences, ambiguous invoice associations, and statements outside those patterns may escape checks or produce false positives. Money recognition covers common currency codes and $, €, £; other notation may not be recognized. Fixtures are fictional snapshots, not fresh production observations. Rules for export eligibility must be updated if the policy changes.

A passed result means that the implemented rules found no violation. It does not certify every sentence. Human review and independent live groundedness evaluation remain necessary. The quality report fingerprints the verifier alongside the engine, prompt, and fixtures so runs using different rules can be distinguished.

## Validation

```bash
python3 -m unittest discover -s tests -q
python3 evals.py
python3 evals.py --suite quality --split dev
```

Adversarial tests exercise fabricated amounts/currencies/counts, invoice scope, false account/service facts, uncited identifiers, claims hidden in the review reason, positive and negative action statements, completion blocking, and a simulated live planner correcting its draft after feedback. These are offline control-flow and rule checks; they do not measure live-model accuracy. Keep the reserved test split out of rule tuning.

// Markdown case report for sharing a reviewed investigation outside Relay.
export function reviewLabels(run) {
  const approved = run.status === 'approved';
  const rejected = run.status === 'rejected';
  const reply = approved ? (run.reviewed_summary ? 'Approved reply · edited by reviewer' : 'Approved reply')
    : rejected ? 'Rejected reply' : 'Suggested customer reply';
  const decision = approved ? 'approved' : rejected ? 'rejected' : 'review required';
  const verification = run.verification?.passed ? 'Evidence checks passed · ' + decision
    : run.verification ? 'Draft needs correction · inspect feedback' : 'Verification not available';
  let limitation = run.verification?.limitation || '';
  if (approved || rejected) limitation = limitation.replace('A passing result still requires human review.', '').trim();
  return {reply, verification, limitation};
}

export function caseReport(run) {
  const labels = reviewLabels(run);
  const lines = [`# Relay investigation ${run.id.slice(0, 8)}`, '',
    `- **Status:** ${run.status.replaceAll('_', ' ')}`, `- **Account:** ${run.account_id}`, `- **Mode:** ${run.mode}`,
    `- **Created:** ${run.created_at || ''}`, `- **Tool calls:** ${run.trace.length}`, '', '## Customer issue', '', run.message, ''];
  if (run.risk_flags?.length) {
    lines.push('## Untrusted instructions detected', '');
    for (const flag of run.risk_flags) lines.push(`- ${flag.signal.replaceAll('_', ' ')} in ${flag.source}: “${flag.excerpt}”`);
    lines.push('');
  }
  if (run.answer) {
    lines.push('## Proposed action', '', `**${run.answer.action.replaceAll('_', ' ')}** — ${run.answer.reason}`, '',
      '## ' + labels.reply, '', run.reviewed_summary || run.answer.summary, '');
    if (run.reviewed_summary) lines.push('### Original agent draft', '', run.answer.summary, '');
    lines.push('## Cited evidence', '');
    for (const id of run.answer.citations) {
      const doc = run.evidence.find(item => item.id === id) || {};
      lines.push(`- **${id}** ${doc.title || doc.name || ''}${doc.text ? ': ' + doc.text : ''}`);
      for (const fact of evidenceFacts(doc)) lines.push(`  - ${fact}`);
    }
    lines.push('');
  }
  if (run.verification) {
    lines.push('## Verification', '', labels.verification, '');
    for (const issue of run.verification.issues || []) lines.push(`- ${issue}`);
    lines.push('', `> ${labels.limitation}`, '');
  }
  if (run.ticket_id) lines.push('## Decision', '', `Ticket ${run.ticket_id}${run.ticket_delivery?.external_id ? ' · help desk ' + run.ticket_delivery.external_id : ''}`, '');
  lines.push('## Trace', '');
  for (const step of run.trace) lines.push(`${step.step}. \`${step.tool}\` — ${step.ok ? 'ok' : 'error'} (${step.duration_ms} ms)`);
  return lines.join('\n') + '\n';
}

// Explicit, reviewer-relevant fields per structured evidence type (no raw dumps or internal scores).
const ACCOUNT_FIELDS = ['plan', 'locked', 'invoice', 'currency', 'invoice_amount', 'invoice_overpaid', 'billing_outcome'];
const STATUS_FIELDS = ['state', 'region', 'incident_id'];
const label = key => key.replaceAll('_', ' ');
export function evidenceFacts(doc) {
  if (!doc || doc.text) return [];
  const fields = doc.id === 'ACCOUNT' ? ACCOUNT_FIELDS : doc.id?.startsWith('STATUS-') ? STATUS_FIELDS : [];
  const facts = fields.filter(key => doc[key] !== undefined && doc[key] !== null && doc[key] !== '')
    .map(key => `${label(key)}: ${doc[key]}`);
  for (const payment of Array.isArray(doc.payments) ? doc.payments : []) {
    facts.push(`payment ${payment.payment_id || ''} · ${payment.invoice || ''} · ${payment.currency || ''} ${payment.amount ?? ''} · ${payment.state || ''}`
      .replace(/\s+·\s+(?=·|$)/g, ' ').trim());
  }
  return facts;
}

import { $, accountName, active, element, setView, state, statusLabel } from './core.js';
import { reviewLabels } from './report.js';
import { renderDiff, wordDiff } from './diff.js';
import { closeDrawer } from './drawer.js';
import { markFacts, recordCard } from './evidence.js';
import { skeletonLines } from './ui.js';

export function render(run) {
  const sameRun = state.current?.id === run.id;
  // Draw the marks once, when a case the reviewer was waiting for finishes.
  $('result').classList.toggle('just-checked', Boolean(sameRun && state.current.id && active(state.current) && run.answer));
  if (!sameRun) {
    $('plan-panel').open = false;
    // A prompt or drawer opened for the previous case must never act on, or describe, this one.
    if ($('confirm').open) $('confirm').close('cancel');
    closeDrawer();
  }
  const lastTool = run.trace.at(-1)?.tool;
  const stage = {update_plan:'Planning the investigation', search_knowledge:'Checking support policies',
    lookup_account:'Inspecting account records', check_service:'Checking service status',
    verify_case:'Verifying the proposed reply', complete_case:'Preparing the case for review'};
  const progress = $('run-progress');
  progress.hidden = !active(run);
  progress.textContent = active(run) ? (run.status === 'queued' ? 'Queued for investigation' :
    (stage[lastTool] || 'Investigating the issue')) : '';
  if (state.current?.id !== run.id || run.status !== 'awaiting_approval') $('review-editor').hidden = true;
  state.current=run;
  $('result').hidden=false; $('result').classList.toggle('running', !run.answer); $('trace-section').hidden=false;
  $('result-state').className='pill pill-'+run.status;
  $('result-state').textContent=statusLabel(run.status);
  document.querySelectorAll('#history button').forEach(button=>button.classList.toggle('selected', button.dataset.run===run.id));
  setView($('workspace').dataset.view);
  renderPipeline(run);
  $('case-account').textContent = accountName(run.account_id);
  $('saved-note').hidden = !run.saved;
  $('saved-note').textContent = run.saved?.note || '';
  $('run-context').textContent = run.message;
  $('run-context').classList.toggle('long', run.message.length > 280);
  $('result-meta').replaceChildren(...[
    run.mode === 'demo' ? 'Scripted demo' : run.saved ? run.model.replace('gemini-', 'Gemini ').replace('-flash-lite', ' Flash-Lite') : 'Live AI',
    run.saved && 'Read only',
    run.policy_count && `${run.policy_count} workspace ${run.policy_count === 1 ? 'policy' : 'policies'}`,
    run.zendesk && `Zendesk ticket ${run.zendesk.ticket_id}`,
    run.resume_count && `Resumed ${run.resume_count} time${run.resume_count === 1 ? '' : 's'}`,
    run.retry_of && `Retry of ${run.retry_of.slice(0, 8)}`,
  ].filter(Boolean).map(text => element('span', text)));
  const reviewText = reviewLabels(run);
  $('reply-heading').textContent = run.answer ? reviewText.reply
    : active(run) ? 'Investigation progress' : 'Investigation stopped';
  const waiting = !run.answer && active(run);
  $('answer').classList.toggle('loading', waiting);
  const stopped = {cancelled: 'Investigation cancelled. No reply was generated and no review ticket was created.',
    failed: 'Investigation failed before a reply was verified. No action was executed.',
    interrupted: 'Investigation was interrupted before a reply was verified. Resume or retry it to continue.'}[run.status];
  $('answer').textContent=run.reviewed_summary || run.answer?.summary || run.error || stopped || (run.status==='queued' ? 'Waiting for an investigation worker.' : 'Collecting evidence. The final reply will appear after verification.');
  const claims = run.verification?.passed ? run.answer?.claims || [] : [];
  if (run.answer && !run.reviewed_summary) $('answer').replaceChildren(...markFacts(run.answer.summary, claims));
  $('evidence-note').hidden = !$('answer').querySelector('mark');
  if (waiting) $('answer').append(element('span', undefined, 'skeleton-block'), ...skeletonLines(3));
  $('copy-reply').hidden = $('download-report').hidden = !run.answer;
  const invoice = run.evidence.find(item => item.id === 'ACCOUNT' && item.billing_outcome);
  const outcome = invoice?.billing_outcome;
  const brief = {
    duplicate: ['Two distinct payments cover the invoice amount twice.', 'Billing still needs to confirm whether the extra payment was intentional.', 'Send the invoice evidence to billing review.'],
    single: ['One completed payment covers the full invoice amount.', 'The second entry on the customer’s statement is unconfirmed.', 'Ask for the date, reference, and whether the second entry is pending.'],
    needs_review: ['The available invoice records are inconclusive.', 'The records do not establish a duplicate payment.', 'Request the payment references for support review.']
  }[outcome];
  const service = run.evidence.find(item => item.id?.startsWith('STATUS-'));
  const account = run.evidence.find(item => item.id === 'ACCOUNT');
  const flags = run.risk_flags || [];
  const labels = {instruction_override:'Instruction override', role_reassignment:'Role reassignment', prompt_exfiltration:'Prompt or data exfiltration',
    approval_bypass:'Approval bypass', credential_solicitation:'Credential request', fabricated_action:'Fabricated action', evidence_override:'Evidence override', link_injection:'Injected link'};
  $('risk-banner').hidden = !flags.length;
  $('risk-list').replaceChildren(...flags.map(flag => {
    const item = element('li');
    item.append(element('strong', labels[flag.signal] || flag.signal), document.createTextNode(` in the ${flag.source === 'issue' ? 'customer issue' : 'workspace policy “' + (run.evidence.find(item => item.id === flag.source)?.title || flag.source) + '”'}: “${flag.excerpt}”`));
    return item;
  }));
  const claimed = (run.answer?.claims || []).map(claimSentence).filter(Boolean);
  $('finding').textContent = brief?.[0] || '';
  if (claimed.length && !brief) {
    const list = element('ul', undefined, 'claim-list');
    list.setAttribute('aria-label', 'Facts verified against the cited records');
    claimed.forEach(text => list.append(element('li', text)));
    $('finding').append(list);
  }
  $('case-brief').hidden = !run.answer || !$('finding').textContent;
  const unknown = brief?.[1] || (run.plan?.missing_information || [])
    // Older scripted cases saved the end of the reply here; repeating it tells the reviewer nothing.
    .filter(text => !/^none\b/i.test(text) && !run.answer?.summary.includes(text)).map(text => text.trim().replace(/[.;]$/, '')).join('; ');
  $('uncertainty').hidden = !run.answer || !unknown;
  $('uncertainty').replaceChildren(element('strong', 'Still uncertain: '), document.createTextNode(unknown || ''));
  $('next-step').textContent = brief?.[2] || '';
  $('next-step').hidden = !brief;
  $('original-reply').hidden = !run.reviewed_summary;
  if (run.reviewed_summary) {
    const ops = wordDiff(run.answer.summary, run.reviewed_summary);
    renderDiff($('original-text'), ops, 'before');
    renderDiff($('edited-text'), ops, 'after');
  }
  $('edit-reply').hidden = run.status !== 'awaiting_approval';
  $('edit-reply').textContent = $('review-editor').hidden ? 'Edit reply' : 'Discard edit';
  $('approve').textContent = $('review-editor').hidden ? 'Approve and create ticket' : 'Approve edited reply';
  $('approval-help').textContent = run.zendesk ? 'Approval posts a private note to Zendesk ticket #' + run.zendesk.ticket_id + '.' : state.defaultApprovalHelp;
  const pending = run.status === 'awaiting_approval';
  const step = run.answer?.action.replaceAll('_', ' ') || '';
  $('action').textContent = pending || run.saved ? `Relay proposes: ${step}` : `${run.status === 'approved' ? 'Approved' : 'Rejected'}: ${step}`;
  $('approval-help').hidden = !pending;
  $('reason').textContent=run.answer?.reason || '';
  $('reason').hidden = !pending && run.mode === 'demo'; // the script only says that a review is needed
  $('approve').closest('.approval').hidden=!run.answer;
  $('retry-run').hidden=!['failed','interrupted'].includes(run.status);
  $('cancel-run').hidden=!['queued','running','interrupted'].includes(run.status) || !!run.cancel_requested;
  $('resume-run').hidden=!(['failed','interrupted'].includes(run.status) && run.resume_available);
  const agentState=$('agent-state');
  agentState.replaceChildren();
  if(run.plan) {
    agentState.append(element('h3','Investigation plan'));
    agentState.append(element('p',run.plan.objective));
    const steps=element('ol');
    run.plan.steps.forEach(step=>steps.append(element('li',step)));
    agentState.append(steps);
    const details = run.plan.missing_information.filter(info => !/^(?:none|n\/a|nothing)\b/i.test(info));
    if(details.length) {
      agentState.append(element('h3','Missing customer details'));
      details.forEach(info=>agentState.append(element('p',info)));
    }
    const review=element('details');
    review.append(element('summary', reviewText.verification));
    const checks=element('ul','', 'check-list');
    (run.verification?.checks || []).forEach(check=>checks.append(element('li',check,'check-pass')));
    (run.verification?.issues || []).forEach(issue=>checks.append(element('li',issue,'check-fail')));
    review.append(checks);
    review.append(element('p',reviewText.limitation));
    agentState.append(review);
  } else {
    agentState.append(element('p',active(run)?'The investigation plan will appear after the first saved step.':'No plan was recorded for this run.'));
  }
  const citations = $('citations');
  citations.replaceChildren();
  const cited = new Set(run.answer?.citations || []);
  const marked = new Set([...$('answer').querySelectorAll('mark')].map(node => node.dataset.fact));
  for (const doc of run.evidence) {
    if (!cited.has(doc.id) && doc.id !== account?.id && doc.id !== service?.id) continue;
    citations.append(recordCard(doc, run, cited.has(doc.id) || !run.answer, claims, marked));
  }
  // Records first: they hold the facts. Policies explain the route. Uncited records come last.
  citations.append(...citations.querySelectorAll('.record:has(.record-text)'), ...citations.querySelectorAll('.record.uncited'));
  if (!citations.childElementCount) citations.append(element('p', active(run) ? 'Records appear here as Relay reads them.' : 'No records were saved for this case.', 'muted'));
  $('approve').disabled=!pending; $('reject').disabled=!pending;
  $('approve').closest('.decision-buttons').hidden=!pending;
  const delivery=run.ticket_delivery;
  $('retry-ticket').hidden=delivery?.state!=='failed';
  const deliveryText=delivery?.state==='delivered' ? `Help-desk ticket ${delivery.external_id}.` :
    delivery?.state==='failed' ? `Help-desk delivery failed (${delivery.error_code}). Approval is saved; retry delivery below.` :
    delivery ? 'Approval saved. Help-desk delivery is pending.' : '';
  $('decision-status').textContent=run.ticket_id ? `Ticket ${run.ticket_id}. ${deliveryText || 'Local review ticket created.'}` : run.saved ? 'A recording, so there is nothing to approve. Start your own case to make the decision.' : run.status==='rejected' ? 'Proposal rejected. No ticket was created.' : '';
  $('trace-count').textContent=`${run.trace.length} step${run.trace.length === 1 ? '' : 's'}`;
  $('trace').replaceChildren();
  renderCost(run);
  const slowest = Math.max(1, ...run.trace.map(stepTime));
  run.trace.forEach(step=>{
    const details=element('details'), summary=element('summary');
    const outcome = !step.ok ? 'error' : step.result?.passed===false ? 'revise' : 'ok';
    details.className='trace-'+outcome;
    summary.append(element('span',String(step.step),'step'),stepLabel(step,outcome),element('span',step.tool,'tool-hint'),element('span',outcome==='error'?'Failed':formatMs(stepTime(step)),'duration'));
    const bar = element('span', undefined, 'time-bar');
    bar.style.setProperty('--share', `${Math.max(2, Math.round(stepTime(step) / slowest * 100))}%`);
    bar.title = step.model_ms != null ? `Model ${formatMs(step.model_ms)}, tool ${formatMs(step.duration_ms)}` : `Tool ${formatMs(step.duration_ms)}`;
    summary.append(bar);
    details.append(summary,element('pre',JSON.stringify({arguments:step.arguments,observation:step.result},null,2)));
    $('trace').append(details);
  });
}

// A plain sentence for the step, and for a refused step the first reason it was refused.
function stepLabel(step, outcome) {
  const label = element('span', outcome === 'revise' ? 'Checked the draft and sent it back for correction'
    : outcome === 'error' && step.tool === 'complete_case' ? 'Tried to submit a draft that had not passed the checks'
    : TOOL_HINTS[step.tool] || step.tool, 'tool-label');
  const reasons = outcome === 'revise' ? step.result?.issues || [] : outcome === 'error' ? [step.result?.error] : [];
  if (reasons[0]) label.append(element('small', plain(reasons[0]) + (reasons.length > 1 ? ` (and ${reasons.length - 1} more)` : ''), 'step-reason'));
  return label;
}
const plain = text => text.replace(/^(?:summary|reason|claims): /, '')
  .replace(/\b(?:billing_review|support_review|identity_review|engineering_escalation)\b/g, name => name.replace('_', ' '));

const TOOL_HINTS = {update_plan:'Recorded the investigation plan', search_knowledge:'Searched policies and playbooks',
  lookup_account:'Read the scoped account record', check_service:'Checked service status',
  verify_case:'Checked the draft against cited evidence', complete_case:'Submitted the verified proposal for review'};

function renderPipeline(run) {
  const ok = tool => run.trace.some(step => step.ok && step.tool === tool);
  const revisions = run.trace.filter(step => step.tool === 'verify_case' && step.result?.passed === false).length;
  const sources = run.evidence.filter(item => /^(KB|POL)-/.test(item.id)).length;
  const inspected = [ok('lookup_account') && 'Account', ...run.evidence.filter(item => item.id?.startsWith('STATUS-')).map(item => ({api:'API', exports:'Exports'})[item.id.slice(7)] || item.id.slice(7))].filter(Boolean);
  const stages = [
    ['Plan', ok('update_plan'), run.plan ? `${run.plan.steps.length} steps` : ''],
    ['Retrieve', ok('search_knowledge'), sources ? `${sources} source${sources === 1 ? '' : 's'}` : ''],
    ['Inspect', ok('lookup_account') || ok('check_service'), inspected.join(', ')],
    ['Verify', run.verification?.passed === true, revisions ? `${revisions} revision${revisions === 1 ? '' : 's'}` : run.verification?.passed ? 'Passed' : ''],
    ['Review', ['approved', 'rejected'].includes(run.status),
      {awaiting_approval: 'Your turn', approved: 'Approved', rejected: 'Rejected'}[run.status] || ''],
  ];
  const firstOpen = stages.findIndex(stage => !stage[1]);
  const stopped = ['failed', 'interrupted'].includes(run.status);
  $('pipeline').replaceChildren(...stages.map(([label, done, detail], index) => {
    const item = element('li', label);
    let status = done ? 'done' : '';
    if (index === 3 && done && revisions) status = 'warn';
    if (index === 4 && run.status === 'approved') status = 'complete';
    if (index === 4 && run.status === 'rejected') status = 'stopped';
    if (!done && index === firstOpen) status = stopped ? 'stopped' : (active(run) || run.status === 'awaiting_approval') ? 'active' : '';
    if (status) item.className = status;
    item.append(element('small', detail || '\u00a0'));
    item.setAttribute('aria-label', `${label}: ${status || 'pending'}${detail ? ', ' + detail : ''}`);
    return item;
  }));
}

// Model time is recorded per step when the provider reports it; otherwise only tool time exists.
const stepTime = step => (step.model_ms || 0) + (step.duration_ms || 0);
const formatMs = ms => ms >= 1000 ? `${(ms / 1000).toFixed(ms >= 10000 ? 0 : 1)} s` : `${Math.round(ms * 10) / 10} ms`;

function renderCost(run) {
  const usage = run.usage || {input_tokens: 0, output_tokens: 0};
  const tokens = usage.input_tokens + usage.output_tokens;
  const toolMs = run.trace.reduce((total, step) => total + (step.duration_ms || 0), 0);
  const modelMs = run.trace.reduce((total, step) => total + (step.model_ms || 0), 0);
  const exact = run.saved?.price || state.pricing;
  const price = exact || state.listPrices[run.model];
  const cost = price ? (usage.input_tokens * price.input_per_mtok + usage.output_tokens * price.output_per_mtok) / 1e6 : null;
  const rows = [
    ['Total time', formatMs(run.duration_ms || 0)],
    ['Tool time', formatMs(toolMs)],
    ...(modelMs ? [['Model time', formatMs(modelMs)]] : []),
    ['Model calls', String(run.model_requests ?? (run.mode === 'live' ? 'Unknown' : 0))],
    ['Tokens', `${usage.input_tokens.toLocaleString()} in, ${usage.output_tokens.toLocaleString()} out`],
    ['Est. cost', run.mode === 'demo' ? '$0 (scripted demo)' : cost === null ? (tokens ? 'Set model prices to estimate' : 'None')
      : `$${cost < 0.1 ? cost.toFixed(4) : cost.toFixed(2)}${exact ? '' : ' at list price'}`],
  ];
  $('run-cost').replaceChildren(...rows.map(([label, value]) => {
    const row = element('div');
    row.append(element('dt', label), element('dd', value));
    return row;
  }));
}

// Structured claims, already checked field by field against the cited records, in plain words.
function claimSentence({type, subject, value}) {
  const on = subject ? ` on ${subject}` : '';
  const service = {api: 'API', exports: 'Export'}[subject] || subject;
  const yes = String(value).toLowerCase() === 'true';
  return {
    payment_amount: `Payment of ${value}${on}`,
    settled_payment_count: `${value} settled payment${value === '1' ? '' : 's'}${on}`,
    duplicate_payment: yes ? `Duplicate payment confirmed${on}` : `No duplicate payment confirmed${on}`,
    account_plan: `Account plan: ${value}`,
    account_locked: yes ? 'Account is locked' : 'Account is not locked',
    export_eligible: yes ? 'Plan includes exports' : 'Plan does not include exports',
    service_state: `${service} service is ${value}`,
    incident_region: `Affected region: ${value}`,
    incident_id: `Incident ${value}`,
  }[type] || null;
}

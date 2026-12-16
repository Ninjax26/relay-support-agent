import { $, api, delivering, element, feedback, scenarios, state } from './core.js';
import { render } from './render.js';
import { history, processRun, watch } from './runs.js';
import { diffStats, renderDiff, wordDiff } from './diff.js';
import { caseReport } from './report.js';
import { copyText, download, toast } from './ui.js';

$('message').addEventListener('keydown', event => {
  if (event.key === 'Enter' && (event.metaKey || event.ctrlKey) && !$('run').disabled) $('investigate-form').requestSubmit();
});
$('investigate-form').onsubmit=async event=>{
  event.preventDefault(); $('run').disabled=true; $('run').textContent='Submitting…';
  const request={message:$('message').value,account_id:$('account').value,mode:$('mode').value};
  if (!$('policy-choice').hidden && $('use-policies').checked) request.use_policies = true;
  if (request.account_id === 'workspace_invoice') request.invoice_id = $('invoice-id').value.trim();
  if (!$('pilot-helpdesk').hidden && $('zendesk-ticket').value.trim()) request.zendesk_ticket = $('zendesk-ticket').value.trim();
  const generation = state.watchGeneration;
  const stillSelected = () => generation === state.watchGeneration;
  const fingerprint=JSON.stringify(request);
  if(!state.pendingSubmission || state.pendingSubmission.fingerprint!==fingerprint) state.pendingSubmission={fingerprint,id:crypto.randomUUID()};
  try {
    const run=await api('/api/runs',{...request,request_id:state.pendingSubmission.id});
    state.pendingSubmission=null;
    processRun(run);
    if (stillSelected()) {
      render(run);
      if (window.matchMedia('(max-width: 760px)').matches) $('result-state').scrollIntoView({block:'start'});
      watch(run.id).catch(error=>feedback(error.message,true));
    } else {
      toast('New investigation saved to the queue.', 'success', 8000, {
        label: 'Open case', run: () => watch(run.id).catch(error => feedback(error.message, true))
      });
    }
    await history();
  } catch(error) {
    if (stillSelected()) feedback(error.message, true);
    else toast('Submission failed. ' + error.message, 'error');
  }
  finally { $('run').disabled=false; $('run').replaceChildren(document.createTextNode('Investigate issue'),element('span','↗')); }
};
// A response can arrive after the reviewer has already selected another case.
// Keep the queue current, but only start a new watch for the original selection.
async function runAction(button, action, receiptKey) {
  if (!state.current) return;
  const id = state.current.id;
  const generation = state.watchGeneration;
  const stillSelected = () => state.watchGeneration === generation && state.current?.id === id;
  const body = {};
  if (receiptKey) {
    if (state[receiptKey]?.runId !== id) state[receiptKey] = {runId: id, id: crypto.randomUUID()};
    body.request_id = state[receiptKey].id;
  }
  button.disabled = true;
  try {
    const run = await api(`/api/runs/${encodeURIComponent(id)}/${action}`, body);
    if (receiptKey) state[receiptKey] = null;
    if (receiptKey) processRun(run);
    if (stillSelected()) {
      render(run);
      watch(run.id).catch(error => feedback(error.message, true));
    }
    await history();
  } catch (error) {
    if (stillSelected()) feedback(error.message, true);
    else toast(`Case ${id.slice(0, 8)} · ${error.message}`, 'error');
  } finally {
    button.disabled = false;
  }
}
$('cancel-run').onclick = event => runAction(event.currentTarget, 'cancel');
$('resume-run').onclick = event => runAction(event.currentTarget, 'resume', 'resumeSubmission');
$('retry-run').onclick = event => runAction(event.currentTarget, 'retry', 'retrySubmission');
$('retry-ticket').onclick = event => runAction(event.currentTarget, 'ticket/retry');
$('more-history').onclick=()=>history(true).catch(error=>feedback(error.message,true));
export function updateBillingSource() {
  $('pilot-invoice').hidden = $('account').value !== 'workspace_invoice';
  $('invoice-id').required = !$('pilot-invoice').hidden;
  $('stripe-hint').hidden = $('account').selectedOptions[0]?.dataset.stripe !== 'true';
}
$('account').addEventListener('change', updateBillingSource);
document.querySelectorAll('[data-scenario]').forEach(button=>button.onclick=()=>{const [account,message]=scenarios[button.dataset.scenario];$('account').value=account;updateBillingSource();$('message').value=message;$('message').focus();feedback('Scenario loaded. Select Investigate issue to run it.');});
$('edit-reply').onclick = () => {
  if (!state.current || state.current.status !== 'awaiting_approval') return;
  const opening = $('review-editor').hidden;
  $('review-editor').hidden = !opening;
  if (opening) {
    $('review-text').value = state.current.answer.summary;
    $('review-text').focus();
    updateLiveDiff();
  }
  render(state.current);
};
// Snapshot of the case on screen. A decision always applies to this snapshot, never to
// whatever happens to be selected when an asynchronous prompt or request finishes.
export function reviewTarget() {
  const run = state.current;
  if (!run || run.status !== 'awaiting_approval') return null;
  const edited = !$('review-editor').hidden;
  return {id: run.id, version: run.version, message: run.message, action: run.answer?.action,
    summary: edited ? $('review-text').value : null};
}
const decisionsInFlight = new Set();
export async function decide(decision, target = reviewTarget()) {
  if (!target || decisionsInFlight.has(target.id)) return;
  decisionsInFlight.add(target.id);
  const showing = () => state.current?.id === target.id;
  if (showing()) { $('approve').disabled=true; $('reject').disabled=true; }
  const body = {decision, expected_version: target.version};
  if (decision === 'approve' && target.summary !== null) body.edited_summary = target.summary;
  const label = target.message.length > 48 ? target.message.slice(0, 48) + '…' : target.message;
  try {
    const run=await api(`/api/runs/${encodeURIComponent(target.id)}/decision`,body);
    // Only redraw if the reviewer is still on this case; otherwise just refresh the queue.
    if (showing()) render(run);
    await history();
    if (showing()) feedback(decision==='approve'?'Approval saved.':'Proposal rejected.');
    toast(decision==='approve' ? `Approved “${label}” · ${run.ticket_id || 'review ticket created'}` : `Rejected “${label}” · no ticket created`, decision==='approve' ? 'success' : 'info');
    if(delivering(run) && showing())watch(run.id).catch(error=>feedback(error.message,true));
  }
  catch(error) {
    if (error.current?.id === target.id) {
      if (showing()) {
        render(error.current);
        feedback(error.message, true);
      } else toast('Decision conflict on ' + label + '. Check the saved reply.', 'error');
      await history();
    } else if (showing()) { feedback(error.message,true); render(state.current); }
    else toast(`Decision on “${label}” was not saved: ${error.message}`, 'error');
  }
  finally { decisionsInFlight.delete(target.id); }
}
$('approve').onclick=()=>decide('approve', reviewTarget());$('reject').onclick=()=>decide('reject', reviewTarget());
$('refresh').onclick=()=>{history().catch(error=>feedback(error.message,true));if(state.current)watch(state.current.id).catch(error=>feedback(error.message,true));};
$('download').onclick=()=>{if(!state.current)return;const url=URL.createObjectURL(new Blob([JSON.stringify(state.current,null,2)],{type:'application/json'}));const link=element('a');link.href=url;link.download=`relay-${state.current.id}.json`;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
$('workflow-nav').onclick=()=>{$('workflow').hidden=!$('workflow').hidden;$('workflow-nav').setAttribute('aria-expanded',String(!$('workflow').hidden));if(!$('workflow').hidden)$('workflow').scrollIntoView({block:'nearest'});};
$('workflow-nav').setAttribute('aria-expanded','false');$('workflow-nav').setAttribute('aria-controls','workflow');
$('workspace-nav').onclick=()=>{$('message').focus();};
$('mode').onchange=()=>{$('mode-tag').textContent=$('mode').value==='demo'?'DETERMINISTIC DEMO':'LIVE LLM';};

export function updateLiveDiff() {
  if (!state.current?.answer) return;
  const ops = wordDiff(state.current.answer.summary, $('review-text').value);
  const {added, removed, approximate} = diffStats(ops);
  renderDiff($('live-diff'), ops, 'inline');
  $('diff-stats').textContent = approximate ? 'Changed region shown as a block (too long to align word by word)'
    : added || removed ? `+${added} / −${removed} words` : 'No changes yet';
}
$('review-text').addEventListener('input', updateLiveDiff);
$('copy-reply').onclick = async () => {
  if (!state.current?.answer) return;
  const text = state.current.reviewed_summary || (!$('review-editor').hidden ? $('review-text').value : state.current.answer.summary);
  toast(await copyText(text) ? 'Reply copied to clipboard' : 'Copy failed. Select the text and copy it manually.', 'success');
};
$('download-report').onclick = () => {
  if (!state.current) return;
  download(`relay-${state.current.id.slice(0, 8)}.md`, caseReport(state.current), 'text/markdown');
  toast('Markdown report downloaded', 'success');
};

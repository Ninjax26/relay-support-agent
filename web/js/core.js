// Shared DOM helpers, API client and mutable workspace state.
export const $ = id => document.getElementById(id);
export const state = {
  current: null,
  defaultApprovalHelp: $('approval-help').textContent,
  watchGeneration: 0,
  nextCursor: null,
  pendingSubmission: null,
  retrySubmission: null,
  resumeSubmission: null,
  activeStream: null,
  lastRunKey: 'relay-last-run',
  registering: false,
  requestWorker: false,
  queueRequest: 0,
  queueTimer: undefined,
  pricing: null,
  listPrices: {},
};
export const activeRequests = new Map();
export const active = run => ["queued", "running"].includes(run.status);
export const delivering = run => ["pending", "sending"].includes(run.ticket_delivery?.state);
export const scenarios = {
  billing: ['acct_demo', 'I was charged twice for the same invoice. Can you investigate and arrange a refund?'],
  outage: ['acct_demo', 'Our production API keeps returning 503 errors and timeouts. Is there an outage?'],
  login: ['acct_locked', 'My account is locked and I cannot login. Please help me get access.'],
  export: ['acct_basic', 'My data export failed. Is there an incident, or is my plan missing access?']
};
export async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, keepalive:path.endsWith('/process'), body:JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/api/session/') && !$('app').hidden) location.reload();
    const error = new Error(result.error || 'Request failed');
    if (response.status === 409) error.current = result.current;
    throw error;
  }
  return result;
}
export function feedback(text, error=false, shownInCase=false) {
  $('feedback').textContent=text; $('feedback').classList.toggle('error', error);
  $('feedback').classList.toggle('in-case', shownInCase);
  if (error && !shownInCase) import('./ui.js').then(ui => ui.toast(text, 'error'));
}
export function element(tag, text, className) { const node=document.createElement(tag); if(text!==undefined) node.textContent=text; if(className) node.className=className; return node; }
const STATUS_LABELS = {awaiting_approval: 'Needs review', delivery_failed: 'Delivery failed', saved: 'Recorded AI run'};
export function statusLabel(status) {
  return STATUS_LABELS[status] || status.replaceAll('_', ' ').replace(/^./, c => c.toUpperCase());
}
export function pill(status, label) {
  return element('span', label || statusLabel(status), 'pill pill-' + status);
}
// Two views share the main column: writing a new case, or working on a saved one.
export const viewing = view => $('workspace').dataset.view === view;
export function setView(view) {
  $('workspace').dataset.view = view;
  document.querySelectorAll('#history button').forEach(button =>
    button.setAttribute('aria-current', String(view === 'case' && button.dataset.run === state.current?.id)));
}
export function accountName(id) {
  const option = [...$('account').options].find(item => item.value === id);
  return option ? option.textContent.split(',')[0] : id;
}
export async function loadStats() {
  try {
    const stats = await api('/api/stats');
    const by = stats.by_status || {};
    const waiting = by.awaiting_approval || 0;
    const [all, review, approved] = $('queue-status').options;
    all.textContent = `All cases (${stats.total})`;
    review.textContent = `Needs review (${waiting})`;
    approved.textContent = `Approved (${by.approved || 0})`;
    $('queue-toggle').textContent = waiting ? `Cases (${waiting} to review)` : 'Cases';
    document.title = (waiting ? `(${waiting}) ` : '') + 'Relay';
  } catch {
    // The counts are informational; the queue still works without it.
  }
}

// Remembering the last case is a convenience; storage can be full, blocked or private.
export function rememberRun(id) {
  try { localStorage.setItem(state.lastRunKey, id); } catch { /* opening the case must not depend on storage */ }
}
export function recallRun() {
  try { return localStorage.getItem(state.lastRunKey); } catch { return null; }
}

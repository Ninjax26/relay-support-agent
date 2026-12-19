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
export function feedback(text, error=false) {
  $('feedback').textContent=text; $('feedback').classList.toggle('error', error);
  if (error) import('./ui.js').then(ui => ui.toast(text, 'error'));
}
export function element(tag, text, className) { const node=document.createElement(tag); if(text!==undefined) node.textContent=text; if(className) node.className=className; return node; }
const STATUS_LABELS = {awaiting_approval: 'Needs review', delivery_failed: 'Delivery failed'};
export function statusLabel(status) {
  return STATUS_LABELS[status] || status.replaceAll('_', ' ').replace(/^./, c => c.toUpperCase());
}
export function pill(status, label) {
  return element('span', label || statusLabel(status), 'pill pill-' + status);
}
export async function loadStats() {
  try {
    const stats = await api('/api/stats');
    const by = stats.by_status || {};
    $('stat-total').textContent = stats.total;
    $('stat-review').textContent = by.awaiting_approval || 0;
    $('stat-approved').textContent = by.approved || 0;
    $('stat-rejected').textContent = by.rejected || 0;
    const waiting = by.awaiting_approval || 0;
    document.title = (waiting ? `(${waiting}) ` : '') + 'Relay — Support Operations Agent';
  } catch {
    // The summary strip is informational; the queue still works without it.
  }
}

// Remembering the last case is a convenience; storage can be full, blocked or private.
export function rememberRun(id) {
  try { localStorage.setItem(state.lastRunKey, id); } catch { /* opening the case must not depend on storage */ }
}
export function recallRun() {
  try { return localStorage.getItem(state.lastRunKey); } catch { return null; }
}

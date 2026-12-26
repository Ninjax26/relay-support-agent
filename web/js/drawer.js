// Evidence drawer: the full cited record beside the case instead of an inline expander.
import { $, element } from './core.js';

let returnFocus = null;

// Everything behind the modal drawer is inert: no focus, clicks or screen-reader access.
function setBackgroundInert(value) {
  for (const node of [document.querySelector('.sidebar'), $('workspace')]) if (node) node.inert = value;
}

export function sourceKind(doc) {
  if (doc.id.startsWith('KB-')) return ['kb', 'POLICY', 'Support playbook'];
  if (doc.id.startsWith('POL-')) return ['pol', 'WORKSPACE', 'Workspace policy'];
  if (doc.id.startsWith('STATUS-')) return ['status', 'STATUS', 'Service status'];
  return ['account', 'RECORD', doc.payments?.length ? 'Payment records' : 'Account record'];
}

export function sourceTitle(doc) {
  return doc.source === 'sample_invoice' ? 'Sample invoice payments'
    : doc.source === 'stripe_sandbox' ? 'Stripe Sandbox invoice payments'
    : doc.title || doc.name || {'STATUS-api': 'API service', 'STATUS-exports': 'Exports service'}[doc.id] || doc.id;
}

function facts(doc) {
  const list = element('dl', undefined, 'drawer-facts');
  const skip = new Set(['id', 'title', 'text', 'payments', 'name', 'source', 'score', 'rank', 'retrieval']);
  for (const [key, value] of Object.entries(doc)) {
    if (skip.has(key) || value === null || typeof value === 'object') continue;
    list.append(element('dt', key.replaceAll('_', ' ')), element('dd', String(value)));
  }
  return list.childElementCount ? list : null;
}

export function openEvidence(doc, run, trigger, highlight) {
  returnFocus = trigger || document.activeElement;
  const [, , label] = sourceKind(doc);
  $('drawer-kind').textContent = label;
  $('drawer-title').textContent = sourceTitle(doc);
  const cited = run.answer?.citations?.includes(doc.id);
  $('drawer-cited').textContent = cited ? `Cited as ${doc.id} in the proposed reply.` : `Retrieved as ${doc.id}; not cited in the reply.`;
  $('drawer-cited').classList.toggle('uncited', !cited);
  const body = $('drawer-body');
  body.replaceChildren();
  if (doc.text) body.append(element('p', doc.text, 'policy-passage'));
  const summary = facts(doc);
  if (summary) body.append(summary);
  if (Array.isArray(doc.payments) && doc.payments.length) {
    const table = element('table', undefined, 'payments-table');
    const head = element('tr');
    const referenced = doc.payments.some(payment => payment.payment_id);
    [...(referenced ? ['Reference'] : []), 'Invoice', 'Amount', 'State'].forEach(text => head.append(element('th', text)));
    table.append(head);
    for (const payment of doc.payments) {
      const row = element('tr');
      [...(referenced ? [payment.payment_id || 'None'] : []), payment.invoice || 'None', `${payment.currency || ''} ${payment.amount ?? ''}`.trim(), payment.state || 'Unknown']
        .forEach(text => row.append(element('td', text)));
      if (highlight && payment.invoice === highlight) row.className = 'highlight';
      table.append(row);
    }
    body.append(table);
  }
  $('drawer-raw').textContent = JSON.stringify(doc, null, 2);
  $('drawer').hidden = false;
  $('drawer-backdrop').hidden = false;
  setBackgroundInert(true);
  requestAnimationFrame(() => { if (!$('drawer').hidden) document.body.classList.add('drawer-open'); });
  $('drawer').focus();
}

export function closeDrawer() {
  if ($('drawer').hidden) return false;
  document.body.classList.remove('drawer-open');
  setBackgroundInert(false);
  $('drawer').hidden = true;
  $('drawer-backdrop').hidden = true;
  returnFocus?.focus?.();
  return true;
}

$('drawer-close').onclick = closeDrawer;
$('drawer-backdrop').onclick = closeDrawer;
$('drawer').addEventListener('keydown', event => {
  if (event.key === 'Escape') { event.stopPropagation(); closeDrawer(); }
  if (event.key !== 'Tab') return;
  const focusable = [...$('drawer').querySelectorAll('button, summary, a[href], [tabindex="0"]')].filter(node => node.offsetParent);
  if (!focusable.length) { event.preventDefault(); return; }
  const first = focusable[0], last = focusable.at(-1);
  const inside = focusable.includes(document.activeElement);
  // The drawer container itself has focus right after opening; treat it as before the first control.
  if (event.shiftKey && (!inside || document.activeElement === first)) { event.preventDefault(); last.focus(); }
  else if (!event.shiftKey && (!inside || document.activeElement === last)) { event.preventDefault(); first.focus(); }
});

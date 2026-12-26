// Command palette (⌘K / Ctrl+K) and single-key shortcuts for reviewers.
import { $, element, state, viewing } from './core.js';
import { decide, reviewTarget } from './actions.js';
import { closeDrawer } from './drawer.js';
import { confirmAction, toast } from './ui.js';

const typing = target => target.closest?.('input, textarea, select, [contenteditable="true"]');
const pending = () => viewing('case') && state.current?.status === 'awaiting_approval';
let items = [], active = 0;

const caseLabel = target => `“${target.message.length > 70 ? target.message.slice(0, 70) + '…' : target.message}”`;

export async function approveWithConfirm() {
  const target = reviewTarget();
  if (!target) return toast('There is no proposal awaiting review.', 'warn');
  const ok = await confirmAction(target.summary !== null ? 'Approve the edited reply?' : 'Approve this proposal?',
    `${caseLabel(target)}. Next step: ${target.action.replaceAll('_', ' ')}. This records your decision and creates the review ticket. No refund or account change is executed.`, 'Approve');
  // The prompt closes itself if the reviewer switches cases, so ok always refers to target.
  if (ok && state.current?.id === target.id) decide('approve', target);
}

export async function rejectWithConfirm() {
  const target = reviewTarget();
  if (!target) return toast('There is no proposal awaiting review.', 'warn');
  const ok = await confirmAction('Reject this proposal?', `${caseLabel(target)}. No ticket will be created.`, 'Reject');
  if (ok && state.current?.id === target.id) decide('reject', target);
}

function newInvestigation() {
  closeDrawer();
  $('new-case').click();
}

function moveCase(step) {
  const cases = [...$('history').querySelectorAll('button[data-run]')];
  if (!cases.length) return;
  const index = cases.findIndex(button => button.classList.contains('selected'));
  const next = cases[Math.min(cases.length - 1, Math.max(0, index === -1 ? 0 : index + step))];
  next.click();
  next.scrollIntoView({block: 'nearest'});
}

function setFilter(value) {
  $('queue-status').value = value;
  $('queue-status').dispatchEvent(new Event('change'));
}

function commands() {
  const list = [
    {group: 'Actions', label: 'New investigation', key: 'N', run: newInvestigation},
    ...[...document.querySelectorAll('[data-scenario]')].map(button => ({group: 'Examples', label: 'Example: ' + button.textContent.trim(), run: () => { newInvestigation(); button.click(); }})),
  ];
  if (pending()) {
    list.push({group: 'Review', label: 'Approve proposal…', key: 'A', run: approveWithConfirm},
      {group: 'Review', label: 'Reject proposal…', key: 'R', run: rejectWithConfirm},
      {group: 'Review', label: $('review-editor').hidden ? 'Edit reply' : 'Discard reply edit', key: 'E', run: () => $('edit-reply').click()});
  }
  if (viewing('case') && state.current?.answer) {
    list.push({group: 'Case', label: 'Copy reply', key: 'C', run: () => $('copy-reply').click()},
      {group: 'Case', label: 'Download Markdown report', run: () => $('download-report').click()},
      {group: 'Case', label: 'Download investigation JSON', run: () => $('download').click()});
  }
  for (const button of $('history').querySelectorAll('button[data-run]')) {
    list.push({group: 'Cases', label: button.querySelector('.issue')?.textContent || 'Case',
      hint: button.querySelector('.pill')?.textContent, run: () => button.click()});
  }
  list.push({group: 'Queue', label: 'Show cases needing review', run: () => setFilter('awaiting_approval')},
    {group: 'Queue', label: 'Show approved cases', run: () => setFilter('approved')},
    {group: 'Queue', label: 'Show all cases', run: () => setFilter('')},
    {group: 'Queue', label: 'Refresh queue', run: () => $('refresh').click()},
    {group: 'Workspace', label: 'Change theme', key: 'T', run: () => toast('Theme: ' + window.relayTheme.cycle())},
    {group: 'Workspace', label: 'How it works', run: () => { newInvestigation(); $('workflow').scrollIntoView({block: 'nearest'}); }},
    {group: 'Workspace', label: 'Keyboard shortcuts', key: '?', run: () => $('shortcuts').showModal()});
  if (!$('sign-out').hidden) list.push({group: 'Workspace', label: $('sign-out').textContent, run: () => $('sign-out').click()});
  return list;
}

function draw() {
  const terms = $('palette-input').value.toLowerCase().split(/\s+/).filter(Boolean);
  items = commands().filter(item => terms.every(term => (item.group + ' ' + item.label).toLowerCase().includes(term))).slice(0, 40);
  active = Math.min(active, Math.max(0, items.length - 1));
  const list = $('palette-list');
  list.replaceChildren();
  let group = null;
  items.forEach((item, index) => {
    if (item.group !== group) {
      group = item.group;
      const header = element('li', group, 'palette-group');
      header.setAttribute('aria-hidden', 'true');
      list.append(header);
    }
    const option = element('li', undefined, 'palette-item' + (index === active ? ' active' : ''));
    option.id = 'palette-option-' + index;
    option.setAttribute('role', 'option');
    option.setAttribute('aria-label', group + ': ' + item.label);
    option.setAttribute('aria-selected', String(index === active));
    option.append(element('span', item.label, 'palette-text'));
    if (item.hint) option.append(element('span', item.hint, 'palette-hint-text'));
    if (item.key) option.append(element('kbd', item.key));
    option.onmousemove = () => { if (active !== index) { active = index; draw(); } };
    option.onclick = () => runItem(index);
    list.append(option);
  });
  if (items.length) {
    $('palette-input').setAttribute('aria-activedescendant', 'palette-option-' + active);
  } else {
    $('palette-input').removeAttribute('aria-activedescendant');
    const empty = element('li', 'No matching cases or commands', 'palette-empty');
    empty.setAttribute('role', 'option');
    empty.setAttribute('aria-disabled', 'true');
    list.append(empty);
  }
  list.querySelector('.active')?.scrollIntoView({block: 'nearest'});
}

function runItem(index) {
  const item = items[index];
  if (!item) return;
  $('palette').close();
  item.run();
}

export function openPalette() {
  if ($('app').hidden) return;
  closeDrawer();
  $('palette-input').value = '';
  active = 0;
  draw();
  $('palette').showModal();
  $('palette-input').focus();
}

$('palette-open').onclick = openPalette;
$('palette-input').addEventListener('input', () => { active = 0; draw(); });
$('palette-input').addEventListener('keydown', event => {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    active = (active + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % Math.max(1, items.length);
    draw();
  } else if (event.key === 'Enter') {
    event.preventDefault();
    runItem(active);
  } else if (event.key === '?' && !$('palette-input').value) {
    event.preventDefault();
    $('palette').close();
    $('shortcuts').showModal();
  }
});
$('palette').addEventListener('click', event => { if (event.target === $('palette')) $('palette').close(); });
document.querySelectorAll('[data-theme-toggle]').forEach(button => {
  button.onclick = () => toast('Theme: ' + window.relayTheme.cycle());
});

document.addEventListener('keydown', event => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    // Never navigate underneath a confirmation, the shortcut list or the evidence drawer.
    if ($('confirm').open || $('shortcuts').open || !$('drawer').hidden) return;
    if ($('palette').open) $('palette').close(); else openPalette();
    return;
  }
  if (event.key === 'Escape' && closeDrawer()) return;
  if (!$('drawer').hidden) return;
  if (event.metaKey || event.ctrlKey || event.altKey || typing(event.target) || document.querySelector('dialog[open]') || $('app').hidden) return;
  const actions = {
    '/': () => $('queue-search').focus(), n: newInvestigation, j: () => moveCase(1), k: () => moveCase(-1),
    e: () => pending() && $('edit-reply').click(), a: approveWithConfirm, r: rejectWithConfirm,
    c: () => viewing('case') && state.current?.answer && $('copy-reply').click(), t: () => toast('Theme: ' + window.relayTheme.cycle()),
    '?': () => $('shortcuts').showModal(),
  };
  const handler = actions[event.key.length === 1 ? event.key.toLowerCase() : event.key];
  if (!handler) return;
  event.preventDefault();
  handler();
});

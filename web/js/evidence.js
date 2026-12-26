// The evidence column: cited records beside the reply, with every checked fact marked in both places.
import { element } from './core.js';
import { openEvidence, sourceKind, sourceTitle } from './drawer.js';

const COUNT_WORDS = ['zero', 'one', 'two', 'three', 'four', 'five'];
const escape = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

// Each claim becomes [key, pattern]. The key ties words in the reply to cells in a record.
function factPatterns(claims) {
  const facts = [];
  for (const {type, subject, value} of claims) {
    const yes = String(value).toLowerCase() === 'true';
    if (/^(INV-|in_)/i.test(subject)) facts.push(['invoice', `\\b${escape(subject)}\\b`]);
    if (type === 'payment_amount') {
      const amount = value.match(/[\d.,]*\d/)?.[0], code = value.match(/[A-Z]{3}/)?.[0];
      facts.push(['amount', escape(value) + (amount && code ? `|\\b${escape(amount)} ${code}\\b` : '')]);
    } else if (type === 'settled_payment_count') {
      facts.push(['settled', `\\b(?:${COUNT_WORDS[value] || value}|${escape(value)}) (?:full )?(?:settled|paid)\\b`]);
    } else if (type === 'account_plan') facts.push(['plan', `\\b${escape(value)}\\b(?= plan)|(?<=plan is )${escape(value)}\\b`]);
    else if (type === 'export_eligible') facts.push(['plan', yes ? 'plan supports exports' : 'not eligible']);
    else if (type === 'account_locked') facts.push(['locked', yes ? '(?<!not )(?<!not marked )\\blocked\\b' : '\\bnot (?:marked )?locked\\b|\\bunlocked\\b']);
    else if (type === 'service_state') facts.push([subject + '-state', `\\b${escape(value)}\\b`]);
    else if (type === 'incident_region') facts.push([subject + '-region', `\\b${escape(value)}\\b`]);
    else if (type === 'incident_id') facts.push([subject + '-incident_id', `\\b${escape(value)}\\b`]);
  }
  return facts;
}

const mark = (text, key) => {
  const node = element('mark', text, 'fact');
  node.dataset.fact = key;
  return node;
};

export function markFacts(text, claims) {
  const found = [];
  for (const [key, pattern] of factPatterns(claims)) {
    for (const match of text.matchAll(new RegExp(pattern, 'gi'))) found.push([match.index, match.index + match[0].length, key]);
  }
  found.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  const nodes = [];
  let position = 0;
  for (const [start, end, key] of found) {
    if (start < position || start === end) continue;
    nodes.push(document.createTextNode(text.slice(position, start)), mark(text.slice(start, end), key));
    position = end;
  }
  nodes.push(document.createTextNode(text.slice(position)));
  return nodes;
}

// `keys` are the facts marked in the reply; a record only marks those.
export function recordCard(doc, run, cited, claims, keys) {
  const invoices = claims.map(claim => claim.subject.toUpperCase()).filter(subject => /^(INV-|IN_)/.test(subject));
  const cell = (tag, text, key, matches = true) => {
    const node = element(tag);
    node.append(matches && keys.has(key) ? mark(text, key) : document.createTextNode(text));
    return node;
  };
  const card = element('article', undefined, 'record' + (cited ? '' : ' uncited'));
  const open = element('button', undefined, 'evidence-chip');
  open.type = 'button';
  open.setAttribute('aria-haspopup', 'dialog');
  open.append(element('span', sourceTitle(doc), 'chip-title'), element('span', cited ? sourceKind(doc)[2] : sourceKind(doc)[2] + ', not cited', 'chip-kind'));
  open.onclick = () => openEvidence(doc, run, open);
  card.append(open);
  if (!cited) return card;
  if (doc.text) card.append(element('p', doc.text, 'record-text'));
  const rows = doc.id === 'ACCOUNT'
    ? [['Plan', doc.plan, 'plan'], ['Locked', typeof doc.locked === 'boolean' ? (doc.locked ? 'Yes' : 'No') : null, 'locked'],
      ['Invoice total', doc.invoice_amount && `${doc.currency} ${doc.invoice_amount}`, null]]
    : doc.id.startsWith('STATUS-')
      ? ['state', 'region', 'incident_id'].map(field => [{state: 'State', region: 'Region', incident_id: 'Incident'}[field], doc[field], doc.id.slice(7) + '-' + field]) : [];
  const facts = rows.filter(([, value]) => value);
  if (facts.length) {
    const list = element('dl', undefined, 'record-facts');
    for (const [label, value, key] of facts) list.append(element('dt', label), cell('dd', value, key));
    card.append(list);
  }
  if (doc.payments?.length) {
    const table = element('table', undefined, 'payments-table'), head = element('thead'), body = element('tbody'), titles = element('tr');
    for (const title of ['Invoice', 'Amount', 'Status']) {
      const th = element('th', title);
      th.scope = 'col';
      titles.append(th);
    }
    head.append(titles);
    for (const payment of doc.payments) {
      const same = !invoices.length || invoices.includes(String(payment.invoice).toUpperCase());
      const row = element('tr');
      row.append(cell('td', payment.invoice || 'None', 'invoice', same), cell('td', `${payment.currency || ''} ${payment.amount ?? ''}`.trim(), 'amount', same),
        cell('td', payment.state || 'Unknown', 'settled', same && payment.state === 'settled'));
      body.append(row);
    }
    table.append(head, body);
    card.append(table);
  }
  return card;
}

// Pointing at a fact brings out the same fact on the other side.
const result = document.getElementById('result');
const light = key => result.querySelectorAll('mark.fact').forEach(node => node.classList.toggle('lit', Boolean(key) && node.dataset.fact === key));
result.addEventListener('pointerover', event => light(event.target.closest?.('mark.fact')?.dataset.fact));
result.addEventListener('pointerleave', () => light(null));

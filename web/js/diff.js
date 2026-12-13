// Word-level diff (LCS over word and whitespace tokens) for reviewer edits.
import { element } from './core.js';

const tokenize = text => (text || '').split(/(\s+)/).filter(Boolean);

const LIMIT = 2_000_000;

export function wordDiff(before, after) {
  if (before === after) return before ? [{op: 'same', text: before}] : [];
  const a = tokenize(before), b = tokenize(after);
  // Trim the shared prefix and suffix so long replies with small edits stay exact and fast.
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let endA = a.length, endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) { endA--; endB--; }
  const head = a.slice(0, start).join(''), tail = a.slice(endA).join('');
  const midA = a.slice(start, endA), midB = b.slice(start, endB);
  const ops = [];
  const push = (op, text) => {
    if (!text) return;
    const last = ops.at(-1);
    if (last && last.op === op) last.text += text; else ops.push({op, text});
  };
  push('same', head);
  if (midA.length * midB.length > LIMIT) {
    // Too large to align word by word: show the changed region as a block and say so.
    push('del', midA.join(''));
    push('ins', midB.join(''));
    ops.approximate = true;
  } else {
    const cols = midB.length + 1;
    const table = new Uint32Array((midA.length + 1) * cols);
    for (let i = midA.length - 1; i >= 0; i--) {
      for (let j = midB.length - 1; j >= 0; j--) {
        table[i * cols + j] = midA[i] === midB[j] ? table[(i + 1) * cols + j + 1] + 1
          : Math.max(table[(i + 1) * cols + j], table[i * cols + j + 1]);
      }
    }
    let i = 0, j = 0;
    while (i < midA.length && j < midB.length) {
      if (midA[i] === midB[j]) { push('same', midA[i]); i++; j++; }
      else if (table[(i + 1) * cols + j] >= table[i * cols + j + 1]) push('del', midA[i++]);
      else push('ins', midB[j++]);
    }
    while (i < midA.length) push('del', midA[i++]);
    while (j < midB.length) push('ins', midB[j++]);
  }
  const result = ops.slice();
  if (ops.approximate) result.approximate = true;
  if (tail) result.push({op: 'same', text: tail});
  return mergeSame(result);
}

function mergeSame(ops) {
  const merged = [];
  for (const item of ops) {
    const last = merged.at(-1);
    if (last && last.op === item.op) last.text += item.text; else merged.push({...item});
  }
  if (ops.approximate) merged.approximate = true;
  return merged;
}

export function diffStats(ops) {
  const words = op => ops.filter(item => item.op === op).reduce((total, item) => total + (item.text.match(/\S+/g) || []).length, 0);
  return {added: words('ins'), removed: words('del'), approximate: Boolean(ops.approximate)};
}

// side: 'before' shows deletions, 'after' shows insertions, 'inline' shows both.
export function renderDiff(target, ops, side) {
  target.replaceChildren(...ops.filter(item => side === 'inline' || item.op === 'same'
      || (side === 'before' ? item.op === 'del' : item.op === 'ins'))
    .map(item => item.op === 'same' ? document.createTextNode(item.text)
      : element(item.op === 'ins' ? 'ins' : 'del', item.text)));
}

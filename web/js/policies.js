import { $, api, element } from './core.js';

export async function loadPolicies() {
  const {items} = await api('/api/policies');
  $('policy-count').textContent = items.length ? '(' + items.length + ')' : '';
  $('policy-choice').hidden = !items.length;
  $('policies').replaceChildren();
  for (const policy of items) {
    const card = element('details', undefined, 'policy-entry');
    const remove = element('button', 'Remove policy', 'secondary');
    remove.type = 'button';
    remove.onclick = async () => {
      remove.disabled = true;
      try {
        await api('/api/policies/remove', {id:policy.id});
        await loadPolicies();
        $('policy-status').textContent = 'Removed from future investigations. Saved cases keep their original evidence.';
      } catch (error) {
        $('policy-status').textContent = error.message;
        remove.disabled = false;
      }
    };
    card.append(element('summary', policy.title), element('pre', policy.text), remove);
    $('policies').append(card);
  }
}
export const POLICY_LIMIT = 3000;
export const codePoints = text => [...text].length;
export function updatePolicyCount() {
  const count = codePoints($('policy-text').value.trim());
  $('policy-count-chars').textContent = `${count.toLocaleString()} / 3,000 characters`;
  $('policy-count-chars').classList.toggle('over', count > POLICY_LIMIT);
  $('policy-text').setCustomValidity(count > POLICY_LIMIT ? 'Policy text is limited to 3,000 characters.' : '');
}
$('policy-text').addEventListener('input', updatePolicyCount);
$('policy-file').onchange = async () => {
  const file = $('policy-file').files[0];
  $('policy-status').textContent = '';
  if (!file) return;
  try {
    // 3,000 characters = 3,000 Unicode code points (what the API counts); UTF-8 needs at most 4 bytes each.
    if (!/\.(txt|md|markdown)$/i.test(file.name) || file.size > POLICY_LIMIT * 4 + 3) {
      throw new Error('Choose a .txt or .md file with up to 3,000 characters.');
    }
    const body = new TextDecoder('utf-8', {fatal:true}).decode(await file.arrayBuffer()).trim();
    if (!body || codePoints(body) > POLICY_LIMIT || body.includes('\0')) {
      throw new Error(`Choose a UTF-8 policy with 1–3,000 characters (this file has ${codePoints(body).toLocaleString()}).`);
    }
    $('policy-title').value = file.name.replace(/\.[^.]+$/, '').slice(0,120);
    $('policy-text').value = body;
    updatePolicyCount();
  } catch (error) {
    $('policy-status').textContent = error.message;
    $('policy-file').value = '';
  }
};
$('policy-form').onsubmit = async event => {
  event.preventDefault();
  $('save-policy').disabled = true;
  $('policy-status').textContent = '';
  try {
    await api('/api/policies', {title:$('policy-title').value, text:$('policy-text').value});
    event.target.reset();
    await loadPolicies();
    $('policy-status').textContent = 'Policy saved.';
  } catch (error) {
    $('policy-status').textContent = error.message;
  } finally {
    $('save-policy').disabled = false;
  }
};

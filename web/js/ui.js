// Small shared UI primitives: toasts, confirmation dialog, relative time, clipboard, skeletons.
import { $, element } from './core.js';

export function toast(message, kind = 'info', timeout = 3200, action = null) {
  const item = element('div', undefined, 'toast toast-' + kind);
  item.append(element('span', message));
  if (action) {
    const button = element('button', action.label, 'secondary');
    button.type = 'button';
    button.onclick = () => { item.remove(); action.run(); };
    item.append(button);
  }
  const close = element('button', '✕', 'toast-close');
  close.type = 'button';
  close.setAttribute('aria-label', 'Dismiss notification');
  close.onclick = () => item.remove();
  item.append(close);
  $('toasts').append(item);
  while ($('toasts').childElementCount > 3) $('toasts').firstElementChild.remove();
  setTimeout(() => item.classList.add('leaving'), timeout);
  setTimeout(() => item.remove(), timeout + 300);
}

export function confirmAction(title, body, okLabel = 'Confirm') {
  const dialog = $('confirm');
  $('confirm-title').textContent = title;
  $('confirm-body').textContent = body;
  $('confirm-ok').textContent = okLabel;
  dialog.returnValue = '';
  dialog.showModal();
  $('confirm-ok').focus();
  return new Promise(resolve => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'ok'), {once: true}));
}

const UNITS = [['year', 31536000], ['month', 2592000], ['week', 604800], ['day', 86400], ['hour', 3600], ['minute', 60]];
const formatter = new Intl.RelativeTimeFormat(undefined, {numeric: 'auto'});
export function relativeTime(value) {
  const seconds = (new Date(value).getTime() - Date.now()) / 1000;
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return formatter.format(Math.round(seconds / size), unit);
  }
  return 'just now';
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = element('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.append(area);
    area.select();
    const copied = document.execCommand('copy');
    area.remove();
    return copied;
  }
}

export function skeletonLines(count, className = 'skeleton-line') {
  return Array.from({length: count}, (_, index) => {
    const line = element('span', undefined, className);
    line.style.setProperty('--w', `${92 - (index * 17) % 40}%`);
    return line;
  });
}

export function download(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], {type}));
  const link = element('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

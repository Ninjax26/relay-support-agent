import { $, accountName, active, activeRequests, api, delivering, element, feedback, loadStats, pill, rememberRun, setView, state, viewing } from './core.js';
import { render } from './render.js';
import { relativeTime, skeletonLines } from './ui.js';

const PAGE_SIZE = 20;
let loadedPages = 1;

export async function history(append=false) {
  if (append && !state.nextCursor) return;
  const request = ++state.queueRequest;
  const params = new URLSearchParams();
  const status = $('queue-status').value;
  const query = $('queue-search').value.trim();
  if (status) params.set('status', status);
  if (query) params.set('q', query);
  if (append) params.set('before', state.nextCursor);
  $('more-history').disabled = true;
  $('queue-feedback').textContent = 'Loading cases…';
  if (!append && !$('history').querySelector('button[data-run]')) {
    $('history').replaceChildren(...Array.from({length: 3}, () => {
      const row = element('div', undefined, 'skeleton-row');
      row.append(...skeletonLines(2));
      return row;
    }));
  }
  try {
    // Rebuild the loaded range atomically. The API caps a single request at 100.
    const list = $('history');
    const items = [];
    const target = (append ? 1 : loadedPages) * PAGE_SIZE;
    let cursor;
    do {
      params.set('limit', Math.min(100, target - items.length));
      const page = await api('/api/runs?' + params);
      if (request !== state.queueRequest) return;
      items.push(...page.items);
      cursor = page.next_cursor;
      if (cursor) params.set('before', cursor);
    } while (cursor && items.length < target);
    const scroll = list.scrollTop;
    const focused = list.contains(document.activeElement) ? document.activeElement.dataset.run : null;
    const fragment = document.createDocumentFragment();
    for (const run of items) {
      const button = element('button');
      button.dataset.run = run.id;
      button.classList.toggle('selected', run.id === state.current?.id);
      const status = run.delivery_state === 'failed' ? 'delivery_failed' : run.status;
      const meta = element('span', `${accountName(run.account_id)}, ${relativeTime(run.created_at)}`, 'meta');
      meta.title = new Date(run.created_at).toLocaleString();
      button.append(element('span', run.message.slice(0,70) + (run.message.length > 70 ? '…' : ''), 'issue'), meta, pill(status));
      if (run.risk) button.append(element('span', 'Contains instructions', 'risk'));
      button.setAttribute('aria-current', String(viewing('case') && run.id === state.current?.id));
      button.onclick = () => openCase(run.id).catch(error => feedback(error.message,true));
      fragment.append(button);
    }
    if (append) {
      loadedPages++;
      list.append(fragment);
    } else {
      list.replaceChildren(fragment);
      if (focused) [...list.children].find(node => node.dataset.run === focused)?.focus({preventScroll:true});
      list.scrollTop = scroll;
      loadStats();
    }
    state.nextCursor = cursor;
    $('more-history').hidden = !state.nextCursor;
    $('queue-feedback').textContent = $('history').childElementCount ? '' :
      (query || status ? 'No cases match your search.' : 'No cases yet. Start with an example.');
  } catch (error) {
    if (request === state.queueRequest) $('queue-feedback').textContent = error.message;
  } finally {
    if (request === state.queueRequest) $('more-history').disabled = false;
  }
}
export function refreshQueue() {
  clearTimeout(state.queueTimer);
  state.queueRequest++;
  loadedPages = 1;
  state.nextCursor = null;
  $('history').replaceChildren();
  $('more-history').hidden = true;
  $('queue-feedback').textContent = 'Loading cases…';
  state.queueTimer = setTimeout(() => history(), 200);
}
$('queue-search').addEventListener('input', refreshQueue);
$('queue-status').addEventListener('change', refreshQueue);
// Every deliberate jump to a case goes through here. Background updates never change the view.
export function openCase(id) {
  setView('case');
  $('sidebar').classList.remove('queue-open');
  $('queue-toggle').setAttribute('aria-expanded', 'false');
  return watch(id);
}
export function processRun(run) {
  if (!state.requestWorker || !active(run) || activeRequests.has(run.id)) return;
  if (run.status === 'running' && Date.now() - Date.parse(run.updated_at) < 100000) return;
  const path = '/api/runs/' + encodeURIComponent(run.id) + '/process';
  activeRequests.set(run.id, api(path, {}).catch(() => {
    // A later poll can reconnect or pick up a queued job.
  }).finally(() => activeRequests.delete(run.id)));
}
export function processDelivery(run) {
  const delivery = run.ticket_delivery;
  if (!state.requestWorker || !delivering(run) || activeRequests.has(run.id)) return;
  const pending = delivery.state === 'pending' && Date.now() >= delivery.next_attempt * 1000;
  const expired = delivery.state === 'sending' && Date.now() - Date.parse(delivery.updated_at) > 31000;
  if (!pending && !expired) return;
  const path = '/api/runs/' + encodeURIComponent(run.id) + '/ticket/process';
  activeRequests.set(run.id, api(path, {}).catch(() => {
    // A later poll can recover an unfinished dispatch.
  }).finally(() => activeRequests.delete(run.id)));
}
export async function pollWatch(id) {
  const generation=++state.watchGeneration;
  let version=null;
  let failures=0;
  let wait=250;
  rememberRun(id);
  while(generation===state.watchGeneration) {
    try {
      const run=await api('/api/runs/'+encodeURIComponent(id));
      if(generation!==state.watchGeneration) return;
      failures=0;
      processRun(run);
      processDelivery(run);
      if(version!==run.version || version===null) { render(run); version=run.version; wait=250; }
      if(!active(run) && !delivering(run)) {
        feedback(run.status==='cancelled'?'Investigation cancelled. No review ticket was created.':run.error || (run.ticket_delivery?.state==='failed'?'Ticket delivery failed. Approval is saved; retry delivery below.':['approved','rejected'].includes(run.status)?'Review decision saved.':'Investigation saved. Review the evidence before approving.'),!!run.error || run.ticket_delivery?.state==='failed');
        await history();
        return;
      }
      if(delivering(run)) { feedback('Approval saved. Delivering the review ticket to the help desk…'); }
      else feedback(run.status==='queued' ? 'Investigation queued. You can submit another issue while workers are busy.' : `Investigation running, ${run.trace.length} steps saved. You can leave and return to this run.`);
    } catch(error) {
      if(++failures>=5) { feedback('Progress connection lost. The job may still be running. Select it from history or refresh to reconnect.',true); return; }
    }
    // Look again as soon as this page's own worker request ends; otherwise back off to 1.5 seconds.
    const pause=new Promise(resolve=>setTimeout(resolve,document.hidden?5000:wait));
    await (activeRequests.has(id) ? Promise.race([pause,activeRequests.get(id)]) : pause);
    wait=Math.min(1500,wait*2);
  }
}
export async function watch(id) {
  if (state.activeStream) { state.activeStream.close(); state.activeStream=null; }
  if (state.requestWorker || !window.EventSource) return pollWatch(id);
  const generation=++state.watchGeneration;
  rememberRun(id);
  const source=new EventSource('/api/runs/'+encodeURIComponent(id)+'/events');
  state.activeStream=source;
  source.onmessage=event=>{
    if (generation!==state.watchGeneration) { source.close(); return; }
    const run=JSON.parse(event.data);
    render(run);
    if (run.cancel_requested && run.status==='running') feedback('Cancellation requested. Relay will stop after the current model request finishes.');
    else if (active(run)) feedback(run.status==='queued'?'Investigation queued.':'Investigation running, '+run.trace.length+' steps saved.');
    else if (delivering(run)) feedback('Approval saved. Delivering the ticket to the help desk…');
    else {
      source.close(); state.activeStream=null;
      feedback(run.status==='cancelled'?'Investigation cancelled. No review ticket was created.':run.error || (run.ticket_delivery?.state==='failed'?'Ticket delivery failed. Approval is saved.':['approved','rejected'].includes(run.status)?'Review decision saved.':'Investigation saved. Review the evidence before approving.'),!!run.error || run.ticket_delivery?.state==='failed');
      history().catch(error=>feedback(error.message,true));
    }
  };
  source.onerror=()=>{
    source.close(); state.activeStream=null;
    if(generation===state.watchGeneration) pollWatch(id).catch(error=>feedback(error.message,true));
  };
}

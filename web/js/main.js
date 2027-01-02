import { updateBillingSource } from './actions.js';
import { $, api, element, feedback, recallRun, state } from './core.js';
import { loadPolicies } from './policies.js';
import { startGuest } from './auth.js';
import { loadSaved } from './saved.js';
import { history, openCase } from './runs.js';

export async function initialize() {
  const query = new URL(location.href).searchParams;
  if (/^[1-9][0-9]{0,15}$/.test(query.get('zendesk_ticket') || '')) {
    sessionStorage.setItem('relay-ticket-link', JSON.stringify({id: query.get('zendesk_ticket'), domain: query.get('zendesk_subdomain')}));
  }
  const session = await api('/api/session');
  const status = new URL(location.href).searchParams.get('signin');
  if (status === 'google-failed' || status === 'google-cancelled') {
    window.history.replaceState(null, '', '/');
    $('auth-status').textContent = status === 'google-failed'
      ? 'Google sign-in could not finish. Try again or sign in with a Relay account.'
      : 'Google sign-in was cancelled.';
  }
  if (session.required && !session.user) {
    $('google-auth').hidden = !session.google_login;
    $('auth').hidden = false;
    // Shareable "open the live demo" links: /?guest=1 starts a guest workspace straight away.
    if (query.get('guest') === '1') startGuest();
    return;
  }
  if (session.user?.guest) {
    $('mode').value = 'demo';
    $('mode').options[1].disabled = true;
    $('mode').options[1].textContent = 'Live AI, sign in to use';
  }
  $('app').hidden = false;
  if (session.user) {
    state.lastRunKey = 'relay-last-run:' + session.user.id;
    $('workspace-label').textContent = session.user.guest ? 'Guest, closes in 24 h' : session.user.username;
    if (session.user.guest) {
      $('sign-out').textContent = 'End session';
      $('guest-banner').hidden = false;
    }
    $('workspace-info').hidden = false;
    $('workspace-id').textContent = session.user.id;
    $('sign-out').hidden = false;
    $('policy-library').hidden = false;
    if (session.user.guest) $('workspace-info').hidden = true;
    loadPolicies().catch(error => {$('policy-status').textContent = error.message;});
  }
  loadSaved().catch(() => { /* The recordings are extra; the workspace works without them. */ });
  const config = await api('/api/config');
  state.requestWorker = config.request_worker;
  state.pricing = config.pricing || null;
  state.listPrices = config.list_prices || {};
  if (config.pilot_stripe) {
    const option = element('option', 'My workspace, Stripe Sandbox invoice');
    option.value = 'workspace_invoice';
    $('account').append(option);
  }
  $('pilot-helpdesk').hidden = !config.pilot_zendesk;
  if (config.pilot_zendesk) {
    const ticket = JSON.parse(sessionStorage.getItem('relay-ticket-link') || 'null');
    if (ticket?.domain === config.pilot_zendesk) $('zendesk-ticket').value = ticket.id;
    sessionStorage.removeItem('relay-ticket-link');
    const updateSource = () => {
      const linked = Boolean($('zendesk-ticket').value.trim());
      $('message').disabled = linked;
      $('message').required = !linked;
    };
    $('zendesk-ticket').addEventListener('input', updateSource);
    updateSource();
  }
  if (config.stripe_cases?.length) {
    const group = element('optgroup');
    group.label = 'Stripe Sandbox invoices';
    for (const scenario of config.stripe_cases) {
      const option = element('option', scenario.title);
      option.value = scenario.id;
      option.dataset.stripe = 'true';
      group.append(option);
    }
    $('account').append(group);
  }
  $('mode').options[1].disabled = Boolean(session.user?.guest) || !config.live_available;
  if (session.user && !session.user.guest) $('mode').options[1].textContent = config.live_available ? 'Live AI, ' + (config.provider === 'gemini' ? 'Gemini' : 'OpenAI') : 'Live AI, unavailable';
  if (config.ticket_connector === 'sandbox') {
    state.defaultApprovalHelp = 'Approval sends the suggested reply, rationale, and cited evidence to the help-desk sandbox.';
  }
  await history();
  updateBillingSource();
  const lastRun = recallRun();
  if (lastRun) openCase(lastRun).catch(error => feedback(error.message, true));
}
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
initialize().catch(error => {
  if ($('app').hidden) {
    $('auth').hidden = false;
    $('auth-status').textContent = error.message;
  } else {
    feedback(error.message, true);
  }
});

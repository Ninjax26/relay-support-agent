(async () => {
  const status = document.getElementById('status');
  try {
    const context = await ZAFClient.init().context();
    if (!Number.isSafeInteger(context.ticketId) || context.ticketId <= 0) throw new Error();
    const link = document.getElementById('open');
    const url = new URL('https://relay-support-desk-ruby.vercel.app/');
    url.searchParams.set('zendesk_ticket', String(context.ticketId));
    url.searchParams.set('zendesk_subdomain', context.account.subdomain);
    link.href = url.href;
    link.hidden = false;
    status.textContent = '';
  } catch {
    status.textContent = 'Open a saved ticket to investigate it in Relay.';
  }
})();

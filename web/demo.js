const panels = [...document.querySelectorAll('.case-panel')];
const links = [...document.querySelectorAll('.practice-layout nav a')];
const restart = document.getElementById('restart');
const key = 'relay-practice-invoices-v1';
let decisions = {};
let question = '';
const replies = {
  amount: 'Customer: Both are $49. That still leaves the payment status unclear.',
  status: 'Customer: The first entry posted yesterday. The second is still marked pending.'
};
try {
  const saved = JSON.parse(sessionStorage.getItem(key) || '{}');
  if (Object.hasOwn(replies, saved?.question)) question = saved.question;
  for (const panel of panels) {
    if (['billing_review', 'support_review'].includes(saved?.[panel.id])) decisions[panel.id] = saved[panel.id];
  }
} catch { /* Practice also works with storage disabled. */ }

function persist() {
  try { sessionStorage.setItem(key, JSON.stringify({...decisions, question})); } catch { /* Keep in-page progress. */ }
}

function display(focusHeading = false) {
  const current = panels.find(panel => '#' + panel.id === location.hash) || panels[0];
  for (const [index, panel] of panels.entries()) {
    const choice = decisions[panel.id];
    panel.hidden = panel !== current;
    const link = links[index];
    link.setAttribute('aria-current', panel === current ? 'page' : 'false');
    link.querySelector('span').textContent = choice ? 'Reviewed' : 'Open';
    const followUp = panel.querySelector('[data-follow-up]');
    if (followUp) {
      followUp.hidden = false;
      followUp.querySelector('.follow-up-reply').textContent = replies[question] || '';
      for (const button of followUp.querySelectorAll('[data-question]')) {
        button.setAttribute('aria-pressed', String(button.dataset.question === question));
      }
    }
    panel.querySelector('[data-routing]').hidden = Boolean(followUp) && question !== 'status';
    for (const button of panel.querySelectorAll('[data-choice]')) {
      button.setAttribute('aria-pressed', String(choice === button.dataset.choice));
    }
    panel.querySelector('.case-outcome').hidden = !choice;
    panel.querySelector('.verdict').textContent = choice === panel.dataset.route
      ? 'Your route matches the evidence.' : 'Take another look at the settled payments.';
    const next = panel.querySelector('.next-case');
    const other = panels.find(item => item !== panel && !decisions[item.id]);
    next.hidden = !choice || !other;
    if (other) {
      next.textContent = 'Review ' + other.querySelector('h2').textContent + ' →';
      next.onclick = () => { location.hash = other.id; };
    }
  }
  const count = Object.keys(decisions).length;
  document.getElementById('case-count').textContent = count + ' of ' + panels.length + ' reviewed';
  restart.hidden = count === 0 && !question;
  if (focusHeading) current.querySelector('h2').focus({preventScroll:true});
}

for (const panel of panels) {
  panel.querySelector('.case-outcome').setAttribute('aria-live', 'polite');
  for (const button of panel.querySelectorAll('[data-question]')) {
    button.onclick = () => {
      question = button.dataset.question;
      delete decisions[panel.id];
      persist();
      display();
      panel.querySelector('.follow-up-reply').focus();
    };
  }
  for (const button of panel.querySelectorAll('[data-choice]')) {
    button.onclick = () => {
      decisions[panel.id] = button.dataset.choice;
      persist();
      display();
      const verdict = panel.querySelector('.verdict');
      verdict.tabIndex = -1;
      verdict.focus();
    };
  }
}
restart.onclick = () => {
  decisions = {};
  question = '';
  persist();
  for (const detail of document.querySelectorAll('.case-policy')) detail.open = false;
  history.replaceState(null, '', '#sample_a');
  display(true);
};
window.addEventListener('hashchange', () => display(true));
display();

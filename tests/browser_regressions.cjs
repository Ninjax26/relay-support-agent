// Browser regression checks for the 2026-12-03 bug audit (R01–R03, R05–R08, R10–R13).
// Start `python3 scripts/serve_qa.py` first, then run `node tests/browser_regressions.cjs`.
const engines = require(process.env.RELAY_QA_PLAYWRIGHT || 'playwright');
const assert = require('node:assert/strict');
const base = process.env.RELAY_QA_BASE || 'http://127.0.0.1:18429';
const results = [];
const check = (name, fn) => results.push([name, fn]);

(async () => {
  const engine = process.env.RELAY_QA_BROWSER || 'chromium';
  const browser = await engines[engine].launch({headless: true, channel: process.env.RELAY_QA_CHANNEL});
  const ctx = await browser.newContext({viewport: {width: 1280, height: 900}, colorScheme: 'dark'});
  await ctx.route('**/*', r => new URL(r.request().url()).origin === new URL(base).origin ? r.continue() : r.abort());
  await ctx.addInitScript({path: require.resolve('axe-core/axe.min.js')});
  const p = await ctx.newPage();
  p.setDefaultTimeout(8000);
  const errors = [];
  p.on('pageerror', e => errors.push(e.message));
  const wait = (fn, arg) => p.waitForFunction(fn, arg, {timeout: 8000});
  const status = id => p.evaluate(async id => (await (await fetch('/api/runs/' + id)).json()).status, id);
  async function accessible() {
    const problems = await p.evaluate(async () => {
      const audit = await window.axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a','wcag2aa','wcag21a','wcag21aa']}});
      return audit.violations.map(v => [v.id, v.nodes.slice(0, 5).map(n => ({target: n.target, reason: n.failureSummary}))]);
    });
    if (problems.length) throw new Error(JSON.stringify(problems));
  }
  await p.goto(base);
  await p.locator('#auth-toggle').waitFor();
  await accessible();
  await p.locator('#auth-toggle').click();
  await p.locator('#username').fill('qa' + Date.now());
  await p.locator('#password').fill('temporary review password');
  await p.locator('#auth-submit').click();
  await p.locator('#app').waitFor();
  // The form and a saved case share the main column, so open the form first.
  const compose = async () => { await p.locator('#new-case').click(); await p.locator('#run').waitFor(); };
  async function make(key) {
    await compose();
    await p.locator(`[data-scenario="${key}"]`).click();
    const msg = await p.locator('#message').inputValue();
    await p.locator('#run').click();
    await wait(m => document.querySelector('#run-context').textContent.includes(m) && document.querySelector('#result-state').textContent === 'Needs review', msg);
    return p.locator('#history button.selected').getAttribute('data-run');
  }
  const open = async id => {
    await p.locator(`button[data-run="${id}"]`).click();
    await wait(id => document.querySelector('#history button.selected')?.dataset.run === id, id);
  };

  const outage = await make('outage'), locked = await make('login'), billing = await make('billing');

  check('Notification contrast during entry and dismissal in both themes', async () => {
    const failures = await p.evaluate(async () => {
      const {toast} = await import('/js/ui.js');
      const root = document.documentElement;
      const original = root.getAttribute('data-theme');
      const failures = [];
      try {
        for (const theme of ['dark', 'light']) {
          root.dataset.theme = theme;
          toast('Review saved', 'success', 60000);
          const item = document.querySelector('#toasts .toast:last-child');
          try {
            for (const phase of ['enter', 'leave']) {
              if (phase === 'leave') item.classList.add('leaving');
              // Freeze real CSS animations so axe samples the same frame on every engine.
              const animations = item.getAnimations();
              for (const animation of animations) {
                animation.pause();
                animation.currentTime = animation.effect.getTiming().duration / 2;
              }
              const opacity = getComputedStyle(item).opacity;
              if (opacity !== '1') failures.push([theme, phase, {opacity}]);
              const audit = await window.axe.run(document.getElementById('toasts'), {runOnly: ['color-contrast']});
              for (const violation of audit.violations) {
                failures.push([theme, phase, violation.nodes.map(n => n.failureSummary)]);
              }
              for (const animation of animations) animation.finish();
              void item.offsetWidth;
            }
          } finally { item.remove(); }
        }
      } finally {
        if (original === null) root.removeAttribute('data-theme');
        else root.setAttribute('data-theme', original);
      }
      return failures;
    });
    assert.equal(failures.length, 0, JSON.stringify(failures));
  });

  check('R01 confirmation cannot be redirected to another case', async () => {
    await open(locked);
    await p.locator('#result-state').click();
    await p.keyboard.press('a');
    await p.locator('#confirm[open]').waitFor();
    assert.match(await p.locator('#confirm-body').innerText(), /locked/);
    await p.keyboard.press('Control+k');
    assert.equal(await p.locator('#palette').evaluate(d => d.open), false, 'palette must not open over a confirmation');
    // Force navigation underneath the prompt (as a background update could): the prompt must close.
    await p.evaluate(id => document.querySelector(`button[data-run="${id}"]`).click(), outage);
    await wait(() => !document.querySelector('#confirm').open);
    await p.waitForTimeout(500);
    assert.equal(await status(locked), 'awaiting_approval');
    assert.equal(await status(outage), 'awaiting_approval');
  });

  check('R01 server rejects a decision for a stale case version', async () => {
    const res = await p.evaluate(async id => {
      const run = await (await fetch('/api/runs/' + id)).json();
      const r = await fetch(`/api/runs/${id}/decision`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({decision: 'approve', expected_version: run.version - 1})});
      return {code: r.status, error: (await r.json()).error};
    }, outage);
    assert.equal(res.code, 400);
    assert.match(res.error, /changed after you opened it/);
    assert.equal(await status(outage), 'awaiting_approval');
  });

  check('R01 confirmed approval applies only to the case in the prompt', async () => {
    await open(locked);
    await p.locator('#result-state').click();
    await p.keyboard.press('a');
    await p.locator('#confirm-ok').click();
    await wait(() => document.querySelector('#result-state').textContent === 'Approved');
    assert.equal(await status(locked), 'approved');
    assert.equal(await status(outage), 'awaiting_approval');
  });

  check('R02 a late save does not take the reviewer back', async () => {
    await open(billing);
    let release, begun;
    const gate = new Promise(r => release = r), started = new Promise(r => begun = r);
    await p.route('**/decision', async r => { begun(); await gate; await r.continue(); });
    await p.locator('#approve').click();
    await started;
    await open(outage);
    release();
    await wait(id => document.querySelector(`button[data-run="${id}"] .pill`)?.textContent === 'Approved', billing);
    await p.waitForTimeout(400);
    assert.match(await p.locator('#run-context').innerText(), /503/);
    assert.equal(await p.locator('#result-state').innerText(), 'Needs review');
    assert.equal(await status(billing), 'approved');
    await p.unroute('**/decision');
  });

  check('A late cancellation refreshes the queue without changing the selected case', async () => {
    let release, started;
    const gate = new Promise(resolve => { release = resolve; });
    const cancelling = new Promise(resolve => { started = resolve; });
    const queued = await p.evaluate(async () => {
      const response = await fetch('/api/runs', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({message: 'Waiting for cancellation'})});
      return (await response.json()).id;
    });
    const processPath = `**/runs/${queued}/process`;
    const cancelPath = `**/runs/${queued}/cancel`;
    await p.route(processPath, route => route.abort());
    await p.route(cancelPath, async route => { started(); await gate; await route.continue(); });
    try {
      await p.locator('#refresh').click();
      await open(queued);
      await p.locator('#cancel-run').click();
      await cancelling;
      await open(outage);
      release();
      await wait(id => document.querySelector(`button[data-run="${id}"] .pill`)?.textContent === 'Cancelled', queued);
      assert.equal(await status(queued), 'cancelled');
      assert.match(await p.locator('#run-context').innerText(), /503/);
      assert.equal(await p.locator('#result-state').innerText(), 'Needs review');
      await open(queued);
      await wait(() => document.querySelector('#result-state').textContent === 'Cancelled');
      assert.match(await p.locator('#answer').innerText(), /cancelled/i);
      assert.doesNotMatch(await p.locator('#answer').innerText(), /will appear/i);
      await open(outage);
    } finally {
      release();
      await p.unroute(processPath);
      await p.unroute(cancelPath);
    }
  });

  check('R05 reverse tab stays inside the evidence drawer', async () => {
    await open(outage);
    await p.locator('.evidence-chip').first().click();
    await p.keyboard.press('Shift+Tab');
    assert.ok(await p.evaluate(() => document.querySelector('#drawer').contains(document.activeElement)));
    await p.keyboard.press('Tab');
    assert.ok(await p.evaluate(() => document.querySelector('#drawer').contains(document.activeElement)));
  });

  check('R06 background shortcuts are suspended while the drawer is open', async () => {
    await p.keyboard.press('n');
    assert.equal(await p.locator('#drawer').isHidden(), false);
    assert.ok(await p.evaluate(() => document.querySelector('#drawer').contains(document.activeElement)));
    await p.keyboard.press('Escape');
    assert.ok(await p.evaluate(() => document.activeElement.classList.contains('evidence-chip')));
  });

  check('Checked facts are marked in the reply and in the records', async () => {
    for (const [id, facts] of [[billing, ['two settled', 'USD 49', 'INV-204']], [outage, ['degraded', 'ap-south-1', 'INC-042']]]) {
      await open(id);
      const [reply, records] = await p.evaluate(() => ['#answer mark', '#citations mark'].map(s => [...document.querySelectorAll(s)].map(n => n.textContent)));
      assert.deepEqual(reply, facts);
      for (const text of facts.slice(1)) assert.ok(records.includes(text), text + ' is not marked in a record');
      const summary = await p.evaluate(async id => (await (await fetch('/api/runs/' + id)).json()).answer.summary, id);
      assert.equal(await p.locator('#answer').textContent(), summary, 'marking must not change the reply');
    }
  });

  check('Review shortcuts do nothing while the reviewer is writing a new case', async () => {
    await open(outage);
    await compose();
    await p.locator('#compose-view h1').click();
    await p.keyboard.press('a');
    await p.keyboard.press('r');
    await p.keyboard.press('e');
    assert.equal(await p.locator('#confirm').evaluate(d => d.open), false);
    assert.equal(await p.locator('#review-editor').evaluate(n => n.hidden), true);
    assert.equal(await status(outage), 'awaiting_approval');
    assert.equal(await p.locator('#workspace').getAttribute('data-view'), 'compose');
    await open(outage);
    assert.equal(await p.locator('#approve').isVisible(), true);
  });

  check('A recorded AI run can be read but not approved', async () => {
    await open(outage);
    await compose();
    assert.equal(await p.locator('#saved-list button').count(), 4);
    await p.locator('#saved-list button').first().click();
    assert.equal(await p.locator('#result-state').textContent(), 'Recorded AI run');
    assert.match(await p.locator('#result-meta').innerText(), /Gemini 3.1 Flash-Lite/);
    assert.equal(await p.locator('#approve').isVisible(), false);
    assert.ok(await p.locator('#answer mark').count() > 0);
    assert.equal(await p.locator('#trace details').count(), 10);
    assert.match(await p.locator('#run-cost').innerText(), /\$0\.0\d+/);
    await accessible();
    for (const key of ['a', 'r', 'e']) await p.keyboard.press(key);
    assert.equal(await p.locator('#confirm').evaluate(d => d.open), false);
    // Refreshing the queue must not ask the server for a case it does not have.
    await p.locator('#refresh').click();
    await p.waitForTimeout(600);
    assert.equal(await p.locator('#result-state').textContent(), 'Recorded AI run');
    assert.equal(await p.locator('#toasts .toast-error').count(), 0);
    await open(outage);
    assert.equal(await p.locator('#saved-note').isVisible(), false);
    assert.equal(await p.locator('#approve').isVisible(), true);
  });

  check('Refused drafts say why, and the numbers are explained', async () => {
    await compose();
    await p.locator('#saved-list button').first().click();
    assert.equal(await p.locator('#trace .trace-revise .step-reason').count(), 3);
    assert.match(await p.locator('#trace .step-reason').first().innerText(), /cite/i);
    await p.locator('.explain summary').click();
    assert.match(await p.locator('.explain').innerText(), /read again at every step/);
    await accessible();
  });

  check('A failed case is announced as an error on both update paths', async () => {
    await open(outage);
    const failed = await p.evaluate(async id => ({...(await (await fetch('/api/runs/' + id)).json()), status: 'failed', answer: null, error: 'Relay used all 16 steps.'}), outage);
    const path = `**/api/runs/${outage}`;
    await p.route(path, route => route.fulfill({json: failed}));
    await p.evaluate(run => {
      window.realEvents = window.EventSource;
      window.EventSource = class { constructor() { setTimeout(() => this.onmessage({data: JSON.stringify(run)}), 50); } close() {} };
    }, failed);
    const runs = (await p.evaluate(() => document.querySelector('link[rel=modulepreload][href$="/runs.js"]').href));
    const core = runs.replace('runs.js', 'core.js');
    try {
      for (const polling of [true, false]) {
        await p.evaluate(async ([core, polling]) => { const {state, feedback} = await import(core); state.requestWorker = polling; feedback(''); }, [core, polling]);
        await p.locator(`button[data-run="${outage}"]`).click();
        await wait(() => document.querySelector('#feedback').textContent === 'Investigation stopped. Relay used all 16 steps.');
        assert.equal(await p.locator('#feedback').evaluate(n => n.classList.contains('error')), true);
        // The card already shows it, so it is not repeated above the title or in a pop-up.
        assert.ok(await p.locator('#feedback').evaluate(n => n.getBoundingClientRect().height <= 1));
        assert.equal(await p.locator('#toasts .toast-error').count(), 0);
        await compose();
        assert.ok(await p.locator('#feedback').evaluate(n => n.getBoundingClientRect().height > 10), 'visible while writing a new case');
      }
    } finally {
      await p.unroute(path);
      await p.evaluate(async core => { window.EventSource = window.realEvents; (await import(core)).state.requestWorker = true; }, core);
      await open(outage);
    }
  });

  check('A finished case appears without waiting for the slow poll', async () => {
    await compose();
    await p.locator('#message').fill('Timing check for API timeouts');
    const started = Date.now();
    await p.locator('#run').click();
    await wait(() => document.querySelector('#run-context').textContent.startsWith('Timing check') && document.querySelector('#result-state').textContent === 'Needs review');
    assert.ok(Date.now() - started < 1200, 'took ' + (Date.now() - started) + ' ms');
  });

  check('The case list opens and closes on a phone', async () => {
    await p.setViewportSize({width: 390, height: 800});
    try {
      assert.equal(await p.locator('#queue-search').isVisible(), false);
      await p.locator('#queue-toggle').click();
      await accessible();
      await open(billing);
      assert.equal(await p.locator('#queue-search').isVisible(), false);
      assert.equal(await p.locator('#queue-toggle').getAttribute('aria-expanded'), 'false');
    } finally { await p.setViewportSize({width: 1280, height: 900}); }
  });

  check('Both themes and views pass the accessibility audit', async () => {
    await open(outage);
    for (const theme of ['light', 'dark']) {
      await p.evaluate(theme => { document.documentElement.dataset.theme = theme; }, theme);
      await p.waitForTimeout(250);
      await accessible();
      await compose();
      await accessible();
      await open(outage);
    }
  });

  check('R07/R08 approved heading and report keep account facts', async () => {
    await open(locked);
    assert.equal(await p.locator('#reply-heading').innerText(), 'Approved reply');
    const file = p.waitForEvent('download');
    await p.locator('#download-report').click();
    const md = require('node:fs').readFileSync(await (await file).path(), 'utf8');
    assert.match(md, /## Approved reply/);
    assert.doesNotMatch(md, /Suggested reply|still requires human review|review required/i);
    assert.match(await p.locator('#agent-state details summary').textContent(), /approved/i);
    assert.match(md, /plan: Business/);
    assert.match(md, /locked: true/);
  });

  check('Reports follow draft, edited and rejected decisions', async () => {
    const reports = await p.evaluate(async id => {
      const {caseReport} = await import('/js/report.js');
      const run = await (await fetch('/api/runs/' + id)).json();
      return [caseReport(run), caseReport({...run,status:'approved',reviewed_summary:'Edited by reviewer.'}),
        caseReport({...run,status:'rejected'})];
    }, outage);
    assert.match(reports[0], /## Suggested customer reply/);
    assert.match(reports[0], /review required/);
    assert.match(reports[1], /## Approved reply · edited by reviewer/);
    assert.match(reports[1], /### Original agent draft/);
    assert.match(reports[2], /## Rejected reply/);
    for (const report of reports.slice(1)) assert.doesNotMatch(report, /still requires human review|review required/i);
  });

  check('R10 policy upload accepts 3,000 code points of emoji', async () => {
    await compose();
    await p.locator('#policy-library summary').first().click();
    const text = '📦'.repeat(1600);
    await p.locator('#policy-file').setInputFiles({name: 'symbols.txt', mimeType: 'text/plain', buffer: Buffer.from(text)});
    await wait(() => document.querySelector('#policy-text').value.length > 0);
    assert.equal(await p.locator('#policy-status').innerText(), '');
    await p.locator('#policy-title').fill('Shipping symbols');
    await p.locator('#save-policy').click();
    await wait(() => /saved/i.test(document.querySelector('#policy-status').textContent));
    const boundary = 'é'.repeat(1500) + '📦'.repeat(1500);
    await p.locator('#policy-file').setInputFiles({name: 'limit.txt', mimeType: 'text/plain', buffer: Buffer.from(boundary)});
    await wait(() => document.querySelector('#policy-count-chars').textContent.startsWith('3,000'));
    assert.equal(await p.locator('#policy-status').innerText(), '');
    await p.locator('#policy-file').setInputFiles({name: 'over.txt', mimeType: 'text/plain', buffer: Buffer.from(boundary + 'a')});
    await wait(() => /3,001/.test(document.querySelector('#policy-status').textContent));
  });

  check('Policy titles count symbols consistently for typing and filenames', async () => {
    const title = p.locator('#policy-title');
    for (const count of [100, 119, 120, 121]) {
      const value = '📦'.repeat(count - 1) + 'é';
      await title.fill(value);
      assert.equal(await title.inputValue(), value);
      assert.equal(await title.evaluate(node => node.validity.valid), count <= 120);
    }
    const filename = 'a'.repeat(119) + '📦';
    await p.locator('#policy-file').setInputFiles({name: filename + '.md', mimeType:'text/markdown', buffer:Buffer.from('Test policy')});
    await wait(() => document.querySelector('#policy-text').value === 'Test policy');
    assert.equal(await title.inputValue(), filename);
    assert.equal(await title.evaluate(node => node.validity.valid), true);
    await p.locator('#save-policy').click();
    await wait(value => document.querySelector('#policies').textContent.includes(value), filename);
  });

  check('R11 accented search finds the exact word', async () => {
    const found = await p.evaluate(async () => {
      const run = await (await fetch('/api/runs', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({message: 'Étiquette de retour pour ma commande'})})).json();
      const search = async q => (await (await fetch('/api/runs?q=' + encodeURIComponent(q))).json()).items.some(i => i.id === run.id);
      return [await search('Étiquette'), await search('étiquette'), await search('tiquette')];
    });
    assert.deepEqual(found, [true, true, true]);
  });

  check('R12 long identical replies produce no phantom edits', async () => {
    const stats = await p.evaluate(async () => {
      const {wordDiff, diffStats} = await import('/js/diff.js');
      const words = Array.from({length: 800}, (_, i) => 'w' + (i % 7)).join(' ');
      return [diffStats(wordDiff(words, words)), diffStats(wordDiff(words, 'changed' + words.slice(2)))];
    });
    assert.deepEqual(stats, [{added: 0, removed: 0, approximate: false}, {added: 1, removed: 1, approximate: false}]);
  });

  check('Mobile reflow and keyboard command navigation', async () => {
    try {
      for (const width of [320, 390, 768, 1280]) {
        await p.setViewportSize({width, height: 800});
        const overflow = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        assert.ok(overflow <= 1, 'Overflow at ' + width + 'px by ' + overflow + 'px');
      }
      await accessible();
      await p.locator('#palette-open').focus();
      await p.keyboard.press('Enter');
      const input = p.getByRole('combobox', {name: 'Search cases and commands'});
      await input.waitFor();
      await p.keyboard.press('ArrowDown');
      assert.equal(await input.getAttribute('aria-activedescendant'), await p.locator('#palette-list').getByRole('option', {selected:true}).getAttribute('id'));
      await accessible();
      await input.fill('no matching commands 987654321');
      assert.equal(await input.getAttribute('aria-activedescendant'), null);
      await p.keyboard.press('Escape');
      await wait(() => !document.querySelector('#palette').open);
      assert.equal(await p.evaluate(() => document.activeElement.id), 'palette-open');
    } finally {
      await p.setViewportSize({width:1280, height:900});
      await p.evaluate(() => document.querySelector('#palette').close());
    }
  });

  check('R13 theme follows the toggle when storage writes fail', async () => {
    await p.evaluate(() => { Storage.prototype.setItem = () => { throw new DOMException('full', 'QuotaExceededError'); }; });
    await p.locator('#theme-toggle').click();
    const state = await p.evaluate(() => ({theme: document.documentElement.dataset.theme, toast: document.querySelector('#toasts').textContent}));
    assert.equal(state.theme, 'light');
    assert.match(state.toast, /Theme: light/);
  });

  check('R03 a case opens when storage is full', async () => {
    await p.locator(`button[data-run="${outage}"]`).click();
    await p.locator(`button[data-run="${billing}"]`).click();
    await wait(() => document.querySelector('#run-context').textContent.includes('charged twice'));
  });

  check('A slow submission keeps the selected case and unsaved reply', async () => {
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    await p.route('**/api/runs', async route => {
      const response = await route.fetch();
      await gate;
      await route.fulfill({response});
    });
    try {
      await compose();
      await p.locator('[data-scenario="login"]').click();
      const start = p.waitForRequest(r => r.method() === 'POST' && r.url().endsWith('/api/runs'));
      await p.locator('#run').click();
      await start;
      await open(outage);
      await p.locator('#edit-reply').click();
      await p.locator('#review-text').fill('Unsaved on original case');
      release();
      await p.getByRole('button', {name:'Open case', exact:true}).waitFor();
      assert.equal(await p.locator('#history .selected').getAttribute('data-run'), outage);
      assert.equal(await p.locator('#review-text').inputValue(), 'Unsaved on original case');
      assert.ok(await p.locator('#review-text').isVisible());
      await p.locator('#edit-reply').click();
    } finally {
      release();
      await p.unroute('**/api/runs');
    }
  });

  check('Older filtered queue entries stay visible after selection and refresh', async () => {
    const count = await p.evaluate(async () => {
      for (let i=0; i<18; i++) {
        const res = await fetch('/api/runs', {method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({message:'Example case ' + i})});
        if (res.status !== 202) throw new Error('Queue fixture ' + res.status);
      }
      return (await (await fetch('/api/runs?limit=100&q=a')).json()).items.length;
    });
    assert.ok(count > 20);
    await p.locator('#queue-search').fill('a');
    await p.locator('#more-history').click();
    await wait(n => document.querySelectorAll('#history [data-run]').length === n, count);
    const refreshed = p.waitForResponse(r => {
      const url = new URL(r.url());
      return url.pathname === '/api/runs' && url.searchParams.get('limit') === '40';
    });
    await open(outage);
    await refreshed;
    await wait(() => !document.querySelector('#more-history').disabled);
    assert.equal(await p.locator('#history [data-run]').count(), count);
    assert.equal(await p.locator('#history .selected').getAttribute('data-run'), outage);
    await p.locator('#queue-search').fill('503');
    await wait(() => document.querySelectorAll('#history [data-run]').length === 1);
  });

  check('A conflicting approval shows the saved text and no success toast', async () => {
    const text = 'The service team should review this issue.';
    const result = await p.evaluate(async ({id,text}) => {
      const res = await fetch('/api/runs/' + id + '/decision', {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({decision:'approve',edited_summary:text})});
      return res.status;
    }, {id:outage, text});
    assert.equal(result, 200);
    await p.locator('#approve').click();
    await wait(() => document.querySelector('#feedback').textContent.includes('different reply'));
    assert.equal(await p.locator('#answer').innerText(), text);
    assert.equal(await p.locator('#result-state').innerText(), 'Approved');
    assert.equal(await p.locator('#toasts .toast-success').filter({hasText:'Approved'}).count(), 0);
  });

  check('Trace shows time, tokens and cost for the case', async () => {
    await open(outage);
    const cost = await p.locator('#run-cost').innerText();
    assert.match(cost, /Total time/);
    assert.match(cost, /\$0 \(scripted demo\)/);
    assert.ok(await p.locator('#trace .time-bar').count() > 0);
  });

  check('A visitor can open a guest workspace from a link and stays in demo mode', async () => {
    const guest = await browser.newContext({viewport: {width: 1280, height: 900}});
    await guest.route('**/*', r => new URL(r.request().url()).origin === new URL(base).origin ? r.continue() : r.abort());
    const g = await guest.newPage();
    let releaseConfig;
    const gate = new Promise(resolve => { releaseConfig = resolve; });
    await g.route('**/api/config', async route => { await gate; await route.continue(); });
    await g.goto(base + '/?guest=1');
    await g.locator('#app').waitFor({state: 'visible'});
    assert.equal(await g.locator('#guest-banner').isVisible(), true);
    assert.equal(await g.locator('#mode option[value="live"]').evaluate(o => o.disabled), true);
    const configured = g.waitForResponse(r => new URL(r.url()).pathname === '/api/config');
    releaseConfig();
    await configured;
    await g.locator('[data-scenario="billing"]').click();
    await g.locator('#run').click();
    await g.waitForFunction(() => document.querySelector('#result-state').textContent === 'Needs review', null, {timeout: 8000});
    assert.equal(await g.evaluate(() => location.search), '');
    await guest.close();
  });

  let failed = 0;
  for (const [name, fn] of results) {
    try { await fn(); console.log('ok   ' + name); }
    catch (error) { failed++; console.log('FAIL ' + name + '\n     ' + error.message.split('\n')[0]); }
  }
  if (errors.length) { failed++; console.log('FAIL page errors: ' + errors.join(' | ')); }
  await browser.close();
  console.log(`${results.length - failed}/${results.length} browser regression checks passed`);
  process.exitCode = failed ? 1 : 0;
})().catch(error => { console.error(error); process.exit(1); });

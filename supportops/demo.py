"""Public practice inbox using synthetic, rules-based investigations."""
from functools import lru_cache
from html import escape

from .agent import investigate

COMPLAINT = "I think I was charged twice for the same invoice."


def case_panel(account, follow_up=False):
    run = investigate(COMPLAINT, account, "demo")
    records = {record["id"]: record for record in run["evidence"]}
    invoice, policy = records["ACCOUNT"], records["KB-101"]
    rows = "".join(
        f'<tr><th scope="row">{escape(p["payment_id"])}</th><td>Settled</td><td>{escape(p["amount"])}</td></tr>'
        for p in invoice["payments"]
    )
    answer = run["answer"]
    case_id = "sample_pending" if follow_up else account
    title = "Pending bank entry" if follow_up else invoice["name"]
    message = (
        "My banking app shows two $49 entries. Can you tell if both went through?"
        if follow_up else COMPLAINT
    )
    conversation = """<fieldset class="practice-controls" data-follow-up hidden>
      <legend>What should you ask the customer?</legend>
      <button type="button" data-question="amount">Are both entries for the same amount?</button>
      <button type="button" data-question="status">Does the second entry say pending or posted?</button>
      <p class="follow-up-reply" aria-live="polite" tabindex="-1"></p></fieldset>""" if follow_up else ""
    recommendation = (
        "The invoice shows one settled payment and the customer reports a pending bank entry. "
        "Keep the case with support. Ask the customer to follow up with the transaction date and "
        "reference if the second entry posts."
        if follow_up else answer["summary"]
    )
    return f"""<article class="case-panel" id="{case_id}" data-route="{escape(answer['action'])}">
      <header><p class="eyebrow">Billing investigation</p><h2 tabindex="-1">{escape(title)}</h2></header>
      <blockquote><small>Customer message</small>“{escape(message)}”</blockquote>
      <h3>Payment records</h3><p>Invoice total <strong>USD {escape(invoice['invoice_amount'])}</strong></p>
      <table><thead><tr><th>Payment reference</th><th>Status</th><th>USD</th></tr></thead><tbody>{rows}</tbody></table>
      <details class="case-policy"><summary>Read the billing policy</summary><p>{escape(policy['text'])}</p></details>
      {conversation}
      <fieldset class="practice-controls" data-routing hidden><legend>Which queue should handle this?</legend>
      <button type="button" data-choice="billing_review">Billing review</button>
      <button type="button" data-choice="support_review">Support review</button></fieldset>
      <section class="case-outcome"><p class="verdict"></p><h3>Relay’s recommendation</h3>
      <strong>{escape(answer['action'].replace('_',' ').capitalize())}</strong><p>{escape(recommendation)}</p>
      <button type="button" class="next-case" hidden></button></section></article>"""


@lru_cache(maxsize=1)
def invoice_demo():
    panels = "".join(case_panel(key) for key in ("sample_a", "sample_b")) + case_panel("sample_b", follow_up=True)
    return ("""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
      <title>Practice inbox · Relay</title><script src="/theme.js"></script><link rel="stylesheet" href="/styles.css"><script src="/demo.js" defer></script></head>
      <body><main class="practice"><header class="practice-bar"><strong>↗ Relay</strong><a href="/">Open workspace ↗</a></header>
      <p class="eyebrow orange">Support desk / Practice</p><h1>Three cases. Follow the evidence.</h1>
      <p>Inspect the synthetic payments and route each case. Compare your decision with Relay’s rules-based investigation.</p>
      <div class="practice-layout"><nav aria-label="Practice inbox"><h2>Inbox</h2>
      <a href="#sample_a">Sample invoice A <span></span></a><a href="#sample_b">Sample invoice B <span></span></a>
      <a href="#sample_pending">Pending bank entry <span></span></a>
      <p id="case-count" aria-live="polite"></p><button type="button" id="restart" hidden>Restart practice</button></nav>
      <div>""" + panels + """</div></div></main></body></html>""").encode()

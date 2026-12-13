"""Read-only Stripe invoice evidence for two administrator-selected USD sandbox cases."""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal


STRIPE_API = "https://api.stripe.com/v1"
STRIPE_VERSION = "2026-11-18.endive"
INVOICE_ID = re.compile(r"in_[A-Za-z0-9]{1,80}")
SCOPES = (
    ("stripe_a", "Stripe sandbox · Invoice A", "RELAY_STRIPE_INVOICE_A"),
    ("stripe_b", "Stripe sandbox · Invoice B", "RELAY_STRIPE_INVOICE_B"),
)
MAX_PAYMENTS = 20
MAX_RESPONSE = 262_144


class StripeEvidenceError(ValueError):
    pass


def sandbox_key():
    key = os.environ.get("RELAY_STRIPE_SANDBOX_KEY", "")
    return key if re.fullmatch(r"(?:rk|sk)_test_[A-Za-z0-9]{12,}", key) else ""


def configured_invoices():
    if not sandbox_key():
        return {}
    cases = {}
    for case_id, title, setting in SCOPES:
        invoice_id = os.environ.get(setting, "")
        if INVOICE_ID.fullmatch(invoice_id):
            cases[case_id] = {"name": title, "stripe_invoice": invoice_id}
    if len({case["stripe_invoice"] for case in cases.values()}) != len(cases):
        return {}
    return cases


class RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_record(path, key=None):
    key = sandbox_key() if key is None else key
    if not key:
        raise StripeEvidenceError("Stripe Sandbox credentials are unavailable.")
    request = urllib.request.Request(
        STRIPE_API + path,
        method="GET",
        headers={"Authorization": "Bearer " + key, "Stripe-Version": STRIPE_VERSION, "Accept": "application/json"},
    )
    try:
        with urllib.request.build_opener(RejectRedirects()).open(request, timeout=8) as response:
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise StripeEvidenceError("Stripe returned more data than the investigation can inspect.")
        return json.loads(raw)
    except urllib.error.HTTPError as exc:
        status = exc.code
        exc.close()
        if status in {401, 403}:
            message = "Stripe Sandbox access was denied. Check that the server key has invoice read access."
        elif status == 404:
            message = "The configured Stripe Sandbox invoice was not found."
        elif status == 429:
            message = "Stripe Sandbox reached its rate limit. Retry later."
        else:
            message = "Stripe Sandbox could not provide the invoice evidence."
        raise StripeEvidenceError(message) from None
    except (urllib.error.URLError, TimeoutError, UnicodeError, json.JSONDecodeError):
        raise StripeEvidenceError("Stripe Sandbox invoice evidence could not be read.") from None


def invoice_evidence(case, *, key=None):
    invoice_id = case["stripe_invoice"]
    if not INVOICE_ID.fullmatch(invoice_id):
        raise StripeEvidenceError("The configured Stripe Sandbox invoice ID is invalid.")
    read = get_record if key is None else lambda path: get_record(path, key=key)
    invoice = read("/invoices/" + invoice_id)
    if (not isinstance(invoice, dict) or invoice.get("id") != invoice_id or invoice.get("object") != "invoice"
            or invoice.get("livemode") is not False or invoice.get("currency") != "usd"
            or type(invoice.get("amount_due")) is not int or invoice["amount_due"] <= 0):
        raise StripeEvidenceError("Stripe returned an unexpected invoice. The connector expects a positive USD sandbox invoice.")

    overpaid = invoice.get("amount_overpaid", 0)
    if type(overpaid) is not int or overpaid < 0:
        raise StripeEvidenceError("Stripe returned an invalid invoice overpayment amount.")
    query = urllib.parse.urlencode({"invoice": invoice_id, "limit": MAX_PAYMENTS})
    ledger = read("/invoice_payments?" + query)
    if (not isinstance(ledger, dict) or ledger.get("object") != "list" or ledger.get("has_more") is not False
            or not isinstance(ledger.get("data"), list) or len(ledger["data"]) > MAX_PAYMENTS):
        raise StripeEvidenceError("Stripe did not return a complete invoice payment list within the investigation limit.")

    payments = []
    sources = set()
    for row in ledger["data"]:
        if (not isinstance(row, dict) or row.get("object") != "invoice_payment" or row.get("invoice") != invoice_id
                or row.get("livemode") is not False or row.get("currency") != "usd"
                or row.get("status") not in ("open", "paid", "canceled")):
            raise StripeEvidenceError("Stripe returned an unexpected invoice payment record.")
        if row["status"] != "paid":
            continue
        payment = row.get("payment")
        kind = payment.get("type") if isinstance(payment, dict) else None
        payment_id = payment.get(kind) if kind in ("payment_intent", "charge", "payment_record") else None
        row_id = row.get("id")
        amount = row.get("amount_paid")
        requested = row.get("amount_requested")
        if (not isinstance(payment_id, str) or not re.fullmatch(r"(?:pi|ch|pr)_[A-Za-z0-9]{1,80}", payment_id)
                or not isinstance(row_id, str) or not re.fullmatch(r"inpay_[A-Za-z0-9]{1,80}", row_id)
                or type(amount) is not int or amount < 0
                or type(requested) is not int or requested <= 0 or payment_id in sources):
            raise StripeEvidenceError("Stripe did not provide distinct, valid paid records for this invoice.")
        sources.add(payment_id)
        payments.append({"invoice": invoice_id, "payment_id": row_id, "stripe_payment": payment_id,
                         "amount": str(Decimal(amount).scaleb(-2)), "currency": "USD", "state": "settled",
                         "amount_minor": amount, "requested_minor": requested})

    due = invoice["amount_due"]
    amounts = [payment["amount_minor"] for payment in payments]
    outcome = "needs_review"
    if amounts == [due] and overpaid == 0:
        outcome = "single"
    elif (amounts == [due, due] or
          (overpaid == due and sorted(amounts) == [0, due] and all(payment["requested_minor"] == due for payment in payments))):
        outcome = "duplicate"
    return {"id": "ACCOUNT", "name": case["name"], "source": "stripe_sandbox", "invoice": invoice_id,
            "invoice_amount": str(Decimal(due).scaleb(-2)), "invoice_amount_minor": due,
            "invoice_overpaid": str(Decimal(overpaid).scaleb(-2)), "invoice_overpaid_minor": overpaid,
            "currency": "USD", "payments": payments, "billing_outcome": outcome}

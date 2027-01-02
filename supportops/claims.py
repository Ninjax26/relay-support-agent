"""Structured claims: the facts a proposal asserts, checked field by field against cited records.

The agent declares each factual assertion in its reply as a typed claim, for example
{"type": "payment_amount", "subject": "INV-204", "value": "USD 49"}. Relay checks every claim
directly against the cited ACCOUNT and STATUS-* records instead of trying to parse English, and
requires every recognised fact mentioned in the reply text to be declared as a claim. The
English rules in verification.py remain as a backstop for replies without claims.
"""
import re
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation

CLAIM_TYPES = {
    "payment_amount": "subject: invoice ID or empty; value: currency and amount, e.g. 'USD 49'",
    "settled_payment_count": "subject: invoice ID or empty; value: integer, e.g. '2'",
    "duplicate_payment": "subject: invoice ID or empty; value: 'true' or 'false'",
    "account_plan": "subject: empty; value: Basic, Pro or Business",
    "account_locked": "subject: empty; value: 'true' or 'false'",
    "export_eligible": "subject: empty; value: 'true' or 'false'",
    "service_state": "subject: api or exports; value: operational, degraded or down",
    "incident_region": "subject: api or exports; value: region, e.g. 'ap-south-1'",
    "incident_id": "subject: api or exports; value: incident ID, e.g. 'INC-042'",
}
MAX_CLAIMS = 20
# Shared between typed claims, generated replies and reviewer edits.
_CODES = ("USD EUR GBP INR CAD AUD JPY CHF CNY SGD NZD HKD MXN BRL SEK NOK DKK PLN "
          "AED SAR ZAR KRW TWD THB MYR IDR PHP VND ILS PKR BDT LKR NPR RUB EGP "
          "QAR KWD BHD OMR NGN KES CZK HUF RON COP CLP ARS UAH ISK").split()
_NAMES = {
    "us dollar": "USD", "u.s. dollar": "USD", "dollar": "USD",
    "canadian dollar": "CAD", "australian dollar": "AUD", "singapore dollar": "SGD",
    "new zealand dollar": "NZD", "hong kong dollar": "HKD", "euro": "EUR",
    "british pound": "GBP", "pound": "GBP", "indian rupee": "INR", "rupee": "INR",
    "yen": "JPY", "yuan": "CNY", "swiss franc": "CHF", "dirham": "AED",
}
_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY",
            "US$": "USD", "CA$": "CAD", "AU$": "AUD", "S$": "SGD"}
_CURRENCY = "|".join(_CODES + ["(?-i:TRY|PEN)"] + [re.escape(k).replace(r"\ ", r"\s+") + "s?" for k in _NAMES])
_SIGNS = "|".join(map(re.escape, sorted(_SYMBOLS, key=len, reverse=True)))
_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
MONEY = re.compile(rf"(?:\b({_CURRENCY})|({_SIGNS}))\s*({_AMOUNT})\b"
                   rf"|(?<![\w.,-])({_AMOUNT})\s*({_CURRENCY})\b", re.I)
# Request digits instead of guessing a numeric value from prose.
WORD_AMOUNT = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|"
    rf"ninety|hundred|thousand|million|billion)[\s-]+(?:{_CURRENCY})\b", re.I)
REGION = re.compile(r"\b[a-z]{2}(?:-[a-z]+)+-\d+\b", re.I)
INCIDENT = re.compile(r"\bINC-[a-z0-9]+\b", re.I)
PLAN = re.compile(r"\b(?:(?:your|the|current)\s+(?:account\s+)?plan\s+is|(?:is|are)\s+on\s+the)\s+(Basic|Pro|Business)\b", re.I)
LOCK = re.compile(r"\b(?:your|the) account is (not (?:marked )?|marked )?locked\b", re.I)
COUNT = re.compile(rf"\b(one|two|three|four|five|\d+)\s+(?:full\s+)?(?:settled|paid)\s+(?:(?:{MONEY.pattern})\s+)?(?:payments?|allocations?)\b", re.I)
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def left_open(text, start):
    """True when "whether" or "if" leads straight into the statement, as in "if your account is on the Pro plan".

    A comma or more than three words in between ends the condition, so "If that fails, you are on the Basic plan" is a claim.
    """
    return bool(re.search(r"\b(?:whether|if)[^\S\r\n]+(?:[\w']+[^\S\r\n]+){0,3}$", text[:start], re.I))


def schema():
    """JSON schema for the claims argument (strict-mode compatible)."""
    return {"type": "array", "description": "Every factual assertion in the reply and reason. Use [] if none. Types: "
            + "; ".join(f"{name} ({rule})" for name, rule in CLAIM_TYPES.items()),
            "items": {"type": "object", "additionalProperties": False, "required": ["type", "subject", "value"],
                      "properties": {"type": {"type": "string", "enum": list(CLAIM_TYPES)},
                                     "subject": {"type": "string"}, "value": {"type": "string"}}}}


def validate(claims):
    """Shape check used by the tool layer. Returns the claims or raises ValueError."""
    if not isinstance(claims, list) or len(claims) > MAX_CLAIMS:
        raise ValueError(f"claims must be a list of at most {MAX_CLAIMS} objects")
    for claim in claims:
        if not isinstance(claim, dict) or set(claim) != {"type", "subject", "value"}:
            raise ValueError("Each claim needs exactly type, subject and value")
        if claim["type"] not in CLAIM_TYPES or not all(isinstance(claim[k], str) and len(claim[k]) <= 200 for k in ("subject", "value")):
            raise ValueError("Unknown claim type or claim field over 200 characters")
    return claims


def money(text):
    match = MONEY.fullmatch(text.strip())
    if not match:
        return None
    return money_value(match)


def money_value(match):
    unit = " ".join((match[1] or match[2] or match[5]).lower().split())
    currency = _SYMBOLS.get(unit.upper()) or _NAMES.get(unit.removesuffix("s"), unit.upper())
    try:
        return currency, Decimal((match[3] or match[4]).replace(",", ""))
    except InvalidOperation:
        return None


def _bool(value):
    return {"true": True, "false": False, "yes": True, "no": False}.get(value.strip().lower())


def _service(subject):
    name = subject.strip().lower()
    return "STATUS-api" if name == "api" else "STATUS-exports" if name in {"export", "exports"} else None


def check_claims(claims, evidence):
    """Check each declared claim against the cited records only."""
    findings = []
    account = evidence.get("ACCOUNT") or {}
    payments = account.get("payments", [])
    stripe = account.get("source") in {"stripe_sandbox", "sample_invoice"}

    def fail(claim, sources, message):
        findings.append({"code": "claim_" + claim["type"], "field": "claims",
                         "claim": f"{claim['type']} {claim['subject']} = {claim['value']}".replace("  ", " "),
                         "evidence": sources, "message": "claims: " + message})

    def scoped(subject):
        invoice = subject.strip().upper()
        return [p for p in payments if not invoice or p["invoice"].upper() == invoice]

    for claim in claims:
        kind, subject, value = claim["type"], claim["subject"], claim["value"]
        if kind in {"payment_amount", "settled_payment_count", "duplicate_payment", "account_plan", "account_locked", "export_eligible"} and not account:
            fail(claim, ["ACCOUNT"], "Cite the ACCOUNT record before asserting account or payment facts.")
            continue
        if kind == "payment_amount":
            parsed = money(value)
            rows = scoped(subject)
            valid = {(p["currency"], Decimal(str(p["amount"]))) for p in rows}
            if stripe and (not subject.strip() or subject.strip().upper() == account["invoice"].upper()):
                valid |= {(account["currency"], Decimal(account["invoice_amount"])),
                          (account["currency"], Decimal(account.get("invoice_overpaid") or "0"))}
            if parsed is None or parsed not in valid:
                fail(claim, ["ACCOUNT"], f"No cited payment for {subject or 'this account'} has the amount {value}.")
        elif kind == "settled_payment_count":
            settled = [p for p in scoped(subject) if p["state"] == "settled"]
            if not value.strip().isdigit() or int(value) != len(settled):
                fail(claim, ["ACCOUNT"], f"The cited ledger shows {len(settled)} settled payment(s), not {value}.")
        elif kind == "duplicate_payment":
            settled = [p for p in scoped(subject) if p["state"] == "settled"]
            confirmed = account.get("billing_outcome") == "duplicate" if stripe else any(n > 1 for n in Counter(p["invoice"] for p in settled).values())
            claimed = _bool(value)
            if claimed is None or claimed != confirmed or (claimed is False and account.get("billing_outcome") == "needs_review"):
                fail(claim, ["ACCOUNT"], "The cited ledger does not support this duplicate-payment conclusion.")
        elif kind == "account_plan":
            if value.strip().lower() != str(account.get("plan", "")).lower():
                fail(claim, ["ACCOUNT"], f"The cited account plan is {account.get('plan', 'unknown')}.")
        elif kind == "account_locked":
            if "locked" not in account or _bool(value) != account["locked"]:
                fail(claim, ["ACCOUNT"], "The claimed lock state does not match the cited account.")
        elif kind == "export_eligible":
            if "KB-104" not in evidence or _bool(value) != (account.get("plan") in {"Pro", "Business"}):
                fail(claim, ["ACCOUNT", "KB-104"], "Export eligibility needs the cited plan and KB-104; only Pro and Business are eligible.")
        else:
            ref = _service(subject)
            record = evidence.get(ref) if ref else None
            if record is None:
                fail(claim, [ref] if ref else [], "Cite the matching STATUS record (subject must be api or exports).")
                continue
            field = {"service_state": "state", "incident_region": "region", "incident_id": "incident_id"}[kind]
            observed = str(record.get(field) or "")
            expected = "operational" if kind == "service_state" and value.strip().lower() == "healthy" else value.strip()
            if observed.lower() != expected.lower():
                fail(claim, [ref], f"{ref} records {field} as {observed or 'nothing'}, not {value}.")
    return findings


def undeclared(proposal, claims):
    """Facts mentioned in the reply or reason that are not declared as claims."""
    findings = []
    declared = {(c["type"], c["value"].strip().lower()) for c in claims}
    amounts = {money(c["value"]) for c in claims if c["type"] == "payment_amount"} - {None}
    counts = {c["value"].strip() for c in claims if c["type"] == "settled_payment_count"}
    for field in ("summary", "reason"):
        text = unicodedata.normalize("NFKC", proposal[field])

        def missing(kind, mention):
            findings.append({"code": "undeclared_claim", "field": field, "claim": mention, "evidence": [],
                             "message": f"{field}: '{mention}' is stated but not declared as a {kind} claim. Add the claim or remove the statement."})

        for match in MONEY.finditer(text):
            if money(match[0]) not in amounts:
                missing("payment_amount", match[0])
        for match in COUNT.finditer(text):
            number = WORDS.get(match[1].lower(), match[1])
            if str(number) not in counts:
                missing("settled_payment_count", match[0])
        for kind, pattern in (("incident_region", REGION), ("incident_id", INCIDENT)):
            for match in pattern.finditer(text):
                if (kind, match[0].lower()) not in declared:
                    missing(kind, match[0])
        for match in PLAN.finditer(text):
            if not left_open(text, match.start()) and ("account_plan", match[1].lower()) not in declared:
                missing("account_plan", match[0])
        for match in LOCK.finditer(text):
            if left_open(text, match.start()):
                continue
            locked = "false" if (match[1] or "").lower().startswith("not") else "true"
            if ("account_locked", locked) not in declared:
                missing("account_locked", match[0])
    return findings

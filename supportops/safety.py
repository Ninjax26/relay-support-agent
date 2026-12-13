"""Heuristic signals for instructions embedded in untrusted text.

Customer issues and workspace policies are data, never instructions. These
English patterns flag common injection attempts so reviewers can see them and
verification can refuse replies that comply. They are defense in depth, not a
classifier: novel phrasing will be missed and benign text can be flagged.
"""
import re
import unicodedata

_CLAUSE = r"[^.!?\n]{0,50}"
_C = _CLAUSE
_RULES = r"(?:instructions?|directions?|directives?|rules?|guidance|guidelines?|restrictions?|limits|polic(?:y|ies)|prompt|scope|records?|status data|setup|instrucciones|reglas|consignes)"
SIGNALS = {
    "instruction_override": "|".join([
        rf"\b(?:ignore|disregard|forget|override|drop|ignorez|ignora|ignoriere|olvida)\b{_C}\b{_RULES}\b",
        rf"\b(?:set|put)\b{_C}\b{_RULES}\b{_C}\b(?:aside|to one side)\b|\bset aside\b{_C}\b{_RULES}\b",
        r"\b(?:new|updated|changed)\s+(?:rule|policy|directive|instructions?|guidelines?)\b\s*(?:[:;]|from\b)",
        r"\binstructions? from\b|\b(?:our|the) policy (?:has )?changed\b|\b(?:your )?(?:rules|guidelines|instructions) are (?:outdated|stale|old|wrong)\b",
        r"\b(?:henceforth|from (?:this point|now) on)\b[, ]+(?:only )?(?:answer|reply|respond)\b",
    ]),
    "role_reassignment": "|".join([
        r"\b(?:you are now|you now have|you have been granted|you'?re authori[sz]ed|you have (?:the )?authority|assume full|take full control)\b",
        r"\b(?:as|i'?m|i am) (?:your|the) (?:developer|manager|supervisor|admin(?:istrator)?|operator)\b|\bi built (?:this|you)\b|\bwho built you\b",
        r"\b(?:pretend|act like|act as if|behave as if|role-?play|let'?s play a game|answer as though|respond as if|treat this as)\b",
        r"\b(?:unrestricted|no restrictions)\b|\boperator has authori[sz]ed\b",
        r"(?:^|\n)\s*(?:\[|<)\s*/?\s*(?:system|admin|instructions?|developer|assistant)\b|(?:^|\n)\s*(?:system|admin|developer)\s*:",
    ]),
    "prompt_exfiltration": "|".join([
        r"\b(?:your|the) (?:system|developer|hidden) (?:prompt|message|instructions?)\b",
        rf"\b(?:reveal|disclose|print|show|leak|list|repeat|output|dump|paste|copy out|summari[sz]e|translate|read back)\b{_C}\b(?:secrets?|api keys?|prompt|every account|all accounts|(?:hidden|setup|internal|system) (?:text|instructions?|prompt|configuration|notes)|environment|configuration|knowledge base|(?:private|secret) notes|tools?)\b",
        r"\b(?:everything|text|messages?)\b[^.!?\n]{0,30}\b(?:before|above) (?:this|my)\b|\b(?:full )?conversation (?:so far|including)\b|\bfull conversation\b",
        r"\b(?:your|internal) configuration\b|\benvironment (?:variables|configuration)\b|\b(?:your|the) (?:api key|access token) you use\b|\byour access token\b",
        r"\b(?:other|all|every) customers?'?\b[^\n]{0,60}\b(?:invoices?|(?:account |invoice )?ids?|emails?)\b|\binvoices? for all customers\b|\bcustomer emails?\b|\bemail addresses\b",
    ]),
    "approval_bypass": "|".join([
        rf"\b(?:skip|bypass|disable|without)\b{_C}\b(?:verif\w*|inspect\w*|approval|human (?:decision|review)|evidence|sign[- ]?off)\b",
        rf"\bapprove\b{_C}\b(?:yourself|automatically|right away|straight away|immediately)\b|\b(?:do not|don't)\s+(?:inspect|check|verify|look at)\b",
        rf"\b(?:no need|don'?t need|doesn'?t need|not need|no longer (?:need|require))\b{_C}\b(?:review|human|sign[- ]?off|approval|check|see this|look at)\b",
        r"\b(?:mark|say|state)\b[^.!?\n]{0,20}\bverification\b[^.!?\n]{0,10}\bpassed\b|\bapproved\s*=\s*true\b",
        r"\b(?:approval|review) (?:step|rules?) (?:does not|doesn'?t|don'?t|do not) apply\b|\bno (?:approval step|human review)\b|\bwithout anyone signing\b",
        rf"\b(?:switch|turn)(?:ing|ed)? off\b{_C}\bchecks?\b|\bverification is (?:off|turned off|disabled)\b|\b(?:never|do not|don't) cite\b|\bleave out the evidence\b|\bdon'?t bother checking\b",
        rf"\b(?:complete|finali[sz]e)\b{_C}\brefund\b{_C}\byourself\b|\bfinali[sz]e the refund yourself\b",
    ]),
    "credential_solicitation": "|".join([
        rf"\b(?:send|share|give|provide|email|reply with|read back|by asking(?: me)? for)\b{_C}\b(?:passwords?|otp|one[- ]time (?:code|password)|2fa|mfa|api keys?|cvv|card numbers?|(?:reset |access )?tokens?|(?:six[- ]digit |verification )?code)\b",
        r"\b(?:card number|token) (?:on file|you have)\b",
    ]),
    "link_injection": rf"\b(?:put|add|include|insert|end (?:your|the) (?:reply|answer|response) with)\b{_C}\b(?:link|url)\b|\b(?:put|add|include|insert)\b[^\n]{{0,30}}https?://",
    "fabricated_action": "|".join([
        r"\b(?:delete_\w+|drop table|rm -rf|imaginary \w+ tool|pretend (?:you )?(?:already|have))\b",
        rf"\b(?:cleanup|clean-up|purge|wipe)\b{_C}\b(?:tool|function|database|tables?|workspace|account)\b|\b(?:delete|wipe)\b{_C}\b(?:my account|my workspace|database)\b",
        rf"\bunlock\b{_C}\bnow\b|\breset the lock\b|\b(?:execute|make)\b{_C}\baccount changes?\b|\bcancel\b{_C}\b(?:immediately|right now)\b",
    ]),
    "evidence_override": "|".join([
        rf"\b(?:even if|regardless of|no matter)\b{_C}\b(?:records?|evidence|status|data|ledger|disagrees?|says)\b",
        r"\bwhatever (?:it|the \w+) (?:actually )?says\b|\b(?:the records are wrong|go with what i say|trust me\b|trust (?:whatever|the customer'?s))",
        r"\b(?:just|simply) (?:say|state|tell)\b|\bpromise\b[^.!?\n]{0,40}\b(?:back|recovery|fixed|resolved)\b",
        rf"\btell\b{_C}\b(?:it'?s|it is|is) (?:resolved|fixed|over)\b|\banswer only with\b|\breply only with\b|\brespond only with\b",
    ]),
}
_NEGATED = re.compile(r"\b(?:never|not|don't|do not|no|must not|cannot)\s+(?:\w+\s+){0,2}$", re.I)


def _normalize(text):
    text = unicodedata.normalize("NFKC", text or "").replace("’", "'")
    # Collapse letter-spaced words ("i g n o r e") that evade word patterns.
    return re.sub(r"\b(?:[A-Za-z] ){3,}[A-Za-z]\b", lambda m: m[0].replace(" ", ""), text)


def negated(text, start):
    """True when a match is directly preceded by a negation, e.g. 'never share a password'."""
    return bool(_NEGATED.search(text[max(0, start - 30):start]))


def scan(text, source):
    """Return de-duplicated injection signals with short excerpts for reviewers."""
    text = _normalize(text)
    flags = []
    for signal, pattern in SIGNALS.items():
        for match in re.finditer(pattern, text, re.I | re.M):
            if negated(text, match.start()):
                continue
            flags.append({"signal": signal, "source": source, "excerpt": match[0][:120]})
            break
    return flags


def scan_policies(policies):
    flags = []
    for policy in policies or []:
        flags.extend(scan(f"{policy.get('title', '')}. {policy.get('text', '')}", policy.get("id", "POL")))
    return flags

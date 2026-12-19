"""Single-workspace pilot integrations. Credentials live only in server settings."""
import base64
import http.client
import json
import os
import re
import urllib.error
import urllib.request

from .stripe_sandbox import INVOICE_ID, RejectRedirects, invoice_evidence
from .ticketing import DeliveryError


def is_pilot(user_id):
    return bool(user_id) and user_id == os.getenv("RELAY_PILOT_WORKSPACE_ID")


def stripe_enabled(user_id):
    return is_pilot(user_id) and bool(re.fullmatch(r"rk_test_[A-Za-z0-9]{12,}", os.getenv("RELAY_PILOT_STRIPE_KEY", "")))


def read_invoice(user_id, invoice_id):
    if not stripe_enabled(user_id):
        raise ValueError("Workspace Stripe Sandbox access is unavailable.")
    if not isinstance(invoice_id, str) or not INVOICE_ID.fullmatch(invoice_id):
        raise ValueError("Enter the sandbox invoice ID beginning with in_.")
    case = {"name": "Workspace sandbox invoice", "stripe_invoice": invoice_id}
    return invoice_evidence(case, key=os.environ["RELAY_PILOT_STRIPE_KEY"])


def zendesk_domain(user_id):
    domain = os.getenv("RELAY_ZENDESK_SUBDOMAIN", "")
    if (is_pilot(user_id) and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", domain)
            and os.getenv("RELAY_ZENDESK_EMAIL") and os.getenv("RELAY_ZENDESK_TOKEN")):
        return domain
    return None


def ticket_request(domain, ticket_id, update=None):
    if not isinstance(ticket_id, str) or not re.fullmatch(r"[1-9][0-9]{0,15}", ticket_id):
        raise ValueError("Enter a numeric Zendesk ticket ID.")
    credentials = os.environ["RELAY_ZENDESK_EMAIL"] + "/token:" + os.environ["RELAY_ZENDESK_TOKEN"]
    req = urllib.request.Request(f"https://{domain}.zendesk.com/api/v2/tickets/{ticket_id}.json",
        data=json.dumps({"ticket": update}).encode() if update is not None else None,
        method="PUT" if update is not None else "GET",
        headers={"Authorization": "Basic " + base64.b64encode(credentials.encode()).decode(),
                 "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.build_opener(RejectRedirects()).open(req, timeout=7) as response:
            raw = response.read(262145)
        if len(raw) > 262144:
            raise DeliveryError("invalid_response")
        ticket = json.loads(raw)["ticket"]
        if not isinstance(ticket, dict) or str(ticket.get("id")) != ticket_id:
            raise DeliveryError("invalid_response")
        return ticket
    except urllib.error.HTTPError as exc:
        status = exc.code
        delay = exc.headers.get("Retry-After")
        exc.close()
        kind = "access" if status in (401, 403) else "quota" if status == 429 else "conflict" if status == 409 else "request"
        raise DeliveryError(kind, retryable=status in (408, 409, 429) or status >= 500, retry_after=delay) from None
    except (OSError, http.client.HTTPException):
        raise DeliveryError("connection", retryable=True) from None
    except (KeyError, ValueError, TypeError):
        raise DeliveryError("invalid_response") from None


def import_ticket(user_id, ticket_id):
    domain = zendesk_domain(user_id)
    if not domain:
        raise ValueError("Zendesk access is unavailable for this workspace.")
    ticket = ticket_request(domain, ticket_id)
    if ticket.get("status") == "closed":
        raise ValueError("Choose a Zendesk ticket that is still open for updates.")
    text = "\n\n".join(v.strip() for v in (ticket.get("subject"), ticket.get("description")) if isinstance(v, str) and v.strip())
    if not text:
        raise ValueError("This ticket has no issue text.")
    return text[:4000], {"ticket_id": ticket_id, "subdomain": domain}


def deliver_note(store, link, payload):
    domain = link["subdomain"]
    owner = os.getenv("RELAY_PILOT_WORKSPACE_ID")
    if zendesk_domain(owner) != domain:
        raise DeliveryError("access")
    try:
        store.require_owner(payload["run_id"], owner)
    except KeyError:
        raise DeliveryError("access") from None
    ticket_id = link["ticket_id"]
    ticket = ticket_request(domain, ticket_id)
    marker = "relay_" + payload["run_id"]
    tags = ticket.get("tags")
    if not isinstance(tags, list) or not isinstance(ticket.get("updated_at"), str):
        raise DeliveryError("invalid_response")
    if marker not in tags:
        excerpts = "\n".join(f"{ref}: {text}" for ref, text in payload.get("evidence", {}).items())
        note = f"Relay review · {payload['action']}\n\n{payload['summary']}\n\n{payload['reason']}\n\n{excerpts}"
        updated = ticket_request(domain, ticket_id, {"comment": {"public": False, "body": note},
            "tags": [*tags, marker], "safe_update": True, "updated_stamp": ticket["updated_at"]})
        if marker not in updated.get("tags", []):
            raise DeliveryError("invalid_response", retryable=True)
    return "ZD-" + ticket_id

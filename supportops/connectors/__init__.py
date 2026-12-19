"""Optional integrations around the core agent.

Nothing in the investigation loop requires these modules to be configured:
- stripe_sandbox: read-only Stripe Sandbox invoice evidence
- pilot: single-workspace Zendesk ticket import and private-note delivery
- ticketing, ticket_sandbox, deliveries: the approved-ticket outbox and its sandbox receivers
"""

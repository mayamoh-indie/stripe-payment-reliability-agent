"""Deterministic, event-scoped assessment; not authoritative current payment state."""


def classify(event):
    kind = event["event_type"]
    if kind == "payment_intent.payment_failed":
        if event.get("decline_code") == "insufficient_funds":
            return "customer_decline", "Request an alternative payment method; avoid blind retries."
        return (
            "payment_failure_unknown",
            "Inspect the current PaymentIntent and documented error code; escalate if unclear.",
        )
    if kind == "payment_intent.processing":
        return (
            "pending_async",
            "Await a terminal event and reconcile current payment state before fulfillment.",
        )
    if kind == "payment_intent.succeeded":
        return (
            "payment_success_observed",
            "Reconcile with current payment state; this event alone does not authorize fulfillment.",
        )
    return "lifecycle_observation", "Retrieve current payment state if investigation is required."

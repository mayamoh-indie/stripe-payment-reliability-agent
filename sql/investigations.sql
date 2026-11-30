-- Delivery duplication is not duplicate payment processing.
SELECT event_id, count(*) AS deliveries
FROM webhook_deliveries GROUP BY event_id HAVING count(*) > 1;

-- Event-level failures (not a per-payment or per-attempt success rate).
SELECT method, currency, decline_code, count(*) AS failure_events
FROM payment_events WHERE event_type = 'payment_intent.payment_failed'
GROUP BY method, currency, decline_code ORDER BY failure_events DESC;

-- Latest observed event per payment, NOT authoritative Stripe status.
WITH ranked AS (
 SELECT *, row_number() OVER (PARTITION BY payment_id ORDER BY stripe_created DESC, event_id) AS rn
 FROM payment_events
)
SELECT payment_id, method, status, stripe_created
FROM ranked WHERE rn = 1 AND status = 'processing';

-- Durable backlog and age.
SELECT count(*) AS backlog, now() - min(created_at) AS oldest_age
FROM outbox WHERE dispatched_at IS NULL;

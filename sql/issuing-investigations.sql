-- Duplicate deliveries, not duplicate card purchases.
SELECT event_id,count(*) AS delivery_count
FROM issuing_deliveries GROUP BY event_id HAVING count(*) > 1;

-- Observed transaction IDs without an authorization link (not necessarily a defect).
SELECT DISTINCT object_id,transaction_type
FROM issuing_events WHERE object_kind='transaction' AND authorization_id IS NULL;

-- Evidence snapshots; do not sum event rows, holds, or across currencies.
SELECT object_id,object_kind,authorization_id,event_type,stripe_created,
       amount_minor,currency,status,approved,transaction_type
FROM issuing_events ORDER BY stripe_created DESC LIMIT 100;

-- Latest observed event (not authoritative current Stripe state).
WITH ranked AS (
    SELECT payment_id, event_id, status, method, stripe_created,
           row_number() OVER (PARTITION BY payment_id ORDER BY stripe_created DESC, event_id DESC) AS rn
    FROM payment_events
)
SELECT o.order_id, o.payment_id, o.status AS order_status,
       r.status AS observed_payment_status, r.method, r.stripe_created,
       CASE WHEN r.payment_id IS NULL THEN 'missing_event'
            WHEN r.status='succeeded' AND o.status='pending' THEN 'possible_order_lag'
            WHEN r.status IS DISTINCT FROM 'succeeded' AND o.status IN ('paid','fulfilled') THEN 'possible_premature_order'
            ELSE 'review_if_needed' END AS observation
FROM merchant_orders o LEFT JOIN ranked r ON o.payment_id=r.payment_id AND r.rn=1;

-- Age of observed processing payments, grouped by local payment method.
WITH ranked AS (
    SELECT *, row_number() OVER (PARTITION BY payment_id ORDER BY stripe_created DESC,event_id DESC) rn
    FROM payment_events
)
SELECT method, count(*) AS processing_count, max(now()-stripe_created) AS oldest_observation
FROM ranked WHERE rn=1 AND status='processing' GROUP BY method;

-- Fail if any required lab table is absent from the selected schema.
DO $schema_check$
DECLARE
    missing text;
BEGIN
    SELECT string_agg(name, ', ' ORDER BY name) INTO missing
    FROM unnest(ARRAY['assessments','billing_deliveries','incident_reports',
        'issuing_deliveries','issuing_events','merchant_orders','notification_jobs',
        'outbox','payment_events','usage_events','webhook_deliveries']) AS required(name)
    WHERE NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_tables
        WHERE schemaname = current_schema() AND tablename = name
    );
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'Missing application tables: %', missing;
    END IF;
END;
$schema_check$;

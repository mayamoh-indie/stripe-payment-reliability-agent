CREATE TABLE IF NOT EXISTS payment_events (
    event_id text PRIMARY KEY,
    event_type text NOT NULL,
    payment_id text NOT NULL,
    stripe_created timestamptz NOT NULL,
    status text,
    method text,
    currency text,
    decline_code text,
    error_code text,
    received_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS payment_events_payment_idx ON payment_events(payment_id, stripe_created);
CREATE TABLE IF NOT EXISTS webhook_deliveries (
    delivery_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id text NOT NULL REFERENCES payment_events(event_id),
    received_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS deliveries_event_idx ON webhook_deliveries(event_id);
CREATE TABLE IF NOT EXISTS outbox (
    event_id text PRIMARY KEY REFERENCES payment_events(event_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    dispatched_at timestamptz,
    attempts integer NOT NULL DEFAULT 0
);

ALTER TABLE outbox ADD COLUMN IF NOT EXISTS next_attempt_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE outbox ADD COLUMN IF NOT EXISTS dead_lettered_at timestamptz;
CREATE TABLE IF NOT EXISTS assessments (
    event_id text PRIMARY KEY REFERENCES payment_events(event_id),
    classification text NOT NULL,
    recommendation text NOT NULL,
    assessed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS merchant_orders (
    order_id text PRIMARY KEY,
    payment_id text NOT NULL UNIQUE,
    amount bigint NOT NULL CHECK (amount > 0),
    currency text NOT NULL CHECK (currency IN ('cad','usd','eur')),
    status text NOT NULL CHECK (status IN ('pending','paid','fulfilled','canceled')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS incident_reports (
    event_id text PRIMARY KEY REFERENCES payment_events(event_id),
    report jsonb NOT NULL,
    escalation_required boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS notification_jobs (
    event_id text NOT NULL REFERENCES incident_reports(event_id),
    channel text NOT NULL CHECK (channel IN ('discord','gitlab')),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sending','sent','uncertain')),
    created_at timestamptz NOT NULL DEFAULT now(),
    claimed_at timestamptz,
    finished_at timestamptz,
    remote_id text,
    PRIMARY KEY(event_id,channel)
);
CREATE INDEX IF NOT EXISTS notification_pending_idx ON notification_jobs(created_at) WHERE status='pending';

-- Separate observational Issuing ledger: authorization holds are not transactions.
CREATE TABLE IF NOT EXISTS issuing_events (
    event_id text PRIMARY KEY,
    event_type text NOT NULL,
    object_id text NOT NULL,
    object_kind text NOT NULL CHECK (object_kind IN ('authorization','transaction')),
    authorization_id text,
    stripe_created timestamptz NOT NULL,
    amount_minor bigint NOT NULL,
    currency text NOT NULL,
    merchant_amount_minor bigint NOT NULL,
    merchant_currency text NOT NULL,
    status text,
    approved boolean,
    transaction_type text CHECK (transaction_type IN ('capture','refund')),
    received_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS issuing_auth_idx ON issuing_events(authorization_id,stripe_created);
CREATE INDEX IF NOT EXISTS issuing_object_idx ON issuing_events(object_id,stripe_created);
CREATE TABLE IF NOT EXISTS issuing_deliveries (
    delivery_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id text NOT NULL REFERENCES issuing_events(event_id),
    received_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS issuing_created_window_idx ON issuing_events(stripe_created,object_id)
    WHERE event_type IN ('issuing_authorization.created','issuing_transaction.created');

-- Append-only at the application boundary; production database privileges are separate.
CREATE TABLE IF NOT EXISTS usage_events (
    usage_id text PRIMARY KEY,
    account_id text NOT NULL,
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    input_tokens bigint NOT NULL CHECK (input_tokens BETWEEN 0 AND 100000000),
    output_tokens bigint NOT NULL CHECK (output_tokens BETWEEN 0 AND 100000000),
    plan text NOT NULL CHECK (plan IN ('standard','pro')),
    price_version text NOT NULL,
    input_rate bigint NOT NULL CHECK (input_rate >= 0),
    output_rate bigint NOT NULL CHECK (output_rate >= 0),
    currency text NOT NULL CHECK (currency='cad'),
    CHECK (input_tokens + output_tokens > 0),
    CHECK (occurred_at <= received_at)
);
CREATE INDEX IF NOT EXISTS usage_account_period_idx
    ON usage_events(account_id,occurred_at,received_at);

-- A claimed dimension is never automatically resent, even after process failure.
CREATE TABLE IF NOT EXISTS billing_deliveries (
    usage_id text NOT NULL REFERENCES usage_events(usage_id),
    dimension text NOT NULL CHECK (dimension IN ('input','output')),
    identifier text NOT NULL UNIQUE,
    customer_id text NOT NULL,
    meter_id text NOT NULL,
    price_id text NOT NULL,
    event_name text NOT NULL,
    tokens bigint NOT NULL CHECK (tokens > 0),
    event_timestamp bigint NOT NULL,
    status text NOT NULL CHECK (status IN ('sending','accepted','uncertain')),
    claimed_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    PRIMARY KEY(usage_id,dimension)
);

-- Dashboard receipt window indexes (additive, lab only).
CREATE INDEX IF NOT EXISTS payment_receipt_idx ON payment_events(received_at);
CREATE INDEX IF NOT EXISTS issuing_receipt_idx ON issuing_events(received_at);
CREATE INDEX IF NOT EXISTS usage_receipt_idx ON usage_events(received_at);

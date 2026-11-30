SELECT event_id, created_at, escalation_required, report->>'classification' AS classification
FROM incident_reports ORDER BY created_at DESC LIMIT 50;

SELECT channel, status, count(*) AS jobs,
       max(now()-created_at) AS oldest_age
FROM notification_jobs GROUP BY channel,status;

SELECT event_id, channel, claimed_at, finished_at
FROM notification_jobs WHERE status IN ('uncertain','sending')
ORDER BY created_at;

SELECT count(*) FILTER (WHERE dispatched_at IS NULL AND dead_lettered_at IS NULL) AS pending,
       count(*) FILTER (WHERE dead_lettered_at IS NOT NULL) AS dead_lettered,
       avg(extract(epoch FROM dispatched_at-created_at)) AS avg_dispatch_seconds
FROM outbox;

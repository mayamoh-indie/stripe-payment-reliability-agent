"""Durable, at-least-once outbox dispatch. Never perform payment mutations."""

import logging
import os
import time
from urllib.parse import urlsplit

import httpx
import psycopg

from app.diagnosis import classify
from app.main import connect, initialize

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 8


def dispatch_once(client, url, token):
    # One row lock across a bounded HTTP request prevents concurrent dispatch of
    # that row. A crash after remote acknowledgement can still cause redelivery.
    with connect() as conn:
        e = conn.execute("""
            SELECT p.*, o.attempts FROM outbox o
            JOIN payment_events p USING(event_id)
            WHERE o.dispatched_at IS NULL AND o.dead_lettered_at IS NULL
              AND o.next_attempt_at <= now()
            ORDER BY o.created_at, o.event_id
            FOR UPDATE OF o SKIP LOCKED LIMIT 1
        """).fetchone()
        if not e:
            return False
        event_id = e["event_id"]
        classification, recommendation = classify(e)
        conn.execute(
            """
            INSERT INTO assessments(event_id, classification, recommendation)
            VALUES (%s,%s,%s) ON CONFLICT(event_id) DO NOTHING
        """,
            (event_id, classification, recommendation),
        )
        payload = {
            "event_id": event_id,
            "payment_id": e["payment_id"],
            "event_type": e["event_type"],
            "payment_method": e["method"],
            "classification": classification,
            "recommendation": recommendation,
        }
        attempt = e["attempts"] + 1
        try:
            r = client.post(
                url,
                json=payload,
                headers={"Authorization": "Bearer " + token, "Idempotency-Key": event_id},
            )
            r.raise_for_status()
            ack = r.json()
            if (
                not isinstance(ack, dict)
                or ack.get("event_id") != event_id
                or ack.get("accepted") is not True
            ):
                raise ValueError("invalid acknowledgement")
        except (httpx.HTTPError, ValueError):
            delay = min(300, 2**attempt)
            conn.execute(
                """
                UPDATE outbox SET attempts=%s,
                  next_attempt_at=now()+(%s * interval '1 second'),
                  dead_lettered_at=CASE WHEN %s >= %s THEN now() ELSE NULL END
                WHERE event_id=%s
            """,
                (attempt, delay, attempt, MAX_ATTEMPTS, event_id),
            )
            log.warning("dispatch unsuccessful event_id=%s attempt=%s", event_id, attempt)
        else:
            conn.execute(
                "UPDATE outbox SET attempts=%s, dispatched_at=now() WHERE event_id=%s",
                (attempt, event_id),
            )
        return True


def main():
    url = os.environ["N8N_WEBHOOK_URL"]
    token = os.environ["N8N_WEBHOOK_TOKEN"]
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or not token
    ):
        raise SystemExit("configure an internal n8n webhook URL and token")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.basicConfig(level=logging.INFO)
    initialize()
    with httpx.Client(timeout=25.0, follow_redirects=False, trust_env=False) as client:
        while True:
            try:
                if not dispatch_once(client, url, token):
                    time.sleep(1)
            except psycopg.Error:
                log.warning("database unavailable; retrying")
                time.sleep(5)


if __name__ == "__main__":
    main()

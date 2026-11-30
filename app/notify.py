"""Opt-in escalation sender. Ambiguous sends require human reconciliation."""

import logging
import os
import re
import time
from urllib.parse import urlsplit

import httpx
import psycopg

from app.main import connect

log = logging.getLogger(__name__)


def config():
    result = {}
    if os.getenv("ENABLE_DISCORD") == "1":
        url = os.getenv("DISCORD_WEBHOOK_URL", "")
        u = urlsplit(url)
        if (
            u.scheme != "https"
            or u.netloc != "discord.com"
            or u.query
            or u.fragment
            or not re.fullmatch(r"/api/webhooks/[0-9]+/[A-Za-z0-9_-]+", u.path)
        ):
            raise ValueError("invalid Discord webhook configuration")
        result["discord"] = (url, {})
    if os.getenv("ENABLE_GITLAB") == "1":
        project = os.getenv("GITLAB_PROJECT_ID", "")
        token = os.getenv("GITLAB_INCIDENT_TOKEN", "")
        if not re.fullmatch(r"[0-9]+", project) or not token:
            raise ValueError("invalid GitLab configuration")
        result["gitlab"] = (
            "https://gitlab.com/api/v4/projects/" + project + "/issues",
            {"PRIVATE-TOKEN": token},
        )
    return result


def claim(destinations):
    # Commit claim BEFORE external call. Never automatically resend a claimed job:
    # crash or network timeout could mean the remote side already accepted it.
    with connect() as conn:
        row = conn.execute(
            """
            SELECT j.event_id,j.channel,r.report
            FROM notification_jobs j JOIN incident_reports r USING(event_id)
            WHERE j.status='pending' AND j.channel=ANY(%s)
            ORDER BY j.created_at,j.event_id,j.channel
            FOR UPDATE OF j SKIP LOCKED LIMIT 1
        """,
            (list(destinations),),
        ).fetchone()
        if row:
            conn.execute(
                """UPDATE notification_jobs SET status='sending', claimed_at=now()
                            WHERE event_id=%s AND channel=%s""",
                (row["event_id"], row["channel"]),
            )
        return row


def payload(job):
    report = job["report"]
    text = (
        "Sandbox payment investigation requires review.\n"
        f"Event: {job['event_id']}\nClassification: {report['classification']}\n"
        f"Runbook: {report['runbook']}\n"
        f"Order reconciliation: {report.get('order_reconciliation', {}).get('classification', 'unknown')}\n"
        "Read-only lab; no financial action executed."
    )
    if job["channel"] == "discord":
        return {"content": text, "allowed_mentions": {"parse": []}}
    return {
        "title": "Sandbox payment incident " + job["event_id"],
        "description": text,
        "confidential": True,
    }


def deliver(client, job, destination):
    url, headers = destination
    try:
        response = client.post(
            url,
            headers=headers,
            json=payload(job),
            params={"wait": "true"} if job["channel"] == "discord" else None,
        )
        response.raise_for_status()
        remote = response.json()
        remote_id = remote.get("id") if isinstance(remote, dict) else None
        if (
            not isinstance(remote_id, (str, int))
            or isinstance(remote_id, bool)
            or not str(remote_id).strip()
        ):
            raise ValueError("missing remote id")
        return "sent", str(remote_id)
    except (httpx.HTTPError, ValueError, TypeError):
        # Do not log request URL (contains a secret) or response body.
        return "uncertain", None


def run_once(client, destinations):
    if not destinations:
        return False
    job = claim(destinations)
    if not job:
        return False
    status, remote_id = deliver(client, job, destinations[job["channel"]])
    with connect() as conn:
        conn.execute(
            """
            UPDATE notification_jobs SET status=%s, remote_id=%s, finished_at=now()
            WHERE event_id=%s AND channel=%s AND status='sending'
        """,
            (status, remote_id, job["event_id"], job["channel"]),
        )
    log.info(
        "notification event_id=%s channel=%s result=%s", job["event_id"], job["channel"], status
    )
    return True


def configure_logging():
    """Never emit transport URLs: Discord webhook paths contain credentials."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.basicConfig(level=logging.INFO)


def main():
    configure_logging()
    destinations = config()
    if not destinations:
        raise SystemExit("No escalation destination enabled")
    with httpx.Client(timeout=8.0, follow_redirects=False, trust_env=False) as client:
        while True:
            try:
                if not run_once(client, destinations):
                    time.sleep(2)
            except psycopg.Error:
                log.warning("database unavailable; check any sending jobs before retry")
                time.sleep(5)


if __name__ == "__main__":
    main()

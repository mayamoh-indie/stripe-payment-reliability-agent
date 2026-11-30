"""Local synthetic AI usage ledger, with exact integer rating and replay protection."""

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg

from app.main import connect, identifier

# CAD cents per million tokens: illustrative prices, not Stripe or model-provider rates.
PRICES = {
    "2026-01": {"standard": (200, 800), "pro": (150, 600)},
    "2026-12": {"standard": (250, 900), "pro": (180, 700)},
}
# Plan assignments are intentionally fixed for this synthetic lab.
ACCOUNTS = {"acct_demo_standard": "standard", "acct_demo_pro": "pro"}
UNITS = 1_000_000
MAX_TOKENS = 100_000_000
MAX_BYTES = 16 * 1024
GRACE = timedelta(hours=24)


def instant(value):
    if not isinstance(value, str):
        raise ValueError("expected UTC timestamp")
    result = datetime.fromisoformat(value)
    if result.utcoffset() != timedelta(0):
        raise ValueError("expected UTC timestamp")
    return result.astimezone(timezone.utc)


def period(month):
    if not isinstance(month, str) or not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", month):
        raise ValueError("invalid billing month")
    start = datetime.fromisoformat(month + "-01T00:00:00+00:00")
    end = (start + timedelta(days=32)).replace(day=1)
    return start, end


def normalize(event, now):
    if not isinstance(event, dict) or set(event) != {
        "source",
        "usage_id",
        "account_id",
        "occurred_at",
        "input_tokens",
        "output_tokens",
    }:
        raise ValueError("invalid usage event fields")
    if event["source"] != "synthetic_ai_usage":
        raise ValueError("synthetic usage only")
    account = identifier(event["account_id"], "acct_demo_")
    if account not in ACCOUNTS:
        raise ValueError("unknown synthetic account")
    eid = identifier(event["usage_id"], "usage_")
    occurred = instant(event["occurred_at"])
    if now.utcoffset() != timedelta(0) or occurred > now:
        raise ValueError("future or invalid receipt time")
    months = [version for version in PRICES if version <= occurred.strftime("%Y-%m")]
    if not months:
        raise ValueError("no effective pricing version")
    version = max(months)
    plan = ACCOUNTS[account]
    input_rate, output_rate = PRICES[version][plan]
    counts = [event["input_tokens"], event["output_tokens"]]
    if any(type(value) is not int or not 0 <= value <= MAX_TOKENS for value in counts):
        raise ValueError("invalid token count")
    if not any(counts):
        raise ValueError("empty usage event")
    return {
        "usage_id": eid,
        "account_id": account,
        "occurred_at": occurred,
        "input_tokens": counts[0],
        "output_tokens": counts[1],
        "plan": plan,
        "price_version": version,
        "input_rate": input_rate,
        "output_rate": output_rate,
        "currency": "cad",
    }


def ingest(conn, event):
    clock = conn.execute("SELECT clock_timestamp() AS now").fetchone()
    if clock is None:
        raise RuntimeError("database clock unavailable")
    row = normalize(event, clock["now"].astimezone(timezone.utc))
    inserted = conn.execute(
        """
        INSERT INTO usage_events(usage_id,account_id,occurred_at,input_tokens,output_tokens,
          plan,price_version,input_rate,output_rate,currency,received_at)
        VALUES (%(usage_id)s,%(account_id)s,%(occurred_at)s,%(input_tokens)s,%(output_tokens)s,
          %(plan)s,%(price_version)s,%(input_rate)s,%(output_rate)s,%(currency)s,clock_timestamp())
        ON CONFLICT(usage_id) DO NOTHING RETURNING usage_id
        """,
        row,
    ).fetchone()
    if inserted:
        return "accepted"
    existing = conn.execute(
        "SELECT * FROM usage_events WHERE usage_id=%s", (row["usage_id"],)
    ).fetchone()
    if existing is None or any(existing[key] != value for key, value in row.items()):
        raise ValueError("usage ID reused with different evidence")
    return "duplicate"


def round_minor(numerator):
    # Round half up after aggregating a price-version/dimension, not per request.
    return (numerator + UNITS // 2) // UNITS


def report(conn, account, month, as_of, complete=False):
    if account not in ACCOUNTS or as_of.utcoffset() != timedelta(0):
        raise ValueError("invalid synthetic account or UTC cutoff")
    start, end = period(month)
    conn.execute("SET TRANSACTION READ ONLY")
    conn.execute("SET LOCAL statement_timeout = '5000ms'")
    rows = conn.execute(
        """
        SELECT plan,price_version,currency,input_rate,output_rate,
            count(*) AS events,sum(input_tokens) AS input_tokens,
            sum(output_tokens) AS output_tokens,
            count(*) FILTER (WHERE received_at >= %s) AS late_events
        FROM usage_events WHERE account_id=%s AND occurred_at >= %s AND occurred_at < %s
          AND received_at <= %s
        GROUP BY plan,price_version,currency,input_rate,output_rate
        ORDER BY price_version,plan,currency,input_rate,output_rate
        """,
        (end + GRACE, account, start, end, as_of),
    ).fetchall()
    lines = []
    totals = {}
    for row in rows:
        input_tokens = int(row["input_tokens"])
        output_tokens = int(row["output_tokens"])
        input_minor = round_minor(input_tokens * row["input_rate"])
        output_minor = round_minor(output_tokens * row["output_rate"])
        lines.append(
            {
                **row,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "input_minor": input_minor,
                "output_minor": output_minor,
            }
        )
        totals[row["currency"]] = totals.get(row["currency"], 0) + input_minor + output_minor
    blockers = []
    if as_of < end + GRACE:
        blockers.append("period_not_mature")
    if not complete:
        blockers.append("source_completeness_not_attested")
    if not rows:
        blockers.append("no_observed_usage")
    return {
        "provenance": "local_synthetic_usage_rating",
        "account_id": account,
        "month": month,
        "observed_as_of": as_of.isoformat(),
        "lines": lines,
        "usage_subtotal_minor_by_currency": totals,
        "late_events": sum(row["late_events"] for row in rows),
        "coverage_blockers": blockers,
        "review_required": bool(blockers or any(row["late_events"] for row in rows)),
        "limitations": "Usage only; not an invoice, tax calculation, credit or settlement record.",
    }


def load(path):
    with Path(path).open("rb") as handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("usage file too large")
    return json.loads(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("ingest")
    write.add_argument("fixture")
    read = sub.add_parser("report")
    read.add_argument("account")
    read.add_argument("month")
    read.add_argument("--complete", action="store_true", help="operator completeness attestation")
    read.add_argument("--as-of", help="UTC evidence cutoff; default now")
    args = parser.parse_args()
    try:
        with connect() as conn:
            if args.command == "ingest":
                result = {"status": ingest(conn, load(args.fixture))}
            else:
                now = datetime.now(timezone.utc)
                as_of = instant(args.as_of) if args.as_of else now
                if as_of > now:
                    raise ValueError("future cutoff")
                result = report(conn, args.account, args.month, as_of, args.complete)
    except (ValueError, OSError, psycopg.Error, KeyError):
        parser.error("invalid synthetic usage or database unavailable")
    print(json.dumps(result, indent=2))
    return 2 if result.get("review_required") else 0


if __name__ == "__main__":
    raise SystemExit(main())

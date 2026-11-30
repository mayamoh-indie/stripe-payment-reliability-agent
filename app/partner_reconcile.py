"""Offline synthetic partner transaction comparison, not a Stripe Issuing API adapter."""

import argparse
import csv
import json
import re
from collections import defaultdict
from io import StringIO
from pathlib import Path

FIELDS = {"transaction_id", "currency", "amount_minor", "kind"}
KINDS = {"capture", "refund"}
MAX_ROWS = 100000
MAX_BYTES = 16 * 1024 * 1024


def load(path):
    # Bound input before parsing, even when the file changes after opening.
    with Path(path).open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("feed byte limit exceeded")
    with StringIO(data.decode("utf-8"), newline="") as f:
        reader = csv.DictReader(f, strict=True)
        if (
            not reader.fieldnames
            or len(reader.fieldnames) != len(FIELDS)
            or set(reader.fieldnames) != FIELDS
        ):
            raise ValueError("unexpected CSV schema")
        rows = []
        for row in reader:
            if len(rows) >= MAX_ROWS:
                raise ValueError("row limit exceeded")
            if set(row) != FIELDS or any(not isinstance(v, str) for v in row.values()):
                raise ValueError("invalid CSV row")
            if not re.fullmatch(r"sim_[A-Za-z0-9_]{1,64}", row["transaction_id"]):
                raise ValueError("synthetic transaction IDs only")
            if row["currency"] not in {"cad", "usd", "eur"} or row["kind"] not in KINDS:
                raise ValueError("unsupported fixture currency or kind")
            if not re.fullmatch(r"-?[0-9]{1,12}", row["amount_minor"]):
                raise ValueError("invalid integer minor units")
            amount = int(row["amount_minor"])
            if (row["kind"] == "capture" and amount <= 0) or (
                row["kind"] == "refund" and amount >= 0
            ):
                raise ValueError("fixture sign convention violated")
            rows.append({**row, "amount_minor": amount})
    return rows


def group(rows):
    by_id = defaultdict(list)
    for row in rows:
        by_id[row["transaction_id"]].append(row)
    return by_id


def reconcile(internal, partner):
    """Compare complete same-window, synthetic capture/refund feeds using mapped IDs.

    No inference of loss from discrepancy alone. Duplicate rows are quarantined;
    totals include raw feed counts and sums, not an asserted settlement balance.
    """
    a, b = group(internal), group(partner)
    differences = []
    matched = 0
    for transaction_id in sorted(a.keys() | b.keys()):
        left, right = a.get(transaction_id, []), b.get(transaction_id, [])
        reasons = []
        if len(left) > 1:
            reasons.append("duplicate_internal")
        if len(right) > 1:
            reasons.append("duplicate_partner")
        if not left:
            reasons.append("missing_internal")
        if not right:
            reasons.append("missing_partner")
        if len(left) == len(right) == 1:
            for field in ("currency", "kind", "amount_minor"):
                if left[0][field] != right[0][field]:
                    reasons.append(field + "_mismatch")
        if reasons:
            differences.append(
                {
                    "transaction_id": transaction_id,
                    "reasons": reasons,
                    "internal": left,
                    "partner": right,
                }
            )
        else:
            matched += 1
    totals = {}
    for side, rows in (("internal", internal), ("partner", partner)):
        for row in rows:
            item = totals.setdefault(
                row["currency"],
                {"internal": 0, "partner": 0, "internal_count": 0, "partner_count": 0},
            )
            item[side] += row["amount_minor"]
            item[side + "_count"] += 1
    for item in totals.values():
        item["raw_delta_minor"] = item["internal"] - item["partner"]
    return {
        "provenance": "synthetic_fixture_only",
        "matched_ids": matched,
        "discrepancy_ids": len(differences),
        "raw_control_totals": totals,
        "differences": differences,
        "review_required": bool(differences),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("internal")
    parser.add_argument("partner")
    args = parser.parse_args()
    try:
        report = reconcile(load(args.internal), load(args.partner))
    except (ValueError, OSError, csv.Error):
        parser.error("invalid synthetic feed; verify schema and sign convention")
    print(json.dumps(report, indent=2))
    return 2 if report["review_required"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

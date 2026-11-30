"""Offline synthetic legacy usage migration rehearsal; no database or provider writes."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import timedelta
from io import StringIO
from pathlib import Path

from app import usage

MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 10000
MAP_FIELDS = {"legacy_customer", "account_id", "plan", "currency"}
USAGE_FIELDS = {
    "legacy_usage_id",
    "legacy_customer",
    "occurred_at",
    "input_tokens",
    "output_tokens",
    "price_version",
}


def source_id(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(prefix + r"[A-Za-z0-9_]{1,80}", value):
        raise ValueError("invalid synthetic legacy identifier")
    return value


def read_bytes(path):
    with Path(path).open("rb") as handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("migration input exceeds byte limit")
    return data


def parse_csv(data, fields):
    reader = csv.DictReader(StringIO(data.decode("utf-8"), newline=""), strict=True)
    if not reader.fieldnames or len(reader.fieldnames) != len(fields):
        raise ValueError("unexpected migration CSV header")
    if set(reader.fieldnames) != fields:
        raise ValueError("unexpected migration CSV header")
    rows = []
    for row in reader:
        if len(rows) >= MAX_ROWS:
            raise ValueError("migration row limit exceeded")
        if set(row) != fields or any(not isinstance(value, str) for value in row.values()):
            raise ValueError("malformed migration CSV row")
        rows.append(row)
    return rows


def map_customers(rows):
    counts = Counter(row["legacy_customer"] for row in rows)
    targets = Counter(row["account_id"] for row in rows)
    mappings = {}
    rejected = []
    for index, row in enumerate(rows, 1):
        try:
            key = source_id(row["legacy_customer"], "legacy_c_")
            if counts[key] != 1 or targets[row["account_id"]] != 1:
                raise ValueError("ambiguous_customer_mapping")
            if usage.ACCOUNTS.get(row["account_id"]) != row["plan"] or row["currency"] != "cad":
                raise ValueError("unsupported_plan_or_currency")
            mappings[key] = row["account_id"]
        except ValueError:
            rejected.append(index)
    return mappings, rejected


def token_count(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,9}", value):
        raise ValueError("invalid integer token count")
    return int(value)


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {
        "source",
        "month",
        "as_of",
        "complete",
        "source_row_count",
        "controls",
    }:
        raise ValueError("invalid manifest")
    if manifest["source"] != "synthetic_legacy_export" or type(manifest["complete"]) is not bool:
        raise ValueError("synthetic sources only")
    start, end = usage.period(manifest["month"])
    cutoff = usage.instant(manifest["as_of"])
    if cutoff < end + timedelta(hours=24):
        raise ValueError("source period not mature")
    count = manifest["source_row_count"]
    if type(count) is not int or not 0 <= count <= MAX_ROWS:
        raise ValueError("invalid source count")
    controls = manifest["controls"]
    if not isinstance(controls, dict) or set(controls) != set(usage.ACCOUNTS):
        raise ValueError("controls required for every synthetic account")
    for control in controls.values():
        if not isinstance(control, dict) or set(control) != {
            "events",
            "input_tokens",
            "output_tokens",
            "usage_minor_cad",
        }:
            raise ValueError("invalid control schema")
        if any(type(v) is not int or not 0 <= v <= 10**15 for v in control.values()):
            raise ValueError("invalid control values")
    return start, end, cutoff


def rehearse(mapping_rows, source_rows, manifest):
    start, end, cutoff = validate_manifest(manifest)
    mappings, rejected_maps = map_customers(mapping_rows)
    counts = Counter(row["legacy_usage_id"] for row in source_rows)
    staged = []
    exceptions = []
    aggregates = defaultdict(lambda: [0, 0, 0])
    for index, row in enumerate(source_rows, 1):
        try:
            legacy_id = source_id(row["legacy_usage_id"], "legacy_u_")
            if counts[legacy_id] != 1:
                exceptions.append({"row": index, "reason": "duplicate_legacy_usage_id"})
                continue
            account = mappings.get(row["legacy_customer"])
            if account is None:
                exceptions.append({"row": index, "reason": "unmapped_customer"})
                continue
            occurred = usage.instant(row["occurred_at"])
            if not start <= occurred < end:
                raise ValueError("outside source window")
            event = {
                "source": "synthetic_ai_usage",
                "usage_id": "usage_mig_" + hashlib.sha256(legacy_id.encode()).hexdigest(),
                "account_id": account,
                "occurred_at": occurred.isoformat(),
                "input_tokens": token_count(row["input_tokens"]),
                "output_tokens": token_count(row["output_tokens"]),
            }
            rated = usage.normalize(event, cutoff)
            if rated["price_version"] != row["price_version"]:
                exceptions.append({"row": index, "reason": "price_version_mismatch"})
                continue
            key = (account, rated["price_version"], rated["input_rate"], rated["output_rate"])
            group = aggregates[key]
            group[0] += 1
            group[1] += rated["input_tokens"]
            group[2] += rated["output_tokens"]
            staged.append(event)
        except ValueError:
            exceptions.append({"row": index, "reason": "invalid_usage_or_window"})
    totals = {
        account: {"events": 0, "input_tokens": 0, "output_tokens": 0, "usage_minor_cad": 0}
        for account in usage.ACCOUNTS
    }
    for (account, _, input_rate, output_rate), (events, inputs, outputs) in aggregates.items():
        control = totals[account]
        control["events"] += events
        control["input_tokens"] += inputs
        control["output_tokens"] += outputs
        control["usage_minor_cad"] += usage.round_minor(inputs * input_rate)
        control["usage_minor_cad"] += usage.round_minor(outputs * output_rate)
    deltas = {
        account: {key: value - manifest["controls"][account][key] for key, value in total.items()}
        for account, total in totals.items()
    }
    blockers = []
    if not manifest["complete"]:
        blockers.append("source_completeness_not_attested")
    if manifest["source_row_count"] != len(source_rows):
        blockers.append("source_count_mismatch")
    if rejected_maps:
        blockers.append("invalid_customer_mappings")
    if exceptions:
        blockers.append("usage_exceptions")
    if any(value for delta in deltas.values() for value in delta.values()):
        blockers.append("control_total_mismatch")
    if not staged:
        blockers.append("no_staged_usage")
    return {
        "provenance": "synthetic_migration_dry_run",
        "month": manifest["month"],
        "as_of": cutoff.isoformat(),
        "source_rows": len(source_rows),
        "staged_rows": len(staged),
        "rejected_mapping_rows": rejected_maps,
        "exceptions": exceptions,
        "expected_controls": manifest["controls"],
        "staged_controls": totals,
        "control_deltas": deltas,
        "blockers": blockers,
        "ready_for_rehearsal": not blockers,
        "staged_events": sorted(staged, key=lambda event: event["usage_id"]),
        "limitations": "No destination inspection or writes; readiness is not launch approval.",
    }


def run(mapping_path, usage_path, manifest_path):
    mapping_data = read_bytes(mapping_path)
    usage_data = read_bytes(usage_path)
    manifest_data = read_bytes(manifest_path)
    report = rehearse(
        parse_csv(mapping_data, MAP_FIELDS),
        parse_csv(usage_data, USAGE_FIELDS),
        json.loads(manifest_data),
    )
    report["input_sha256"] = {
        name: hashlib.sha256(data).hexdigest()
        for name, data in (
            ("mapping", mapping_data),
            ("usage", usage_data),
            ("manifest", manifest_data),
        )
    }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mapping")
    parser.add_argument("usage")
    parser.add_argument("manifest")
    args = parser.parse_args()
    try:
        report = run(args.mapping, args.usage, args.manifest)
    except (ValueError, OSError, csv.Error):
        parser.error("invalid synthetic migration input")
    print(json.dumps(report, indent=2))
    return 0 if report["ready_for_rehearsal"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Offline sandbox launch-readiness assessment; never authorizes deployment."""

import argparse
import hashlib
import json
import re
from datetime import timedelta
from pathlib import Path

from app.usage import instant

# Each gate requires its own artifact and named evidence class.
GATES = {
    "migration_rehearsal": "synthetic_ci",
    "destination_preflight": "sandbox_observed",
    "card_success_decline": "sandbox_observed",
    "acss_lifecycle": "sandbox_observed",
    "billing_reconciliation": "sandbox_observed",
    "retry_recovery": "sandbox_observed",
    "security_review": "manual_review",
    "rollback_rehearsal": "sandbox_observed",
    "hypercare_handoff": "manual_review",
}
ROLES = ("technical", "finance", "security", "operations", "sponsor")
MAX_BYTES = 2 * 1024 * 1024
MAX_AGE = timedelta(days=7)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hex_value(value, length):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{" + str(length) + "}", value)


def read_bytes(path):
    with Path(path).open("rb") as handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("evidence exceeds byte limit")
    return data


def fingerprint(sha, evidence):
    payload = {"candidate_sha": sha, "evidence": evidence}
    return digest(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {
        "environment",
        "candidate_sha",
        "as_of",
        "evidence",
        "approvals",
    }:
        raise ValueError("invalid readiness manifest")
    if manifest["environment"] != "sandbox" or not hex_value(manifest["candidate_sha"], 40):
        raise ValueError("sandbox candidate SHA required")
    as_of = instant(manifest["as_of"])
    evidence, approvals = manifest["evidence"], manifest["approvals"]
    if not isinstance(evidence, dict) or not set(evidence) <= set(GATES):
        raise ValueError("unknown evidence gate")
    if not isinstance(approvals, dict) or not set(approvals) <= set(ROLES):
        raise ValueError("unknown approval role")
    return as_of


def check_evidence(record, gate, sha, as_of, directory):
    if not isinstance(record, dict) or set(record) != {
        "candidate_sha",
        "provenance",
        "status",
        "observed_at",
        "artifact_sha256",
    }:
        return "invalid_record", None
    if record["candidate_sha"] != sha:
        return "candidate_mismatch", None
    if record["provenance"] != GATES[gate]:
        return "insufficient_provenance", None
    if record["status"] != "passed":
        return "nonpassing_evidence", None
    try:
        observed = instant(record["observed_at"])
    except ValueError:
        return "invalid_observation_time", None
    if observed > as_of or as_of - observed > MAX_AGE:
        return "stale_or_future_evidence", None
    if not hex_value(record["artifact_sha256"], 64):
        return "invalid_artifact_digest", None
    path = Path(directory) / (gate + ".json")
    try:
        if path.is_symlink():
            return "unsafe_artifact", None
        actual = digest(read_bytes(path))
    except (OSError, ValueError):
        return "artifact_unavailable", None
    if actual != record["artifact_sha256"]:
        return "artifact_digest_mismatch", None
    return "passed", observed


def check_approval(record, sha, evidence_digest, as_of, latest):
    if not isinstance(record, dict) or set(record) != {
        "candidate_sha",
        "evidence_digest",
        "decision",
        "reviewer",
        "approved_at",
    }:
        return "invalid_approval"
    if record["candidate_sha"] != sha or record["evidence_digest"] != evidence_digest:
        return "approval_scope_mismatch"
    if record["decision"] != "approve":
        return "approval_not_granted"
    reviewer = record["reviewer"]
    if not isinstance(reviewer, str) or not re.fullmatch(r"reviewer_[A-Za-z0-9_]{1,64}", reviewer):
        return "invalid_reviewer"
    try:
        approved = instant(record["approved_at"])
    except ValueError:
        return "invalid_approval_time"
    if approved < latest or approved > as_of or as_of - approved > MAX_AGE:
        return "approval_time_outside_window"
    return "approved"


def assess(manifest, directory):
    as_of = validate_manifest(manifest)
    sha = manifest["candidate_sha"]
    evidence = manifest["evidence"]
    evidence_digest = fingerprint(sha, evidence)
    gates = {}
    observed_times = []
    for gate in GATES:
        if gate not in evidence:
            gates[gate] = "missing"
            continue
        status, observed = check_evidence(evidence[gate], gate, sha, as_of, directory)
        gates[gate] = status
        if observed is not None:
            observed_times.append(observed)
    approvals = {}
    reviewers = set()
    for role in ROLES:
        record = manifest["approvals"].get(role)
        if record is None:
            approvals[role] = "missing"
        elif not all(value == "passed" for value in gates.values()):
            approvals[role] = "evidence_incomplete"
        else:
            status = check_approval(record, sha, evidence_digest, as_of, max(observed_times))
            if status == "approved":
                if record["reviewer"] in reviewers:
                    status = "reviewer_not_independent"
                reviewers.add(record["reviewer"])
            approvals[role] = status
    blockers = [f"gate:{key}:{value}" for key, value in gates.items() if value != "passed"]
    blockers.extend(
        f"approval:{key}:{value}" for key, value in approvals.items() if value != "approved"
    )
    return {
        "provenance": "local_readiness_assessment",
        "environment": "sandbox",
        "candidate_sha": sha,
        "as_of": as_of.isoformat(),
        "evidence_digest": evidence_digest,
        "gates": gates,
        "approvals": approvals,
        "blockers": blockers,
        "decision": "NO_GO" if blockers else "READY_FOR_HUMAN_REVIEW",
        "deployment_authorized": False,
        "limitations": (
            "Local evidence and approval attestations are unauthenticated. "
            "Hashes bind bytes, not truth. Independent human review is mandatory."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("evidence_directory")
    parser.add_argument("--expect-no-go", action="store_true", help="CI rehearsal assertion only")
    args = parser.parse_args()
    try:
        result = assess(json.loads(read_bytes(args.manifest)), args.evidence_directory)
    except (ValueError, OSError):
        parser.exit(1, "invalid readiness manifest or evidence input\n")
    print(json.dumps(result, indent=2))
    if args.expect_no_go:
        return 0 if result["decision"] == "NO_GO" else 1
    return 2 if result["decision"] == "NO_GO" else 0


if __name__ == "__main__":
    raise SystemExit(main())

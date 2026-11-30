"""Fail-closed readiness controls; all complete evidence in tests is fictional."""

import json
import sys
from pathlib import Path

import pytest

from app import readiness as r

SHA = "a" * 40
AS_OF = "2026-11-17T22:00:00Z"
OBSERVED = "2026-11-17T12:00:00Z"


def manifest():
    return {
        "environment": "sandbox",
        "candidate_sha": SHA,
        "as_of": AS_OF,
        "evidence": {},
        "approvals": {},
    }


def complete_bundle(path):
    value = manifest()
    for gate, provenance in r.GATES.items():
        data = json.dumps({"test_fixture": gate}).encode()
        (path / (gate + ".json")).write_bytes(data)
        value["evidence"][gate] = {
            "candidate_sha": SHA,
            "provenance": provenance,
            "status": "passed",
            "observed_at": OBSERVED,
            "artifact_sha256": r.digest(data),
        }
    digest = r.fingerprint(SHA, value["evidence"])
    for role in r.ROLES:
        value["approvals"][role] = {
            "candidate_sha": SHA,
            "evidence_digest": digest,
            "decision": "approve",
            "reviewer": "reviewer_" + role,
            "approved_at": AS_OF,
        }
    return value


def test_empty_evidence_is_no_go(tmp_path):
    result = r.assess(manifest(), tmp_path)
    assert result["decision"] == "NO_GO"
    assert len(result["blockers"]) == len(r.GATES) + len(r.ROLES)
    assert result["deployment_authorized"] is False


def test_consistent_bundle_requires_human_review(tmp_path):
    value = complete_bundle(tmp_path)
    result = r.assess(value, tmp_path)
    assert result["decision"] == "READY_FOR_HUMAN_REVIEW"
    assert result["blockers"] == []
    assert result["deployment_authorized"] is False
    assert result["evidence_digest"] == r.fingerprint(SHA, value["evidence"])


@pytest.mark.parametrize(
    "patch,status",
    [
        ({"candidate_sha": "b" * 40}, "candidate_mismatch"),
        ({"provenance": "synthetic_ci"}, "insufficient_provenance"),
        ({"status": "failed"}, "nonpassing_evidence"),
        ({"observed_at": "bad"}, "invalid_observation_time"),
        ({"observed_at": "2026-11-01T00:00:00Z"}, "stale_or_future_evidence"),
        ({"observed_at": "2026-11-18T00:00:00Z"}, "stale_or_future_evidence"),
        ({"artifact_sha256": "bad"}, "invalid_artifact_digest"),
        ({"artifact_sha256": "b" * 64}, "artifact_digest_mismatch"),
        ({"extra": True}, "invalid_record"),
    ],
)
def test_invalid_gate_blocks_every_approval(tmp_path, patch, status):
    value = complete_bundle(tmp_path)
    value["evidence"]["billing_reconciliation"].update(patch)
    report = r.assess(value, tmp_path)
    assert report["gates"]["billing_reconciliation"] == status
    assert set(report["approvals"].values()) == {"evidence_incomplete"}
    assert report["decision"] == "NO_GO"


def test_missing_changed_and_symlink_evidence(tmp_path):
    value = complete_bundle(tmp_path)
    path = tmp_path / "billing_reconciliation.json"
    path.unlink()
    assert r.assess(value, tmp_path)["gates"]["billing_reconciliation"] == "artifact_unavailable"
    path.write_text("changed")
    assert (
        r.assess(value, tmp_path)["gates"]["billing_reconciliation"] == "artifact_digest_mismatch"
    )
    path.unlink()
    path.symlink_to(tmp_path / "migration_rehearsal.json")
    assert r.assess(value, tmp_path)["gates"]["billing_reconciliation"] == "unsafe_artifact"


@pytest.mark.parametrize(
    "patch,status",
    [
        ({"candidate_sha": "b" * 40}, "approval_scope_mismatch"),
        ({"evidence_digest": "c" * 64}, "approval_scope_mismatch"),
        ({"decision": "reject"}, "approval_not_granted"),
        ({"reviewer": "invalid"}, "invalid_reviewer"),
        ({"approved_at": "bad"}, "invalid_approval_time"),
        ({"approved_at": "2026-11-17T10:00:00Z"}, "approval_time_outside_window"),
        ({"approved_at": "2026-11-18T00:00:00Z"}, "approval_time_outside_window"),
        ({"extra": True}, "invalid_approval"),
        ({"reviewer": "reviewer_technical"}, "reviewer_not_independent"),
    ],
)
def test_approval_failure(tmp_path, patch, status):
    value = complete_bundle(tmp_path)
    value["approvals"]["sponsor"].update(patch)
    report = r.assess(value, tmp_path)
    assert report["approvals"]["sponsor"] == status
    assert report["decision"] == "NO_GO"


def test_updated_evidence_invalidates_approvals(tmp_path):
    value = complete_bundle(tmp_path)
    value["evidence"]["billing_reconciliation"]["observed_at"] = AS_OF
    report = r.assess(value, tmp_path)
    assert set(report["gates"].values()) == {"passed"}
    assert set(report["approvals"].values()) == {"approval_scope_mismatch"}


@pytest.mark.parametrize(
    "patch",
    [
        {"environment": "production"},
        {"candidate_sha": "invalid"},
        {"as_of": "2026-11-17"},
        {"evidence": {"unknown": {}}},
        {"approvals": {"unknown": {}}},
        {"extra": 1},
    ],
)
def test_manifest_validation(tmp_path, patch):
    with pytest.raises(ValueError):
        r.assess({**manifest(), **patch}, tmp_path)


def test_fingerprint_order_independent(tmp_path):
    value = complete_bundle(tmp_path)
    evidence = value["evidence"]
    assert r.fingerprint(SHA, evidence) == r.fingerprint(
        SHA, dict(reversed(list(evidence.items())))
    )


def test_byte_limit(tmp_path, monkeypatch):
    value = complete_bundle(tmp_path)
    monkeypatch.setattr(r, "MAX_BYTES", 1)
    assert set(r.assess(value, tmp_path)["gates"].values()) == {"artifact_unavailable"}


def test_cli(tmp_path, capsys, monkeypatch):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest()))
    args = ["readiness", str(path), str(tmp_path)]
    monkeypatch.setattr(sys, "argv", args)
    assert r.main() == 2
    assert json.loads(capsys.readouterr().out)["decision"] == "NO_GO"
    monkeypatch.setattr(sys, "argv", args + ["--expect-no-go"])
    assert r.main() == 0
    path.write_text(json.dumps(complete_bundle(tmp_path)))
    assert r.main() == 1
    monkeypatch.setattr(sys, "argv", args)
    assert r.main() == 0
    path.write_text("invalid")
    with pytest.raises(SystemExit) as exc:
        r.main()
    assert exc.value.code == 1


def test_pending_example():
    root = Path(__file__).resolve().parents[1] / "examples" / "readiness"
    value = json.loads((root / "pending.json").read_text())
    assert r.assess(value, root)["decision"] == "NO_GO"

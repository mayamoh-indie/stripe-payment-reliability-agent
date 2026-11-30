"""Migration rehearsal contracts and financial control invariants."""

import copy
import json
import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app import migration, usage

ROOT = Path(__file__).resolve().parents[1] / "examples" / "migration"


def inputs():
    return (
        migration.parse_csv((ROOT / "customers.csv").read_bytes(), migration.MAP_FIELDS),
        migration.parse_csv((ROOT / "usage.csv").read_bytes(), migration.USAGE_FIELDS),
        json.loads((ROOT / "manifest.json").read_text()),
    )


def test_clean_rehearsal_and_stable_identity():
    maps, rows, manifest = inputs()
    report = migration.rehearse(maps, rows, manifest)
    assert report["ready_for_rehearsal"]
    assert report["source_rows"] == report["staged_rows"] == 2
    assert report["staged_controls"] == manifest["controls"]
    assert all(v == 0 for delta in report["control_deltas"].values() for v in delta.values())
    replay = migration.rehearse(list(reversed(maps)), list(reversed(rows)), manifest)
    assert replay == report
    for event in report["staged_events"]:
        assert event["usage_id"].startswith("usage_mig_")
        assert usage.normalize(event, usage.instant(manifest["as_of"]))["currency"] == "cad"


@pytest.mark.parametrize(
    "patch,reason",
    [
        ({"legacy_customer": "legacy_c_unknown"}, "unmapped_customer"),
        ({"price_version": "2026-12"}, "price_version_mismatch"),
        ({"input_tokens": "-1"}, "invalid_usage_or_window"),
        ({"input_tokens": "1.2"}, "invalid_usage_or_window"),
        ({"input_tokens": "100000001"}, "invalid_usage_or_window"),
        ({"occurred_at": "2026-11-01T00:00:00Z"}, "invalid_usage_or_window"),
        ({"occurred_at": "2026-10-01T12:00:00-05:00"}, "invalid_usage_or_window"),
        ({"legacy_usage_id": "real_identifier"}, "invalid_usage_or_window"),
    ],
)
def test_usage_exceptions(patch, reason):
    maps, rows, manifest = inputs()
    rows[0].update(patch)
    result = migration.rehearse(maps, rows, manifest)
    assert result["exceptions"] == [{"row": 1, "reason": reason}]
    assert result["staged_rows"] == 1
    assert "control_total_mismatch" in result["blockers"]
    assert not result["ready_for_rehearsal"]


def test_duplicate_usage_quarantines_all_occurrences():
    maps, rows, manifest = inputs()
    rows.append({**rows[0], "input_tokens": "1"})
    report = migration.rehearse(maps, rows, manifest)
    assert report["staged_rows"] == 1
    assert report["exceptions"] == [
        {"row": 1, "reason": "duplicate_legacy_usage_id"},
        {"row": 3, "reason": "duplicate_legacy_usage_id"},
    ]
    assert "source_count_mismatch" in report["blockers"]


@pytest.mark.parametrize(
    "patch",
    [
        {"legacy_customer": "real"},
        {"account_id": "acct_missing"},
        {"plan": "pro"},
        {"currency": "usd"},
    ],
)
def test_bad_customer_mapping(patch):
    maps, rows, manifest = inputs()
    maps[0].update(patch)
    result = migration.rehearse(maps, rows, manifest)
    assert result["rejected_mapping_rows"] == [1]
    assert result["staged_rows"] == 1
    assert "invalid_customer_mappings" in result["blockers"]


def test_duplicate_mapping_and_target_collision():
    maps, rows, manifest = inputs()
    maps.append({**maps[0], "legacy_customer": "legacy_c_other"})
    result = migration.rehearse(maps, rows, manifest)
    assert result["rejected_mapping_rows"] == [1, 3]
    maps[-1] = copy.deepcopy(maps[0])
    assert migration.rehearse(maps, rows, manifest)["rejected_mapping_rows"] == [1, 3]


@pytest.mark.parametrize(
    "patch",
    [
        {"source": "live"},
        {"complete": 1},
        {"month": "2026-13"},
        {"as_of": "2026-11-01T00:00:00Z"},
        {"source_row_count": True},
        {"controls": {}},
    ],
)
def test_invalid_manifest(patch):
    maps, rows, manifest = inputs()
    with pytest.raises(ValueError):
        migration.rehearse(maps, rows, {**manifest, **patch})


def test_bad_controls_and_unattested_source():
    maps, rows, manifest = inputs()
    manifest["complete"] = False
    manifest["controls"]["acct_demo_standard"]["usage_minor_cad"] = 599
    result = migration.rehearse(maps, rows, manifest)
    assert result["control_deltas"]["acct_demo_standard"]["usage_minor_cad"] == 1
    assert result["blockers"] == [
        "source_completeness_not_attested",
        "control_total_mismatch",
    ]
    manifest["controls"]["acct_demo_standard"]["usage_minor_cad"] = True
    with pytest.raises(ValueError):
        migration.validate_manifest(manifest)


def test_empty_source_not_ready():
    maps, _, manifest = inputs()
    manifest["source_row_count"] = 0
    for control in manifest["controls"].values():
        for key in control:
            control[key] = 0
    result = migration.rehearse(maps, [], manifest)
    assert result["blockers"] == ["no_staged_usage"]


@pytest.mark.parametrize("data", [b"bad\n", b"legacy_customer,account_id,plan,currency\na,b,c\n"])
def test_csv_schema(data):
    with pytest.raises(ValueError):
        migration.parse_csv(data, migration.MAP_FIELDS)


def test_bounds(monkeypatch):
    monkeypatch.setattr(migration, "MAX_BYTES", 1)
    with pytest.raises(ValueError, match="byte limit"):
        migration.read_bytes(ROOT / "customers.csv")
    monkeypatch.setattr(migration, "MAX_ROWS", 1)
    with pytest.raises(ValueError, match="row limit"):
        migration.parse_csv((ROOT / "customers.csv").read_bytes(), migration.MAP_FIELDS)


@given(st.lists(st.integers(min_value=1, max_value=10000), min_size=1, max_size=20))
def test_aggregate_rating_matches_control(amounts):
    maps, original, manifest = inputs()
    rows = [
        {
            **original[0],
            "legacy_usage_id": f"legacy_u_{i}",
            "input_tokens": str(n),
            "output_tokens": "0",
        }
        for i, n in enumerate(amounts)
    ]
    manifest["source_row_count"] = len(rows)
    manifest["controls"]["acct_demo_standard"] = {
        "events": len(rows),
        "input_tokens": sum(amounts),
        "output_tokens": 0,
        "usage_minor_cad": (sum(amounts) * 200 + 500000) // 1000000,
    }
    manifest["controls"]["acct_demo_pro"] = {
        "events": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "usage_minor_cad": 0,
    }
    result = migration.rehearse(maps, rows, manifest)
    assert result["ready_for_rehearsal"]
    assert result["staged_rows"] == len(rows)


def test_cli_hashes_and_blocked_exit(monkeypatch, capsys, tmp_path):
    args = ["migration", str(ROOT / "customers.csv"), str(ROOT / "usage.csv")]
    monkeypatch.setattr(sys, "argv", [*args, str(ROOT / "manifest.json")])
    assert migration.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert all(len(value) == 64 for value in result["input_sha256"].values())
    manifest = inputs()[2]
    manifest["complete"] = False
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    monkeypatch.setattr(sys, "argv", [*args, str(path)])
    assert migration.main() == 2
    assert not json.loads(capsys.readouterr().out)["ready_for_rehearsal"]
    path.write_text("invalid")
    with pytest.raises(SystemExit) as exc:
        migration.main()
    assert exc.value.code == 2

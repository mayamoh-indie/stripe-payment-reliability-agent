"""Exercise operator preflight and schema assertions without deploying containers."""

import os
import shutil
import subprocess
from pathlib import Path

import psycopg
import pytest

from app.main import connect

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_CHECK = (ROOT / "sql/check-schema.sql").read_text()


def test_schema_check_passes(isolated_db):
    with connect() as conn:
        conn.execute(SCHEMA_CHECK)


def test_schema_check_fails_missing_table(isolated_db):
    with connect() as conn:
        conn.execute("DROP TABLE billing_deliveries")
    with pytest.raises(psycopg.errors.RaiseException, match="billing_deliveries"):
        with connect() as conn:
            conn.execute(SCHEMA_CHECK)


@pytest.mark.parametrize("mode,expected", [(0o600, 1), (0o644, 0)])
def test_preflight_schema_permissions(tmp_path, mode, expected):
    for name in ("scripts", "sql", "bin"):
        (tmp_path / name).mkdir()
    script = tmp_path / "scripts/preflight.sh"
    shutil.copyfile(ROOT / "scripts/preflight.sh", script)
    env_path = tmp_path / ".env"
    env_path.write_text("")
    env_path.chmod(0o600)
    schema = tmp_path / "sql/schema.sql"
    schema.write_text("SELECT 1;")
    schema.chmod(mode)
    for name in ("docker", "stripe"):
        stub = tmp_path / "bin" / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o700)
    result = subprocess.run(
        ["bash", str(script)],
        env={**os.environ, "PATH": str(tmp_path / "bin") + os.pathsep + os.environ["PATH"]},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == expected
    if expected:
        assert "chmod 644 sql/schema.sql" in result.stdout
    else:
        assert "Preflight complete" in result.stdout
    assert env_path.stat().st_mode & 0o777 == 0o600


def test_webhook_checkpoint_reports_only_sanitized_diagnostics(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "bin").mkdir()
    script = tmp_path / "scripts/check-webhook-sandbox.sh"
    shutil.copyfile(ROOT / "scripts/check-webhook-sandbox.sh", script)

    docker = tmp_path / "bin/docker"
    docker.write_text(
        """#!/bin/sh
case "$1 $2 $3 $4" in
    'compose exec -T api')
        printf '%s\\n' 'Receiver signing secret configured: yes'
        ;;
    'compose logs --no-color --since')
        printf '%s\\n' \\
            'api | INFO: private-address - "POST /webhook HTTP/1.1" 200 OK' \\
            'api | INFO: private-address - "POST /webhook HTTP/1.1" 400 Bad Request' \\
            'api | INFO: private-address - "GET /healthz HTTP/1.1" 200 OK' \\
            'api | sensitive fixture marker'
        ;;
    'compose exec -T db')
        query=$(cat)
        case "$query" in
            'BEGIN READ ONLY;'*'public.outbox'*'ROLLBACK;') echo 'read-only query' ;;
            *) exit 2 ;;
        esac
        ;;
    *) exit 3 ;;
esac
""",
        newline="\n",
    )
    docker.chmod(0o700)

    result = subprocess.run(
        ["bash", str(script)],
        env={**os.environ, "PATH": str(tmp_path / "bin") + os.pathsep + os.environ["PATH"]},
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )

    assert result.stdout.splitlines() == [
        "Stripe CLI listener processes: 0",
        "Receiver signing secret configured: yes",
        "Webhook responses (last 30 days, up to 2,000 log lines):",
        "200 1",
        "400 1",
        "read-only query",
    ]
    assert result.stderr == ""

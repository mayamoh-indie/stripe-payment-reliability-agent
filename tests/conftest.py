"""Shared isolated PostgreSQL fixtures."""

import os
import time
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app import main


@pytest.fixture
def isolated_db(monkeypatch):
    dsn = os.getenv("DATABASE_URL")
    if not dsn:
        if os.getenv("REQUIRE_DB") == "1":
            pytest.fail("database required")
        pytest.skip("database not configured")
    schema = "review_" + uuid4().hex
    for attempt in range(30):
        try:
            admin = psycopg.connect(dsn, autocommit=True)
            break
        except psycopg.OperationalError:
            if attempt == 29:
                raise
            time.sleep(1)
    with admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            monkeypatch.setenv(
                "DATABASE_URL", make_conninfo(dsn, options=f"-c search_path={schema}")
            )
            main.initialize()
            yield
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

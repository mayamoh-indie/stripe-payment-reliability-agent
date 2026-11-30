"""Separate read-only investigation service; no automatic paid model calls."""

import hmac
import os

import psycopg
from fastapi import FastAPI, HTTPException, Request

from app.investigate import investigate

app = FastAPI(title="Payment reliability investigation")


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/internal/investigate/{event_id}")
def get_investigation(event_id: str, request: Request):
    token = os.getenv("AGENT_API_TOKEN", "")
    auth = request.headers.get("authorization", "")
    if not token or not hmac.compare_digest(auth.encode(), ("Bearer " + token).encode()):
        raise HTTPException(401, "unauthorized")
    try:
        result = investigate(event_id, review=False)
    except ValueError:
        raise HTTPException(400, "invalid event ID")
    except (psycopg.Error, KeyError):
        raise HTTPException(503, "database unavailable")
    if result is None:
        raise HTTPException(404, "event not found")
    return result

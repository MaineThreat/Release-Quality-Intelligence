"""Shared fixtures. Every test gets a fresh in-memory desk and a controllable clock, so tests are independent."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from helpdesk.api import create_app
from helpdesk.service import HelpDesk

DATA = Path(__file__).parent / "data"
TOKEN = "test-agent-token-0123456789"
AGENT = {"X-Agent-Token": TOKEN}
T0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self, start: datetime = T0):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


def load(name: str) -> list[dict]:
    return [json.loads(line) for line in (DATA / name).read_text().splitlines() if line.strip()]


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def desk(clock) -> HelpDesk:
    return HelpDesk(":memory:", clock=clock)


@pytest.fixture
def client(desk) -> TestClient:
    return TestClient(create_app(desk, TOKEN))


def ticket(client, title="App crashes on save", body="Error 500 when saving a report.", email="ana@example.com"):
    r = client.post("/api/tickets", json={"title": title, "body": body, "customer_email": email})
    assert r.status_code == 201, r.text
    return r.json()

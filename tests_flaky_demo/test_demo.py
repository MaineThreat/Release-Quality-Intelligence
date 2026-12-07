"""Planted failures. Ground truth (what triage should say) is in PLANTED; the triage code never reads it."""

import os
import random
import socket

from fastapi.testclient import TestClient

from devplat.server import create_app

PLANTED = {
    "test_poll_until_ready": "flaky",  # timing: depends on how fast a background job "finishes"
    "test_uses_state_from_earlier_test": "flaky",  # order dependence: passes only if test_seed_cache ran first
    "test_metrics_backend_reachable": "environment",
    "test_update_keeps_region": "test_bug",  # typo in the test's own dict key
    "test_patch_description_round_trip": "real_bug",  # the release candidate drops description on PATCH
}
AUTH = {"Authorization": "Bearer dev-token"}
_CACHE = {}
RUN = int(os.environ.get("FLAKE_RUN", "0"))


def build():
    # DEMO_BUILD=rc is the release candidate under test; it contains a real product bug
    return TestClient(create_app(mutant="patch-ignores-description" if os.environ.get("DEMO_BUILD") == "rc" else None))


def test_create_and_get():
    c = build()
    p = c.post("/v1/projects", json={"name": "demo", "region": "us-east"}, headers=AUTH).json()
    assert c.get(f"/v1/projects/{p['id']}", headers=AUTH).json() == p


def test_seed_cache():
    _CACHE["project"] = {"name": "cached", "region": "eu-west"}
    assert _CACHE["project"]["name"] == "cached"


def test_uses_state_from_earlier_test():
    assert _CACHE.get("project", {}).get("region") == "eu-west", "cache empty: depends on test order"


def test_poll_until_ready():
    # simulates a job finishing after a random delay with a fixed client-side timeout
    finished_after = random.Random(RUN * 7919).uniform(0.0, 1.3)
    assert finished_after < 1.0, f"job not ready after timeout (took {finished_after:.2f}s)"


def test_metrics_backend_reachable():
    host, port = os.environ.get("DEMO_METRICS", "127.0.0.1:9").split(":")
    with socket.create_connection((host, int(port)), timeout=0.5):
        pass


def test_update_keeps_region():
    c = build()
    p = c.post("/v1/projects", json={"name": "keep", "region": "eu-west"}, headers=AUTH).json()
    r = c.patch(f"/v1/projects/{p['id']}", json={"tier": "pro"}, headers=AUTH).json()
    assert r["regoin"] == "eu-west"


def test_patch_description_round_trip():
    c = build()
    p = c.post("/v1/projects", json={"name": "desc", "region": "us-east"}, headers=AUTH).json()
    r = c.patch(f"/v1/projects/{p['id']}", json={"description": "new"}, headers=AUTH).json()
    assert r["description"] == "new"


def test_list_contains_created():
    c = build()
    c.post("/v1/projects", json={"name": "listed", "region": "us-east"}, headers=AUTH)
    assert [p["name"] for p in c.get("/v1/projects", headers=AUTH).json()["projects"]] == ["listed"]

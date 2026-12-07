# Demo suite with planted failure types, used to exercise the flake runner and failure triage (devplat.flake).
# Not part of the normal test run. FLAKE_RUN selects the run number; FLAKE_REVERSE=1 reverses test order.
import os


def pytest_collection_modifyitems(items):
    if os.environ.get("FLAKE_REVERSE") == "1":
        items.reverse()

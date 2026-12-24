"""G03: honest, non-secret acceptance status for remote connector environments.

The local test suite uses mocked drivers.  This report never turns those
mocks into "verified" for a real deployment: without a configured live
profile every dimension stays pending.  It deliberately exposes no hosts,
credentials or other connection settings.
"""
from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import json
import os


CONNECTOR_KINDS = ("mysql", "trino", "elasticsearch", "rest")
DIMENSIONS = (
    ("driver", "驱动"),
    ("auth", "认证"),
    ("tls", "TLS"),
    ("field_mapping", "字段映射"),
    ("pagination", "分页"),
    ("timeout", "超时"),
    ("limits", "限额"),
)
_DRIVER_MODULES = {
    "mysql": "pymysql",
    "trino": "trino.dbapi",
    "elasticsearch": "urllib.request",
    "rest": "urllib.request",
}
LOCAL_CONTRACT_TESTS = [
    "tests/test_zero_etl.py::test_remote_profiles[mysql]",
    "tests/test_zero_etl.py::test_remote_profiles[trino]",
    "tests/test_zero_etl.py::test_remote_profiles[elasticsearch]",
    "tests/test_zero_etl.py::test_remote_timeouts_do_not_become_generic_connector_errors",
    "tests/test_zero_etl.py::test_rest_contract",
    "tests/test_query_pushdown.py::test_unsupported_connector_operations_have_explicit_reasons",
]


def _profiles(environment) -> dict:
    try:
        value = json.loads(environment.get("ONTO_QUERY_PROFILES", "{}") or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def acceptance_report(environment=None) -> dict:
    """Return a credential-free G03 matrix; live checks need deployment env."""
    environment = os.environ if environment is None else environment
    profiles = _profiles(environment)
    rows = []
    pending = 0
    for kind in CONNECTOR_KINDS:
        module = _DRIVER_MODULES[kind]
        try:
            installed = bool(importlib.util.find_spec(module))
        except (ImportError, ModuleNotFoundError, ValueError):
            installed = False
        matched = sum(1 for item in profiles.values()
                      if isinstance(item, dict) and item.get("kind") == kind)
        connected = bool(matched) if kind != "rest" else bool(
            environment.get("ONTO_G03_REST_BASE_URL"))
        checks = []
        for key, label in DIMENSIONS:
            # Driver availability can be checked locally; it is not a proof
            # that a real connection works.  Everything else stays pending.
            if key == "driver":
                state = "driver_installed_connection_pending" if installed \
                    else "pending_driver"
            else:
                state = "pending_live_verification"
            pending += state != "verified"
            checks.append({
                "id": key, "label": label, "status": state,
            })
        rows.append({
            "kind": kind,
            "driver": {"module": module, "installed": installed},
            "live_environment": {
                "connected": connected,
                "matching_profiles": matched,
            },
            "checks": checks,
            "status": "pending_live_verification",
        })
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dimensions": [label for _, label in DIMENSIONS],
        "kinds": rows,
        "live_checks_run": False,
        "pending_count": pending,
        "local_contract_tests": LOCAL_CONTRACT_TESTS,
        "profile_environment_present": bool(environment.get("ONTO_QUERY_PROFILES")),
        "rest_environment_present": bool(environment.get("ONTO_G03_REST_BASE_URL")),
        "next_step": (
            "Configure non-secret ONTO_QUERY_PROFILES (and a live REST source) "
            "then run tests/manual/g03_connector_acceptance.py in the target "
            "deployment and repeat driver/auth/TLS/field-mapping/pagination/"
            "timeout/limits checks against the real services."),
        "limitations": (
            "Local mocked tests prove branches only. No live MySQL, Trino, "
            "Elasticsearch or REST service was connected in this environment."),
    }

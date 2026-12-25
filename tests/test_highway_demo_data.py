"""Demo values in the highway-settlement example must fit their field shapes."""

from __future__ import annotations

import re
from datetime import datetime

from examples.highway_settlement import demo


def test_highway_demo_values_fit_field_shapes():
    plates = [row["plate"] for row in demo.VEHICLES]
    assert len(plates) == len(set(plates)) == 5
    assert all(re.fullmatch(r"鲁[A-Z][A-Z0-9]{5}", plate) for plate in plates)

    vehicles = set(plates)
    assert all(route["plate"] in vehicles for route in demo.ROUTES)
    for route in demo.ROUTES:
        parsed = datetime.fromisoformat(route["ts"])
        assert parsed.second != 0
        assert parsed.tzinfo is None

    assert all(op["name"].endswith("公司") for op in demo.OPERATORS)
    assert all(op["region"].startswith("山东省") for op in demo.OPERATORS)
    assert all(row["rate_per_km"] > 0 for row in demo.SECTIONS)
    assert all(row["length_km"] > 0 for row in demo.SECTIONS)


def test_highway_demo_runs_in_memory_and_keeps_accounting(capsys):
    assert demo.main(["--memory"]) == 0
    output = capsys.readouterr().out
    assert "通行费合计 244.5 = 清分合计 244.5" in output
    assert "高速清分结算" in output

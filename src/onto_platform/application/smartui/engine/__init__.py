"""Bundled Smart UI compiler for standalone platform installations."""

from pathlib import Path

from . import compiler, models, planner, rules


def modules():
    return dict(compiler=compiler, models=models, planner=planner, rules=rules,
                derive_capabilities=models.derive_capabilities,
                resolve_query_root=models.resolve_query_root,
                version="1.0.0-bundled", source=Path(__file__).parent)

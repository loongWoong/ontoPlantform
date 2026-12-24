"""Compatibility exports for the external-engine loader.

The full engine keeps capability derivation in ``models``.  The platform's
loader historically imported these names from a top-level
``onto_ui_engine.capabilities`` module, so the bundled copy exposes the same
entry points and can be dropped in as an external checkout for switching tests.
"""

from .models import derive_capabilities, resolve_query_root

__all__ = ["derive_capabilities", "resolve_query_root"]

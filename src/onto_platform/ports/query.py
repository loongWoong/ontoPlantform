"""Bounded scans. Identifiers originate in owner-approved mappings only."""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Scan:
    columns: tuple[str, ...]
    predicates: tuple[tuple[str, str, object], ...]
    key: str
    limit: int
    timeout: float
    #: Optional source-side sort; empty means ``key`` ascending.
    order_by: str = ""
    descending: bool = False
    #: Optional offset for stateless paging (keyset remains the default).
    offset: int = 0
    #: Source-side aggregate request.  Empty means a normal row scan.
    group_by: tuple[str, ...] = ()
    #: ``(output_alias, op, source_field)``; count may omit the field.
    aggregates: tuple[tuple[str, str, str | None], ...] = ()


class QueryConnector(Protocol):
    def scan(self, request: Scan) -> list[dict]: ...

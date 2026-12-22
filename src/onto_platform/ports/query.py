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


class QueryConnector(Protocol):
    def scan(self, request: Scan) -> list[dict]: ...

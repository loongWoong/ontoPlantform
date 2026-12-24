"""Read-only executors, independent of the import connector's fetch protocol."""
import json
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from pathlib import Path

from ...errors import ConnectorError, QueryFieldMismatchError, ValidationError
from ...ports.query import Scan

OPS = {"eq": "=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<=", "in": "IN"}


def identifier(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", name):
        raise ValidationError("invalid query identifier")
    return '"' + name + '"'


def statement(table, request):
    args, clauses = [], []
    for field, op, value in request.predicates:
        values = value if op == "in" else [value]
        placeholders = ",".join("?" for _ in values)
        clauses.append(f"{identifier(field)} {OPS[op]} ({placeholders})")
        args.extend(values)
    where = " AND ".join(clauses) or "1"
    order = identifier(request.order_by or request.key)
    direction = "DESC" if request.descending else "ASC"
    if request.aggregates:
        select = [identifier(name) for name in request.group_by]
        for alias, op, field in request.aggregates:
            if op == "count":
                expr = "COUNT(*)" if not field else f"COUNT({identifier(field)})"
            else:
                expr = f"{op.upper()}({identifier(field)})"
            select.append(f"{expr} AS {identifier(alias)}")
        cols = ",".join(select)
        group = (" GROUP BY " + ",".join(map(identifier, request.group_by))
                 if request.group_by else "")
        # For aggregates an explicit sort is optional; group keys make the
        # result deterministic when the caller did not ask for one.
        if request.order_by:
            order_clause = f" ORDER BY {order} {direction}"
        elif request.group_by:
            order_clause = " ORDER BY " + ",".join(
                identifier(name) for name in request.group_by)
        else:
            order_clause = ""
        if request.offset:
            return (f"SELECT {cols} FROM {identifier(table)} WHERE {where}"
                    f"{group}{order_clause} LIMIT ? OFFSET ?",
                    [*args, request.limit, request.offset])
        return (f"SELECT {cols} FROM {identifier(table)} WHERE {where}"
                f"{group}{order_clause} LIMIT ?", [*args, request.limit])
    cols = ",".join(map(identifier, request.columns))
    if request.offset:
        return (f"SELECT {cols} FROM {identifier(table)} WHERE {where} "
                f"ORDER BY {order} {direction} LIMIT ? OFFSET ?",
                [*args, request.limit, request.offset])
    return (f"SELECT {cols} FROM {identifier(table)} WHERE {where} "
            f"ORDER BY {order} {direction} LIMIT ?",
            [*args, request.limit])


class SQLiteReader:
    capabilities = frozenset({"filter", "sort", "pagination", "aggregate"})

    def __init__(self, config, asset):
        self.uri = Path(config["path"]).resolve().as_uri() + "?mode=ro"
        self.table = asset.get("table")
        identifier(self.table)

    def scan(self, request: Scan):
        deadline = time.monotonic() + request.timeout
        db = sqlite3.connect(self.uri, uri=True, timeout=request.timeout)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.set_progress_handler(lambda: time.monotonic() >= deadline, 500)
            # SQLite can interpret an unknown quoted column as a string literal.
            columns = {r[1] for r in db.execute("SELECT * FROM pragma_table_info(?)", (self.table,))}
            if not set(request.columns) <= columns:
                missing = sorted(set(request.columns) - columns)
                raise QueryFieldMismatchError(
                    "source column drift: missing " + ", ".join(missing))
            return [dict(r) for r in db.execute(*statement(self.table, request))]
        finally:
            db.close()


class StaticReader:
    capabilities = frozenset({"filter", "sort", "pagination", "aggregate"})

    def __init__(self, config, asset):
        self.rows = asset["rows"]

    def scan(self, request):
        if len(self.rows) > 10000:
            raise ValidationError("static fixture too large")
        db = sqlite3.connect(":memory:")
        try:
            cols = ",".join(map(identifier, request.columns))
            db.execute(f"CREATE TABLE fixture ({cols})")
            marks = ",".join("?" for _ in request.columns)
            db.executemany(f"INSERT INTO fixture VALUES ({marks})",
                           (tuple(row[c] for c in request.columns) for row in self.rows))
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(*statement("fixture", request))]
        finally:
            db.close()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ConnectorError("query redirect refused")


class RestReader:
    """Explicit contract: GET with JSON scan and bounded, ordered rows."""
    capabilities = frozenset({"filter"})

    def __init__(self, config, asset):
        self.url = config["base_url"].rstrip("/") + "/" + asset["path"].lstrip("/")
        self.headers = config.get("headers", {})
        parts = urllib.parse.urlsplit(self.url)
        if (parts.scheme not in ("http", "https") or not parts.hostname or
                parts.query or parts.fragment or asset.get("protocol") != "scan-v1"):
            raise ValidationError("expected a scan-v1 HTTP endpoint")

    def scan(self, request):
        spec = dict(columns=request.columns, predicates=request.predicates,
                    order_by=request.key, limit=request.limit)
        url = self.url + "?" + urllib.parse.urlencode({"scan": json.dumps(spec)})
        req = urllib.request.Request(url, headers=self.headers)
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=request.timeout) as response:
            raw = response.read(4_194_305)
        if len(raw) > 4_194_304:
            raise ConnectorError("query response too large")
        result = json.loads(raw)
        rows = result["rows"]
        if (result.get("complete") is not True or not isinstance(rows, list)
                or len(rows) > request.limit or any(not isinstance(r, dict) for r in rows)):
            raise ConnectorError("incomplete scan response")
        # Enforce the same predicates locally for untrusted API results.
        checked = StaticReader({}, {"rows": rows}).scan(request)
        if len(checked) != len(rows):
            raise ConnectorError("source ignored required predicates")
        return checked


READERS = {"sqlite": SQLiteReader, "static": StaticReader, "rest": RestReader}


def reader_for(source, asset):
    from .registry import REMOTE_KINDS
    if source["kind"] in REMOTE_KINDS:
        from .remote import RemoteReader
        return RemoteReader(source, source["assets"][asset]["config"])
    if source["kind"] not in READERS:
        raise ValidationError("source does not support bounded scans")
    return READERS[source["kind"]](source["config"], source["assets"][asset]["config"])

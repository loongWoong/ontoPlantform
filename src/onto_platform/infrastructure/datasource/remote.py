"""Optional external readers. The server owns endpoints and credentials.

A source contains only a profile name. The profile is pinned to its workspace
before any network operation, including a connection test.
"""
from contextlib import closing
from datetime import date
import json
import os
import re
import urllib.request

from ...errors import ConnectorError, QuerySourceTimeoutError, ValidationError


def profile(kind, config, wid):
    try:
        p = json.loads(os.environ.get("ONTO_QUERY_PROFILES", "{}"))[config["profile"]]
        if not wid or p["workspace_id"] != wid or p["kind"] != kind:
            raise KeyError
        return p["connection"]
    except (KeyError, ValueError, TypeError):
        raise ValidationError("missing or unauthorized external profile") from None


def connect(kind, settings, timeout):
    try:
        if kind == "mysql":
            import pymysql
            return pymysql.connect(**settings, read_timeout=timeout,
                                   connect_timeout=max(1, int(timeout)))
        from trino.dbapi import connect as trino_connect
        return trino_connect(**settings, request_timeout=timeout, max_attempts=1)
    except ImportError:
        raise ConnectorError("install onto-platform[external] for this driver") from None
    except Exception as exc:
        message = str(exc).lower()
        if (isinstance(exc, TimeoutError) or "timed out" in message
                or "timeout" in message):
            raise QuerySourceTimeoutError("external database connection timed out") from None
        raise ConnectorError("external database connection failed") from None


def search(settings, index, body, timeout):
    from .query import NoRedirect
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", index):
        raise ValidationError("invalid search index")
    url = settings["base_url"].rstrip("/") + "/" + index + "/_search"
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          **settings.get("headers", {})})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as response:
        raw = response.read(4_194_305)
    if len(raw) > 4_194_304:
        raise ConnectorError("search response too large")
    payload = json.loads(raw)
    if payload.get("timed_out"):
        raise QuerySourceTimeoutError("search timed out")
    if payload["_shards"]["failed"]:
        raise ConnectorError("incomplete search result")
    return [hit["_source"] for hit in payload["hits"]["hits"]]


class ProfileConnector:
    def __init__(self, kind, config, workspace_id):
        self.kind = kind
        self.settings = profile(kind, config, workspace_id)

    def test(self):
        try:
            if self.kind == "elasticsearch":
                search(self.settings, self.settings["test_index"], {"size": 0}, 5)
            else:
                with closing(connect(self.kind, self.settings, 5)) as db, closing(db.cursor()) as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
            return True
        except Exception:
            raise ConnectorError("profile connection test failed") from None

    def fetch(self, asset):
        raise ValidationError("query-only source; use a bounded read plan")


class RemoteReader:
    def __init__(self, source, asset):
        self.kind = source["kind"]
        self.settings = profile(self.kind, source["config"], source["workspace_id"])
        self.table = asset["table"]
        self.capabilities = (
            frozenset({"filter", "sort", "pagination"})
            if self.kind == "elasticsearch"
            else frozenset({"filter", "sort", "pagination", "aggregate"}))

    def scan(self, request):
        from .query import identifier, statement
        if self.kind == "elasticsearch":
            if request.aggregates:
                raise ValidationError(
                    "elasticsearch connector does not support aggregate "
                    "pushdown; use a SQL connector or aggregate on the platform")
            filters = []
            for field, op, value in request.predicates:
                if op in ("eq", "in"):
                    filters.append({"term" if op == "eq" else "terms": {field: value}})
                else:
                    filters.append({"range": {field: {op: value}}})
            body = {"query": {"bool": {"filter": filters}}, "_source": request.columns,
                    "sort": [{request.order_by or request.key:
                              "desc" if request.descending else "asc"}],
                    "size": request.limit, "from": request.offset,
                    "track_total_hits": False}
            return search(self.settings, self.table, body, request.timeout)
        parts = self.table.split(".")
        if len(parts) > (3 if self.kind == "trino" else 2):
            raise ValidationError("invalid qualified table")
        sql, args = statement(parts[-1], request)
        qualified = ".".join(map(identifier, parts))
        sql = sql.replace("FROM " + identifier(parts[-1]), "FROM " + qualified, 1)
        if self.kind == "mysql":
            sql = sql.replace('"', chr(96)).replace("?", "%s")
        with closing(connect(self.kind, self.settings, request.timeout)) as db, closing(db.cursor()) as cur:
            cur.execute(sql, args)
            return [dict(zip(request.columns, (v.isoformat() if isinstance(v, date) else v
                                                for v in row), strict=True))
                    for row in cur.fetchall()]

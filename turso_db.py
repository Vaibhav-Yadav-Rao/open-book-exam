"""Lightweight zero-dependency Turso (libSQL Hrana v2 HTTPS) driver compatible with sqlite3."""

import base64
import http.client
import json
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request

_ORIG_URLOPEN = urllib.request.urlopen
_CONN_POOL_LOCK = threading.Lock()
_CONN_POOL: dict[str, list[http.client.HTTPConnection]] = {}


def _borrow_http_conn(host_key: str, scheme: str, netloc: str, timeout: float) -> http.client.HTTPConnection:
    with _CONN_POOL_LOCK:
        bucket = _CONN_POOL.get(host_key)
        if bucket:
            conn = bucket.pop()
            conn.timeout = timeout
            return conn
    if scheme == "http":
        return http.client.HTTPConnection(netloc, timeout=timeout)
    return http.client.HTTPSConnection(netloc, timeout=timeout)


def _return_http_conn(host_key: str, conn: http.client.HTTPConnection | None) -> None:
    if conn is None:
        return
    with _CONN_POOL_LOCK:
        bucket = _CONN_POOL.setdefault(host_key, [])
        if len(bucket) < 8:
            bucket.append(conn)
            return
    try:
        conn.close()
    except Exception:
        pass


def normalize_turso_http_url(raw_url: str) -> str:
    url = (raw_url or "").strip().rstrip("/")
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://") :]
    return url


def _encode_arg(val) -> dict:
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        return {"type": "float", "value": val}
    if isinstance(val, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(bytes(val)).decode("ascii")}
    return {"type": "text", "value": str(val)}


def _decode_cell(cell: dict):
    ctype = cell.get("type")
    if ctype == "null" or "value" not in cell and ctype != "blob":
        return None
    if ctype == "integer":
        return int(cell["value"])
    if ctype == "float":
        return float(cell["value"])
    if ctype == "text":
        return str(cell["value"])
    if ctype == "blob":
        return base64.b64decode(cell.get("base64") or "")
    return cell.get("value")


class TursoRow:
    """Drop-in sqlite3.Row replacement supporting index lookup, key lookup, keys(), and dict(row)."""

    def __init__(self, columns: list[str], values: list):
        self._columns = columns
        self._values = values
        self._index_by_name = {col: idx for idx, col in enumerate(columns)}

    def keys(self) -> list[str]:
        return list(self._columns)

    def __len__(self) -> int:
        return len(self._values)

    def __iter__(self):
        return iter(self._values)

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._values[key]
        if key in self._index_by_name:
            return self._values[self._index_by_name[key]]
        raise KeyError(key)


class TursoCursor:
    """sqlite3.Cursor-compatible wrapper around Hrana v2 execute results."""

    def __init__(self, columns: list[str], rows: list[TursoRow], rowcount: int = 0, lastrowid: int | None = None):
        self._columns = columns
        self._rows = rows
        self._pos = 0
        self.rowcount = rowcount
        self.lastrowid = lastrowid

    def fetchone(self) -> TursoRow | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[TursoRow]:
        rest = self._rows[self._pos :]
        self._pos = len(self._rows)
        return rest

    def fetchmany(self, size: int = 1) -> list[TursoRow]:
        end = min(len(self._rows), self._pos + max(0, size))
        chunk = self._rows[self._pos : end]
        self._pos = end
        return chunk


class TursoConnection:
    """Stateful-baton HTTPS client for Turso / libSQL speaking sqlite3.Connection's core API."""

    def __init__(self, url: str, auth_token: str = "", timeout: float = 12.0):
        self.base_url = normalize_turso_http_url(url)
        self.pipeline_url = f"{self.base_url}/v2/pipeline"
        self.auth_token = (auth_token or "").strip()
        self.timeout = timeout
        self.baton: str | None = None
        self._last_insert_rowid: int = 0
        self.row_factory = None
        self._closed = False
        self._http_conn: http.client.HTTPConnection | None = None
        self._http_host: str = ""
        self._pending_pragmas: list[str] = []

    def _reset_http_conn(self) -> None:
        if self._http_conn is not None:
            try:
                self._http_conn.close()
            except Exception:
                pass
            self._http_conn = None
            self._http_host = ""

    def _post_json_keepalive(self, target_url: str, raw_body: bytes, headers: dict) -> tuple[int, str]:
        parsed = urllib.parse.urlparse(target_url)
        host_key = f"{parsed.scheme}://{parsed.netloc}"
        path = parsed.path or "/v2/pipeline"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        for attempt in range(2):
            try:
                if self._http_conn is None or self._http_host != host_key:
                    self._reset_http_conn()
                    self._http_conn = _borrow_http_conn(host_key, parsed.scheme, parsed.netloc, self.timeout)
                    self._http_host = host_key
                self._http_conn.request("POST", path, body=raw_body, headers=headers)
                resp = self._http_conn.getresponse()
                resp_text = resp.read().decode("utf-8", errors="replace")
                return resp.status, resp_text
            except (http.client.HTTPException, OSError):
                self._reset_http_conn()
                if attempt == 1:
                    raise
        raise sqlite3.OperationalError("Turso HTTP request failed")

    def _send_pipeline(self, requests_list: list[dict]) -> dict:
        pragma_count = 0
        if self._pending_pragmas and requests_list and requests_list[0].get("type") != "close":
            pragma_reqs = [{"type": "execute", "stmt": {"sql": p, "args": []}} for p in self._pending_pragmas]
            pragma_count = len(pragma_reqs)
            requests_list = pragma_reqs + requests_list
            self._pending_pragmas = []

        payload = {"requests": requests_list}
        if self.baton:
            payload["baton"] = self.baton
        raw_body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        target_url = self.pipeline_url

        if urllib.request.urlopen is not _ORIG_URLOPEN:
            req = urllib.request.Request(target_url, data=raw_body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                if self.baton and exc.code in (400, 404, 409):
                    self.baton = None
                    payload.pop("baton", None)
                    retry_req = urllib.request.Request(
                        f"{self.base_url}/v2/pipeline",
                        data=json.dumps(payload).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(retry_req, timeout=self.timeout) as retry_resp:
                        data = json.loads(retry_resp.read().decode("utf-8"))
                else:
                    raise sqlite3.OperationalError(f"Turso HTTP {exc.code}: {err_body}") from exc
            except Exception as exc:
                raise sqlite3.OperationalError(f"Turso connection error: {exc}") from exc
        else:
            try:
                status, resp_text = self._post_json_keepalive(target_url, raw_body, headers)
                if status in (400, 404, 409) and self.baton:
                    self.baton = None
                    payload.pop("baton", None)
                    status, resp_text = self._post_json_keepalive(
                        f"{self.base_url}/v2/pipeline",
                        json.dumps(payload).encode("utf-8"),
                        headers,
                    )
                if status >= 400:
                    raise sqlite3.OperationalError(f"Turso HTTP {status}: {resp_text}")
                data = json.loads(resp_text)
            except sqlite3.OperationalError:
                raise
            except Exception as exc:
                raise sqlite3.OperationalError(f"Turso connection error: {exc}") from exc

        if data.get("baton"):
            self.baton = data["baton"]
        if data.get("base_url"):
            self.base_url = str(data["base_url"]).rstrip("/")
            self.pipeline_url = f"{self.base_url}/v2/pipeline"
        if pragma_count > 0 and isinstance(data.get("results"), list):
            data["results"] = data["results"][pragma_count:]
        return data

    def _parse_stmt_result(self, entry: dict) -> TursoCursor:
        if entry.get("type") == "error":
            err = entry.get("error") or {}
            msg = str(err.get("message") or err or "Turso SQL error")
            low = msg.lower()
            if "constraint" in low or "unique" in low:
                raise sqlite3.IntegrityError(msg)
            raise sqlite3.OperationalError(msg)

        result = ((entry.get("response") or {}).get("result")) or {}
        cols = [str(c.get("name") or "") for c in (result.get("cols") or [])]
        raw_rows = result.get("rows") or []
        rows = [TursoRow(cols, [_decode_cell(cell) for cell in r]) for r in raw_rows]
        last_id_raw = result.get("last_insert_rowid")
        last_id = None
        if last_id_raw is not None:
            try:
                last_id = int(last_id_raw)
                if last_id > 0:
                    self._last_insert_rowid = last_id
            except (TypeError, ValueError):
                last_id = None
        affected = int(result.get("affected_row_count") or 0)
        return TursoCursor(cols, rows, rowcount=affected, lastrowid=last_id)

    def execute(self, sql: str, params=()) -> TursoCursor:
        clean_sql = (sql or "").strip()
        # Fast-path local-only SQLite file PRAGMAs that aren't needed over remote HTTPS
        upper_sql = clean_sql.upper()
        if upper_sql.startswith("PRAGMA JOURNAL_MODE") or upper_sql.startswith("PRAGMA SYNCHRONOUS") or upper_sql.startswith("PRAGMA BUSY_TIMEOUT"):
            return TursoCursor([], [])
        if upper_sql.rstrip(";") == "PRAGMA FOREIGN_KEYS = ON":
            self._pending_pragmas.append("PRAGMA foreign_keys = ON;")
            return TursoCursor([], [])
        if upper_sql.rstrip(";") == "SELECT LAST_INSERT_ROWID()" and self._last_insert_rowid > 0:
            return TursoCursor(["last_insert_rowid()"], [TursoRow(["last_insert_rowid()"], [self._last_insert_rowid])])

        args = [_encode_arg(v) for v in (params or ())]
        resp = self._send_pipeline([{"type": "execute", "stmt": {"sql": clean_sql, "args": args}}])
        results = resp.get("results") or []
        if not results:
            return TursoCursor([], [])
        return self._parse_stmt_result(results[0])

    def executemany(self, sql: str, seq_of_params) -> TursoCursor:
        reqs = [
            {"type": "execute", "stmt": {"sql": sql.strip(), "args": [_encode_arg(v) for v in params]}}
            for params in seq_of_params
        ]
        if not reqs:
            return TursoCursor([], [])
        last_cur = TursoCursor([], [])
        for start in range(0, len(reqs), 100):
            resp = self._send_pipeline(reqs[start : start + 100])
            for entry in resp.get("results") or []:
                last_cur = self._parse_stmt_result(entry)
        return last_cur

    def executescript(self, script: str) -> None:
        stmts = []
        for raw_stmt in (script or "").split(";"):
            lines = [ln for ln in raw_stmt.splitlines() if not ln.strip().startswith("--")]
            stmt = "\n".join(lines).strip()
            if stmt:
                stmts.append({"type": "execute", "stmt": {"sql": stmt, "args": []}})
        if not stmts:
            return
        resp = self._send_pipeline(stmts)
        for entry in resp.get("results") or []:
            self._parse_stmt_result(entry)

    def commit(self) -> None:
        # Each auto-commit statement or pipeline already persists immediately on Turso HTTP
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._pending_pragmas = []
        if self.baton:
            try:
                self._send_pipeline([{"type": "close"}])
            except Exception:
                pass
            self.baton = None
        if self._http_conn is not None and self._http_host:
            _return_http_conn(self._http_host, self._http_conn)
            self._http_conn = None
            self._http_host = ""
        else:
            self._reset_http_conn()

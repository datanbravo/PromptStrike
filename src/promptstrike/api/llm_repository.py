import csv
import io
import json
import socket
import urllib.error
import urllib.parse
import urllib.request

from psycopg.rows import dict_row

from .db import get_connection


REQUIRED_CSV_COLUMNS = {"name", "provider", "model", "connection_url"}
MAX_CSV_BYTES = 1024 * 1024


def _validated_url(value: str) -> str:
    url = (value or "").strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Connection URL must be an absolute HTTP or HTTPS URL")
    if parsed.username or parsed.password or parsed.fragment or parsed.query:
        raise ValueError("Connection URL cannot contain credentials, a query, or a fragment")
    try:
        parsed.port
    except ValueError as error:
        raise ValueError("Connection URL has an invalid port") from error
    if len(url) > 2048:
        raise ValueError("Connection URL is too long")
    return url.rstrip("/")


def parse_csv(text: str) -> list[dict]:
    try:
        reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff'), newline=""), strict=True)
        names = [header.strip() for header in (reader.fieldnames or [])]
        headers = set(names)
        if len(names) != len(headers):
            raise ValueError("CSV contains duplicate column names")
        if headers - REQUIRED_CSV_COLUMNS:
            raise ValueError("CSV supports only name, provider, model, connection_url; enter API keys in the connection form")
        missing = REQUIRED_CSV_COLUMNS - headers
        if missing:
            raise ValueError("CSV requires columns: name, provider, model, connection_url")

        rows = []
        seen = set()
        for row_number, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"CSV row {row_number} has the wrong number of fields")
            normalized = {(key or "").strip(): (value or "").strip() for key, value in row.items()}
            item = {key: normalized.get(key, "") for key in REQUIRED_CSV_COLUMNS}
            if not all(item.values()):
                raise ValueError(f"CSV row {row_number} has an empty required field")
            item["connection_url"] = _validated_url(item["connection_url"])
            identity = (item['provider'].lower(), item['model'], item['connection_url'])
            if identity in seen:
                raise ValueError(f"CSV row {row_number} duplicates a model endpoint")
            seen.add(identity)
            for key in ("name", "provider", "model"):
                if len(item[key]) > 512:
                    raise ValueError(f"CSV row {row_number} has an oversized {key} field")
            rows.append(item)
            if len(rows) > 100:
                raise ValueError("CSV is limited to 100 LLM entries")
        if not rows:
            raise ValueError("CSV must contain at least one LLM row")
        return rows
    except csv.Error as error:
        raise ValueError("CSV format is invalid") from error


def add_llms(project_id: int, rows: list[dict]) -> list[str] | None:
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT 1 FROM projects WHERE project_id = %s", (project_id,))
            if cur.fetchone() is None:
                return None
            ids = []
            for item in rows:
                cur.execute(
                    """INSERT INTO llm_connections (name, provider, model, connection_url)
                       VALUES (%s, %s, %s, %s) RETURNING llm_id""",
                    (item["name"], item["provider"], item["model"], item["connection_url"]),
                )
                llm_id = cur.fetchone()["llm_id"]
                cur.execute(
                    "INSERT INTO project_llms (project_id, llm_id) VALUES (%s, %s)",
                    (project_id, llm_id),
                )
                ids.append(str(llm_id))
            return ids


def list_llms(project_id: int) -> list[dict]:
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT l.llm_id, l.name, l.provider, l.model, l.connection_url,
                          l.connection_status, l.last_checked_at
                   FROM project_llms pl JOIN llm_connections l USING (llm_id)
                   WHERE pl.project_id = %s ORDER BY pl.added_at, l.name""",
                (project_id,),
            )
            return cur.fetchall()


def update_llm(project_id: int, llm_id, item: dict) -> dict | None:
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT l.* FROM llm_connections l
                   JOIN project_llms pl USING (llm_id)
                   WHERE pl.project_id = %s AND l.llm_id = %s FOR UPDATE OF l""",
                (project_id, llm_id),
            )
            existing = cur.fetchone()
            if existing is None:
                return None
            changed = any(existing[key] != item[key] for key in item)
            if changed:
                cur.execute("SELECT COUNT(*) AS total FROM project_llms WHERE llm_id = %s", (llm_id,))
                if cur.fetchone()['total'] > 1:
                    raise ValueError("Shared LLM connections cannot be edited here")
            connection_changed = any(existing[key] != item[key] for key in ('provider', 'model', 'connection_url'))
            cur.execute(
                """UPDATE llm_connections SET name = %s, provider = %s, model = %s,
                   connection_url = %s,
                   connection_status = CASE WHEN %s THEN 'unknown' ELSE connection_status END,
                   last_checked_at = CASE WHEN %s THEN NULL ELSE last_checked_at END
                   WHERE llm_id = %s
                   RETURNING llm_id, name, provider, model, connection_url, connection_status, last_checked_at""",
                (item['name'], item['provider'], item['model'], item['connection_url'],
                 connection_changed, connection_changed, llm_id),
            )
            return cur.fetchone()


def delete_llm(project_id: int, llm_id) -> bool:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM project_llms WHERE project_id = %s AND llm_id = %s RETURNING llm_id",
                (project_id, llm_id),
            )
            return cur.fetchone() is not None


def _probe_url(llm: dict) -> str:
    base_url = llm["connection_url"]
    parsed = urllib.parse.urlsplit(base_url)
    path = parsed.path.rstrip("/")
    provider = llm.get("provider", "").strip().lower()
    if path.endswith("/chat/completions") or path.endswith("/messages"):
        path = path.rsplit("/", 1)[0]
    if path.endswith("/models") or path.endswith("/tags"):
        endpoint = path
    elif path.endswith("/api") or provider == "ollama":
        endpoint = path + "/tags" if path.endswith("/api") else path + "/api/tags"
    elif path.endswith("/v1"):
        endpoint = path + "/models"
    else:
        endpoint = path + "/v1/models"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, endpoint, "", ""))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _probe_connection(llm: dict, api_key: str | None) -> tuple[bool, str]:
    try:
        url = _validated_url(llm["connection_url"])
    except ValueError:
        return False, "Invalid connection URL."
    parsed = urllib.parse.urlsplit(url)
    if api_key and api_key.strip() and parsed.scheme != 'https' and parsed.hostname not in {'localhost', '127.0.0.1', '::1'}:
        return False, "API keys require HTTPS except on localhost."
    if api_key and any(ord(char) < 32 or ord(char) > 126 for char in api_key):
        return False, "API key contains invalid characters."
    probe_url = _probe_url(llm)
    headers = {"Accept": "application/json", "User-Agent": "PromptStrike/1.0"}
    if api_key and api_key.strip():
        if llm.get("provider", "").strip().lower() == "anthropic":
            headers["x-api-key"] = api_key.strip()
            headers["anthropic-version"] = "2023-06-01"
        else:
            headers["Authorization"] = f"Bearer {api_key.strip()}"
    request = urllib.request.Request(probe_url, headers=headers, method="GET")
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=8) as response:
            raw = response.read(MAX_CSV_BYTES + 1)
            if len(raw) > MAX_CSV_BYTES:
                return False, "The endpoint response is too large."
            body = json.loads(raw.decode("utf-8"))
        if not isinstance(body, dict):
            return False, "The endpoint returned an invalid response."
        models = body.get("data", body.get("models", []))
        if isinstance(models, list) and models:
            ids = [item.get("id", item.get("name", item.get("model", "")))
                   for item in models if isinstance(item, dict)]
            target = llm["model"]
            ollama = llm.get('provider', '').lower() == 'ollama' or probe_url.endswith('/api/tags')
            if not any(model_id == target or (ollama and ':' not in target and model_id == target + ':latest')
                               for model_id in ids if isinstance(model_id, str)):
                return False, "The endpoint responded, but the configured model was not listed."
        else:
            return False, "The endpoint did not list the configured model."
        return True, "Connection verified."
    except urllib.error.HTTPError as error:
        if error.code == 401:
            return False, "Authentication failed. Check the API key."
        if error.code == 403:
            return False, "Access denied (HTTP 403). Check provider permissions or network restrictions; this does not necessarily mean the API key is invalid."
        return False, f"Endpoint returned HTTP {error.code}."
    except (urllib.error.URLError, TimeoutError, socket.timeout):
        return False, "Could not reach the endpoint. Check the URL and service availability."
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False, "The endpoint did not return valid JSON."
    except (ValueError, OSError):
        return False, "Could not validate or reach the endpoint."


def test_llm(project_id: int, llm_id, api_key: str | None) -> dict | None:
    with get_connection() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT l.llm_id, l.name, l.provider, l.model, l.connection_url
                   FROM project_llms pl JOIN llm_connections l USING (llm_id)
                   WHERE pl.project_id = %s AND l.llm_id = %s""",
                (project_id, llm_id),
            )
            llm = cur.fetchone()
            if llm is None:
                return None
            connected, message = _probe_connection(llm, api_key)
            cur.execute(
                """UPDATE llm_connections SET connection_status = %s, last_checked_at = now()
                   WHERE llm_id = %s""",
                ("connected" if connected else "error", llm_id),
            )
            return {"status": "connected" if connected else "error", "message": message}

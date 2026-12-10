"""Small Supabase REST/Storage client.

The bot authenticates with the service role key, so the database rules in
``schema.sql`` stay strict: the public API can read approved profiles, and only
the bot (server side) can write.
"""

from __future__ import annotations

import time
from typing import Any, Iterable, Mapping, Sequence

import requests

RETRIES = 3
TIMEOUT = 20


class SupabaseError(RuntimeError):
    """A Supabase request failed."""

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


class Supabase:
    def __init__(self, url: str, key: str, *, session: requests.Session | None = None):
        self.url = url.rstrip("/")
        self.key = key
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "apikey": key,
                "Authorization": f"Bearer {key}",
                "Accept": "application/json",
            }
        )

    # ---------------------------------------------------------------- transport
    def _request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        kwargs.setdefault("timeout", TIMEOUT)
        last: Exception | None = None
        for attempt in range(RETRIES):
            try:
                response = self.session.request(method, url, **kwargs)
            except requests.RequestException as exc:
                last = exc
            else:
                if response.status_code < 500:
                    return response
                last = SupabaseError(
                    _describe(response), status=response.status_code
                )
            if attempt + 1 < RETRIES:
                time.sleep(0.4 * (attempt + 1))
        raise SupabaseError(f"Supabase request failed: {last}")

    def _json(self, method: str, url: str, **kwargs: Any) -> Any:
        response = self._request(method, url, **kwargs)
        if response.status_code >= 400:
            raise SupabaseError(
                _describe(response),
                status=response.status_code,
                code=_error_code(response),
            )
        if not response.content:
            return None
        if "application/json" in response.headers.get("content-type", ""):
            return response.json()
        return response.text

    # -------------------------------------------------------------------- table
    def select(
        self,
        table: str,
        *,
        columns: str = "*",
        filters: Mapping[str, str] | None = None,
        order: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        single: bool = False,
    ) -> Any:
        params: dict[str, str] = {"select": columns}
        params.update(filters or {})
        if order:
            params["order"] = order
        if limit is not None:
            params["limit"] = str(limit)
        if offset is not None:
            params["offset"] = str(offset)
        headers = {"Accept": "application/vnd.pgrst.object+json"} if single else {}
        rows = self._json(
            "GET", f"{self.url}/rest/v1/{table}", params=params, headers=headers
        )
        if single and isinstance(rows, dict):
            return rows
        return rows or []

    def select_page(
        self,
        table: str,
        *,
        columns: str = "*",
        filters: Mapping[str, str] | None = None,
        order: str | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        """Select one page of rows and the total row count in the same request."""
        params: dict[str, str] = {"select": columns}
        params.update(filters or {})
        if order:
            params["order"] = order
        headers = {
            "Prefer": "count=exact",
            "Range-Unit": "items",
            "Range": f"{offset}-{offset + max(limit, 1) - 1}",
        }
        response = self._request(
            "GET", f"{self.url}/rest/v1/{table}", params=params, headers=headers
        )
        if response.status_code >= 400:
            raise SupabaseError(
                _describe(response), status=response.status_code, code=_error_code(response)
            )
        rows = response.json() if response.content else []
        total = len(rows)
        content_range = response.headers.get("content-range", "")
        if "/" in content_range:
            tail = content_range.rsplit("/", 1)[1].strip()
            if tail.isdigit():
                total = int(tail)
        return rows or [], total

    def insert(self, table: str, row: Mapping[str, Any]) -> dict:
        rows = self._json(
            "POST",
            f"{self.url}/rest/v1/{table}",
            json=dict(row),
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise SupabaseError(f"Insert into {table} returned no row.")
        return rows[0]

    def update(self, table: str, row: Mapping[str, Any], filters: Mapping[str, str]) -> list[dict]:
        rows = self._json(
            "PATCH",
            f"{self.url}/rest/v1/{table}",
            params=dict(filters),
            json=dict(row),
            headers={"Prefer": "return=representation"},
        )
        return rows or []

    def delete(self, table: str, filters: Mapping[str, str]) -> list[dict]:
        rows = self._json(
            "DELETE",
            f"{self.url}/rest/v1/{table}",
            params=dict(filters),
            headers={"Prefer": "return=representation"},
        )
        return rows or []

    def rpc(self, function: str, payload: Mapping[str, Any] | None = None) -> Any:
        return self._json(
            "POST", f"{self.url}/rest/v1/rpc/{function}", json=dict(payload or {})
        )

    # ------------------------------------------------------------------ storage
    def upload(self, bucket: str, path: str, data: bytes, *, content_type: str = "application/json") -> None:
        response = self._request(
            "POST",
            f"{self.url}/storage/v1/object/{bucket}/{path}",
            data=data,
            headers={
                "Content-Type": content_type,
                "x-upsert": "true",
                "Cache-Control": "3600",
            },
        )
        if response.status_code >= 400:
            raise SupabaseError(
                f"Storage upload failed: {_describe(response)}", status=response.status_code
            )

    def download(self, bucket: str, path: str) -> bytes:
        response = self._request("GET", f"{self.url}/storage/v1/object/{bucket}/{path}")
        if response.status_code >= 400:
            raise SupabaseError(
                f"Storage download failed: {_describe(response)}", status=response.status_code
            )
        return response.content

    def signed_url(self, bucket: str, path: str, *, expires_in: int = 900) -> str:
        payload = self._json(
            "POST",
            f"{self.url}/storage/v1/object/sign/{bucket}/{path}",
            json={"expiresIn": expires_in},
        )
        signed = (payload or {}).get("signedURL") or (payload or {}).get("signedUrl")
        if not signed:
            raise SupabaseError("Supabase did not return a signed URL.")
        if signed.startswith("/"):
            return f"{self.url}/storage/v1{signed}"
        return signed

    def remove(self, bucket: str, paths: Sequence[str]) -> None:
        if not paths:
            return
        response = self._request(
            "DELETE", f"{self.url}/storage/v1/object/{bucket}", json={"prefixes": list(paths)}
        )
        if response.status_code >= 400 and response.status_code != 404:
            raise SupabaseError(
                f"Storage delete failed: {_describe(response)}", status=response.status_code
            )


def _describe(response: requests.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        message = payload.get("message") or payload.get("error") or payload.get("hint")
        if message:
            return f"{response.status_code}: {message}"
    text = (response.text or "").strip()
    return f"{response.status_code}: {text[:200]}" if text else f"HTTP {response.status_code}"


def _error_code(response: requests.Response) -> str | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    if isinstance(payload, dict):
        value = payload.get("code")
        return str(value) if value else None
    return None


def is_unique_violation(error: Exception) -> bool:
    """True when Postgres rejected a duplicate key (SQLSTATE 23505)."""
    return isinstance(error, SupabaseError) and (
        error.code == "23505" or "duplicate key" in str(error).lower()
    )


def chunked(items: Iterable[Any], size: int) -> list[list[Any]]:
    out: list[list[Any]] = []
    batch: list[Any] = []
    for item in items:
        batch.append(item)
        if len(batch) == size:
            out.append(batch)
            batch = []
    if batch:
        out.append(batch)
    return out

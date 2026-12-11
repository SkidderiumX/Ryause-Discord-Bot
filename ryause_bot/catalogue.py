"""Read the two static catalogues (official + community) from GitHub.

Both repositories publish the same shape:

``index.json``
    ``{"schema": 1, "name": ..., "profiles": [{file, title, author, description, mc, sha1}]}``

``profiles/<file>.json``
    The profile itself, hashed by ``sha1``.

Downloads go to ``raw.githubusercontent.com`` first and fall back to the jsDelivr
CDN, because the two caches refresh at different times after a push.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import requests

TIMEOUT = 20
MAX_INDEX_BYTES = 1024 * 1024
MAX_PROFILE_BYTES = 256 * 1024

#: Typing one of these as ``query`` means "do not filter".
ALL_ALIASES = {"all", "everything", "any", "*"}


def normalise_query(value: str | None) -> str | None:
    """Return ``None`` for an empty query or one of the ``all`` aliases."""
    if value is None:
        return None
    text = value.strip()
    if not text or text.lower() in ALL_ALIASES:
        return None
    return text


class CatalogueError(RuntimeError):
    pass


@dataclass(frozen=True)
class RemoteProfile:
    file: str
    title: str
    author: str
    description: str
    mc: str
    sha1: str

    @property
    def display(self) -> str:
        return self.title or self.file


@dataclass
class CatalogueIndex:
    name: str
    client: str
    mc: str
    updated: str
    profiles: list[RemoteProfile] = field(default_factory=list)
    fetched_at: float = 0.0
    stale: bool = False


def _parse(text: str) -> CatalogueIndex:
    document = json.loads(text)
    if not isinstance(document, dict):
        raise CatalogueError("index.json is not a JSON object.")
    entries: list[RemoteProfile] = []
    for raw in document.get("profiles") or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("file") or "").strip()
        if not name:
            continue
        entries.append(
            RemoteProfile(
                file=name,
                title=str(raw.get("title") or name),
                author=str(raw.get("author") or "unknown"),
                description=str(raw.get("description") or ""),
                mc=str(raw.get("mc") or document.get("mc") or "1.8.9"),
                sha1=str(raw.get("sha1") or "").lower(),
            )
        )
    return CatalogueIndex(
        name=str(document.get("name") or "Profile catalogue"),
        client=str(document.get("client") or ""),
        mc=str(document.get("mc") or ""),
        updated=str(document.get("updated") or ""),
        profiles=entries,
    )


class Catalogue:
    """A cached view of one GitHub profile repository."""

    def __init__(self, repo: str, *, branch: str = "main", ttl: int = 300, cache_dir: Path | None = None):
        self.repo = repo
        self.branch = branch
        self.ttl = ttl
        self.cache_dir = cache_dir
        self._index: CatalogueIndex | None = None
        self._lock = asyncio.Lock()

    # --------------------------------------------------------------------- URLs
    @property
    def slug(self) -> str:
        return self.repo.replace("/", "-").lower()

    def raw_url(self, path: str) -> str:
        return f"https://raw.githubusercontent.com/{self.repo}/{self.branch}/{path}"

    def cdn_url(self, path: str) -> str:
        return f"https://cdn.jsdelivr.net/gh/{self.repo}@{self.branch}/{path}"

    def page_url(self, name: str | None = None) -> str:
        return (
            f"https://github.com/{self.repo}/blob/{self.branch}/profiles/{name}.json"
            if name
            else f"https://github.com/{self.repo}"
        )

    # ------------------------------------------------------------------- loading
    def cached(self) -> CatalogueIndex | None:
        return self._index

    async def index(self, *, force: bool = False) -> CatalogueIndex:
        async with self._lock:
            if not force and self._index and time.time() - self._index.fetched_at < self.ttl:
                return self._index
            try:
                text = await asyncio.to_thread(self._fetch_text, "index.json", MAX_INDEX_BYTES)
                parsed = _parse(text)
                parsed.fetched_at = time.time()
                self._index = parsed
                self._write_cache(text)
                return parsed
            except Exception as exc:  # noqa: BLE001 - surface as CatalogueError below
                fallback = self._read_cache()
                if fallback is not None:
                    fallback.stale = True
                    self._index = fallback
                    return fallback
                raise CatalogueError(f"Could not load {self.repo}/index.json: {exc}") from exc

    async def profile_bytes(self, entry: RemoteProfile) -> bytes:
        data = await asyncio.to_thread(
            self._fetch_bytes, f"profiles/{entry.file}.json", MAX_PROFILE_BYTES
        )
        if entry.sha1 and hashlib.sha1(data).hexdigest() != entry.sha1:
            # A CDN may still serve the previous file right after a push.
            data = await asyncio.to_thread(
                self._fetch_bytes, f"profiles/{entry.file}.json", MAX_PROFILE_BYTES, True
            )
            if hashlib.sha1(data).hexdigest() != entry.sha1:
                raise CatalogueError(
                    f"Checksum mismatch for {entry.file}.json; try refreshing the catalogue."
                )
        return data

    def search(self, query: str | None, limit: int | None = None) -> list[RemoteProfile]:
        entries = self._index.profiles if self._index else []
        needle = normalise_query(query)
        if needle is None:
            return entries if limit is None else entries[:limit]
        needle = needle.lower()
        hits = [
            entry
            for entry in entries
            if needle in entry.title.lower()
            or needle in entry.author.lower()
            or needle in entry.description.lower()
            or needle in entry.file.lower()
        ]
        return hits if limit is None else hits[:limit]

    # ------------------------------------------------------------------- network
    def _fetch_text(self, path: str, limit: int) -> str:
        return self._fetch_bytes(path, limit).decode("utf-8-sig", errors="replace")

    def _fetch_bytes(self, path: str, limit: int, cdn_first: bool = False) -> bytes:
        urls = [self.cdn_url(path), self.raw_url(path)]
        if not cdn_first:
            urls.reverse()
        errors: list[str] = []
        for url in urls:
            try:
                response = requests.get(url, timeout=TIMEOUT)
            except requests.RequestException as exc:
                errors.append(f"{url}: {exc}")
                continue
            if response.status_code != 200:
                errors.append(f"{url}: HTTP {response.status_code}")
                continue
            if len(response.content) > limit:
                raise CatalogueError(f"{path} is larger than {limit // 1024} KiB.")
            return response.content
        raise CatalogueError("; ".join(errors))

    # --------------------------------------------------------------------- cache
    def _cache_path(self) -> Path | None:
        if not self.cache_dir:
            return None
        return self.cache_dir / f"{self.slug}.json"

    def _write_cache(self, text: str) -> None:
        path = self._cache_path()
        if not path:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError:
            pass

    def _read_cache(self) -> CatalogueIndex | None:
        path = self._cache_path()
        if not path or not path.is_file():
            return None
        try:
            parsed = _parse(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:  # noqa: BLE001 - a broken cache is simply ignored
            return None
        parsed.stale = True
        return parsed


def filter_entries(entries: Iterable[RemoteProfile], query: str | None) -> list[RemoteProfile]:
    needle = normalise_query(query)
    if needle is None:
        return list(entries)
    needle = needle.lower()
    return [
        entry
        for entry in entries
        if needle in entry.title.lower()
        or needle in entry.author.lower()
        or needle in entry.description.lower()
    ]

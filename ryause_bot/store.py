"""Database access for uploaded configs (``public.user_configs``).

The bot is the only writer. Reads are used for listings, autocomplete and the
staff review queue.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from .profiles import ProfileFile
from .supabase import Supabase, SupabaseError, is_unique_violation

TABLE = "user_configs"
SORTS = {
    "recent": "created_at.desc",
    "popular": "downloads.desc,created_at.desc",
    "name": "title.asc",
}
SORT_LABELS = {"recent": "newest", "popular": "most loaded", "name": "name"}
PER_PAGE = 5


class SlugTaken(RuntimeError):
    def __init__(self, slug: str, owner_id: str | None):
        super().__init__(f"`{slug}` is already used by another upload.")
        self.slug = slug
        self.owner_id = owner_id


@dataclass(frozen=True)
class Page:
    rows: list[dict]
    total: int
    page: int
    pages: int


class ConfigStore:
    def __init__(self, db: Supabase, bucket: str = "user-configs"):
        self.db = db
        self.bucket = bucket

    # -------------------------------------------------------------------- reads
    def page(
        self,
        *,
        sort: str = "recent",
        query: str | None = None,
        author_id: str | None = None,
        status: str | None = "approved",
        page: int = 0,
        per_page: int = PER_PAGE,
    ) -> Page:
        filters: dict[str, str] = {}
        if status:
            filters["status"] = f"eq.{status}"
        if author_id:
            filters["author_id"] = f"eq.{author_id}"
        if query:
            needle = _sanitise(query)
            filters["or"] = (
                f"(title.ilike.*{needle}*,description.ilike.*{needle}*,"
                f"author_name.ilike.*{needle}*,slug.ilike.*{needle}*)"
            )
        page = max(page, 0)
        rows, total = self.db.select_page(
            TABLE,
            filters=filters,
            order=SORTS.get(sort, SORTS["recent"]),
            limit=per_page,
            offset=page * per_page,
        )
        pages = max(1, (total + per_page - 1) // per_page)
        return Page(rows=rows, total=total, page=min(page, pages - 1), pages=pages)

    def get(self, slug: str, *, include_hidden: bool = True) -> dict | None:
        filters = {"slug": f"eq.{slug}"}
        if not include_hidden:
            filters["status"] = "eq.approved"
        rows = self.db.select(TABLE, filters=filters, limit=1)
        return rows[0] if rows else None

    def count(self, status: str | None = None) -> int:
        filters = {"status": f"eq.{status}"} if status else None
        _, total = self.db.select_page(TABLE, columns="id", filters=filters, limit=1, offset=0)
        return total

    def search_slugs(self, query: str, *, limit: int = 25) -> list[dict]:
        needle = _sanitise(query)
        filters = {
            "or": f"(slug.ilike.*{needle}*,title.ilike.*{needle}*)",
            "status": "in.(approved,pending)",
        }
        order = "downloads.desc,title.asc"
        rows, _ = self.db.select_page(
            TABLE, columns="slug,title,status,downloads", filters=filters, order=order, limit=limit
        )
        return rows

    # ------------------------------------------------------------------- writes
    def upload(
        self,
        *,
        slug: str,
        profile: ProfileFile,
        author_id: str,
        author_name: str,
        title: str,
        description: str,
        tags: Iterable[str],
        mc: str,
    ) -> dict:
        storage_path = f"{slug}/{profile.sha1[:16]}.json"
        self.db.upload(self.bucket, storage_path, profile.data)

        row = {
            "slug": slug,
            "title": title[:64],
            "description": description[:400],
            "author_id": author_id,
            "author_name": author_name[:64],
            "mc": mc,
            "tags": list(tags)[:8],
            "sha1": profile.sha1,
            "size_bytes": profile.size,
            "storage_path": storage_path,
            "status": "pending",
            "reviewed_by": None,
            "reviewed_at": None,
            "review_note": None,
            "pr_url": None,
            "updated_at": _now(),
        }
        try:
            return self.db.insert(TABLE, row)
        except SupabaseError as exc:
            if not is_unique_violation(exc):
                self._safe_remove([storage_path])
                raise
        existing = self.get(slug)
        if not existing:
            self._safe_remove([storage_path])
            raise SlugTaken(slug, None)
        if str(existing.get("author_id")) != str(author_id):
            self._safe_remove([storage_path])
            raise SlugTaken(slug, str(existing.get("author_id")))

        old_path = existing.get("storage_path")
        updated = self.db.update(
            TABLE,
            {
                **row,
                "version": int(existing.get("version") or 1) + 1,
                "downloads": int(existing.get("downloads") or 0),
            },
            {"id": f"eq.{existing['id']}"},
        )
        if old_path and old_path != storage_path:
            self._safe_remove([old_path])
        if not updated:
            raise SupabaseError("Could not update the existing config row.")
        return updated[0]

    def bump_downloads(self, config_id: str) -> None:
        try:
            self.db.rpc("increment_config_downloads", {"config_id": config_id})
        except SupabaseError:
            pass

    def set_review(
        self,
        config_id: str,
        status: str,
        *,
        reviewer_id: str,
        note: str | None = None,
        pr_url: str | None = None,
    ) -> dict | None:
        payload: dict[str, Any] = {
            "status": status,
            "reviewed_by": reviewer_id,
            "reviewed_at": _now(),
            "review_note": (note or None),
            "updated_at": _now(),
        }
        if pr_url:
            payload["pr_url"] = pr_url
        rows = self.db.update(TABLE, payload, {"id": f"eq.{config_id}"})
        return rows[0] if rows else None

    def attach_pr(self, config_id: str, pr_url: str) -> None:
        self.db.update(TABLE, {"pr_url": pr_url}, {"id": f"eq.{config_id}"})

    def delete(self, row: dict) -> None:
        self.db.delete(TABLE, {"id": f"eq.{row['id']}"})
        self._safe_remove([row.get("storage_path")] if row.get("storage_path") else [])

    def read_bytes(self, row: dict) -> bytes:
        return self.db.download(self.bucket, row["storage_path"])

    def download_url(self, row: dict, *, expires_in: int = 900) -> str:
        return self.db.signed_url(self.bucket, row["storage_path"], expires_in=expires_in)

    def _safe_remove(self, paths: Iterable[str | None]) -> None:
        clean = [p for p in paths if p]
        if not clean:
            return
        try:
            self.db.remove(self.bucket, clean)
        except SupabaseError:
            pass


def _sanitise(value: str) -> str:
    """Strip characters that would break a PostgREST ``or=(...)`` filter."""
    cleaned = "".join(ch for ch in value if ch.isalnum() or ch in " -_.")
    return cleaned.strip() or "%"


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()

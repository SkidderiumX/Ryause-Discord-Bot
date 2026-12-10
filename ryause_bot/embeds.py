"""Embed builders shared by the slash commands."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

import discord

BRAND = 0x5865F2
OK = 0x57F287
WARN = 0xFEE75C
BAD = 0xED4245

STATUS_ICON = {"approved": "✅", "pending": "⏳", "rejected": "❌", "deleted": "🗑️"}
STATUS_LABEL = {
    "approved": "approved",
    "pending": "waiting for review",
    "rejected": "rejected",
    "deleted": "deleted",
}


def status_text(row: dict) -> str:
    status = str(row.get("status") or "pending")
    return f"{STATUS_ICON.get(status, '•')} {STATUS_LABEL.get(status, status)}"


def short(text: str, limit: int = 120) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def timestamp(value: Any) -> str:
    """Render an ISO timestamp as a Discord relative time, falling back to text."""
    if not value:
        return "unknown"
    if isinstance(value, (int, float)):
        moment = datetime.fromtimestamp(value, tz=timezone.utc)
    else:
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return str(value)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
    return discord.utils.format_dt(moment, style="R")


def userconfig_list(
    rows: Iterable[dict],
    *,
    page: int,
    pages: int,
    total: int,
    pending: int,
    sort_label: str,
    query: str | None = None,
    stale: bool = False,
) -> discord.Embed:
    """The ``/usercontent list`` embed, modelled on the Miau user-config embed."""
    entries = list(rows)
    embed = discord.Embed(
        title="User configs",
        colour=BRAND,
        description=(
            f"> **{total}** published · **{pending}** awaiting review · sorted by {sort_label}\n"
            "> Upload with `/usercontent upload`, then staff approve it and a pull request is opened."
        ),
    )
    if not entries:
        embed.add_field(
            name="Nothing here yet",
            value=(
                f"No profiles match `{short(query, 60)}`."
                if query
                else "Nobody has uploaded a config yet. Try `/usercontent upload`."
            ),
            inline=False,
        )
        return embed

    blocks: list[str] = []
    for row in entries:
        name = row.get("title") or row.get("slug")
        slug = row.get("slug") or "?"
        author = row.get("author_name") or "unknown"
        downloads = int(row.get("downloads") or 0)
        description = short(row.get("description") or "no description", 100)
        status = str(row.get("status") or "pending")
        badge = "" if status == "approved" else f" · {STATUS_ICON.get(status, '•')} {status}"
        blocks.append(
            f"**{discord.utils.escape_markdown(str(name), as_needed=False)}** `{slug}`\n"
            f"↳ By {discord.utils.escape_markdown(author, as_needed=False)} · "
            f"{downloads} loads{badge} · {discord.utils.escape_markdown(description, as_needed=False)}"
        )

    while blocks:
        text = "\n\n".join(blocks)
        if len(text) <= 3900:
            break
        blocks.pop()
    embed.description += "\n\n" + "\n\n".join(blocks)
    embed.set_footer(text=f"page {page}/{max(pages, 1)}" + ("  ·  cached copy" if stale else ""))
    return embed


def userconfig_detail(row: dict) -> discord.Embed:
    """The ``/usercontent info`` embed."""
    status = str(row.get("status") or "pending")
    colour = {"approved": OK, "pending": WARN, "rejected": BAD}.get(status, BRAND)
    embed = discord.Embed(
        title=f"{row.get('title') or row.get('slug')}",
        colour=colour,
        description=short(row.get("description") or "_No description._", 400),
    )
    embed.add_field(name="Status", value=status_text(row), inline=True)
    embed.add_field(name="Loads", value=f"{int(row.get('downloads') or 0)}", inline=True)
    embed.add_field(name="Size", value=f"{int(row.get('size_bytes') or 0) // 1024} KiB", inline=True)
    embed.add_field(name="Author", value=f"<@{row.get('author_id')}>", inline=True)
    embed.add_field(name="Minecraft", value=row.get("mc") or "1.8.9", inline=True)
    embed.add_field(name="Uploaded", value=timestamp(row.get("created_at")), inline=True)
    embed.add_field(name="SHA-1", value=f"`{row.get('sha1')}`", inline=False)

    tags = row.get("tags") or []
    if tags:
        embed.add_field(name="Tags", value=", ".join(f"`{t}`" for t in tags), inline=False)
    if row.get("review_note"):
        embed.add_field(name="Review note", value=short(row["review_note"], 400), inline=False)
    if row.get("pr_url"):
        embed.add_field(name="Pull request", value=row["pr_url"], inline=False)

    embed.set_footer(text=f"name {row.get('slug')} · click Download for a 15 minute link")
    return embed


def catalogue_embed(
    *,
    source_name: str,
    repo_url: str,
    entries: list[Any],
    page: int,
    pages: int,
    total: int,
    query: str | None,
    updated: str,
    stale: bool,
) -> discord.Embed:
    embed = discord.Embed(
        title=source_name,
        url=repo_url,
        colour=BRAND,
        description=(
            f"> **{total}** profiles" + (f" matching `{short(query, 50)}`" if query else "")
            + (f" · index updated {updated}" if updated else "")
        ),
    )
    if not entries:
        embed.add_field(name="No matches", value="Try a different search term.", inline=False)
        return embed

    blocks: list[str] = []
    for entry in entries:
        blocks.append(
            f"**{discord.utils.escape_markdown(entry.display, as_needed=False)}** `{entry.file}`\n"
            f"↳ By {discord.utils.escape_markdown(entry.author, as_needed=False)} · "
            f"{discord.utils.escape_markdown(short(entry.description or 'no description', 100), as_needed=False)}"
        )
    while blocks:
        text = "\n\n".join(blocks)
        if len(text) <= 3900:
            break
        blocks.pop()
    embed.description += "\n\n" + "\n\n".join(blocks)
    embed.set_footer(
        text=f"page {page}/{max(pages, 1)}" + ("  ·  cached copy" if stale else "")
    )
    return embed


def upload_receipt(row: dict, *, published: bool = False) -> discord.Embed:
    embed = discord.Embed(
        title="Config uploaded",
        colour=OK if published else WARN,
        description=(
            f"**{row.get('title')}** `{row.get('slug')}`\n"
            f"↳ {row.get('size_bytes', 0) // 1024} KiB · sha1 `{str(row.get('sha1'))[:12]}…`"
        ),
    )
    embed.add_field(name="Status", value=status_text(row), inline=True)
    if not published:
        embed.add_field(
            name="What happens next",
            value=(
                "A staff member reviews it with `/usercontent approve`. "
                "Once approved it becomes available in-game and in `/usercontent list`."
            ),
            inline=False,
        )
    embed.set_footer(text="Keep the file name short: it becomes the in-game profile name.")
    return embed

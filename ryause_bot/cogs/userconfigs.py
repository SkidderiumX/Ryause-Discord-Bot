"""``/usercontent`` — upload, browse, review and download community profiles."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from .. import embeds
from ..catalogue import normalise_query
from ..github import GitHubError
from ..profiles import ProfileError, slugify, valid_name, validate
from ..store import SlugTaken
from ..supabase import SupabaseError
from ..ui import ConfigActionsView, ConfirmView, PagedView

log = logging.getLogger(__name__)

SORT_CHOICES = [
    app_commands.Choice(name="Newest", value="recent"),
    app_commands.Choice(name="Most loaded", value="popular"),
    app_commands.Choice(name="Name", value="name"),
]
STATUS_CHOICES = [
    app_commands.Choice(name="Approved (public)", value="approved"),
    app_commands.Choice(name="Pending review", value="pending"),
    app_commands.Choice(name="Rejected", value="rejected"),
    app_commands.Choice(name="Everything", value="all"),
]


def staff_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.client.is_staff(interaction.user):  # type: ignore[attr-defined]
            return True
        raise app_commands.CheckFailure("Staff only — you need one of the reviewer roles.")

    return app_commands.check(predicate)


async def autocomplete_slug(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    store = interaction.client.store  # type: ignore[attr-defined]
    try:
        rows = await asyncio.to_thread(store.search_slugs, current or "", limit=25)
    except Exception:  # noqa: BLE001 - autocomplete must never raise
        return []
    choices: list[app_commands.Choice[str]] = []
    for row in rows:
        status = row.get("status")
        marker = "" if status == "approved" else f" · {status}"
        label = f"{row.get('title') or row['slug']} ({row['slug']}){marker}"
        choices.append(app_commands.Choice(name=label[:100], value=row["slug"]))
    return choices


class UserConfigs(commands.Cog):
    group = app_commands.Group(
        name="usercontent",
        description="Upload and browse Ryause profile configs",
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ------------------------------------------------------------------ commands
    @group.command(name="upload", description="Upload a Ryause profile file for review")
    @app_commands.describe(
        file="The .json profile exported by Ryause (Manager → Create profile)",
        title="Shown in the catalogue. Defaults to the file name",
        description="One or two lines about the config",
        tags="Comma separated tags, e.g. closet, legit, reach",
        name="In-game name, 1-14 letters/digits/space/_/-. Defaults to the title",
    )
    @app_commands.checks.cooldown(1, 20.0, key=lambda interaction: interaction.user.id)
    async def upload(
        self,
        interaction: discord.Interaction,
        file: discord.Attachment,
        title: str | None = None,
        description: str | None = None,
        tags: str | None = None,
        name: str | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        limit = self.bot.config.max_upload_bytes

        if file.size and file.size > limit:
            await interaction.followup.send(
                f"That file is {file.size // 1024} KiB; the limit is {limit // 1024} KiB.",
                ephemeral=True,
            )
            return

        try:
            data = await file.read()
        except discord.HTTPException as exc:
            await interaction.followup.send(f"Could not read the attachment: {exc}", ephemeral=True)
            return

        try:
            profile = validate(data)
        except ProfileError as exc:
            await interaction.followup.send(
                f"**Not a valid profile.** {exc}\n"
                "Export one in-game with `Manager` → `Create profile`.",
                ephemeral=True,
            )
            return

        if name:
            slug = name.strip().replace(" ", "-")
            if not valid_name(slug):
                await interaction.followup.send(
                    "`name` must be 1-14 characters of letters, digits, `_` or `-`.",
                    ephemeral=True,
                )
                return
        else:
            slug = slugify(title or Path(file.filename).stem)

        existing = await asyncio.to_thread(self.bot.store.get, slug)
        if existing and str(existing.get("author_id")) != str(interaction.user.id):
            await interaction.followup.send(
                f"`{slug}` is already used by <@{existing.get('author_id')}>.\n"
                f"Pick another with the `name:` option, for example `{slug[: min(11, len(slug))]}-me`.",
                ephemeral=True,
            )
            return

        author_name = getattr(interaction.user, "display_name", interaction.user.name)
        parsed_tags = _parse_tags(tags)

        try:
            row = await asyncio.to_thread(
                self.bot.store.upload,
                slug=slug,
                profile=profile,
                author_id=str(interaction.user.id),
                author_name=author_name,
                title=title or Path(file.filename).stem or slug,
                description=description or "",
                tags=parsed_tags,
                mc="1.8.9",
            )
        except SlugTaken as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        except SupabaseError as exc:
            log.exception("Upload failed")
            await interaction.followup.send(f"Storing the config failed: {exc}", ephemeral=True)
            return

        updated = existing is not None
        await interaction.followup.send(
            embed=embeds.upload_receipt(row).set_footer(
                text=(
                    "Replaced your previous version — waiting for review again."
                    if updated
                    else "Keep the name short: it becomes the in-game profile name."
                )
            ),
            ephemeral=True,
        )

        receipt = discord.Embed(
            title="New config waiting for review" if not updated else "Config updated",
            colour=embeds.WARN,
            description=(
                f"**{row['title']}** `{row['slug']}` by {interaction.user.mention}\n"
                f"↳ {profile.module_count} modules · {profile.size // 1024} KiB · "
                f"sha1 `{profile.sha1[:12]}…`\n"
                f"{description or '_no description_'}"
            ),
        )
        receipt.add_field(
            name="Review",
            value=f"`/usercontent approve {row['slug']}` or `/usercontent reject {row['slug']}`",
            inline=False,
        )
        await self.bot.notify_log(receipt)

    @group.command(name="list", description="List published user configs")
    @app_commands.describe(
        sort="Order of the list",
        author="Only show configs from this member",
        status="Review status (staff only)",
        query="Search titles, authors and descriptions, or 'all' for everything",
    )
    @app_commands.choices(sort=SORT_CHOICES, status=STATUS_CHOICES)
    async def list_configs(
        self,
        interaction: discord.Interaction,
        sort: app_commands.Choice[str] | None = None,
        author: discord.Member | None = None,
        status: app_commands.Choice[str] | None = None,
        query: str | None = None,
    ) -> None:
        await interaction.response.defer()
        query = normalise_query(query)
        staff = self.bot.is_staff(interaction.user)
        status_value = status.value if status and staff else "approved"
        if status_value == "all":
            status_value = None
        sort_value = sort.value if sort else "recent"

        async def render(page: int):
            result = await asyncio.to_thread(
                self.bot.store.page,
                sort=sort_value,
                query=query,
                author_id=str(author.id) if author else None,
                status=status_value,
                page=page,
            )
            pending = await asyncio.to_thread(self.bot.store.count, "pending") if staff else 0
            embed = embeds.userconfig_list(
                result.rows,
                page=result.page + 1,
                pages=result.pages,
                total=result.total,
                pending=pending,
                sort_label=embeds.short(
                    f"{SORT_CHOICES_LABEL.get(sort_value, sort_value)}"
                    + (f" · by {author.display_name}" if author else "")
                    + (f" · {status_value or 'all statuses'}" if staff else ""),
                    60,
                ),
                query=query,
            )
            return embed, result.pages, result.total

        embed, pages, total = await render(0)
        view = PagedView(interaction.user.id, render)
        view.pages = pages
        view.total = total
        view._sync()
        await interaction.followup.send(embed=embed, view=view)

    @group.command(name="info", description="Show one user config")
    @app_commands.describe(name="Config name")
    @app_commands.autocomplete(name=autocomplete_slug)
    async def info(self, interaction: discord.Interaction, name: str) -> None:
        await interaction.response.defer(ephemeral=True)
        await self._send_info(interaction, name.strip())

    @group.command(name="refresh", description="Refresh a config or repost the list")
    @app_commands.describe(name="Leave empty to repost the public list")
    @app_commands.autocomplete(name=autocomplete_slug)
    async def refresh(self, interaction: discord.Interaction, name: str | None = None) -> None:
        if name:
            await interaction.response.defer(ephemeral=True)
            await self._send_info(interaction, name.strip())
            return
        await self.list_configs.callback(self, interaction)  # type: ignore[misc]

    @group.command(name="delete", description="Delete one of your uploaded configs")
    @app_commands.describe(name="Config name")
    @app_commands.autocomplete(name=autocomplete_slug)
    async def delete(self, interaction: discord.Interaction, name: str) -> None:
        row = await asyncio.to_thread(self.bot.store.get, name.strip())
        if not row:
            await interaction.response.send_message(f"No config named `{name}`.", ephemeral=True)
            return
        if not self._can_delete(interaction.user, row):
            await interaction.response.send_message(
                "Only the uploader or staff can delete that config.", ephemeral=True
            )
            return
        confirm = ConfirmView(interaction.user.id)
        await interaction.response.send_message(
            f"Delete **{row['title']}** `{row['slug']}`? "
            "This removes the file and the catalogue entry.",
            view=confirm,
            ephemeral=True,
        )
        await confirm.wait()
        if not confirm.value:
            return
        await self._perform_delete(interaction, row, confirmed=True)

    @group.command(name="approve", description="Approve a config and open a pull request")
    @app_commands.describe(name="Config name", note="Optional message to the uploader")
    @app_commands.autocomplete(name=autocomplete_slug)
    @staff_only()
    async def approve(
        self, interaction: discord.Interaction, name: str, note: str | None = None
    ) -> None:
        await interaction.response.defer()
        row = await asyncio.to_thread(self.bot.store.get, name.strip())
        if not row:
            await interaction.followup.send(f"No config named `{name}`.")
            return
        if row.get("status") == "approved":
            await interaction.followup.send(f"`{row['slug']}` is already approved.")
            return

        data = await asyncio.to_thread(self.bot.store.read_bytes, row)
        try:
            profile = validate(data)
        except ProfileError as exc:
            await interaction.followup.send(
                f"`{row['slug']}` no longer validates ({exc}); it was not published."
            )
            return

        pr_url = None
        problem = None
        if self.bot.github is None:
            problem = "GITHUB_TOKEN is not configured, so no pull request was opened."
        else:
            try:
                pr = await asyncio.to_thread(
                    self.bot.github.publish_profile,
                    name=row["slug"],
                    title=row["title"],
                    author=row["author_name"],
                    description=row.get("description") or "",
                    mc=row.get("mc") or "1.8.9",
                    sha1=profile.sha1,
                    data=data,
                    uploader=f"{interaction.user} ({interaction.user.id})",
                )
                pr_url = pr.url
            except GitHubError as exc:
                problem = f"GitHub rejected the request: {exc}"

        reviewed = await asyncio.to_thread(
            self.bot.store.set_review,
            row["id"],
            "approved",
            reviewer_id=str(interaction.user.id),
            note=" · ".join(x for x in (note, problem) if x) or None,
            pr_url=pr_url,
        )
        assert reviewed is not None

        embed = discord.Embed(
            title="Config approved",
            colour=embeds.OK,
            description=(
                f"**{row['title']}** `{row['slug']}` by <@{row['author_id']}>\n"
                + (f"[Pull request]({pr_url}) opened on `{self.bot.config.community_repo}`."
                   if pr_url
                   else problem or "Published without a pull request.")
            ),
        )
        if note:
            embed.add_field(name="Note", value=note, inline=False)
        await interaction.followup.send(embed=embed)
        await self.bot.notify_log(embed, content=f"Approved by {interaction.user.mention}")

    @group.command(name="reject", description="Reject a config")
    @app_commands.describe(name="Config name", note="Reason shown to the uploader")
    @app_commands.autocomplete(name=autocomplete_slug)
    @staff_only()
    async def reject(
        self, interaction: discord.Interaction, name: str, note: str | None = None
    ) -> None:
        await interaction.response.defer()
        row = await asyncio.to_thread(self.bot.store.get, name.strip())
        if not row:
            await interaction.followup.send(f"No config named `{name}`.")
            return
        await asyncio.to_thread(
            self.bot.store.set_review,
            row["id"],
            "rejected",
            reviewer_id=str(interaction.user.id),
            note=note,
        )
        embed = discord.Embed(
            title="Config rejected",
            colour=embeds.BAD,
            description=f"**{row['title']}** `{row['slug']}` by <@{row['author_id']}>",
        )
        if note:
            embed.add_field(name="Reason", value=note[:1000], inline=False)
        await interaction.followup.send(embed=embed)
        await self.bot.notify_log(embed, content=f"Rejected by {interaction.user.mention}")

    # ------------------------------------------------------------------- helpers
    async def _send_info(self, interaction: discord.Interaction, slug: str) -> None:
        row = await asyncio.to_thread(self.bot.store.get, slug)
        if not row:
            await interaction.followup.send(f"No config named `{slug}`.", ephemeral=True)
            return
        if (
            row.get("status") != "approved"
            and not self.bot.is_staff(interaction.user)
            and str(row.get("author_id")) != str(interaction.user.id)
        ):
            await interaction.followup.send("That config is not public yet.", ephemeral=True)
            return
        view = ConfigActionsView(
            row=row,
            can_delete=self._can_delete(interaction.user, row),
            on_download=self._on_download,
            on_delete=self._on_delete,
        )
        await interaction.followup.send(embed=embeds.userconfig_detail(row), view=view, ephemeral=True)

    def _can_delete(self, user: discord.abc.User, row: dict) -> bool:
        return str(row.get("author_id")) == str(user.id) or self.bot.is_staff(user)

    async def _on_download(self, interaction: discord.Interaction, row: dict) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            url = await asyncio.to_thread(self.bot.store.download_url, row)
        except SupabaseError as exc:
            await interaction.followup.send(f"Could not build a download link: {exc}", ephemeral=True)
            return
        await asyncio.to_thread(self.bot.store.bump_downloads, row["id"])
        await interaction.followup.send(
            content=(
                f"**{row['title']}** `{row['slug']}`\n{url}\n"
                "The link expires in 15 minutes. Drop the file into "
                "`.minecraft/keystrokes/profiles/` or use `Manager` → `Load profiles`."
            ),
            ephemeral=True,
        )

    async def _on_delete(self, interaction: discord.Interaction, row: dict) -> None:
        if not self._can_delete(interaction.user, row):
            await interaction.response.send_message("Not your config.", ephemeral=True)
            return
        confirm = ConfirmView(interaction.user.id)
        await interaction.response.send_message(
            f"Delete **{row['title']}** `{row['slug']}`?",
            view=confirm,
            ephemeral=True,
        )
        await confirm.wait()
        if not confirm.value:
            return
        await self._perform_delete(interaction, row, confirmed=True)

    async def _perform_delete(
        self, interaction: discord.Interaction, row: dict, *, confirmed: bool
    ) -> None:
        problem = None
        if row.get("status") == "approved" and self.bot.github is not None:
            try:
                pr = await asyncio.to_thread(
                    self.bot.github.unpublish_profile,
                    name=row["slug"],
                    title=row["title"],
                    reason=f"Deleted by {interaction.user} ({interaction.user.id})",
                )
                if pr:
                    problem = f"A removal pull request was opened: {pr.url}"
            except GitHubError as exc:
                problem = f"Could not open a removal pull request: {exc}"

        try:
            await asyncio.to_thread(self.bot.store.delete, row)
        except SupabaseError as exc:
            await interaction.edit_original_response(
                content=f"Deleting `{row['slug']}` failed: {exc}", view=None
            )
            return

        message = f"Deleted `{row['slug']}`."
        if problem:
            message += f" {problem}"
        await interaction.edit_original_response(content=message, view=None)
        await self.bot.notify_log(
            discord.Embed(
                title="Config deleted",
                colour=embeds.BAD,
                description=(
                    f"**{row['title']}** `{row['slug']}` by {interaction.user.mention}"
                    + (f"\n{problem}" if problem else "")
                ),
            )
        )


SORT_CHOICES_LABEL = {"recent": "newest", "popular": "most loaded", "name": "name"}


def _parse_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    tags: list[str] = []
    for part in raw.replace("#", "").split(","):
        tag = " ".join(part.split())
        tag = "".join(ch for ch in tag if ch.isalnum() or ch in " -_")[:20]
        if tag and tag.lower() not in {t.lower() for t in tags}:
            tags.append(tag)
    return tags[:8]


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(UserConfigs(bot))

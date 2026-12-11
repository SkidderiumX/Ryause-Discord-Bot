"""Interactive components: pagination, download menus and delete confirmation."""

from __future__ import annotations

import io
from typing import Awaitable, Callable, Sequence

import discord


class PagedView(discord.ui.View):
    """Prev/next/refresh controls bound to the invoking user."""

    def __init__(
        self,
        owner_id: int,
        render: Callable[[int], Awaitable[tuple[discord.Embed, int, int]]],
        *,
        timeout: float = 240,
    ):
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self._render = render
        self.page = 0
        self.pages = 1
        self.total = 0
        self.sync_state()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Run the command yourself to browse it.", ephemeral=True
            )
            return False
        return True

    def sync_state(self) -> None:
        self.previous.disabled = self.page <= 0
        self.next.disabled = self.page >= self.pages - 1
        self.counter.label = f"{self.page + 1}/{max(self.pages, 1)}"

    async def show(self, interaction: discord.Interaction) -> None:
        embed, pages, total = await self._render(self.page)
        self.pages = max(pages, 1)
        self.total = total
        self.page = max(0, min(self.page, self.pages - 1))
        self.sync_state()
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(emoji="◀", style=discord.ButtonStyle.secondary, row=0)
    async def previous(self, interaction: discord.Interaction, _: discord.ui.Button):
        self.page -= 1
        await self.show(interaction)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True, row=0)
    async def counter(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.defer()

    @discord.ui.button(emoji="▶", style=discord.ButtonStyle.secondary, row=0)
    async def next(self, interaction: discord.Interaction, _: discord.ui.Button):
        self.page += 1
        await self.show(interaction)

    @discord.ui.button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.primary, row=0)
    async def refresh(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self.show(interaction)

    async def on_timeout(self) -> None:
        for child in self.children:
            child.disabled = True


class DownloadSelect(discord.ui.Select):
    """Pick one profile from the current page and receive it as a file."""

    def __init__(
        self,
        entries: Sequence,
        fetch: Callable[[object], Awaitable[bytes]],
        *,
        row: int = 1,
    ):
        self._entries = {entry.file: entry for entry in entries}
        self._fetch = fetch
        options = [
            discord.SelectOption(
                label=(entry.display or entry.file)[:100],
                value=entry.file,
                description=(f"by {entry.author}"[:100] if entry.author else None),
            )
            for entry in list(entries)[:25]
        ]
        super().__init__(
            placeholder="Download a profile as a file…",
            options=options or [discord.SelectOption(label="Nothing here", value="__none__")],
            disabled=not options,
            row=row,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        name = self.values[0] if self.values else ""
        entry = self._entries.get(name)
        if entry is None:
            await interaction.response.send_message("Unknown profile.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            data = await self._fetch(entry)
        except Exception as exc:  # noqa: BLE001 - reported to the user
            await interaction.followup.send(f"Download failed: {exc}", ephemeral=True)
            return
        await interaction.followup.send(
            content=(
                f"**{entry.display}** by {entry.author}\n"
                "Drop this into `.minecraft/keystrokes/profiles/`, then use "
                "`Manager` → `Load profiles`."
            ),
            file=discord.File(io.BytesIO(data), filename=f"{entry.file}.json"),
            ephemeral=True,
        )


class CatalogueView(PagedView):
    """Paged catalogue embed with a download menu for the visible profiles."""

    def __init__(
        self,
        owner_id: int,
        render: Callable[[int], Awaitable[tuple[discord.Embed, int, int]]],
        entries_for_page: Callable[[int], Sequence],
        fetch: Callable[[object], Awaitable[bytes]],
        *,
        timeout: float = 300,
    ):
        self._entries_for_page = entries_for_page
        self._fetch = fetch
        self._select: DownloadSelect | None = None
        super().__init__(owner_id, render, timeout=timeout)
        self._install_select(0)

    def _install_select(self, page: int) -> None:
        if self._select is not None:
            self.remove_item(self._select)
        self._select = DownloadSelect(self._entries_for_page(page), self._fetch, row=1)
        self.add_item(self._select)

    async def show(self, interaction: discord.Interaction) -> None:
        embed, pages, total = await self._render(self.page)
        self.pages = max(pages, 1)
        self.total = total
        self.page = max(0, min(self.page, self.pages - 1))
        self._install_select(self.page)
        self.sync_state()
        await interaction.response.edit_message(embed=embed, view=self)


class ConfigActionsView(discord.ui.View):
    """Download + delete buttons for a single uploaded config."""

    def __init__(
        self,
        *,
        row: dict,
        can_delete: bool,
        on_download: Callable[[discord.Interaction, dict], Awaitable[None]],
        on_delete: Callable[[discord.Interaction, dict], Awaitable[None]],
        timeout: float = 900,
    ):
        super().__init__(timeout=timeout)
        self.row = row
        self.on_download = on_download
        self.on_delete = on_delete
        if not can_delete:
            self.delete.disabled = True
            self.delete.visible = False

    @discord.ui.button(label="Download", emoji="⬇", style=discord.ButtonStyle.success)
    async def download(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self.on_download(interaction, self.row)

    @discord.ui.button(label="Delete", emoji="🗑", style=discord.ButtonStyle.danger)
    async def delete(self, interaction: discord.Interaction, _: discord.ui.Button):
        await self.on_delete(interaction, self.row)


class ConfirmView(discord.ui.View):
    def __init__(self, owner_id: int, *, timeout: float = 60):
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self.value: bool | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Not your confirmation.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Delete", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _: discord.ui.Button):
        self.value = True
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="Keep it", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        self.value = False
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()

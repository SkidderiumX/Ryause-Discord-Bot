"""Configuration for the Ryause Discord bot.

Everything is driven by environment variables (or a local ``.env`` file) so the
same image runs unchanged on a laptop, a VPS or a free host.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ConfigError(RuntimeError):
    """A required environment variable is missing or malformed."""


def load_dotenv(path: Path = PROJECT_ROOT / ".env") -> None:
    """Read a ``KEY=value`` file into ``os.environ`` without extra dependencies.

    Existing environment variables win, so a host dashboard always overrides the
    file. Values may be quoted, ``#`` starts a comment and blank lines are ignored.
    """
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _text(name: str, default: str | None = None, *, required: bool = False) -> str:
    value = os.environ.get(name, default)
    if value is None or (required and not str(value).strip()):
        raise ConfigError(
            f"{name} is not set. Copy .env.example to .env and fill it in, "
            "or set the variable in your host's dashboard."
        )
    return str(value).strip()


def _optional_id(name: str) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a numeric Discord ID, got {raw!r}.") from None


def _id_set(name: str) -> frozenset[int]:
    raw = os.environ.get(name, "")
    ids: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.add(int(part))
        except ValueError:
            raise ConfigError(
                f"{name} expects comma separated Discord role IDs, got {part!r}."
            ) from None
    return frozenset(ids)


@dataclass(frozen=True)
class Config:
    """Resolved settings for one bot process."""

    token: str
    supabase_url: str
    supabase_key: str
    official_repo: str = "SkidderiumX/Ryause-Official-Profiles"
    community_repo: str = "SkidderiumX/Ryause-Community-Profiles"
    repo_branch: str = "main"
    github_token: str | None = None
    github_api: str = "https://api.github.com"
    guild_id: int | None = None
    staff_roles: frozenset[int] = frozenset()
    log_channel_id: int | None = None
    bucket: str = "user-configs"
    index_ttl: int = 300
    max_upload_bytes: int = 256 * 1024

    @classmethod
    def from_env(cls) -> "Config":
        ttl = _text("CATALOGUE_TTL", "300")
        try:
            index_ttl = max(30, int(ttl))
        except ValueError:
            raise ConfigError(f"CATALOGUE_TTL must be a number of seconds, got {ttl!r}.") from None
        return cls(
            token=_text("DISCORD_TOKEN", required=True),
            supabase_url=_text("SUPABASE_URL", required=True).rstrip("/"),
            supabase_key=_text("SUPABASE_SERVICE_KEY", required=True),
            official_repo=_text("OFFICIAL_REPO", "SkidderiumX/Ryause-Official-Profiles"),
            community_repo=_text("COMMUNITY_REPO", "SkidderiumX/Ryause-Community-Profiles"),
            repo_branch=_text("REPO_BRANCH", "main"),
            github_token=os.environ.get("GITHUB_TOKEN") or None,
            github_api=_text("GITHUB_API", "https://api.github.com").rstrip("/"),
            guild_id=_optional_id("DISCORD_GUILD_ID"),
            staff_roles=_id_set("STAFF_ROLE_IDS"),
            log_channel_id=_optional_id("LOG_CHANNEL_ID"),
            bucket=_text("SUPABASE_BUCKET", "user-configs"),
            index_ttl=index_ttl,
        )

    def problems(self) -> list[str]:
        """Non-fatal issues worth printing at startup."""
        found: list[str] = []
        if not self.supabase_url.startswith("https://"):
            found.append("SUPABASE_URL should start with https://")
        if self.supabase_key.startswith("sb_publishable_"):
            found.append(
                "SUPABASE_SERVICE_KEY looks like a publishable key; uploads need the "
                "service role key or they will be rejected by row level security."
            )
        if not self.github_token:
            found.append(
                "GITHUB_TOKEN is not set: approvals will be stored in Supabase but no "
                "pull request will be opened on the community repository."
            )
        if not self.staff_roles:
            found.append(
                "STAFF_ROLE_IDS is empty: only the person who uploaded a profile can "
                "delete it, and nobody can approve or reject."
            )
        if self.guild_id is None:
            found.append(
                "DISCORD_GUILD_ID is not set: slash commands sync globally, which can "
                "take up to an hour to appear."
            )
        return found

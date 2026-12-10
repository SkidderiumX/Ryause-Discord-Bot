"""Rules for Ryause profile files, shared by upload, validation and publishing.

The in-game loader accepts a profile when:

* the file is 256 KiB or smaller,
* its name is 1-14 characters of letters, digits, space, ``_`` or ``-``,
* it parses as a JSON object containing a ``modules`` array.

The Java client writes profile files with the platform default charset, so the
official files are often cp1252 rather than UTF-8. We therefore keep the bytes we
received: the SHA-1 in ``index.json`` is a hash of those exact bytes, and the
original encoding is what the client expects to read back.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass

MAX_BYTES = 256 * 1024
MAX_NAME = 14
_ALLOWED_RUN = re.compile(r"[^A-Za-z0-9 _-]+")
_ALLOWED = re.compile(r"[A-Za-z0-9 _-]+")
_CANDIDATE_ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")


class ProfileError(ValueError):
    """The uploaded file is not a usable Ryause profile."""


def sha1_hex(data: bytes) -> str:
    """Lowercase SHA-1 of the raw file, matching ``index.json``."""
    return hashlib.sha1(data).hexdigest()


@dataclass(frozen=True)
class ProfileFile:
    """A validated profile, keeping the original bytes for hashing and upload."""

    data: bytes
    document: dict
    encoding: str

    @property
    def sha1(self) -> str:
        return hashlib.sha1(self.data).hexdigest()

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def module_count(self) -> int:
        modules = self.document.get("modules")
        return len(modules) if isinstance(modules, list) else 0


def valid_name(name: str) -> bool:
    """Mirror of ``Profiles.validName`` in the client."""
    if not name or len(name) > MAX_NAME:
        return False
    return _ALLOWED.fullmatch(name) is not None


def slugify(title: str, *, fallback: str = "") -> str:
    """Turn a title into a legal profile name of at most 14 characters.

    Spaces become ``-`` so the name is safe inside a URL and a git path while
    still being accepted by the loader.
    """
    text = unicodedata.normalize("NFKD", title or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = _ALLOWED_RUN.sub("-", text.replace(" ", "-"))
    text = re.sub(r"-{2,}", "-", text).strip("-_")
    if len(text) > MAX_NAME:
        cut = text[:MAX_NAME]
        if "-" in cut[1:]:
            cut = cut[: cut.rfind("-")] or cut
        text = cut.rstrip("-_")
    if text:
        return text
    return fallback[:MAX_NAME].rstrip("-_") or "profile"


def suggest_name(base: str, taken: set[str]) -> str:
    """Return ``base`` or ``base-2``, ``base-3``... that is free and still legal."""
    base = slugify(base)
    if base not in taken:
        return base
    for n in range(2, 100):
        suffix = f"-{n}"
        stem = base[: MAX_NAME - len(suffix)].rstrip("-_")
        candidate = f"{stem}{suffix}"
        if candidate not in taken:
            return candidate
    raise ProfileError("Could not build a free profile name; try a different name.")


def decode(data: bytes) -> tuple[str, dict]:
    """Decode a profile file and return ``(encoding, document)``."""
    last: Exception | None = None
    for encoding in _CANDIDATE_ENCODINGS:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError as exc:
            last = exc
            continue
        stripped = text.lstrip("\ufeff \t\r\n")
        if not stripped:
            raise ProfileError("The file is empty.")
        try:
            document = json.loads(stripped)
        except json.JSONDecodeError as exc:
            last = exc
            continue
        if not isinstance(document, dict):
            raise ProfileError(
                f"The file is a JSON {type(document).__name__}; a Ryause profile must be an object."
            )
        if "modules" not in document:
            raise ProfileError(
                'The file has no "modules" list, so it is not a Ryause profile.'
            )
        if not isinstance(document["modules"], list):
            raise ProfileError('The "modules" value must be a list.')
        return encoding, document
    raise ProfileError(f"The file is not valid JSON ({last}).") from None


def validate(data: bytes) -> ProfileFile:
    """Validate raw bytes and return a hashing-safe :class:`ProfileFile`."""
    if not data:
        raise ProfileError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise ProfileError(
            f"The file is {len(data) // 1024} KiB; the limit is {MAX_BYTES // 1024} KiB."
        )
    encoding, document = decode(data)
    if not document.get("modules"):
        raise ProfileError("The profile contains no modules.")
    return ProfileFile(data=data, document=document, encoding=encoding)


def summarise(profile: ProfileFile) -> str:
    """Short human readable description used in Discord embeds."""
    keybind = profile.document.get("keybind", 0)
    bits = [f"{profile.module_count} modules"]
    if isinstance(keybind, int) and keybind > 0:
        bits.append(f"keybind {keybind}")
    bits.append(f"{profile.size // 1024} KiB")
    if profile.encoding != "utf-8-sig":
        bits.append(profile.encoding)
    return " · ".join(bits)

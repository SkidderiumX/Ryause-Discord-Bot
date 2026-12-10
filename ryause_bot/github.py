"""Publish approved profiles to the community repository through the GitHub API.

The bot never commits to the default branch. Each approval creates a short-lived
branch with two changes — the new ``profiles/<name>.json`` file and an updated
``index.json`` — then opens a pull request so a maintainer still has the final
say.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import date
from typing import Any

import requests

TIMEOUT = 20


class GitHubError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class PullRequest:
    number: int
    url: str


class GitHub:
    def __init__(
        self,
        token: str,
        repo: str,
        *,
        branch: str = "main",
        api: str = "https://api.github.com",
        session: requests.Session | None = None,
    ):
        self.repo = repo
        self.branch = branch
        self.api = f"{api.rstrip('/')}/repos/{repo}"
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "ryause-community-bot",
            }
        )

    # ----------------------------------------------------------------- transport
    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.session.request(method, f"{self.api}{path}", timeout=TIMEOUT, **kwargs)
        if response.status_code >= 400:
            message = _message(response)
            raise GitHubError(f"GitHub {method} {path} failed: {message}", status=response.status_code)
        if not response.content:
            return None
        return response.json()

    # ------------------------------------------------------------------- reading
    def head_sha(self, branch: str | None = None) -> str:
        data = self._call("GET", f"/git/ref/heads/{branch or self.branch}")
        return data["object"]["sha"]

    def read_file(self, path: str, ref: str | None = None) -> tuple[bytes, str]:
        data = self._call(
            "GET", f"/contents/{path}", params={"ref": ref or self.branch}
        )
        if isinstance(data, list):
            raise GitHubError(f"{path} is a directory, not a file.")
        content = base64.b64decode(data["content"])
        return content, data["sha"]

    # ------------------------------------------------------------------- writing
    def create_branch(self, name: str, sha: str) -> None:
        try:
            self._call("POST", "/git/refs", json={"ref": f"refs/heads/{name}", "sha": sha})
        except GitHubError as exc:
            if exc.status == 422:  # branch already exists, reuse it
                return
            raise

    def write_file(
        self,
        path: str,
        data: bytes,
        message: str,
        *,
        branch: str,
        sha: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(data).decode("ascii"),
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        self._call("PUT", f"/contents/{path}", json=payload)

    def delete_file(self, path: str, message: str, *, branch: str, sha: str) -> None:
        self._call(
            "DELETE",
            f"/contents/{path}",
            json={"message": message, "sha": sha, "branch": branch},
        )

    def open_pr(self, title: str, head: str, body: str, *, base: str | None = None) -> PullRequest:
        data = self._call(
            "POST",
            "/pulls",
            json={"title": title, "head": head, "base": base or self.branch, "body": body},
        )
        return PullRequest(number=data["number"], url=data["html_url"])

    # ------------------------------------------------------------------ profiles
    def publish_profile(
        self,
        *,
        name: str,
        title: str,
        author: str,
        description: str,
        mc: str,
        sha1: str,
        data: bytes,
        uploader: str,
    ) -> PullRequest:
        """Add or replace one profile and open a pull request."""
        base_sha = self.head_sha()
        branch = f"profile/{name}-{sha1[:7]}"
        self.create_branch(branch, base_sha)

        path = f"profiles/{name}.json"
        existing_sha = None
        try:
            _, existing_sha = self.read_file(path, branch)
        except GitHubError as exc:
            if exc.status != 404:
                raise

        self.write_file(
            path,
            data,
            f"{'Update' if existing_sha else 'Add'} profile {name}",
            branch=branch,
            sha=existing_sha,
        )

        index_bytes, index_sha = self.read_file("index.json", branch)
        index = json.loads(index_bytes.decode("utf-8-sig"))
        entry = {
            "file": name,
            "title": title,
            "author": author,
            "description": description,
            "mc": mc,
            "sha1": sha1,
        }
        entries = [p for p in index.get("profiles", []) if p.get("file") != name]
        entries.append(entry)
        entries.sort(key=lambda p: str(p.get("title", "")).lower())
        index["profiles"] = entries
        index["updated"] = date.today().isoformat()

        self.write_file(
            "index.json",
            json.dumps(index, indent=4, ensure_ascii=False).encode("utf-8"),
            f"Register profile {name} in index.json",
            branch=branch,
            sha=index_sha,
        )

        body = "\n".join(
            [
                f"**{title}** (`{name}`)",
                "",
                description or "_No description provided._",
                "",
                "| | |",
                "| --- | --- |",
                f"| Author | {author} |",
                f"| Uploaded by | {uploader} |",
                f"| Minecraft | {mc} |",
                f"| SHA-1 | `{sha1}` |",
                f"| File size | {len(data)} bytes |",
                "",
                "Uploaded through the Ryause Discord bot and approved there.",
            ]
        )
        return self.open_pr(
            title=f"Add profile: {title} ({name})",
            head=branch,
            body=body,
        )

    def unpublish_profile(self, *, name: str, title: str, reason: str) -> PullRequest | None:
        """Remove a profile from the repository; returns ``None`` if it is not there."""
        base_sha = self.head_sha()
        path = f"profiles/{name}.json"
        try:
            _, file_sha = self.read_file(path)
        except GitHubError as exc:
            if exc.status == 404:
                return None
            raise

        branch = f"remove/{name}-{base_sha[:7]}"
        self.create_branch(branch, base_sha)
        self.delete_file(path, f"Remove profile {name}", branch=branch, sha=file_sha)

        index_bytes, index_sha = self.read_file("index.json", branch)
        index = json.loads(index_bytes.decode("utf-8-sig"))
        before = len(index.get("profiles", []))
        index["profiles"] = [p for p in index.get("profiles", []) if p.get("file") != name]
        if len(index["profiles"]) != before:
            index["updated"] = date.today().isoformat()
            self.write_file(
                "index.json",
                json.dumps(index, indent=4, ensure_ascii=False).encode("utf-8"),
                f"Remove profile {name} from index.json",
                branch=branch,
                sha=index_sha,
            )

        return self.open_pr(
            title=f"Remove profile: {title} ({name})",
            head=branch,
            body=f"Removing `{name}` from the catalogue.\n\nReason: {reason}",
        )


def _message(response: requests.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return (response.text or "").strip()[:200] or f"HTTP {response.status_code}"
    if isinstance(payload, dict):
        detail = payload.get("message") or ""
        errors = payload.get("errors")
        if errors:
            detail = f"{detail} ({errors})"
        return detail or f"HTTP {response.status_code}"
    return str(payload)[:200]

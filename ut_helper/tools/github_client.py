"""GitHub atomic tools + URL parsing + rate-limit aware HTTP client."""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from typing import Any

import httpx


GITHUB_API = "https://api.github.com"


class GitHubRateLimitError(RuntimeError):
    """Raised when GitHub API returns 403/429 with rate-limit headers exhausted."""


@dataclass
class RepoRef:
    owner: str
    repo: str

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.repo}"


_URL_PATTERNS = [
    # GitHub URL (any subpath like /tree/main, /blob/..., /issues/123 is tolerated)
    re.compile(r"^https?://github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?(?:[/#?]|$)"),
    # SSH
    re.compile(r"^git@github\.com:([^/\s]+)/([^/\s]+?)(?:\.git)?/?$"),
    # Bare owner/repo slug
    re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)/([A-Za-z0-9][A-Za-z0-9_.-]*)$"),
]


def parse_repo(url_or_slug: str) -> RepoRef | None:
    s = (url_or_slug or "").strip()
    for pat in _URL_PATTERNS:
        m = pat.match(s)
        if m:
            return RepoRef(owner=m.group(1), repo=m.group(2))
    return None


class GitHubClient:
    def __init__(self, token: str = "", timeout: float = 30.0) -> None:
        self.token = token
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        h = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ut-helper/0.1",
        }
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _request(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        url = path if path.startswith("http") else f"{GITHUB_API}{path}"
        with httpx.Client(timeout=self.timeout) as client:
            r = client.get(url, headers=self._headers(), params=params)
        if r.status_code in (403, 429):
            remaining = r.headers.get("X-RateLimit-Remaining")
            if remaining == "0":
                raise GitHubRateLimitError(
                    "GitHub API 速率限制已触发。建议在配置中填入 personal access token："
                    "运行 `ut-helper config`，将 [github].token 设为你的 PAT。"
                )
        return r

    def get_repo(self, owner: str, repo: str) -> dict[str, Any]:
        r = self._request(f"/repos/{owner}/{repo}")
        r.raise_for_status()
        return r.json()

    def get_tree(self, owner: str, repo: str, ref: str) -> list[dict[str, Any]]:
        # Try recursive first.
        r = self._request(f"/repos/{owner}/{repo}/git/trees/{ref}", params={"recursive": "1"})
        if r.status_code == 404:
            return []
        r.raise_for_status()
        data = r.json()
        return data.get("tree", [])

    def get_content(self, owner: str, repo: str, path: str, ref: str | None = None) -> dict[str, Any] | None:
        params = {"ref": ref} if ref else None
        r = self._request(f"/repos/{owner}/{repo}/contents/{path}", params=params)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list):
            return {"type": "dir", "entries": data}
        if data.get("encoding") == "base64" and data.get("content"):
            try:
                data["decoded"] = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                data["decoded"] = ""
        return data

    def get_readme(self, owner: str, repo: str) -> str | None:
        r = self._request(f"/repos/{owner}/{repo}/readme")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        data = r.json()
        if data.get("encoding") == "base64" and data.get("content"):
            try:
                return base64.b64decode(data["content"]).decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                return None
        return None

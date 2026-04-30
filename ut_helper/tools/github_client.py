"""GitHub atomic tools + URL parsing + rate-limit aware HTTP client."""

from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx


GITHUB_API = "https://api.github.com"


class GitHubRateLimitError(RuntimeError):
    """Raised when GitHub API returns 403/429 with rate-limit exhausted.

    Carries structured context (reset time, limit, whether request was
    authenticated) so the caller can surface actionable guidance to the LLM.
    """

    def __init__(
        self,
        message: str,
        *,
        authed: bool,
        limit: int | None = None,
        remaining: int | None = None,
        reset_epoch: int | None = None,
    ) -> None:
        super().__init__(message)
        self.authed = authed
        self.limit = limit
        self.remaining = remaining
        self.reset_epoch = reset_epoch

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "error": "github_rate_limited",
            "message": str(self),
            "authed": self.authed,
            "limit": self.limit,
            "remaining": self.remaining,
        }
        if self.reset_epoch:
            d["reset_epoch"] = self.reset_epoch
            wait = max(0, self.reset_epoch - int(time.time()))
            d["reset_in_seconds"] = wait
            d["reset_in_minutes"] = round(wait / 60, 1)
        # Hint the LLM how to recover.
        d["recovery_hints"] = _recovery_hints(self.authed)
        return d


def _recovery_hints(authed: bool) -> list[str]:
    hints = [
        # This is the strategic fallback — no API quota at all.
        "调用 github_prepare_local 把仓库克隆到本地（不受 API 限流影响），然后用 local_list_tree / local_read_file / local_grep 读文件。",
    ]
    if not authed:
        hints.append(
            "或者让用户执行 `ut-helper config` 配置 GitHub personal access token，"
            "匿名 60 次/小时 → 认证后 5000 次/小时；只需要 public_repo 权限。"
        )
    else:
        hints.append("或者等 reset 时间到了再重试。")
    return hints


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
            "User-Agent": "ut-helper",
        }
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _request(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        url = path if path.startswith("http") else f"{GITHUB_API}{path}"
        with httpx.Client(timeout=self.timeout) as client:
            r = client.get(url, headers=self._headers(), params=params)
        if r.status_code in (403, 429):
            remaining_hdr = r.headers.get("X-RateLimit-Remaining")
            if remaining_hdr == "0":
                def _int(h: str) -> int | None:
                    v = r.headers.get(h)
                    try:
                        return int(v) if v is not None else None
                    except ValueError:
                        return None

                reset = _int("X-RateLimit-Reset")
                limit = _int("X-RateLimit-Limit")
                wait_min = None
                if reset:
                    wait_min = max(0, round((reset - int(time.time())) / 60, 1))
                msg = (
                    f"GitHub API 速率限制已触发"
                    f"（{'已认证' if self.token else '匿名'} 配额，"
                    f"上限 {limit}/h"
                )
                if wait_min is not None:
                    msg += f"，重置还需约 {wait_min} 分钟"
                msg += ")。"
                raise GitHubRateLimitError(
                    msg,
                    authed=bool(self.token),
                    limit=limit,
                    remaining=0,
                    reset_epoch=reset,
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

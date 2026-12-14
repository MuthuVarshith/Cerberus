"""Download a bug video that was uploaded to a GitHub issue.

Only GitHub's own upload hosts are followed (every redirect hop is checked), the size is capped
while streaming, and no GitHub credential is sent: uploads on public repositories are public.
Uploads on private repositories need a signed-in browser session and cannot be fetched by the App.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx

from repair.video.frames import MAX_VIDEO_BYTES

_ALLOWED_HOST = re.compile(
    r"^(github\.com|(?:private-)?user-images\.githubusercontent\.com|objects\.githubusercontent\.com"
    r"|github-production-user-asset-[a-z0-9]+\.s3\.amazonaws\.com)$"
)


class VideoDownloadError(RuntimeError):
    pass


def allowed_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and bool(_ALLOWED_HOST.match(parsed.hostname or ""))


def download_video(url: str, dest: str, max_bytes: int = MAX_VIDEO_BYTES, client: Optional[httpx.Client] = None) -> str:
    http = client or httpx.Client(timeout=60.0, follow_redirects=False)
    current = url
    try:
        for _ in range(6):
            if not allowed_url(current):
                raise VideoDownloadError(f"refusing to fetch the video from {urlparse(current).hostname}")
            with http.stream("GET", current) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    current = urljoin(current, resp.headers.get("location", ""))
                    continue
                if resp.status_code != 200:
                    raise VideoDownloadError(f"video download failed: HTTP {resp.status_code} (private repository uploads "
                                             "cannot be fetched by the App)")
                size = 0
                with open(dest, "wb") as f:
                    for chunk in resp.iter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise VideoDownloadError(f"video is larger than {max_bytes // (1024 * 1024)} MB")
                        f.write(chunk)
                return dest
        raise VideoDownloadError("too many redirects")
    finally:
        if client is None:
            http.close()

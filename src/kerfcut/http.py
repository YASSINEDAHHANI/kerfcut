"""Minimal HTTP client on the standard library, so API providers need no SDKs."""

from __future__ import annotations

import json
import uuid
import urllib.error
import urllib.request
from pathlib import Path


class APIError(RuntimeError):
    pass


def _send(req: urllib.request.Request, timeout: float) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:800]
        raise APIError(f"{req.full_url} -> HTTP {e.code}: {body}") from None
    except urllib.error.URLError as e:
        raise APIError(f"{req.full_url} unreachable: {e.reason}") from None


def post_json(url: str, payload: dict, headers: dict | None = None, timeout: float = 300) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    return _send(req, timeout)


def post_multipart(url: str, fields: list[tuple[str, str]], file_field: str, file_path: Path,
                   headers: dict | None = None, timeout: float = 600) -> dict:
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{file_path.name}"\r\n'
        f"Content-Type: audio/wav\r\n\r\n".encode() + file_path.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(url, data=b"".join(parts), method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}", **(headers or {})})
    return _send(req, timeout)

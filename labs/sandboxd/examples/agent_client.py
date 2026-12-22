#!/usr/bin/env python3
"""Minimal sandboxd client using only the Python standard library.

Usage:
  export SANDBOXD_URL=http://10.8.0.14:8088
  export SANDBOXD_TOKEN=...
  python3 agent_client.py
"""

import json
import os
import urllib.error
import urllib.request

BASE = os.environ.get("SANDBOXD_URL", "http://10.8.0.14:8088").rstrip("/")
TOKEN = os.environ["SANDBOXD_TOKEN"]


def _call(method: str, path: str, body=None, raw: bytes | None = None):
    url = f"{BASE}{path}"
    data = None
    headers = {"Authorization": f"Bearer {TOKEN}"}
    if raw is not None:
        data = raw
        headers["Content-Type"] = "application/octet-stream"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=700) as resp:
            payload = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            if "application/json" in ctype:
                return json.loads(payload)
            return payload
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"{method} {path} -> {exc.code}: {exc.read().decode(errors='replace')}"
        ) from exc


def create(image="python:3.11-slim", ttl=1800, network=True) -> dict:
    return _call(
        "POST",
        "/v1/sandboxes",
        {"image": image, "ttl_seconds": ttl, "network": network},
    )


def exec_cmd(sid: str, cmd, timeout=60, cwd="/workspace") -> dict:
    return _call(
        "POST",
        f"/v1/sandboxes/{sid}/exec",
        {"cmd": cmd, "timeout_seconds": timeout, "cwd": cwd},
    )


def upload(sid: str, path: str, data: bytes) -> dict:
    return _call("PUT", f"/v1/sandboxes/{sid}/files?path={path}", raw=data)


def download(sid: str, path: str) -> bytes:
    return _call("GET", f"/v1/sandboxes/{sid}/files?path={path}")


def list_files(sid: str, path: str = "") -> dict:
    return _call("GET", f"/v1/sandboxes/{sid}/files/list?path={path}")


def destroy(sid: str) -> dict:
    return _call("DELETE", f"/v1/sandboxes/{sid}")


if __name__ == "__main__":
    sb = create(image="python:3.11-slim", ttl=600)
    sid = sb["id"]
    print("created", sid, "expires_at", sb["expires_at"])
    try:
        upload(sid, "hello.txt", b"hello from agent\n")
        print(list_files(sid))
        print(exec_cmd(sid, "cat hello.txt && python -V && uname -a"))
        print(exec_cmd(sid, 'python -c "print(sum(range(10)))"'))
        print("download:", download(sid, "hello.txt"))
    finally:
        destroy(sid)
        print("deleted", sid)

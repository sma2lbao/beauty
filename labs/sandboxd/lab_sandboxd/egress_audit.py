"""Bounded JSONL audit writer (stdlib only)."""

from __future__ import annotations

import fcntl
import json
import os
import sys
import threading
import time
import uuid


class AuditWriter:
    def __init__(
        self,
        path: str,
        internal_id: str,
        caller_id: str,
        max_bytes: int = 2 * 1024 * 1024,
    ):
        self.path = path
        self.internal_id = internal_id or ""
        self.caller_id = caller_id or ""
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        directory = os.path.dirname(path) or "."
        os.makedirs(directory, exist_ok=True)
        self._seq = self._load_seq()

    @property
    def lock_path(self) -> str:
        return self.path + ".lock"

    @property
    def seq_path(self) -> str:
        return self.path + ".seq"

    def _load_seq(self) -> int:
        try:
            with open(self.seq_path, encoding="utf-8") as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            pass
        try:
            with open(self.path, encoding="utf-8") as f:
                last = 0
                for line in f:
                    try:
                        last = max(last, int(json.loads(line).get("seq", 0)))
                    except (ValueError, TypeError):
                        continue
                return last
        except OSError:
            return 0

    def write(self, **fields) -> None:
        try:
            with self._lock:
                os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
                with open(self.lock_path, "a+", encoding="utf-8") as lf:
                    fcntl.flock(lf, fcntl.LOCK_EX)
                    try:
                        self._seq += 1
                        event = {
                            "seq": self._seq,
                            "id": uuid.uuid4().hex,
                            "sandbox_id": self.caller_id or self.internal_id,
                            "sandboxd_id": self.internal_id,
                            "host": fields.get("host"),
                            "port": fields.get("port"),
                            "resolved_ip": fields.get("resolved_ip"),
                            "decision": fields.get("decision", "deny"),
                            "reason": fields.get("reason", ""),
                            "rule": fields.get("rule"),
                            "method": fields.get("method"),
                            "status": fields.get("status"),
                            "bytes_in": int(fields.get("bytes_in", 0) or 0),
                            "bytes_out": int(fields.get("bytes_out", 0) or 0),
                            "duration_ms": int(fields.get("duration_ms", 0) or 0),
                            "started_at": fields.get("started_at", time.time()),
                        }
                        with open(self.path, "a", encoding="utf-8") as f:
                            f.write(json.dumps(event, separators=(",", ":")) + "\n")
                        tmp = self.seq_path + ".tmp"
                        with open(tmp, "w", encoding="utf-8") as f:
                            f.write(str(self._seq))
                        os.replace(tmp, self.seq_path)
                        try:
                            if os.path.getsize(self.path) > self.max_bytes:
                                self._trim_locked()
                        except OSError:
                            pass
                    finally:
                        fcntl.flock(lf, fcntl.LOCK_UN)
        except Exception as exc:  # noqa: BLE001
            print(f"audit write failed: {exc}", file=sys.stderr, flush=True)

    def _trim_locked(self) -> None:
        with open(self.path, encoding="utf-8") as f:
            lines = f.readlines()
        if len(lines) <= 1:
            return
        keep = lines[len(lines) // 2 :]
        tmp = self.path + ".trim"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(keep)
        os.replace(tmp, self.path)

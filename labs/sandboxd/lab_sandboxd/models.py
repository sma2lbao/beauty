"""Request models."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class CreateSandbox(BaseModel):
    image: str | None = None
    network: bool = True
    memory_mb: int | None = None
    cpus: float | None = None
    ttl_seconds: int | None = None
    owner: str = Field(default="", max_length=128)
    env: dict[str, str] = Field(default_factory=dict)
    sandbox_id: str | None = None
    egress: dict[str, Any] | None = None


class ExecRequest(BaseModel):
    cmd: str | list[str]
    shell: bool | None = None
    cwd: str = "/workspace"
    env: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: int | None = None
    detach: bool = False


class ExtendRequest(BaseModel):
    ttl_seconds: int

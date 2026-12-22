"""Shared Docker client."""

from __future__ import annotations

import docker

client = docker.from_env(timeout=180)

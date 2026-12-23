"""会话/run 的 repo_ref 快照与继承。"""

from __future__ import annotations

from pathlib import Path

from agent_orchestrator.main import create_app
from fastapi.testclient import TestClient

from tests.conftest import ACCOUNT, _settings, verifier


def _client(tmp_path: Path) -> TestClient:
    app = create_app(_settings(tmp_path, "repo-ref.db"), token_verifier=verifier())
    return TestClient(app)


def test_conversation_repo_ref_is_inherited_by_run(tmp_path: Path) -> None:
    repo_ref = {
        "provider": "github",
        "repository": "octo/hello",
        "ref": "main",
        "path": "/workspace",
    }
    with _client(tmp_path) as client:
        created = client.post(
            "/api/v1/conversations",
            json={"title": "repo task", "repo_ref": repo_ref},
            headers=ACCOUNT,
        )
        assert created.status_code == 201, created.text
        conversation = created.json()
        assert conversation["repo_ref"] == repo_ref
        run = client.post(
            "/api/v1/runs",
            json={
                "title": "repo run",
                "goal": "看看代码",
                "conversation_id": conversation["id"],
            },
            headers=ACCOUNT,
        )
    assert run.status_code == 201, run.text
    assert run.json()["repo_ref"] == repo_ref

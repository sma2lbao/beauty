"""assistant tool_calls 历史参数清洗:坏 JSON 不能把 Ollama 请求打崩。"""

from __future__ import annotations

import litellm
from fastapi.testclient import TestClient


def test_invalid_tool_history_arguments_are_sanitized(
    client: TestClient, monkeypatch
) -> None:
    """坏 JSON 的 assistant tool_calls 历史在进 litellm 前归一成 {}。"""
    captured: dict = {}

    async def fake_acompletion(**kwargs):
        captured.update(kwargs)
        message = type("M", (), {"content": "ok", "tool_calls": None})()
        return type(
            "R", (), {"choices": [type("C", (), {"message": message})()], "usage": None}
        )()

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    resp = client.post(
        "/v1/completions",
        json={
            "messages": [
                {"role": "user", "content": "写文件"},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "write",
                                "arguments": '{"content":"<html>"} extra',
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_1",
                    "content": '{"ok":false,"error":{"code":"tool.invalid_args"}}',
                },
            ]
        },
    )
    assert resp.status_code == 200
    sent = captured["messages"]
    assert sent[1]["tool_calls"][0]["function"]["arguments"] == "{}"

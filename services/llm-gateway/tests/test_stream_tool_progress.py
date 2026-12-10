"""流式工具调用参数进度:生成期间按字数节流转发,不泄露半截调用。

从 test_completions.py 拆出:该文件已到体量上限(RFC-006 R-45,单文件 ≤500 行),
"工具参数生成进度"与"正文/工具调用收尾"是两条独立契约。
"""

import litellm
from fastapi.testclient import TestClient

from tests.test_completions import BODY, _fake_stream, _fragment, _sse_frames


def test_completion_stream_tool_progress_is_throttled(
    client: TestClient, monkeypatch
) -> None:
    """参数跨过 512 字符才再报一帧进度;半截调用始终不外泄。"""
    first = '{"query":"'
    monkeypatch.setattr(
        litellm,
        "acompletion",
        _fake_stream(
            [
                {"tool_calls": [_fragment(0, "call_1", "search_knowledge", first)]},
                {"tool_calls": [_fragment(arguments="x" * 600)]},
                {"tool_calls": [_fragment(arguments="y" * 600)]},
                {"tool_calls": [_fragment(arguments='"}')]},
            ]
        ),
    )
    frames = _sse_frames(client.post("/v1/completions/stream", json=BODY).text)

    progress = [frame["tool_progress"] for frame in frames if "tool_progress" in frame]
    # 首片段必报;之后 600+ 才跨过 512 阈值,各再报一次(最后 2 字符不报)
    assert [item["chars"] for item in progress] == [10, 610, 1210]
    assert all(item["name"] == "search_knowledge" for item in progress)
    assert all(
        "tool_calls" not in frame for frame in frames if "tool_progress" in frame
    )

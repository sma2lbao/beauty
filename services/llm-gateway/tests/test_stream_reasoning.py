"""流式推理内容:reasoning_content 单独成片,不并入正文。

从 test_completions.py 拆出:该文件已到体量上限(RFC-006 R-45,单文件 ≤500 行),
推理内容的增量语义与"正文分片"是两条独立契约,单独成文更清楚。
"""

import litellm
from fastapi.testclient import TestClient

from tests.test_completions import BODY, _fake_stream, _sse_frames


def test_completion_stream_reasoning_is_separate_frame(
    client: TestClient, monkeypatch
) -> None:
    """推理模型的 reasoning_content 单独成片,不并入正文/收尾全文。"""
    monkeypatch.setattr(
        litellm,
        "acompletion",
        _fake_stream(
            [
                {"reasoning_content": "先想"},
                {"reasoning_content": "一下"},
                "答",
                "案",
            ]
        ),
    )
    resp = client.post("/v1/completions/stream", json=BODY)

    assert resp.status_code == 200
    frames = _sse_frames(resp.text)
    assert [frame.get("reasoning") for frame in frames[:-1]] == [
        "先想",
        "一下",
        None,
        None,
    ]
    assert [frame.get("delta") for frame in frames[:-1]] == ["", "", "答", "案"]
    # 收尾片只对账正文:思考内容不进 content
    assert frames[-1]["done"] is True
    assert frames[-1]["content"] == "答案"

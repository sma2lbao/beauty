"""计划结构化:验收标准/预期交付物解析、持久化、编辑重解析与派生继承。"""

from __future__ import annotations

from agent_orchestrator.graph.plan_parse import (
    ExpectedDeliverable,
    merge_acceptance_criteria,
    parse_acceptance_criteria,
    parse_expected_deliverables,
    parse_plan_markdown,
    sanitize_expected_deliverables,
)

from tests.conftest import ACCOUNT, FakeLLM, _client

PLAN_TEXT = """# 执行计划:贪吃蛇小游戏

## 步骤
1. 创建 snake.html 并实现游戏逻辑

## 验收标准
- [ ] 方向键控制蛇移动
- [ ] 吃到食物蛇身增长
- [ ] 撞墙或撞到自己时游戏结束

## 预期交付物
- [必选] snake.html | html | 可直接用浏览器打开的贪吃蛇游戏
- [可选] README.md | markdown | 使用说明
"""

GAME_DELIVERABLE = {
    "filename": "snake.html",
    "kind": "html",
    "description": "可直接用浏览器打开的贪吃蛇游戏",
    "required": True,
}
README_DELIVERABLE = {
    "filename": "README.md",
    "kind": "markdown",
    "description": "使用说明",
    "required": False,
}


def test_parse_plan_markdown_extracts_criteria_and_deliverables() -> None:
    criteria, deliverables = parse_plan_markdown(PLAN_TEXT)
    assert criteria == [
        "方向键控制蛇移动",
        "吃到食物蛇身增长",
        "撞墙或撞到自己时游戏结束",
    ]
    assert [item.as_dict() for item in deliverables] == [
        GAME_DELIVERABLE,
        README_DELIVERABLE,
    ]


def test_parse_ignores_placeholders_and_outside_sections() -> None:
    markdown = """# 执行计划

## 步骤
- [ ] 这不是验收标准

## 验收标准
- [ ] (无显式验收标准)

## 预期交付物
- (无)
"""
    assert parse_acceptance_criteria(markdown) == []
    assert parse_expected_deliverables(markdown) == []


def test_parse_accepts_english_headings_and_lenient_item_forms() -> None:
    markdown = """# Plan

## Acceptance Criteria
- [x] output file exists
- output file exists
1. other criterion

## Deliverables
- [optional] notes.md | Markdown notes
- report.pdf
- 一份完整说明
"""
    criteria, deliverables = parse_plan_markdown(markdown)
    assert criteria == ["output file exists", "other criterion"]
    assert [item.as_dict() for item in deliverables] == [
        {
            "filename": "notes.md",
            "kind": "markdown",
            "description": "Markdown notes",
            "required": False,
        },
        {
            "filename": "report.pdf",
            "kind": "pdf",
            "description": "",
            "required": True,
        },
        {
            "filename": None,
            "kind": "file",
            "description": "一份完整说明",
            "required": True,
        },
    ]


def test_parse_infers_spreadsheet_and_presentation_kinds() -> None:
    markdown = """## 预期交付物
- [必选] summary.xlsx | 数据汇总
- [必选] slides.pptx | 演示稿
- [可选] report.docx | Word 报告
"""
    deliverables = parse_expected_deliverables(markdown)
    assert [item.kind for item in deliverables] == [
        "spreadsheet",
        "presentation",
        "document",
    ]


def test_parse_deliverable_rejects_escaping_filename() -> None:
    markdown = """## 预期交付物
- [必选] ../etc/passwd | file | 越界
"""
    deliverables = parse_expected_deliverables(markdown)
    assert len(deliverables) == 1
    assert deliverables[0].filename is None
    assert deliverables[0].description == "越界"


def test_merge_criteria_preserves_order_and_dedupes() -> None:
    merged = merge_acceptance_criteria(["显式标准", "计划标准"], ["计划标准", "新标准"])
    assert merged == ["显式标准", "计划标准", "新标准"]


def test_sanitize_deliverables_accepts_objects_and_dicts() -> None:
    sanitized = sanitize_expected_deliverables(
        [
            ExpectedDeliverable(filename="a.html", kind="html"),
            {"filename": "./b.png", "kind": "image", "required": False},
            {"filename": "../c", "kind": "unknown", "description": "bad"},
            "not-a-deliverable",
        ]
    )
    assert sanitized == [
        {
            "filename": "a.html",
            "kind": "html",
            "description": "",
            "required": True,
        },
        {
            "filename": "b.png",
            "kind": "image",
            "description": "",
            "required": False,
        },
        {
            "filename": None,
            "kind": "file",
            "description": "bad",
            "required": True,
        },
    ]


def test_plan_persists_criteria_and_deliverables(tmp_path) -> None:
    fake = FakeLLM([PLAN_TEXT])
    with _client(tmp_path, fake) as client:
        created = client.post(
            "/api/v1/runs",
            json={"title": "贪吃蛇", "goal": "帮我写一个贪吃蛇小游戏"},
            headers=ACCOUNT,
        )
        assert created.status_code == 201
        run_id = created.json()["id"]
        assert created.json()["acceptance_criteria"] == []
        assert created.json()["expected_deliverables"] == []
        assert created.json()["verification"] is None

        planned = client.post(f"/api/v1/runs/{run_id}/plan", headers=ACCOUNT)
        assert planned.status_code == 200
        assert planned.json()["status"] == "awaiting_approval"

        run = client.get(f"/api/v1/runs/{run_id}", headers=ACCOUNT).json()
        assert run["acceptance_criteria"] == [
            "方向键控制蛇移动",
            "吃到食物蛇身增长",
            "撞墙或撞到自己时游戏结束",
        ]
        assert run["expected_deliverables"] == [
            GAME_DELIVERABLE,
            README_DELIVERABLE,
        ]


def test_plan_merges_user_criteria_with_parsed_criteria(tmp_path) -> None:
    fake = FakeLLM([PLAN_TEXT])
    with _client(tmp_path, fake) as client:
        created = client.post(
            "/api/v1/runs",
            json={
                "title": "贪吃蛇",
                "goal": "帮我写一个贪吃蛇小游戏",
                "acceptance_criteria": ["显式标准", "方向键控制蛇移动"],
            },
            headers=ACCOUNT,
        )
        run_id = created.json()["id"]
        client.post(f"/api/v1/runs/{run_id}/plan", headers=ACCOUNT)
        run = client.get(f"/api/v1/runs/{run_id}", headers=ACCOUNT).json()
        assert run["acceptance_criteria"] == [
            "显式标准",
            "方向键控制蛇移动",
            "吃到食物蛇身增长",
            "撞墙或撞到自己时游戏结束",
        ]


def test_update_plan_reparses_and_updates_graph_state(tmp_path) -> None:
    edited_plan = """# 修订计划

## 验收标准
- [ ] 新验收标准

## 预期交付物
- [必选] game.html | html | 修订后的游戏页面
"""
    verify_pass = (
        '{"summary": "通过", "verdicts": {"显式标准": true, "新验收标准": true}}'
    )
    fake = FakeLLM([PLAN_TEXT, "执行", verify_pass, "交付正文"])
    with _client(tmp_path, fake) as client:
        created = client.post(
            "/api/v1/runs",
            json={
                "title": "贪吃蛇",
                "goal": "帮我写一个贪吃蛇小游戏",
                "acceptance_criteria": ["显式标准"],
            },
            headers=ACCOUNT,
        )
        run_id = created.json()["id"]
        client.post(f"/api/v1/runs/{run_id}/plan", headers=ACCOUNT)

        patched = client.patch(
            f"/api/v1/runs/{run_id}/plan",
            json={"plan_markdown": edited_plan},
            headers=ACCOUNT,
        )
        assert patched.status_code == 200

        run = client.get(f"/api/v1/runs/{run_id}", headers=ACCOUNT).json()
        # 旧计划解析出的标准被替换,用户显式标准保留并排在最前
        assert run["acceptance_criteria"] == ["显式标准", "新验收标准"]
        assert run["expected_deliverables"] == [
            {
                "filename": "game.html",
                "kind": "html",
                "description": "修订后的游戏页面",
                "required": True,
            }
        ]

        approved = client.post(f"/api/v1/runs/{run_id}/approve", headers=ACCOUNT)
        assert approved.status_code == 200
        assert approved.json()["status"] == "completed"
        # 审批后的 verify 提示词用的是编辑后的验收标准
        verify_prompt = fake.calls[2][1]["content"]
        assert "新验收标准" in verify_prompt
        assert "计划标准" not in verify_prompt


def test_retry_and_fork_inherit_expected_deliverables(tmp_path) -> None:
    # retry:parent 在 execute 失败,子 run 继承计划与预期交付物
    fake = FakeLLM([PLAN_TEXT, "执行"], fail_on_call=2)
    with _client(tmp_path, fake) as client:
        created = client.post(
            "/api/v1/runs",
            json={"title": "贪吃蛇", "goal": "帮我写一个贪吃蛇小游戏"},
            headers=ACCOUNT,
        )
        parent_id = created.json()["id"]
        client.post(f"/api/v1/runs/{parent_id}/plan", headers=ACCOUNT)
        failed = client.post(
            f"/api/v1/runs/{parent_id}/approve", headers=ACCOUNT
        ).json()
        assert failed["status"] == "failed"

        retried = client.post(f"/api/v1/runs/{parent_id}/retry", headers=ACCOUNT)
        assert retried.status_code == 201
        child = retried.json()
        assert child["expected_deliverables"] == [
            GAME_DELIVERABLE,
            README_DELIVERABLE,
        ]

    # fork:完成的 parent 派生新 run,同样继承预期交付物
    verify_pass = '{"summary": "ok", "verdicts": {"计划标准": true}}'
    fork_plan = """# 执行计划

## 验收标准
- [ ] 计划标准

## 预期交付物
- [必选] snake.html | html | 贪吃蛇
"""
    fake_fork = FakeLLM([fork_plan, "执行", verify_pass, "交付"])
    fork_dir = tmp_path / "fork"
    fork_dir.mkdir()
    with _client(fork_dir, fake_fork) as client:
        created = client.post(
            "/api/v1/runs",
            json={"title": "贪吃蛇", "goal": "帮我写一个贪吃蛇小游戏"},
            headers=ACCOUNT,
        )
        parent_id = created.json()["id"]
        client.post(f"/api/v1/runs/{parent_id}/plan", headers=ACCOUNT)
        completed = client.post(
            f"/api/v1/runs/{parent_id}/approve", headers=ACCOUNT
        ).json()
        assert completed["status"] == "completed"

        forked = client.post(f"/api/v1/runs/{parent_id}/fork", json={}, headers=ACCOUNT)
        assert forked.status_code == 201
        assert forked.json()["expected_deliverables"] == [
            {
                "filename": "snake.html",
                "kind": "html",
                "description": "贪吃蛇",
                "required": True,
            }
        ]

from __future__ import annotations

from blog_service.core.reading import estimate_reading_minutes


def test_minimum_one_minute():
    assert estimate_reading_minutes("短句。") == 1


def test_chinese_and_english_combined():
    chinese = "字" * 700  # 350 字/分
    assert estimate_reading_minutes(chinese) == 2
    english = " ".join(["word"] * 440)  # 220 词/分
    assert estimate_reading_minutes(english) == 2


def test_code_blocks_ignored():
    content = "引言。\n\n```ts\n" + "const x = 1\n" * 500 + "```\n"
    assert estimate_reading_minutes(content) == 1

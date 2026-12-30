"""pptx 渲染:python-pptx 生成演示文稿(可选封面 + 每页标题/要点)。"""

from __future__ import annotations

import io
from typing import Any

from pptx import Presentation
from pptx.util import Pt

from tool_service.services.documents.spec import DocumentError


def render(arguments: dict[str, Any]) -> bytes:
    raw_slides = arguments.get("slides")
    if not isinstance(raw_slides, list) or not raw_slides:
        raise DocumentError(
            "tool.invalid_args", "slides 必须是非空数组", "至少提供一页幻灯片"
        )
    presentation = Presentation()
    title = arguments.get("title")
    if isinstance(title, str) and title.strip():
        cover = presentation.slides.add_slide(presentation.slide_layouts[0])
        cover.shapes.title.text = title.strip()
        subtitle = cover.placeholders[1]
        subtitle_text = arguments.get("subtitle")
        subtitle.text = (
            subtitle_text.strip()
            if isinstance(subtitle_text, str) and subtitle_text.strip()
            else ""
        )
    for index, slide_spec in enumerate(raw_slides):
        if not isinstance(slide_spec, dict):
            raise DocumentError("tool.invalid_args", f"slides[{index}] 必须是对象")
        slide_title = str(slide_spec.get("title") or "").strip()
        if not slide_title:
            raise DocumentError(
                "tool.invalid_args", f"slides[{index}].title 必须是非空字符串"
            )
        bullets = slide_spec.get("bullets") or []
        if not isinstance(bullets, list):
            raise DocumentError(
                "tool.invalid_args", f"slides[{index}].bullets 必须是数组"
            )
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = slide_title
        body = slide.placeholders[1]
        text_frame = body.text_frame
        text_frame.clear()
        items = [str(item) for item in bullets if str(item).strip()]
        if not items:
            continue
        for item_index, item in enumerate(items):
            paragraph = (
                text_frame.paragraphs[0]
                if item_index == 0
                else text_frame.add_paragraph()
            )
            paragraph.text = item
            paragraph.level = 0
            for run in paragraph.runs:
                run.font.size = Pt(18 if len(items) <= 6 else 14)
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()

"""pptx 渲染:纯标准库生成最小可用 OOXML 演示文稿(无第三方依赖)。

输出是可被 PowerPoint / LibreOffice / python-pptx 打开的标准 pptx 包:
presentation + slideMaster + slideLayout + theme + 每页 slide。文本全部转义,
封面(可选 title/subtitle)与内容页(标题 + 要点)均使用显式文本框,不依赖模板
占位符,因此空白模板也能稳定渲染。
"""

from __future__ import annotations

import io
import zipfile
from typing import Any
from xml.sax.saxutils import escape

from tool_service.services.documents.spec import DocumentError

# 16:9 画布(EMU:1 英寸 = 914400)
SLIDE_CX = 12192000
SLIDE_CY = 6858000

NS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SLIDE_REL_TYPE = f"{OFFICE_REL}/slide"
SLIDE_LAYOUT_REL_TYPE = f"{OFFICE_REL}/slideLayout"
SLIDE_MASTER_REL_TYPE = f"{OFFICE_REL}/slideMaster"
THEME_REL_TYPE = f"{OFFICE_REL}/theme"
PRESENTATION_REL_TYPE = f"{OFFICE_REL}/officeDocument"

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/ppt/presentation.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.presentationml.'
    'presentation.main+xml"/>'
    '<Override PartName="/ppt/slideMasters/slideMaster1.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.presentationml.'
    'slideMaster+xml"/>'
    '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.presentationml.'
    'slideLayout+xml"/>'
    '<Override PartName="/ppt/theme/theme1.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
    "{slides}"
    "</Types>"
)

ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<Relationships xmlns="{PKG_REL}">'
    f'<Relationship Id="rId1" Type="{PRESENTATION_REL_TYPE}" '
    'Target="ppt/presentation.xml"/>'
    "</Relationships>"
)

SLIDE_MASTER = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f"<p:sldMaster {NS}>"
    '<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/>'
    "</p:bgRef></p:bg><p:spTree>"
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/>'
    '</p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/>'
    '<a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/>'
    "</a:xfrm></p:grpSpPr></p:spTree></p:cSld>"
    '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
    'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
    'accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
    '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/>'
    "</p:sldLayoutIdLst>"
    '<p:txStyles><p:titleStyle><a:lvl1pPr algn="ctr">'
    '<a:defRPr sz="4400"/></a:lvl1pPr></p:titleStyle>'
    '<p:bodyStyle><a:lvl1pPr><a:defRPr sz="2800"/></a:lvl1pPr></p:bodyStyle>'
    '<p:otherStyle><a:lvl1pPr><a:defRPr sz="1800"/></a:lvl1pPr></p:otherStyle>'
    "</p:txStyles></p:sldMaster>"
)

SLIDE_MASTER_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<Relationships xmlns="{PKG_REL}">'
    f'<Relationship Id="rId1" Type="{SLIDE_LAYOUT_REL_TYPE}" '
    'Target="../slideLayouts/slideLayout1.xml"/>'
    f'<Relationship Id="rId2" Type="{THEME_REL_TYPE}" '
    'Target="../theme/theme1.xml"/>'
    "</Relationships>"
)

SLIDE_LAYOUT = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<p:sldLayout {NS} type="blank" preserve="1">'
    '<p:cSld name="Blank"><p:spTree>'
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/>'
    '</p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/>'
    '<a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/>'
    "</a:xfrm></p:grpSpPr></p:spTree></p:cSld>"
    "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
)

SLIDE_LAYOUT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<Relationships xmlns="{PKG_REL}">'
    f'<Relationship Id="rId1" Type="{SLIDE_MASTER_REL_TYPE}" '
    'Target="../slideMasters/slideMaster1.xml"/>'
    "</Relationships>"
)

THEME = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'name="Office Theme"><a:themeElements>'
    '<a:clrScheme name="Office">'
    '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
    '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
    '<a:dk2><a:srgbClr val="44546A"/></a:dk2>'
    '<a:lt2><a:srgbClr val="E7E6E6"/></a:lt2>'
    '<a:accent1><a:srgbClr val="4472C4"/></a:accent1>'
    '<a:accent2><a:srgbClr val="ED7D31"/></a:accent2>'
    '<a:accent3><a:srgbClr val="A5A5A5"/></a:accent3>'
    '<a:accent4><a:srgbClr val="FFC000"/></a:accent4>'
    '<a:accent5><a:srgbClr val="5B9BD5"/></a:accent5>'
    '<a:accent6><a:srgbClr val="70AD47"/></a:accent6>'
    '<a:hlink><a:srgbClr val="0563C1"/></a:hlink>'
    '<a:folHlink><a:srgbClr val="954F72"/></a:folHlink>'
    "</a:clrScheme>"
    '<a:fontScheme name="Office">'
    '<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/>'
    '<a:cs typeface=""/></a:majorFont>'
    '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/>'
    '<a:cs typeface=""/></a:minorFont>'
    "</a:fontScheme>"
    '<a:fmtScheme name="Office">'
    "<a:fillStyleLst>"
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    "</a:fillStyleLst>"
    "<a:lnStyleLst>"
    '<a:ln w="6350"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
    '<a:ln w="12700"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
    '<a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
    "</a:lnStyleLst>"
    "<a:effectStyleLst>"
    "<a:effectStyle><a:effectLst/></a:effectStyle>"
    "<a:effectStyle><a:effectLst/></a:effectStyle>"
    "<a:effectStyle><a:effectLst/></a:effectStyle>"
    "</a:effectStyleLst>"
    "<a:bgFillStyleLst>"
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    "</a:bgFillStyleLst>"
    "</a:fmtScheme></a:themeElements></a:theme>"
)

_GROUP_PROPS = (
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/>'
    '</p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/>'
    '<a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/>'
    "</a:xfrm></p:grpSpPr>"
)


def _paragraphs_xml(
    lines: list[str],
    *,
    size: int,
    bold: bool = False,
    bullets: bool = False,
    align: str | None = None,
) -> str:
    parts: list[str] = []
    for line in lines:
        ppr = ""
        if bullets:
            ppr = '<a:pPr marL="342900" indent="-342900"><a:buChar char="•"/></a:pPr>'
        elif align:
            ppr = f'<a:pPr algn="{align}"/>'
        bold_attr = ' b="1"' if bold else ""
        parts.append(
            f"<a:p>{ppr}<a:r>"
            f'<a:rPr lang="zh-CN" sz="{size}"{bold_attr} dirty="0"/>'
            f"<a:t>{escape(line)}</a:t></a:r></a:p>"
        )
    return "".join(parts)


def _text_box(
    shape_id: int,
    name: str,
    *,
    x: int,
    y: int,
    cx: int,
    cy: int,
    paragraphs: str,
) -> str:
    return (
        "<p:sp><p:nvSpPr>"
        f'<p:cNvPr id="{shape_id}" name="{name}"/>'
        '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/>'
        f'<a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        '<p:txBody><a:bodyPr wrap="square" anchor="t"/><a:lstStyle/>'
        f"{paragraphs}</p:txBody></p:sp>"
    )


def _slide_xml(shapes: list[str]) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<p:sld {NS}><p:cSld><p:spTree>{_GROUP_PROPS}"
        + "".join(shapes)
        + "</p:spTree></p:cSld>"
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"
    )


def _cover_slide(title: str, subtitle: str) -> str:
    shapes = [
        _text_box(
            2,
            "Title",
            x=1371600,
            y=1828800,
            cx=9448800,
            cy=1463040,
            paragraphs=_paragraphs_xml([title], size=4000, bold=True, align="ctr"),
        )
    ]
    if subtitle:
        shapes.append(
            _text_box(
                3,
                "Subtitle",
                x=1371600,
                y=3474720,
                cx=9448800,
                cy=914400,
                paragraphs=_paragraphs_xml([subtitle], size=2000, align="ctr"),
            )
        )
    return _slide_xml(shapes)


def _content_slide(title: str, bullets: list[str]) -> str:
    shapes = [
        _text_box(
            2,
            "Title",
            x=548640,
            y=365760,
            cx=11094720,
            cy=1097280,
            paragraphs=_paragraphs_xml([title], size=3200, bold=True),
        )
    ]
    if bullets:
        body_size = 1800 if len(bullets) <= 6 else 1400
        shapes.append(
            _text_box(
                3,
                "Content",
                x=731520,
                y=1645920,
                cx=10728960,
                cy=4754880,
                paragraphs=_paragraphs_xml(bullets, size=body_size, bullets=True),
            )
        )
    return _slide_xml(shapes)


def _slide_rels() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_REL}">'
        f'<Relationship Id="rId1" Type="{SLIDE_LAYOUT_REL_TYPE}" '
        'Target="../slideLayouts/slideLayout1.xml"/>'
        "</Relationships>"
    )


def _content_type_overrides(count: int) -> str:
    return "".join(
        f'<Override PartName="/ppt/slides/slide{index}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.'
        'presentationml.slide+xml"/>'
        for index in range(1, count + 1)
    )


def _presentation_xml(slide_count: int) -> str:
    slide_ids = "".join(
        f'<p:sldId id="{255 + index}" r:id="rId{index + 1}"/>'
        for index in range(1, slide_count + 1)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<p:presentation {NS}>"
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/>'
        "</p:sldMasterIdLst>"
        f"<p:sldIdLst>{slide_ids}</p:sldIdLst>"
        f'<p:sldSz cx="{SLIDE_CX}" cy="{SLIDE_CY}"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        "</p:presentation>"
    )


def _presentation_rels(slide_count: int) -> str:
    rels = [
        f'<Relationship Id="rId1" Type="{SLIDE_MASTER_REL_TYPE}" '
        'Target="slideMasters/slideMaster1.xml"/>'
    ]
    for index in range(1, slide_count + 1):
        rels.append(
            f'<Relationship Id="rId{index + 1}" Type="{SLIDE_REL_TYPE}" '
            f'Target="slides/slide{index}.xml"/>'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_REL}">' + "".join(rels) + "</Relationships>"
    )


def render(arguments: dict[str, Any]) -> bytes:
    raw_slides = arguments.get("slides")
    if not isinstance(raw_slides, list) or not raw_slides:
        raise DocumentError(
            "tool.invalid_args", "slides 必须是非空数组", "至少提供一页幻灯片"
        )
    slides: list[str] = []
    title = arguments.get("title")
    if isinstance(title, str) and title.strip():
        subtitle = arguments.get("subtitle")
        slides.append(
            _cover_slide(
                title.strip(),
                subtitle.strip()
                if isinstance(subtitle, str) and subtitle.strip()
                else "",
            )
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
        items = [str(item) for item in bullets if str(item).strip()]
        slides.append(_content_slide(slide_title, items))

    count = len(slides)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            CONTENT_TYPES.format(slides=_content_type_overrides(count)),
        )
        archive.writestr("_rels/.rels", ROOT_RELS)
        archive.writestr("ppt/presentation.xml", _presentation_xml(count))
        archive.writestr("ppt/_rels/presentation.xml.rels", _presentation_rels(count))
        archive.writestr("ppt/slideMasters/slideMaster1.xml", SLIDE_MASTER)
        archive.writestr(
            "ppt/slideMasters/_rels/slideMaster1.xml.rels", SLIDE_MASTER_RELS
        )
        archive.writestr("ppt/slideLayouts/slideLayout1.xml", SLIDE_LAYOUT)
        archive.writestr(
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels", SLIDE_LAYOUT_RELS
        )
        archive.writestr("ppt/theme/theme1.xml", THEME)
        for index, slide_xml in enumerate(slides, start=1):
            archive.writestr(f"ppt/slides/slide{index}.xml", slide_xml)
            archive.writestr(f"ppt/slides/_rels/slide{index}.xml.rels", _slide_rels())
    return buffer.getvalue()

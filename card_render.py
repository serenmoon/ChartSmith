# Copyright (c) 2026 Bb18273645.
# SPDX-License-Identifier: AGPL-3.0-or-later
# 本作品以 AGPL-3.0-or-later 授权；闭源商业使用需另行取得商业许可，详见 COMMERCIAL-LICENSE.md。
"""QQ / Telegram 等 IM 的 cards / stack 本地渲染。

与 ``render.py`` 的流程图不同，这里按手机聊天宽度（360 逻辑 px）排版：

* 透明底 RGBA，外层大圆角只露出 8 逻辑 px 的透明安全边；
* 蓝 / 绿 / 紫低饱和步骤卡，文字保持不透明底以保证任意聊天壁纸上可读；
* 动态高度、紧凑裁切，默认 2 倍像素输出 720px 宽。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

try:  # 包内相对导入 / 脚本兜底
    from . import render as _render
except ImportError:
    import render as _render


def _hex(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


# 与 views/cards/style.css 的浅色 token 保持一致。
PALETTE: dict[str, dict[str, str]] = {
    "blue": {"fill": "#EEF4FA", "border": "#C8D9E8", "ink": "#243C53", "deep": "#4B7298"},
    "green": {"fill": "#EDF5F1", "border": "#C7DDD4", "ink": "#243E37", "deep": "#427768"},
    "purple": {"fill": "#F2EFF8", "border": "#D8D0E7", "ink": "#392F50", "deep": "#6A5A93"},
    "amber": {"fill": "#FBF5EA", "border": "#E7D8BA", "ink": "#5A4320", "deep": "#8A6A2F"},
    "rose": {"fill": "#FAF0EF", "border": "#E7CECA", "ink": "#5C3338", "deep": "#995C61"},
    "neutral": {"fill": "#F4F6F9", "border": "#D9E0E9", "ink": "#243144", "deep": "#68788C"},
}

WHITE = (255, 255, 255)
OUTER_FILL = (255, 255, 255)
OUTER_BORDER = _hex("#E2E8F0")
MUTED = _hex("#5C6C80")
LINK = _hex("#7C8DA3")
PILL_FILL = _hex("#F8FAFC")
PILL_BORDER = _hex("#E2E8F0")
PILL_TEXT = _hex("#526277")
NOTE_FILL = _hex("#F7F9FC")
NOTE_BORDER = _hex("#E2E8F0")
TABLE_LINE = _hex("#E5E7EB")

# 逻辑 px
CANVAS_W = 360
OUT_MARGIN = 8
OUT_W = 344
OUT_RADIUS = 18
OUT_PAD = 12
CONTENT_X = OUT_MARGIN + OUT_PAD
CONTENT_W = OUT_W - OUT_PAD * 2
PAD_TOP = 14
PAD_BOTTOM = 14
STEP_RADIUS = 14
STEP_PAD_X = 14
STEP_PAD_Y = 13
TILE_RADIUS = 14
TILE_PAD = 12


def _rgb(tone: str) -> dict[str, tuple[int, int, int]]:
    palette = PALETTE.get(tone) or PALETTE["blue"]
    return {key: _hex(value) for key, value in palette.items()}


def _wrap_text(
    metrics: _render.TextMetrics,
    oversample: int,
    text: str,
    size: float,
    bold: bool,
    max_width: float,
    max_lines: int,
) -> list[str]:
    """按最大宽度折行；支持中英文混排，超出最大行数时补省略号。"""
    if not text:
        return []
    font = metrics.font(size, bold)
    max_px = max_width * oversample
    lines: list[str] = []
    current = ""
    for ch in text:
        trial = current + ch
        if not current or font.getlength(trial) <= max_px:
            current = trial
            continue
        cut = current.rfind(" ")
        if cut > 0 and ch != " ":
            lines.append(current[:cut].rstrip())
            current = current[cut + 1 :].lstrip() + ch
        else:
            lines.append(current.rstrip())
            current = ch.lstrip()
    if current:
        lines.append(current.rstrip())
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        ellipsis = "…"
        while last and font.getlength(last + ellipsis) > max_px:
            last = last[:-1]
        lines[-1] = last.rstrip() + ellipsis
    return lines


def _fit_text(
    metrics: _render.TextMetrics,
    oversample: int,
    text: str,
    size: float,
    max_width: float,
) -> str:
    """单行截断（用于连接器标签）。"""
    if not text:
        return ""
    font = metrics.font(size)
    max_px = max_width * oversample
    if font.getlength(text) <= max_px:
        return text
    result = text
    while result and font.getlength(result + "…") > max_px:
        result = result[:-1]
    return result.rstrip() + "…"


def render_cards(
    cards: dict,
    out_path: str | Path,
    font_path: str | None = None,
    scale: int = 2,
    max_width: int | None = 2048,
    max_height: int | None = 3200,
) -> Path:
    """把 ``cards.normalize_cards`` 的结果渲染成透明底 PNG。

    Args:
        cards: 规范化后的卡片内容模型。
        out_path: 输出 PNG 路径。
        font_path: 可选中文字体路径。
        scale: 输出像素倍率（默认 2 → 720px 宽）。
        max_width: 输出宽度上限，超出时等比缩小。
        max_height: 输出高度上限，超出时等比缩小。

    Returns:
        实际写入的路径。
    """
    steps = cards.get("steps") or []
    if not steps:
        raise ValueError("没有可渲染的卡片")

    scale = max(1, min(3, int(scale)))
    # 内部画得更大再降采样，圆角、三角箭头和文字边缘更平滑
    oversample = max(2, scale * 2)
    metrics = _render.TextMetrics(oversample, font_path)

    def wrap(
        text: str,
        size: float,
        bold: bool,
        max_width: float,
        max_lines: int,
    ) -> list[str]:
        return _wrap_text(metrics, oversample, text, size, bold, max_width, max_lines)

    title_lines = wrap(cards.get("title") or "", 20, True, CONTENT_W, 3)
    subtitle_lines = wrap(cards.get("subtitle") or "", 13, False, CONTENT_W, 2)
    header_h = len(title_lines) * 26
    if subtitle_lines:
        header_h += 4 + len(subtitle_lines) * 19

    outer_y = OUT_MARGIN
    cursor_y = outer_y + PAD_TOP + header_h
    if steps:
        cursor_y += 12

    mode = cards.get("mode") or "stack"
    stack_cards: list[dict] = []
    connectors: list[dict] = []
    tiles: list[dict] = []

    if mode == "stack":
        text_w = CONTENT_W - STEP_PAD_X * 2
        prev_bottom = None
        for index, step in enumerate(steps):
            t_lines = wrap(step.get("title") or "", 16, True, text_w, 3)
            d_lines = wrap(step.get("desc") or "", 13, False, text_w, 4)
            body_h = len(t_lines) * 22 + (4 + len(d_lines) * 19 if d_lines else 0)
            card_h = max(58, body_h + STEP_PAD_Y * 2)
            if prev_bottom is not None:
                gap = 32 if stack_cards and steps[index - 1].get("link") else 28
                connectors.append(
                    {
                        "y0": prev_bottom,
                        "y1": prev_bottom + gap,
                        "link": steps[index - 1].get("link") or "",
                    }
                )
                cursor_y = prev_bottom + gap
            stack_cards.append(
                {
                    "step": step,
                    "y": cursor_y,
                    "h": card_h,
                    "title_lines": t_lines,
                    "desc_lines": d_lines,
                }
            )
            prev_bottom = cursor_y + card_h
            cursor_y += card_h
    else:
        gap_x, gap_y = 12, 10
        tile_w = (CONTENT_W - gap_x) / 2
        text_w = tile_w - TILE_PAD * 2
        row: list[dict] = []
        row_y = cursor_y
        row_bottom = cursor_y
        for index, step in enumerate(steps):
            t_lines = wrap(step.get("title") or "", 15, True, text_w, 2)
            d_lines = wrap(step.get("desc") or "", 13, False, text_w, 3)
            body_h = len(t_lines) * 21 + (6 + len(d_lines) * 18 if d_lines else 0)
            tile_h = max(70, body_h + TILE_PAD * 2)
            tile = {
                "step": step,
                "x": CONTENT_X + len(row) * (tile_w + gap_x),
                "y": row_y,
                "w": tile_w,
                "h": tile_h,
                "title_lines": t_lines,
                "desc_lines": d_lines,
            }
            row.append(tile)
            if len(row) == 2:
                row_h = max(item["h"] for item in row)
                for item in row:
                    item["h"] = row_h
                tiles.extend(row)
                row_bottom = row_y + row_h
                row_y += row_h + gap_y
                row = []
        if row:
            tiles.extend(row)
            row_bottom = row_y + max(item["h"] for item in row)
        cursor_y = row_bottom

    # 可选表格（与截图里的「概念 / 含义」一致）
    table_blocks: list[dict] = []
    raw_table = cards.get("table")
    if raw_table and raw_table.get("headers"):
        headers = raw_table["headers"]
        col_count = len(headers)
        if col_count == 2:
            fractions = [0.36, 0.64]
        else:
            fractions = [1.0 / col_count] * col_count
        col_widths = [CONTENT_W * fraction for fraction in fractions]
        cursor_y += 14
        header_cells = [
            wrap(header, 13, True, col_width - 12, 2) for header, col_width in zip(headers, col_widths)
        ]
        header_h_rows = max((len(cell) for cell in header_cells), default=1) * 19 + 14
        table_blocks.append(
            {
                "kind": "header",
                "y": cursor_y,
                "h": header_h_rows,
                "cells": header_cells,
                "bold": True,
                "col_widths": col_widths,
            }
        )
        cursor_y += header_h_rows
        for row in raw_table.get("rows") or []:
            cells = [
                wrap(str(row[i]) if i < len(row) else "", 13, False, col_width - 12, 3)
                for i, col_width in enumerate(col_widths)
            ]
            row_h = max((len(cell) for cell in cells), default=1) * 19 + 14
            table_blocks.append(
                {
                    "kind": "row",
                    "y": cursor_y,
                    "h": row_h,
                    "cells": cells,
                    "bold": False,
                    "col_widths": col_widths,
                }
            )
            cursor_y += row_h

    note_lines: list[str] = []
    note_y = cursor_y
    note_h = 0
    if cards.get("note"):
        note_lines = wrap(cards["note"], 12, False, CONTENT_W - 20, 2)
        note_h = len(note_lines) * 18 + 12
        note_y = cursor_y + 10
        cursor_y = note_y + note_h

    outer_bottom = cursor_y + PAD_BOTTOM
    outer_h = outer_bottom - outer_y
    canvas_h = outer_bottom + OUT_MARGIN

    canvas = Image.new("RGBA", (CANVAS_W * oversample, canvas_h * oversample), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    def px(value: float) -> float:
        return value * oversample

    def rect(x: float, y: float, w: float, h: float, radius: float,
             fill: tuple[int, int, int], outline: tuple[int, int, int] | None = None) -> None:
        draw.rounded_rectangle(
            [px(x), px(y), px(x + w), px(y + h)],
            radius=px(radius),
            fill=fill,
            outline=outline,
            width=max(1, round(oversample)) if outline else 0,
        )

    # 外层白卡：透明只留在圆角与 8px 安全边
    rect(OUT_MARGIN, outer_y, OUT_W, outer_h, OUT_RADIUS, OUTER_FILL, OUTER_BORDER)

    # 标题与副标题（左对齐）
    text_y = outer_y + PAD_TOP
    for i, line in enumerate(title_lines):
        draw.text(
            (px(CONTENT_X), px(text_y + i * 26 + 13)),
            line,
            font=metrics.font(20, True),
            fill=_rgb("neutral")["ink"],
            anchor="lm",
        )
    if subtitle_lines:
        sub_top = text_y + len(title_lines) * 26 + 4
        for i, line in enumerate(subtitle_lines):
            draw.text(
                (px(CONTENT_X), px(sub_top + i * 19 + 9.5)),
                line,
                font=metrics.font(13),
                fill=MUTED,
                anchor="lm",
            )

    # 连接器先画，之后卡片盖住线端
    axis_x = OUT_MARGIN + OUT_W / 2
    arrow_w, arrow_h = 10, 8
    for connector in connectors:
        y0, y1 = connector["y0"], connector["y1"]
        top_y = y0 + 4
        tip_y = y1 - 4
        if tip_y <= top_y:
            continue
        shaft_end = max(top_y, tip_y - arrow_h)
        draw.line(
            [(px(axis_x), px(top_y)), (px(axis_x), px(shaft_end))],
            fill=LINK,
            width=max(1, round(2 * oversample)),
        )
        draw.polygon(
            [
                (px(axis_x), px(tip_y)),
                (px(axis_x - arrow_w / 2), px(tip_y - arrow_h)),
                (px(axis_x + arrow_w / 2), px(tip_y - arrow_h)),
            ],
            fill=LINK,
        )
        link = connector.get("link") or ""
        if link:
            link_font = metrics.font(12)
            max_label_w = (OUT_MARGIN + OUT_W - OUT_PAD) - (axis_x + 12) - 16
            fitted = _fit_text(metrics, oversample, link, 12, max(24, max_label_w))
            label_w = link_font.getlength(fitted) / oversample + 16
            label_x = axis_x + 12
            label_x = min(label_x, OUT_MARGIN + OUT_W - OUT_PAD - label_w)
            label_y = (y0 + y1) / 2
            rect(label_x, label_y - 12, label_w, 24, 12, PILL_FILL, PILL_BORDER)
            draw.text(
                (px(label_x + label_w / 2), px(label_y)),
                fitted,
                font=link_font,
                fill=PILL_TEXT,
                anchor="mm",
            )

    # stack 卡片
    for card in stack_cards:
        step = card["step"]
        palette = _rgb(step.get("tone") or "blue")
        y, h = card["y"], card["h"]
        rect(CONTENT_X, y, CONTENT_W, h, STEP_RADIUS, palette["fill"], palette["border"])
        t_lines = card["title_lines"]
        d_lines = card["desc_lines"]
        title_block = len(t_lines) * 22
        desc_block = 4 + len(d_lines) * 19 if d_lines else 0
        start_y = y + (h - title_block - desc_block) / 2
        center_x = CONTENT_X + CONTENT_W / 2
        for i, line in enumerate(t_lines):
            draw.text(
                (px(center_x), px(start_y + i * 22 + 11)),
                line,
                font=metrics.font(16, True),
                fill=palette["ink"],
                anchor="mm",
            )
        for i, line in enumerate(d_lines):
            draw.text(
                (px(center_x), px(start_y + title_block + 4 + i * 19 + 9.5)),
                line,
                font=metrics.font(13),
                fill=MUTED,
                anchor="mm",
            )

    # cards 网格
    for tile in tiles:
        step = tile["step"]
        palette = _rgb(step.get("tone") or "blue")
        rect(
            tile["x"],
            tile["y"],
            tile["w"],
            tile["h"],
            TILE_RADIUS,
            palette["fill"],
            palette["border"],
        )
        left = tile["x"] + TILE_PAD
        top = tile["y"] + TILE_PAD
        for i, line in enumerate(tile["title_lines"]):
            draw.text(
                (px(left), px(top + i * 21 + 10.5)),
                line,
                font=metrics.font(15, True),
                fill=palette["ink"],
                anchor="lm",
            )
        desc_top = top + len(tile["title_lines"]) * 21 + 6
        for i, line in enumerate(tile["desc_lines"]):
            draw.text(
                (px(left), px(desc_top + i * 18 + 9)),
                line,
                font=metrics.font(13),
                fill=MUTED,
                anchor="lm",
            )

    # 可选表格
    for block in table_blocks:
        x = CONTENT_X
        y, h = block["y"], block["h"]
        for i, cell_lines in enumerate(block["cells"]):
            cell_x = x + sum(block["col_widths"][:i])
            for line_index, line in enumerate(cell_lines):
                draw.text(
                    (px(cell_x + 6), px(y + 7 + line_index * 19 + 9.5)),
                    line,
                    font=metrics.font(13, block["bold"]),
                    fill=_rgb("neutral")["ink"],
                    anchor="lm",
                )
            if i:
                separator_x = cell_x
                draw.line(
                    [(px(separator_x), px(y + 7)), (px(separator_x), px(y + h - 7))],
                    fill=TABLE_LINE,
                    width=max(1, round(oversample)),
                )
        draw.line(
            [(px(x), px(y + h)), (px(x + CONTENT_W), px(y + h))],
            fill=TABLE_LINE,
            width=max(1, round(oversample)),
        )

    # 底部说明胶囊
    if note_lines:
        text_w_max = max(
            metrics.font(12).getlength(line) / oversample for line in note_lines
        )
        pill_w = min(CONTENT_W, max(40, text_w_max + 20))
        rect(CONTENT_X, note_y, pill_w, note_h, 12, NOTE_FILL, NOTE_BORDER)
        for i, line in enumerate(note_lines):
            draw.text(
                (px(CONTENT_X + 10), px(note_y + 6 + i * 18 + 9)),
                line,
                font=metrics.font(12),
                fill=MUTED,
                anchor="lm",
            )

    # 预乘 alpha 降采样，避免透明边缘出现黑 / 白晕
    final_size = (CANVAS_W * scale, canvas_h * scale)
    canvas = _downsample_rgba(canvas, final_size)
    canvas = _fit_canvas(canvas, max_width, max_height)

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(target, format="PNG", optimize=True)
    return target


def _downsample_rgba(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """以预乘 alpha 缩放 RGBA，避免透明边缘白边 / 黑晕。"""
    if image.size == size:
        return image
    return (
        image.convert("RGBa")
        .resize(size, Image.Resampling.LANCZOS)
        .convert("RGBA")
    )


def _fit_canvas(
    canvas: Image.Image,
    max_width: int | None,
    max_height: int | None,
) -> Image.Image:
    limit_w = int(max_width) if max_width else 0
    limit_h = int(max_height) if max_height else 0
    width, height = canvas.size
    ratios = [
        limit / size
        for limit, size in ((limit_w, width), (limit_h, height))
        if limit and size > limit
    ]
    if not ratios:
        return canvas
    factor = min(ratios)
    new_size = (max(1, round(width * factor)), max(1, round(height * factor)))
    return _downsample_rgba(canvas, new_size)


def image_size(path: str | Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


__all__ = ["PALETTE", "image_size", "render_cards"]

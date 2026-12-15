# Copyright (c) 2026 Bb18273645.
# SPDX-License-Identifier: AGPL-3.0-or-later
# 本作品以 AGPL-3.0-or-later 授权；闭源商业使用需另行取得商业许可，详见 COMMERCIAL-LICENSE.md。
"""卡片 / 步骤卡的数据契约、校验与 ChatUI 负载。

同一份 ``mode: stack`` / ``mode: cards`` 结构会分别交给：

* ``card_render.py``：给 QQ / Telegram 等 IM 渲染透明底 PNG；
* ``views/cards/``：给 AstrBot ChatUI 渲染原生 HTML 卡片。

本模块只依赖标准库，可脱离 Pillow 和 AstrBot 单独测试。
"""

from __future__ import annotations

from typing import Any

try:  # AstrBot 以包内相对导入加载插件
    from . import layout as _layout
except ImportError:  # 直接运行测试 / 脚本
    import layout as _layout

CARD_MODES = ("stack", "cards")
TONE_CYCLE = ("blue", "green", "purple")
TONE_MAP = {
    "blue": "blue",
    "green": "green",
    "purple": "purple",
    "amber": "amber",
    "rose": "rose",
    "neutral": "neutral",
    "info": "blue",
    "success": "green",
    "brand": "purple",
    "warn": "amber",
    "error": "rose",
}

MAX_TABLE_COLS = 3
MAX_TABLE_ROWS = 8


def resolve_mode(spec: dict) -> str:
    """返回 ``diagram`` / ``stack`` / ``cards``；未知取值直接报错。"""
    raw = spec.get("mode")
    if raw is None:
        raw = spec.get("layout")
    mode = str(raw or "diagram").strip().lower()
    if mode in ("", "diagram", "flow", "flowchart"):
        return "diagram"
    if mode in ("stack", "steps"):
        return "stack"
    if mode in ("cards", "card", "grid"):
        return "cards"
    raise ValueError("mode 只支持 diagram / stack / cards")


def _plain(value: object) -> str:
    """压成单行并清理字体里没有字形的 emoji。"""
    return _layout._plain(value)


def normalize_cards(spec: dict, max_items: int = 12) -> dict:
    """校验并规范化 stack / cards 结构。

    Args:
        spec: 模型传入的结构，支持 ``steps`` 或与流程图兼容的 ``nodes``。
        max_items: 最多展示多少张卡片，超出部分写入 ``note`` 而不是静默丢弃。

    Returns:
        供渲染器与 ChatUI 共用的一份内容模型。

    Raises:
        ValueError: 卡片数据为空、mode 不支持，或 stack/cards 携带了不兼容的连线。
    """
    mode = resolve_mode(spec)
    if mode == "diagram":
        raise ValueError("normalize_cards 只接受 mode=stack / cards")

    max_items = max(1, int(max_items))
    raw_items = spec.get("steps")
    if not isinstance(raw_items, list):
        raw_items = spec.get("nodes")
    if not isinstance(raw_items, list):
        raw_items = []

    title_limit = 48
    if mode == "stack":
        item_title_limit, item_desc_limit, link_limit = 48, 80, 16
    else:
        item_title_limit, item_desc_limit, link_limit = 16, 32, 0

    truncated_fields = 0
    notes: list[str] = []
    raw_note = _plain(spec.get("note") or "")
    if raw_note:
        notes.append(raw_note[:120])

    def clip(value: object, limit: int) -> str:
        nonlocal truncated_fields
        text = _plain(value)
        if len(text) > limit:
            truncated_fields += 1
            return text[: max(1, limit - 1)] + "…"
        return text

    items: list[dict] = []
    step_ids: list[str] = []
    for index, raw in enumerate(raw_items[:max_items]):
        if not isinstance(raw, dict):
            continue
        title = _plain(
            raw.get("title")
            or raw.get("label")
            or raw.get("name")
            or raw.get("id")
            or (f"步骤 {index + 1}" if mode == "stack" else f"卡片 {index + 1}")
        )
        desc = _plain(
            raw.get("desc")
            or raw.get("description")
            or raw.get("sub")
            or raw.get("sublabel")
            or ""
        )
        raw_tone = str(raw.get("tone") or "").strip().lower()
        tone = TONE_MAP.get(raw_tone) or TONE_CYCLE[index % len(TONE_CYCLE)]
        step_ids.append(str(raw.get("id") or f"s{index + 1}"))
        items.append(
            {
                "title": clip(title or f"步骤 {index + 1}", item_title_limit),
                "desc": clip(desc, item_desc_limit) if desc else "",
                "tone": tone,
                "link": "",
            }
        )

    if not items:
        raise ValueError("没有可展示的卡片内容：请提供 steps 或 nodes")

    omitted_items = max(0, len(raw_items) - max_items)
    if omitted_items:
        notes.append(f"已省略 {omitted_items} 项")

    id_to_index = {step_id: index for index, step_id in enumerate(step_ids)}
    raw_edges = spec.get("edges") or []
    if not isinstance(raw_edges, list):
        raw_edges = []
    if raw_edges:
        if mode == "cards":
            raise ValueError("cards 模式不支持连线；有分支/回边请用 mode=diagram，顺序步骤用 mode=stack")
        links: dict[int, str] = {}
        for raw_edge in raw_edges:
            if not isinstance(raw_edge, dict):
                continue
            src = str(raw_edge.get("from") or "")
            dst = str(raw_edge.get("to") or "")
            src_index = id_to_index.get(src)
            dst_index = id_to_index.get(dst)
            if src_index is None or dst_index is None or dst_index != src_index + 1:
                raise ValueError(
                    "stack 只支持按顺序连接相邻步骤；有分支或回边请改用 mode=diagram"
                )
            label = clip(raw_edge.get("label") or "", link_limit)
            if label:
                links[src_index] = label
        for index, label in links.items():
            items[index]["link"] = label

    if mode == "stack":
        for index, raw in enumerate(raw_items[:max_items]):
            if index >= len(items) or not isinstance(raw, dict):
                continue
            if items[index]["link"]:
                continue
            raw_link = raw.get("link") or raw.get("connector") or ""
            if raw_link:
                items[index]["link"] = clip(raw_link, link_limit)

    table = _normalize_table(spec.get("table"), clip, notes)

    final_title = clip(
        spec.get("title") or ("步骤卡片" if mode == "stack" else "卡片"),
        title_limit,
    )
    final_subtitle = clip(spec.get("subtitle") or "", 72)
    if truncated_fields:
        notes.append(f"部分文字过长已截断（{truncated_fields} 处）")

    return {
        "mode": mode,
        "title": final_title,
        "subtitle": final_subtitle,
        "steps": items,
        "table": table,
        "note": "；".join(part for part in notes if part),
        "truncated": truncated_fields,
        "omitted": omitted_items,
    }


def _normalize_table(raw_table: Any, clip: Any, notes: list[str]) -> dict | None:
    """规范化可选的轻量表格；超过行列上限的部分记录到 note。"""
    if not isinstance(raw_table, dict):
        return None
    raw_headers = raw_table.get("headers")
    raw_rows = raw_table.get("rows")
    if not isinstance(raw_headers, list) or not isinstance(raw_rows, list):
        return None
    headers = [clip(header, 24) for header in raw_headers[:MAX_TABLE_COLS]]
    if not headers:
        return None
    width = len(headers)
    rows: list[list[str]] = []
    for raw_row in raw_rows[:MAX_TABLE_ROWS]:
        if isinstance(raw_row, dict):
            cells = [raw_row.get(header) for header in raw_headers[:width]]
        elif isinstance(raw_row, (list, tuple)):
            cells = list(raw_row[:width])
        else:
            continue
        cells = [clip(cell, 36) for cell in cells]
        cells += [""] * (width - len(cells))
        rows.append(cells)
    dropped_rows = max(0, len(raw_rows) - MAX_TABLE_ROWS)
    dropped_cols = max(0, len(raw_headers) - MAX_TABLE_COLS)
    if dropped_rows or dropped_cols:
        notes.append(f"表格已省略 {dropped_rows} 行 / {dropped_cols} 列")
    return {"headers": headers, "rows": rows}


def view_payload(cards: dict) -> dict:
    """生成传给 AstrBot ChatUI 视图的 JSON 负载（不含任何可执行内容）。"""
    table = cards.get("table")
    return {
        "version": 1,
        "mode": cards["mode"],
        "title": cards["title"],
        "subtitle": cards.get("subtitle") or "",
        "steps": [
            {
                "title": step["title"],
                "desc": step.get("desc") or "",
                "tone": step.get("tone") or "blue",
                "link": step.get("link") or "",
            }
            for step in cards.get("steps", [])
        ],
        "table": (
            {
                "headers": list(table["headers"]),
                "rows": [list(row) for row in table["rows"]],
            }
            if table
            else None
        ),
        "note": cards.get("note") or "",
    }


def plain_summary(cards: dict) -> str:
    """给模型 / 纯文字回退用的紧凑摘要，确保任何情况下都有可读内容。"""
    title = cards.get("title") or "结构卡片"
    steps = cards.get("steps") or []
    if cards.get("mode") == "stack":
        parts = []
        for step in steps:
            piece = str(step.get("title") or "")
            if step.get("desc"):
                piece += f"（{step['desc']}）"
            parts.append(piece)
            if step.get("link"):
                parts.append(f"→ {step['link']} →")
        body = " ".join(parts).replace("→ →", "→")
    else:
        body = "；".join(
            str(step.get("title") or "")
            + (f"（{step['desc']}）" if step.get("desc") else "")
            for step in steps
        )
    lines = [f"{title}：{body}"] if body else [title]
    table = cards.get("table")
    if table and table.get("headers"):
        header_line = " | ".join(table["headers"])
        row_lines = [" | ".join(str(cell) for cell in row) for row in table.get("rows") or []]
        lines.extend([header_line, *row_lines])
    if cards.get("note"):
        lines.append(str(cards["note"]))
    return "\n".join(lines)


__all__ = [
    "CARD_MODES",
    "TONE_CYCLE",
    "TONE_MAP",
    "normalize_cards",
    "plain_summary",
    "resolve_mode",
    "view_payload",
]

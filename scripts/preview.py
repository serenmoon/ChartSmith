#!/usr/bin/env python
# Copyright (c) 2026 Bb18273645.
# SPDX-License-Identifier: AGPL-3.0-or-later
# 本作品以 AGPL-3.0-or-later 授权；闭源商业使用需另行取得商业许可，详见 COMMERCIAL-LICENSE.md。
"""生成示例图片，用眼睛验收版式。

用法：python scripts/preview.py [输出目录]
没有安装 Pillow 时只输出 SVG 风格的坐标摘要（这里不生成预览）。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import card_render  # noqa: E402
import cards  # noqa: E402
import context  # noqa: E402
import layout  # noqa: E402
import render  # noqa: E402
from examples import CONTEXT_DEMO, SAMPLES  # noqa: E402


def render_context_demo(out_dir: Path, metrics: render.TextMetrics) -> None:
    """把「标题/标签从最近对话补全」的效果也出一张图，方便 README 引用。"""
    history = CONTEXT_DEMO["history"]
    terms = context.extract_terms(history)
    topic = context.topic_from(history, terms=terms)
    spec, filled = context.fill_spec(CONTEXT_DEMO["spec"], terms, topic)
    drawing = layout.build_layout_auto(spec, measure=metrics.measure)
    png = render.render_layout(
        drawing,
        out_dir / "07-context.png",
        scale=2,
        max_width=2048,
        max_height=3200,
    )
    width, height = render.image_size(png)
    print(
        f"07-context.png  {width}x{height}（{drawing['direction']} 排版）  "
        f"自动补全：{', '.join(filled) or '无'}  标题：{spec['title']}"
    )


def main() -> int:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "preview"
    out_dir.mkdir(parents=True, exist_ok=True)
    metrics = render.TextMetrics(scale=2)
    font = render.resolve_font_path()
    print(f"字体：{font}")

    for name, spec in SAMPLES.items():
        drawing = layout.build_layout_auto(spec, measure=metrics.measure)
        png = render.render_layout(
            drawing,
            out_dir / f"{name}.png",
            scale=2,
            max_width=2048,
            max_height=3200,
        )
        width, height = render.image_size(png)
        print(
            f"{name}.png  {width}x{height}（{drawing['direction']} 排版）  "
            f"{len(drawing['nodes'])} 节点 / {len(drawing['edges'])} 连线  "
            f"{png.stat().st_size // 1024} KB"
            + (f"  note={drawing['note']}" if drawing["note"] else "")
        )

    render_context_demo(out_dir, metrics)

    card_samples = {
        "card-stack": {
            "mode": "stack",
            "title": "Shell、Terminal 与程序",
            "subtitle": "从输入到执行的三层关系",
            "steps": [
                {"title": "Terminal（终端）", "desc": "提供文本输入和输出的交互界面"},
                {"title": "Shell（命令解释器）", "desc": "解析命令、管理执行流程"},
                {"title": "操作系统与程序", "desc": "执行文件操作、进程管理等任务"},
            ],
            "table": {
                "headers": ["概念", "含义"],
                "rows": [
                    ["Terminal", "终端，提供交互界面"],
                    ["Shell", "命令解释器，解析命令"],
                    ["OS", "执行文件操作与进程管理"],
                ],
            },
        },
        "card-cards": {
            "mode": "cards",
            "title": "发布流水线的六个模块",
            "subtitle": "并列模块概览，颜色只做分区",
            "steps": [
                {"title": "代码检出", "desc": "拉取仓库与依赖"},
                {"title": "静态扫描", "desc": "发现潜在问题"},
                {"title": "单元测试", "desc": "验证核心逻辑"},
                {"title": "构建镜像", "desc": "生成可部署产物"},
                {"title": "灰度发布", "desc": "小流量验证"},
                {"title": "监控告警", "desc": "观察指标与异常"},
            ],
        },
    }
    for name, spec in card_samples.items():
        normalized = cards.normalize_cards(spec)
        png = card_render.render_cards(
            normalized,
            out_dir / f"{name}.png",
            scale=2,
            max_width=2048,
            max_height=3200,
        )
        width, height = card_render.image_size(png)
        print(f"{name}.png  {width}x{height}（{normalized['mode']}，透明 RGBA）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Copyright (c) 2026 Bb18273645.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""cards / stack 数据模型、ChatUI 负载与透明 PNG 渲染测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cards  # noqa: E402
import delivery  # noqa: E402

try:
    from PIL import Image

    import card_render  # noqa: E402
except ImportError:  # pragma: no cover
    Image = None
    card_render = None


STACK_SPEC = {
    "mode": "stack",
    "title": "Shell 与 Terminal",
    "subtitle": "从输入到执行",
    "steps": [
        {"title": "Terminal（终端）", "desc": "提供文本输入和输出的交互界面"},
        {"title": "Shell（命令解释器）", "desc": "解析命令、管理执行流程"},
        {"title": "操作系统与程序", "desc": "执行文件操作、进程管理等任务"},
    ],
}


class DeliveryProbeTest(unittest.TestCase):
    def test_supports_chatui_requires_flag_and_view_result(self):
        class Event:
            platform_meta = type("Meta", (), {"support_ui_interaction": True})()

            def view_result(self, **kwargs):
                return kwargs

        self.assertTrue(delivery.supports_chatui(Event()))
        self.assertFalse(delivery.supports_chatui(Event(), enabled=False))

        class OldEvent:
            platform_meta = type("Meta", (), {})()

        self.assertFalse(delivery.supports_chatui(OldEvent()))

        class NoMethodEvent:
            platform_meta = type("Meta", (), {"support_ui_interaction": True})()

        self.assertFalse(delivery.supports_chatui(NoMethodEvent()))


class CardsModelTest(unittest.TestCase):
    def test_mode_aliases(self):
        self.assertEqual(cards.resolve_mode({}), "diagram")
        self.assertEqual(cards.resolve_mode({"mode": "stack"}), "stack")
        self.assertEqual(cards.resolve_mode({"layout": "cards"}), "cards")
        with self.assertRaises(ValueError):
            cards.resolve_mode({"mode": "unknown"})

    def test_stack_defaults_cycle_blue_green_purple(self):
        result = cards.normalize_cards(STACK_SPEC)
        self.assertEqual(result["mode"], "stack")
        self.assertEqual([step["tone"] for step in result["steps"]], ["blue", "green", "purple"])
        self.assertEqual(result["note"], "")

    def test_nodes_and_edges_chain_labels(self):
        spec = {
            "mode": "stack",
            "nodes": [
                {"id": "a", "label": "入口", "sub": "用户"},
                {"id": "b", "label": "处理", "sub": "服务"},
            ],
            "edges": [{"from": "a", "to": "b", "label": "调用"}],
        }
        result = cards.normalize_cards(spec)
        self.assertEqual(result["steps"][0]["link"], "调用")
        self.assertEqual(result["steps"][0]["desc"], "用户")

    def test_non_linear_edges_are_rejected(self):
        with self.assertRaises(ValueError):
            cards.normalize_cards(
                {
                    "mode": "stack",
                    "steps": [{"title": "A"}, {"title": "B"}],
                    "edges": [{"from": "s1", "to": "s2"}, {"from": "s1", "to": "s1"}],
                }
            )
        with self.assertRaises(ValueError):
            cards.normalize_cards(
                {
                    "mode": "cards",
                    "steps": [{"title": "A"}, {"title": "B"}],
                    "edges": [{"from": "a", "to": "b"}],
                }
            )

    def test_long_text_is_reported_not_silently_clipped(self):
        result = cards.normalize_cards(
            {"mode": "stack", "steps": [{"title": "很长" * 30, "desc": "说明" * 60}]}
        )
        self.assertGreater(result["truncated"], 0)
        self.assertIn("截断", result["note"])
        self.assertTrue(result["steps"][0]["title"].endswith("…"))

    def test_cards_limits_text_and_omits_extra_items(self):
        spec = {
            "mode": "cards",
            "steps": [{"title": f"模块{i}", "desc": "说明文字"} for i in range(14)],
            "table": {
                "headers": ["概念", "含义", "备注", "多余列"],
                "rows": [["Terminal", "交互界面"]] + [["x", "y"]] * 10,
            },
        }
        result = cards.normalize_cards(spec, max_items=12)
        self.assertEqual(len(result["steps"]), 12)
        self.assertEqual(result["omitted"], 2)
        self.assertEqual(len(result["table"]["headers"]), 3)
        self.assertEqual(len(result["table"]["rows"]), 8)
        self.assertIn("已省略 2 项", result["note"])
        self.assertIn("表格已省略", result["note"])

    def test_view_payload_and_summary(self):
        result = cards.normalize_cards(STACK_SPEC)
        payload = cards.view_payload(result)
        self.assertEqual(payload["mode"], "stack")
        self.assertEqual(len(payload["steps"]), 3)
        summary = cards.plain_summary(result)
        self.assertIn("Terminal", summary)
        self.assertIn("Shell", summary)


@unittest.skipIf(card_render is None, "需要 Pillow")
class CardRenderTest(unittest.TestCase):
    def test_stack_png_is_rgba_transparent_and_compact(self):
        result = cards.normalize_cards(STACK_SPEC)
        with tempfile.TemporaryDirectory() as tmp:
            png = card_render.render_cards(result, Path(tmp) / "stack.png", scale=2)
            with Image.open(png) as image:
                self.assertEqual(image.mode, "RGBA")
                self.assertEqual(image.width, 720)
                self.assertLess(image.height, 1500)
                alpha = image.getchannel("A")
                self.assertEqual(alpha.getpixel((0, 0)), 0)
                self.assertEqual(alpha.getpixel((image.width - 1, 0)), 0)
                self.assertEqual(alpha.getpixel((0, image.height - 1)), 0)
                self.assertEqual(alpha.getpixel((image.width - 1, image.height - 1)), 0)
                self.assertEqual(alpha.getpixel((image.width // 2, image.height // 2)), 255)
                bbox = alpha.getbbox()
                self.assertIsNotNone(bbox)
                left, top, right, bottom = bbox
                # 外层 8 逻辑 px 透明安全边，@2x 后约 16px；抗锯齿后允许 13~20px
                self.assertTrue(12 <= left <= 20, left)
                self.assertTrue(12 <= top <= 20, top)
                self.assertTrue(12 <= image.width - right <= 20, image.width - right)
                self.assertTrue(12 <= image.height - bottom <= 20, image.height - bottom)

    def test_cards_png_is_rgba_and_accepts_scale(self):
        result = cards.normalize_cards(
            {
                "mode": "cards",
                "title": "模块卡片",
                "steps": [
                    {"title": "代码检出", "desc": "拉取仓库"},
                    {"title": "静态扫描", "desc": "发现问题"},
                    {"title": "单元测试", "desc": "验证逻辑"},
                ],
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            for scale in (1, 2, 3):
                png = card_render.render_cards(result, Path(tmp) / f"cards{scale}.png", scale=scale)
                with Image.open(png) as image:
                    self.assertEqual(image.mode, "RGBA")
                    self.assertEqual(image.width, 360 * scale)
                    self.assertEqual(image.getchannel("A").getpixel((0, 0)), 0)

    def test_render_rejects_empty_cards(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                card_render.render_cards(
                    {"mode": "stack", "steps": []}, Path(tmp) / "empty.png"
                )


if __name__ == "__main__":
    unittest.main()

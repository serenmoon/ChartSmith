# Copyright (c) 2026 Bb18273645.
# SPDX-License-Identifier: AGPL-3.0-or-later
"""用最小 AstrBot 桩验证 ChatUI / IM 双通道路由，不启动 AstrBot。"""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from PIL import Image  # noqa: F401
except ImportError:  # pragma: no cover
    Image = None


STACK = {
    "mode": "stack",
    "title": "Shell 与 Terminal",
    "steps": [
        {"title": "Terminal", "desc": "提供交互界面"},
        {"title": "Shell", "desc": "解析命令"},
    ],
}


@unittest.skipIf(Image is None, "需要 Pillow")
class RoutingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = {
            name: sys.modules.get(name)
            for name in (
                "astrbot",
                "astrbot.api",
                "astrbot.api.event",
                "astrbot.api.star",
            )
        }
        astrbot = types.ModuleType("astrbot")
        api = types.ModuleType("astrbot.api")

        class Logger:
            def info(self, *args, **kwargs):
                pass

            def warning(self, *args, **kwargs):
                pass

            def error(self, *args, **kwargs):
                pass

            def debug(self, *args, **kwargs):
                pass

        api.logger = Logger()
        event_mod = types.ModuleType("astrbot.api.event")

        class AstrMessageEvent:
            pass

        class Filter:
            def llm_tool(self, **kwargs):
                return lambda func: func

            def command(self, *args, **kwargs):
                return lambda func: func

        event_mod.AstrMessageEvent = AstrMessageEvent
        event_mod.filter = Filter()
        star_mod = types.ModuleType("astrbot.api.star")

        class Context:
            pass

        class Star:
            def __init__(self, context):
                self.context = context

        class StarTools:
            @staticmethod
            def get_data_dir():
                return Path(tempfile.mkdtemp(prefix="chartsmith_routing_"))

        star_mod.Context = Context
        star_mod.Star = Star
        star_mod.StarTools = StarTools
        sys.modules.update(
            {
                "astrbot": astrbot,
                "astrbot.api": api,
                "astrbot.api.event": event_mod,
                "astrbot.api.star": star_mod,
            }
        )
        cls.main = importlib.import_module("main")
        cls.plugin = cls.main.Main(object(), config={})

    @classmethod
    def tearDownClass(cls):
        for name, module in cls._saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def _run_tool(self, event):
        async def run():
            return [
                item
                async for item in self.plugin.render_diagram(
                    event, spec=json.dumps(STACK, ensure_ascii=False)
                )
            ]

        return asyncio.run(run())

    def test_chatui_event_yields_native_view(self):
        class ChatEvent:
            platform_meta = SimpleNamespace(support_ui_interaction=True)
            unified_msg_origin = "webchat:user"

            def get_message_str(self):
                return "画卡片"

            def plain_result(self, text):
                return ("plain", text)

            def view_result(self, **kwargs):
                return ("view", kwargs)

        items = self._run_tool(ChatEvent())
        self.assertEqual(len(items), 1)
        kind, payload = items[0]
        self.assertEqual(kind, "view")
        self.assertEqual(payload["name"], "cards")
        self.assertEqual(payload["data"]["mode"], "stack")
        self.assertIn("Terminal", payload["text"])

    def test_im_event_yields_png_delivery(self):
        class Result:
            path = None
            text = None

            def file_image(self, path):
                self.path = path
                return self

            def message(self, text):
                self.text = text
                return self

        class IMEvent:
            platform_meta = SimpleNamespace(support_ui_interaction=False)
            unified_msg_origin = "aiocqhttp:group"
            sent = None

            def get_message_str(self):
                return "画卡片"

            def plain_result(self, text):
                return ("plain", text)

            def make_result(self):
                return Result()

            async def send(self, message):
                self.sent = message

        event = IMEvent()
        items = self._run_tool(event)
        self.assertEqual(len(items), 1)
        self.assertIsInstance(items[0], str)
        self.assertIsNotNone(event.sent)
        self.assertTrue(Path(event.sent.path).is_file())
        with Image.open(event.sent.path) as image:
            self.assertEqual(image.mode, "RGBA")
            self.assertEqual(image.width, 720)


if __name__ == "__main__":
    unittest.main()

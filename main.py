# Copyright (c) 2026 Bb18273645.
# SPDX-License-Identifier: AGPL-3.0-or-later
# 本作品以 AGPL-3.0-or-later 授权；闭源商业使用需另行取得商业许可，详见 COMMERCIAL-LICENSE.md。
"""图匠（ChartSmith）——让 AstrBot 把结构化内容画成一张排版好的图片。

数据流：
    LLM --(render_diagram 工具, JSON 结构)--> 本插件
        --> layout.build_layout()  计算分层/坐标/走线
        --> render.render_layout() 用 Pillow 直接画成 PNG（2 倍超采样）
        --> yield event.image_result(本地文件)  图片直接发到聊天里

设计取舍见 README；提示词见 提示词.md。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections import defaultdict, deque
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools

try:  # AstrBot 以 data.plugins.<插件名>.main 的方式导入，走包内相对导入
    from . import card_render as _card_render
    from . import cards as _cards
    from . import context as _context
    from . import delivery as _delivery
    from . import layout as _layout
    from . import render as _render
except ImportError:  # 直接 python main.py / 测试脚本里导入时的兜底
    import card_render as _card_render
    import cards as _cards
    import context as _context
    import delivery as _delivery
    import layout as _layout
    import render as _render

DEFAULTS = {
    "max_nodes": 16,
    "max_edges": 24,
    "per_minute": 6,
    "max_parallel": 2,
    "scale": 2,
    "max_width": 2048,
    "max_height": 3200,
    "auto_direction": True,
    "context_fill": True,
    "context_messages": 6,
    "font_path": "",
    "chatui_cards": True,
}

CACHE_TTL_SECONDS = 7 * 24 * 3600
CACHE_MAX_FILES = 200
# 渲染样式/协议改变时递增，避免命中旧版 RGB 白底缓存
CACHE_RENDER_VERSION = 2

_USAGE = (
    "用法：/diagram {JSON}\n"
    '例：/diagram {"title":"登录流程","nodes":[{"id":"a","label":"用户"},'
    '{"id":"b","label":"网关"}],"edges":[{"from":"a","to":"b","label":"HTTPS"}]}'
)


def _strip_command(message: str) -> str:
    """从消息原文里剥掉指令名和代码块围栏，留下 JSON 正文。

    Args:
        message: 消息原文，形如 ``/diagram {"title": ...}``。

    Returns:
        去掉指令名与 ``` 围栏后的 JSON 文本；只有指令名没有正文时返回空串。
    """
    text = (message or "").strip()
    parts = text.split(maxsplit=1)
    if len(parts) == 1 and not text.startswith(("{", "[")):
        return ""
    if len(parts) == 2 and not parts[0].startswith(("{", "[")):
        text = parts[1].strip()
    if text.startswith("```"):
        text = text[3:]
        if text[:4].lower() == "json":
            text = text[4:]
        text = text.lstrip()
    if text.endswith("```"):
        text = text[:-3].rstrip()
    return text


class Main(Star):
    """图匠插件入口。

    AstrBot 会以 ``Main(context=..., config=...)`` 实例化本类；``config`` 是
    ``_conf_schema.json`` 生成的配置字典，缺省值由 ``DEFAULTS`` 兜底。
    """

    def __init__(self, context: Context, config: dict | None = None) -> None:
        super().__init__(context)
        self.context: Context = context
        self.config: dict = config or {}

        cfg = dict(DEFAULTS)
        cfg.update({k: v for k, v in self.config.items() if k in DEFAULTS})
        self.cfg = cfg
        self.scale = max(1, min(3, int(cfg["scale"])))
        self.font_path = str(cfg["font_path"] or "").strip() or None

        # 渲染并发上限：Pillow 走线程池，但 CPU 核数有限，串几张更稳
        self._sem = asyncio.Semaphore(max(1, int(cfg["max_parallel"])))
        # 会话 -> 最近渲染时间戳，做每分钟限流
        self._hits: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=64))
        # 文本测量器：布局阶段拿它算节点宽度
        self._metrics = _render.TextMetrics(scale=self.scale, font_path=self.font_path)

        self.data_dir: Path = StarTools.get_data_dir()
        self.cache_dir: Path = self.data_dir / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        font = _render.resolve_font_path(self.font_path)
        logger.info(
            f"[chartsmith] 插件已加载，缓存目录：{self.cache_dir}；"
            f"中文字体：{font or '未找到（中文可能显示为方块，请配置 font_path）'}"
        )

    # ── LLM 工具 ──────────────────────────────────────────────────────
    @filter.llm_tool(name="render_diagram")
    async def render_diagram(self, event: AstrMessageEvent, spec: str = ""):
        """把结构化流程、步骤卡或模块卡直接发到聊天里。

        适合：流程图、架构图、调用链、状态机、模块关系（3~16 个节点），
        以及步骤卡/模块卡（mode=stack/cards，2~12 项）。消息端支持 ChatUI（如 AstrBot WebChat）
        时自动渲染为原生 HTML 卡片；QQ / Telegram 等自动渲染为透明底紧凑 PNG。

        Args:
            spec(string): 结构 JSON 字符串。默认 mode=diagram：{"title":"标题","subtitle":"可选","direction":"TB","nodes":[{"id":"a","label":"客户端","sub":"浏览器","tone":"neutral"}],"edges":[{"from":"a","to":"b","label":"HTTPS","style":"solid"}]}；tone 取 neutral/brand/info/success/warn/error，style 取 solid/dashed，direction 取 TB/LR（省略时自动挑更好读的方向）。步骤卡用 mode="stack"：{"mode":"stack","title":"Shell 与 Terminal","steps":[{"title":"Terminal","desc":"提供文本输入输出界面"},{"title":"Shell","desc":"解析命令与管理流程","tone":"success"}],"table":{"headers":["概念","含义"],"rows":[["Terminal","交互界面"]]}}；并行模块用 mode="cards"，steps 为卡片数组，不支持 edges。title/label 优先使用最近对话专有名词；留空时插件会按最近几条消息自动补全。label 里不要用 emoji。不要提供坐标。
        """
        if not self._allow(event):
            yield event.plain_result("画图太频繁了，休息一下再画 🐢")
            return

        context_texts = await self._recent_texts(event)
        use_chatui = _delivery.supports_chatui(event, bool(self.cfg["chatui_cards"]))
        result = await self._produce(spec, context_texts, render_cards_png=not use_chatui)
        if result.get("error"):
            yield event.plain_result(result["error"])
            return

        if result.get("kind") == "cards" and use_chatui:
            card_data = result["cards"]
            summary = _cards.plain_summary(card_data)
            filled = result.get("filled") or []
            filled_note = f"\n（其中 {len(filled)} 处标题按最近对话自动补全）" if filled else ""
            try:
                yield event.view_result(
                    name="cards",
                    data=_cards.view_payload(card_data),
                    text=f"{summary}{filled_note}\n（卡片已显示在对话中。）",
                    title=card_data.get("title") or "ChartSmith 卡片",
                )
            except Exception as exc:  # noqa: BLE001 - 视图创建失败时仍交付文字摘要
                logger.error(f"[chartsmith] ChatUI 卡片创建失败：{exc}", exc_info=True)
                yield event.plain_result(f"卡片暂时没显示出来，先给你要点：\n{summary}")
            return

        error = await self._deliver(event, result)
        if error:
            yield event.plain_result(error)
            return
        filled = result.get("filled") or []
        extra = f"其中 {len(filled)} 处标题/标签按最近对话自动补全。" if filled else ""
        if result.get("kind") == "cards":
            yield (
                f"卡片已发出（{result['width']}x{result['height']}px，{result['mode']} 布局）。{extra}"
                "接下来用不超过两句话说明结论或读图要点，不要复述卡片里已有的名词。"
            )
            return
        # 交给模型的工具结果：只说"已发出"，避免模型重复图里的名词
        yield (
            f"图已发出（{result['nodes']} 个节点，{result['width']}x{result['height']}px，"
            f"{result['direction']} 排版）。{extra}"
            "接下来用不超过两句话说明结论或读图要点，不要复述图中已有的名词。"
        )

    # ── 调试指令 ──────────────────────────────────────────────────────
    @filter.command("diagram")
    async def diagram_cmd(self, event: AstrMessageEvent):
        """手动渲染一张图，方便排查链路：/diagram {JSON}"""
        spec_text = _strip_command(event.get_message_str())
        if not spec_text:
            yield event.plain_result(_USAGE)
            return
        use_chatui = _delivery.supports_chatui(event, bool(self.cfg["chatui_cards"]))
        result = await self._produce(spec_text, render_cards_png=not use_chatui)
        if result.get("error"):
            yield event.plain_result(result["error"])
            return
        if result.get("kind") == "cards" and use_chatui:
            card_data = result["cards"]
            summary = _cards.plain_summary(card_data)
            try:
                yield event.view_result(
                    name="cards",
                    data=_cards.view_payload(card_data),
                    text=summary,
                    title=card_data.get("title") or "ChartSmith 卡片",
                )
            except Exception as exc:  # noqa: BLE001 - 视图创建失败时仍交付文字摘要
                logger.error(f"[chartsmith] ChatUI 卡片创建失败：{exc}", exc_info=True)
                yield event.plain_result(f"卡片暂时没显示出来，先给你要点：\n{summary}")
            return
        error = await self._deliver(event, result)
        if error:
            yield event.plain_result(error)

    @filter.command("图匠")
    async def tujiang_cmd(self, event: AstrMessageEvent):
        """/diagram 的中文别名。"""
        async for item in self.diagram_cmd(event):
            yield item

    # ── 内部 ─────────────────────────────────────────────────────────
    async def _produce(
        self,
        spec_text: str | dict,
        context_texts: list[str] | None = None,
        render_cards_png: bool = True,
    ) -> dict:
        """把 JSON 文本变成缓存里的 PNG。

        Args:
            spec_text: 模型或用户给出的结构 JSON。
            context_texts: 最近几条对话文本（越新越靠前）；给了就按它补齐缺失的标题/标签。
            render_cards_png: false 时 cards/stack 只返回内容模型，给 ChatUI 原生组件用，不画 PNG。

        Returns:
            成功时含 ``png`` / ``note`` / ``nodes`` / ``width`` / ``height`` / ``filled``，
            失败时含 ``error``。
        """
        try:
            spec = spec_text if isinstance(spec_text, dict) else json.loads(spec_text)
            if not isinstance(spec, dict):
                raise ValueError("最外层必须是 JSON 对象")
        except Exception as exc:  # noqa: BLE001 - 模型给的 JSON 什么都可能
            logger.warning(f"[chartsmith] 结构解析失败：{exc}；原文={str(spec_text)[:200]}")
            return {
                "error": "图没画出来：结构 JSON 不合法。请只输出一个 JSON 对象，"
                "包含 nodes/edges（流程图）或 mode=stack/cards 的 steps 数组。",
            }

        filled: list[str] = []
        if context_texts and bool(self.cfg["context_fill"]):
            terms = _context.extract_terms(context_texts)
            topic = _context.topic_from(context_texts, terms=terms)
            spec, filled = _context.fill_spec(spec, terms, topic)
            if filled:
                logger.info(f"[chartsmith] 用最近对话补全：{', '.join(filled)}")

        try:
            mode = _cards.resolve_mode(spec)
        except ValueError as exc:
            return {"error": f"图没画出来：{exc}"}

        if mode in _cards.CARD_MODES:
            try:
                card_data = _cards.normalize_cards(
                    spec, max_items=min(int(self.cfg["max_nodes"]), 12)
                )
            except ValueError as exc:
                return {"error": f"图没画出来：{exc}"}
            result = {
                "kind": "cards",
                "mode": mode,
                "cards": card_data,
                "note": card_data.get("note") or "",
                "nodes": len(card_data["steps"]),
                "filled": filled,
            }
            if not render_cards_png:
                return result

            cache_key = hashlib.sha256(
                json.dumps(
                    [
                        "chartsmith",
                        CACHE_RENDER_VERSION,
                        "cards",
                        card_data,
                        self.scale,
                        int(self.cfg["max_width"]),
                        int(self.cfg["max_height"]),
                    ],
                    ensure_ascii=False,
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()
            png = self.cache_dir / f"{cache_key}.png"
            if not self._is_fresh(png):
                staging = png.with_name(f"{png.stem}.tmp.png")
                try:
                    async with self._sem:
                        await asyncio.to_thread(
                            _card_render.render_cards,
                            card_data,
                            staging,
                            self.font_path,
                            self.scale,
                            int(self.cfg["max_width"]),
                            int(self.cfg["max_height"]),
                        )
                    os.replace(staging, png)
                except Exception as exc:  # noqa: BLE001 - 渲染失败也要交付文字要点
                    logger.error(f"[chartsmith] 卡片渲染失败：{exc}", exc_info=True)
                    self._unlink(staging)
                    return {
                        "error": f"卡片渲染失败了，先给你要点：\n{_cards.plain_summary(card_data)}"
                    }
                self._evict_cache()
            width, height = _card_render.image_size(png)
            result.update({"png": png, "width": width, "height": height})
            return result

        try:
            drawing = _layout.build_layout_auto(
                spec,
                measure=self._metrics.measure,
                max_nodes=int(self.cfg["max_nodes"]),
                max_edges=int(self.cfg["max_edges"]),
                auto_direction=bool(self.cfg["auto_direction"]),
            )
        except ValueError as exc:
            logger.warning(f"[chartsmith] 布局失败：{exc}")
            return {"error": f"图没画出来：{exc}"}

        cache_key = hashlib.sha256(
            json.dumps(
                [
                    "chartsmith",
                    CACHE_RENDER_VERSION,
                    spec,
                    self.scale,
                    int(self.cfg["max_width"]),
                    int(self.cfg["max_height"]),
                    bool(self.cfg["auto_direction"]),
                    int(self.cfg["max_nodes"]),
                    int(self.cfg["max_edges"]),
                ],
                ensure_ascii=False,
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        png = self.cache_dir / f"{cache_key}.png"

        if not self._is_fresh(png):
            # 先画到临时文件再原子替换，避免并发或崩溃留下半张图
            staging = png.with_name(f"{png.stem}.tmp.png")
            try:
                async with self._sem:
                    await asyncio.to_thread(
                        _render.render_layout,
                        drawing,
                        staging,
                        self.font_path,
                        self.scale,
                        int(self.cfg["max_width"]),
                        int(self.cfg["max_height"]),
                    )
                os.replace(staging, png)
            except Exception as exc:  # noqa: BLE001 - 渲染失败要优雅降级
                logger.error(f"[chartsmith] 渲染失败：{exc}", exc_info=True)
                self._unlink(staging)
                return {"error": "图渲染失败了，先用文字回答你。"}
            self._evict_cache()

        width, height = _render.image_size(png)
        return {
            "kind": "diagram",
            "png": png,
            "note": drawing["note"],
            "nodes": len(drawing["nodes"]),
            "direction": drawing["direction"],
            "width": width,
            "height": height,
            "filled": filled,
        }

    async def _recent_texts(self, event: AstrMessageEvent) -> list[str]:
        """取最近几条对话文本，用来自动补全图表的标题/标签。

        Args:
            event: 当前消息事件。

        Returns:
            文本列表，当前消息在最前，随后是会话历史里较新的消息；关闭或失败时返回空列表。
        """
        limit = int(self.cfg["context_messages"])
        if limit <= 0 or not bool(self.cfg["context_fill"]):
            return []

        texts: list[str] = []
        current = (event.get_message_str() or "").strip()
        if current:
            texts.append(current)

        manager = getattr(self.context, "conversation_manager", None)
        if manager is None or len(texts) >= limit:
            return texts[:limit]

        try:
            conversation_id = await manager.get_curr_conversation_id(event.unified_msg_origin)
            if not conversation_id:
                return texts[:limit]
            conversation = await manager.get_conversation(
                event.unified_msg_origin,
                conversation_id,
            )
            history = json.loads(conversation.history or "[]") if conversation else []
            texts.extend(_context.parse_history(history, limit=limit - len(texts)))
        except Exception as exc:  # noqa: BLE001 - 读历史失败不该影响出图
            logger.debug(f"[chartsmith] 读取会话历史失败：{exc}")
        return texts[:limit]

    async def _deliver(self, event: AstrMessageEvent, result: dict) -> str | None:
        """把图片和说明作为一条消息发出去。

        QQ（aiocqhttp）会把「文字 + 图片」合成一条消息，Telegram 会先发图再跟一行说明，
        两种情况都比「先发图、再单独发一条文字」干净。发送失败（NapCat 上传失败、
        TG 超时等）时不让异常冒到工具层，返回一句兜底文案。

        Args:
            event: 消息事件。
            result: ``_produce`` 的返回值。

        Returns:
            成功返回 None，失败返回要发给用户的文字。
        """
        png = Path(result["png"])
        try:
            if not png.is_file() or png.stat().st_size <= 0:
                raise FileNotFoundError(str(png))
        except OSError as exc:
            logger.error(f"[chartsmith] 图片文件不可用：{exc}")
            return "图渲染出来了但文件不见了，先用文字回答你。"

        message = event.make_result().file_image(str(png))
        if result.get("note"):
            message.message(result["note"])
        try:
            await event.send(message)
        except Exception as exc:  # noqa: BLE001 - 平台侧上传图片随时可能失败
            logger.error(f"[chartsmith] 图片发送失败：{exc}", exc_info=True)
            return "图片发送失败了（平台侧没接住这张图），先用文字回答你。"
        return None

    def _allow(self, event: AstrMessageEvent) -> bool:
        """按会话做每分钟限流，避免群里被刷图。"""
        limit = int(self.cfg["per_minute"])
        if limit <= 0:
            return True
        now = time.time()
        hits = self._hits[event.unified_msg_origin]
        while hits and now - hits[0] > 60:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        # 会话很多时清一次空队列，避免长期运行时字典只增不减
        if len(self._hits) > 1000:
            for key in [k for k, v in self._hits.items() if not v]:
                self._hits.pop(key, None)
        return True

    @staticmethod
    def _is_fresh(path: Path) -> bool:
        """缓存文件是否存在且没过期。"""
        try:
            return time.time() - path.stat().st_mtime < CACHE_TTL_SECONDS
        except OSError:
            return False

    def _evict_cache(self) -> None:
        """清掉过期缓存，并保证缓存文件数不超过上限（按最近使用淘汰）。"""
        try:
            files = [p for p in self.cache_dir.glob("*.png") if p.is_file()]
        except OSError:
            return
        now = time.time()
        alive: list[tuple[float, Path]] = []
        for path in files:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if now - mtime > CACHE_TTL_SECONDS:
                self._unlink(path)
                continue
            alive.append((mtime, path))
        if len(alive) <= CACHE_MAX_FILES:
            return
        alive.sort()
        for _, path in alive[: len(alive) - CACHE_MAX_FILES]:
            self._unlink(path)

    @staticmethod
    def _unlink(path: Path) -> None:
        """删除缓存文件，失败只记一条 debug 日志。"""
        try:
            os.unlink(path)
        except OSError:
            logger.debug(f"[chartsmith] 清理缓存失败：{path}")

    async def terminate(self) -> None:
        """插件被禁用或重载时清理内存状态。"""
        self._hits.clear()

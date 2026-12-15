# Copyright (c) 2026 Bb18273645.
# SPDX-License-Identifier: AGPL-3.0-or-later
# 本作品以 AGPL-3.0-or-later 授权；闭源商业使用需另行取得商业许可，详见 COMMERCIAL-LICENSE.md。
"""平台能力探测：决定卡片走 AstrBot ChatUI 还是本地 PNG。"""

from __future__ import annotations


def supports_chatui(event: object, enabled: bool = True) -> bool:
    """当前平台是否支持 AstrBot 的官方聊天消息 HTML 视图。

    新版 AstrBot 在平台元数据上声明 ``support_ui_interaction``；只有真正支持
    的适配器（目前内置的是 webchat）才会走 ``event.view_result()``。
    旧版本没有该字段或没有 ``view_result`` 时返回 False，自然回退到 Pillow。
    """
    if not enabled:
        return False
    meta = getattr(event, "platform_meta", None)
    if not bool(getattr(meta, "support_ui_interaction", False)):
        return False
    return callable(getattr(event, "view_result", None))


__all__ = ["supports_chatui"]

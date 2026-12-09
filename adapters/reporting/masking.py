"""脱敏：默认关闭，开启后屏蔽 IPv4 与邮箱。"""

from __future__ import annotations

import re

_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")


def mask_text(text: str) -> str:
    text = _IPV4.sub("***.***.***.***", text)
    text = _EMAIL.sub("***@***", text)
    return text

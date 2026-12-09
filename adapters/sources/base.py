"""日志来源的通用数据结构。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BytesSource:
    """内存中的日志内容，用于压缩包展开后的文件。"""

    name: str
    data: bytes

    def read_bytes(self) -> bytes:
        return self.data

"""一次输出的数据快照：业务域负责填充 header/items/body，输出域只消费它。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Source:
    kind: str
    header: dict[str, str] = field(default_factory=dict)
    items: list[dict[str, str]] = field(default_factory=list)
    body: str | None = None

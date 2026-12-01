"""批量转写的队列顺序：短的先跑，未知时长放最后。"""

from __future__ import annotations


def sort_entries(entries: list[dict]) -> None:
    """原地按 duration 升序排序；duration<=0 视为未知，排在最后。"""
    entries.sort(
        key=lambda item: (
            0 if float(item.get("duration") or 0) > 0 else 1,
            float(item.get("duration") or 0),
        )
    )

"""The user's local date and UTC offset, sent to the server wherever the brief is fetched."""

from datetime import datetime


def today_and_offset(now: datetime | None = None) -> tuple[str, int]:
    """(`YYYY-MM-DD` in local time, minutes east of UTC). The date decides "overdue"."""
    local = now if now is not None else datetime.now().astimezone()
    offset = local.utcoffset()
    minutes = int(offset.total_seconds() // 60) if offset is not None else 0
    return local.strftime("%Y-%m-%d"), max(-840, min(840, minutes))


def context_params() -> dict[str, str | int]:
    today, offset = today_and_offset()
    return {"today": today, "utc_offset": offset}

"""Local clock formatting helpers shared by the prompt, fast router, and status tools."""

from __future__ import annotations

from datetime import datetime, timedelta

_WEEKDAYS_ZH = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
_DAY_LABELS = {0: "今天", 1: "明天", 2: "后天", -1: "昨天", -2: "前天"}


def weekday_zh(dt: datetime) -> str:
    return _WEEKDAYS_ZH[dt.weekday()]


def local_now() -> datetime:
    return datetime.now().astimezone()


def format_now_for_prompt(now: datetime | None = None) -> str:
    """Format local date, weekday, clock, and UTC offset for prompt injection / status replies."""
    dt = now or local_now()
    tz = dt.strftime("%z")
    tz_label = f"UTC{tz[:3]}:{tz[3:]}" if len(tz) == 5 else "本地时间"
    return f"{dt.year}年{dt.month}月{dt.day}日 {weekday_zh(dt)} {dt.hour:02d}:{dt.minute:02d}（{tz_label}）"


def format_date_reply(now: datetime, *, offset_days: int = 0, label: str | None = None) -> str:
    dt = now + timedelta(days=offset_days)
    day_label = label or _DAY_LABELS.get(offset_days, "今天")
    return f"{day_label}是{dt.year}年{dt.month}月{dt.day}日，{weekday_zh(dt)}。"


def format_time_reply(now: datetime) -> str:
    hour = now.hour
    if hour < 6:
        period = "凌晨"
    elif hour < 9:
        period = "早上"
    elif hour < 12:
        period = "上午"
    elif hour < 13:
        period = "中午"
    elif hour < 18:
        period = "下午"
    else:
        period = "晚上"
    if hour == 0:
        clock = "零点"
        if now.minute:
            clock += f"{now.minute}分"
    else:
        h12 = hour % 12 or 12
        clock = f"{h12}点"
        if now.minute:
            clock += f"{now.minute}分"
    return f"现在是{period}{clock}。"

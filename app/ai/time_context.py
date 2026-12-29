"""Local clock formatting helpers shared by the prompt, fast router, and status tools."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

_WEEKDAYS_ZH = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
_DAY_LABELS = {0: "今天", 1: "明天", 2: "后天", -1: "昨天", -2: "前天"}
_LUNAR_MONTHS = ("正月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "冬月", "腊月")
_HEAVENLY_STEMS = "甲乙丙丁戊己庚辛壬癸"
_EARTHLY_BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
_ZODIACS = ("鼠", "牛", "虎", "兔", "龙", "蛇", "马", "羊", "猴", "鸡", "狗", "猪")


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


def format_date_reference(now: datetime | None = None) -> str:
    """Format surrounding dates so the LLM never does weekday/date arithmetic from memory."""
    dt = now or local_now()
    parts = []
    for offset, label in ((-1, "昨天"), (0, "今天"), (1, "明天"), (2, "后天")):
        day = dt + timedelta(days=offset)
        parts.append(f"{label}：{day.year}年{day.month}月{day.day}日 {weekday_zh(day)}")
    return "日期参照：" + "；".join(parts)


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


def format_month_reply(now: datetime) -> str:
    return f"现在是{now.month}月。"


def format_year_reply(now: datetime) -> str:
    return f"今年是{now.year}年。"


def _lunar_object(dt: datetime) -> Any | None:
    try:
        from lunardate import LunarDate
    except Exception:
        return None
    try:
        return LunarDate.from_solar_date(dt.year, dt.month, dt.day)
    except Exception:
        return None


def _ganzhi_year(lunar_year: int) -> str:
    return _HEAVENLY_STEMS[(lunar_year - 4) % 10] + _EARTHLY_BRANCHES[(lunar_year - 4) % 12]


def _zodiac(lunar_year: int) -> str:
    return _ZODIACS[(lunar_year - 4) % 12]


def _lunar_day_name(day: int) -> str:
    ones = "一二三四五六七八九"
    if day < 10:
        return "初" + ones[day - 1]
    if day == 10:
        return "初十"
    if day == 20:
        return "二十"
    if day == 30:
        return "三十"
    prefix = "十" if day < 20 else "廿"
    return prefix + ones[day % 10 - 1]


def _lunar_month_name(month: int, *, leap: bool = False) -> str:
    name = _LUNAR_MONTHS[max(1, min(12, month)) - 1]
    return ("闰" + name) if leap else name


def _lunar_is_leap(lunar: Any) -> bool:
    flag = getattr(lunar, "is_leap_month", None)
    if flag is None:
        flag = getattr(lunar, "isLeapMonth", False)
    return bool(flag)


def format_lunar_for_prompt(now: datetime | None = None) -> str:
    """Format today's Chinese lunar date with Ganzhi year and zodiac, or empty when unavailable."""
    dt = now or local_now()
    lunar = _lunar_object(dt)
    if lunar is None:
        return ""
    month = _lunar_month_name(int(lunar.month), leap=_lunar_is_leap(lunar))
    year_gz = _ganzhi_year(int(lunar.year))
    zodiac = _zodiac(int(lunar.year))
    return f"农历：{year_gz}年（{zodiac}年）{month}{_lunar_day_name(int(lunar.day))}"


def format_lunar_reply(now: datetime, *, offset_days: int = 0) -> str | None:
    dt = now + timedelta(days=offset_days)
    lunar = _lunar_object(dt)
    if lunar is None:
        return None
    month = _lunar_month_name(int(lunar.month), leap=_lunar_is_leap(lunar))
    day = _lunar_day_name(int(lunar.day))
    day_label = _DAY_LABELS.get(offset_days, "今天")
    return f"{day_label}是农历{_ganzhi_year(int(lunar.year))}年{month}{day}。"


def format_zodiac_reply(now: datetime | None = None) -> str | None:
    dt = now or local_now()
    lunar = _lunar_object(dt)
    if lunar is None:
        return None
    year = int(lunar.year)
    return f"今年是农历{_ganzhi_year(year)}年，生肖属{_zodiac(year)}。"

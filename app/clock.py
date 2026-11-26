from datetime import datetime, time, timedelta, date


DAY_START = 4
WEEK = "월화수목금토일"


def day_start(prop) -> int:
    if not prop:
        return DAY_START
    hour = prop.get("biz_day_start_hour")
    return DAY_START if hour is None else int(hour)


def business_date(when: datetime, start_hour: int) -> date:
    if when.time() < time(start_hour, 0):
        return when.date() - timedelta(days=1)
    return when.date()


def at(business: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(business, time.min) + timedelta(hours=hour, minutes=minute)


def label(hour: int) -> str:
    if hour < 24:
        return f"{hour}시"
    if hour == 24:
        return "24시 (자정)"
    return f"{hour}시 (익일 {hour - 24}시)"


def fmt_dt(value) -> str:
    if value is None:
        return ""
    return value.strftime("%m/%d %H:%M")


def fmt_date(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        value = value.date()
    return f"{value.month:02d}/{value.day:02d} ({WEEK[value.weekday()]})"


def as_text(value):
    """변경 기록에 남기는 값. 자바 LocalDateTime.toString()과 같은 형태."""
    if value is None:
        return None
    if isinstance(value, datetime):
        text = value.strftime("%Y-%m-%dT%H:%M:%S")
        if text.endswith(":00"):
            text = text[:-3]
        return text
    return str(value)

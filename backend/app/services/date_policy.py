from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.models.query_plan import DateBounds


def _safe_tz(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo("UTC")


def _month_start(dt: datetime, offset_months: int = 0) -> datetime:
    total = dt.year * 12 + (dt.month - 1) + offset_months
    year = total // 12
    month = total % 12 + 1
    return datetime(year, month, 1, 0, 0, 0, tzinfo=dt.tzinfo)


def _fmt_iso(dt: datetime, dialect: str) -> str:
    utc_dt = dt.astimezone(timezone.utc)
    if dialect == "postgres":
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return utc_dt.strftime("%Y-%m-%d %H:%M:%S")


def resolve_date_range(
    label: str | None,
    tz_name: str = "UTC",
    dialect: str = "sqlite",
    now: datetime | None = None,
) -> DateBounds:
    """Resolve natural-language time labels into explicit half-open [start, end) bounds."""
    tz = _safe_tz(tz_name)
    current = (now or datetime.now(timezone.utc)).astimezone(tz)
    key = (label or "all_time").strip().lower()

    if key in ("last_month", "last month", "previous month"):
        start = _month_start(current, -1)
        end = _month_start(current, 0)
        return DateBounds(
            label=f"Last calendar month ({start.strftime('%b %Y')})",
            start_iso=_fmt_iso(start, dialect),
            end_iso=_fmt_iso(end, dialect),
            timezone=tz_name,
            policy="calendar_month",
        )

    if key in ("this_month", "this month", "current month"):
        start = _month_start(current, 0)
        end = _month_start(current, 1)
        return DateBounds(
            label=f"This calendar month ({start.strftime('%b %Y')})",
            start_iso=_fmt_iso(start, dialect),
            end_iso=_fmt_iso(end, dialect),
            timezone=tz_name,
            policy="calendar_month",
        )

    if key in ("this_quarter", "this quarter", "current quarter"):
        q_start_month = ((current.month - 1) // 3) * 3 + 1
        start = datetime(current.year, q_start_month, 1, 0, 0, 0, tzinfo=tz)
        end = _month_start(start, 3)
        q_num = (q_start_month - 1) // 3 + 1
        return DateBounds(
            label=f"Q{q_num} {current.year} (current quarter)",
            start_iso=_fmt_iso(start, dialect),
            end_iso=_fmt_iso(end, dialect),
            timezone=tz_name,
            policy="calendar_quarter",
        )

    if key in ("last_quarter", "last quarter", "previous quarter"):
        q_start_month = ((current.month - 1) // 3) * 3 + 1
        cur_q_start = datetime(current.year, q_start_month, 1, 0, 0, 0, tzinfo=tz)
        start = _month_start(cur_q_start, -3)
        end = cur_q_start
        q_num = (start.month - 1) // 3 + 1
        return DateBounds(
            label=f"Q{q_num} {start.year} (last quarter)",
            start_iso=_fmt_iso(start, dialect),
            end_iso=_fmt_iso(end, dialect),
            timezone=tz_name,
            policy="calendar_quarter",
        )

    if key in ("this_year", "this year", "current year", "ytd"):
        start = datetime(current.year, 1, 1, 0, 0, 0, tzinfo=tz)
        end = datetime(current.year + 1, 1, 1, 0, 0, 0, tzinfo=tz)
        return DateBounds(
            label=f"This year ({current.year})",
            start_iso=_fmt_iso(start, dialect),
            end_iso=_fmt_iso(end, dialect),
            timezone=tz_name,
            policy="calendar_year",
        )

    if key in ("last_6_months", "last six months", "last 6 months", "past 6 months"):
        start = _month_start(current, -5)
        end = _month_start(current, 1)
        return DateBounds(
            label=f"Last 6 calendar months ({start.strftime('%b %Y')} – {current.strftime('%b %Y')})",
            start_iso=_fmt_iso(start, dialect),
            end_iso=_fmt_iso(end, dialect),
            timezone=tz_name,
            policy="calendar_month",
        )

    if key in ("last_12_months", "last 12 months", "past year", "last year"):
        start = _month_start(current, -11)
        end = _month_start(current, 1)
        return DateBounds(
            label=f"Last 12 calendar months ({start.strftime('%b %Y')} – {current.strftime('%b %Y')})",
            start_iso=_fmt_iso(start, dialect),
            end_iso=_fmt_iso(end, dialect),
            timezone=tz_name,
            policy="calendar_month",
        )

    for days in (30, 60, 90, 120, 180, 365):
        if key in (f"last_{days}_days", f"last {days} days", f"past {days} days"):
            start = current - timedelta(days=days)
            return DateBounds(
                label=f"Trailing {days} days",
                start_iso=_fmt_iso(start, dialect),
                end_iso=_fmt_iso(current, dialect),
                timezone=tz_name,
                policy="rolling_days",
            )

    return DateBounds(
        label="All available history",
        start_iso=None,
        end_iso=None,
        timezone=tz_name,
        policy="unbounded",
    )


def cutoff_iso(days: int, tz_name: str = "UTC", dialect: str = "sqlite", now: datetime | None = None) -> str:
    tz = _safe_tz(tz_name)
    dt = (now or datetime.now(timezone.utc)).astimezone(tz) - timedelta(days=days)
    return _fmt_iso(dt, dialect)

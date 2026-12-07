import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")

_WEEKDAYS = {
    "월요일": 0,
    "화요일": 1,
    "수요일": 2,
    "목요일": 3,
    "금요일": 4,
    "토요일": 5,
    "일요일": 6,
}
_SCHEDULE_RULE = re.compile(
    r"(?P<label>평일|주말|[월화수목금토일]요일"
    r"(?:\s*[~-]\s*[월화수목금토일]요일)?)"
    r"\s*\((?P<times>[^)]*)\)"
)
_TIME = re.compile(r"(?<!\d)(?P<hour>\d{1,2}):(?P<minute>\d{2})(?!\d)")
_ARTIST_CONCERT_TITLE = re.compile(
    r"^\s*(?P<artist>[A-Z0-9][A-Z0-9&'+.\-\s]{0,79}?)"
    r"\s+CONCERT(?=\s*[:：-]|$)"
)
_GENERIC_EVENT_TITLE_WORDS = {
    "AWARD",
    "AWARDS",
    "CEREMONY",
    "CHRISTMAS",
    "COUNTDOWN",
    "END",
    "FESTIVAL",
    "GALA",
    "GLOBAL",
    "K",
    "KPOP",
    "MUSIC",
    "NEW",
    "POP",
    "SEOUL",
    "SHOW",
    "SPECIAL",
    "YEAR",
}


def parse_kopis_runtime_minutes(runtime: str | None) -> int | None:
    if runtime is None:
        return None
    hours_match = re.search(r"(\d+)\s*시간", runtime)
    minutes_match = re.search(r"(\d+)\s*분", runtime)
    if hours_match is None and minutes_match is None:
        return None
    hours = int(hours_match.group(1)) if hours_match else 0
    minutes = int(minutes_match.group(1)) if minutes_match else 0
    total = hours * 60 + minutes
    return total or None


def parse_kopis_artist_names(
    cast: str | None,
    *,
    concert_name: str | None = None,
) -> list[str]:
    normalized = re.sub(r"<br\s*/?>", ",", cast or "", flags=re.IGNORECASE)
    names = [name.strip() for name in re.split(r"[,/·|;\n]+", normalized)]
    parsed_names = list(dict.fromkeys(name for name in names if name))
    if parsed_names or concert_name is None:
        return parsed_names

    title_match = _ARTIST_CONCERT_TITLE.match(concert_name)
    if title_match is None:
        return []
    artist_candidate = title_match.group("artist").strip()
    candidate_words = re.findall(r"[A-Z]+", artist_candidate)
    if not candidate_words or all(
        word in _GENERIC_EVENT_TITLE_WORDS for word in candidate_words
    ):
        return []
    return [artist_candidate]


def parse_kopis_schedule(
    *,
    start_date: date,
    end_date: date,
    schedule: str | None,
) -> dict[date, list[datetime]]:
    if end_date < start_date:
        return {}

    sessions: defaultdict[date, set[datetime]] = defaultdict(set)
    dates = list(_date_range(start_date, end_date))
    for match in _SCHEDULE_RULE.finditer(schedule or ""):
        weekdays = _parse_weekdays(match.group("label"))
        times = _parse_times(match.group("times"))
        for performance_date in dates:
            if performance_date.weekday() not in weekdays:
                continue
            for start_time in times:
                sessions[performance_date].add(
                    datetime.combine(performance_date, start_time, tzinfo=SEOUL)
                )

    return {
        performance_date: sorted(sessions.get(performance_date, set()))
        for performance_date in dates
    }


def _date_range(start_date: date, end_date: date):
    current = start_date
    while current <= end_date:
        yield current
        current += timedelta(days=1)


def _parse_weekdays(label: str) -> set[int]:
    if label == "평일":
        return set(range(5))
    if label == "주말":
        return {5, 6}

    parts = re.split(r"\s*[~-]\s*", label)
    start = _WEEKDAYS[parts[0]]
    if len(parts) == 1:
        return {start}
    end = _WEEKDAYS[parts[1]]
    if start <= end:
        return set(range(start, end + 1))
    return {*range(start, 7), *range(0, end + 1)}


def _parse_times(value: str) -> list[time]:
    result: list[time] = []
    for match in _TIME.finditer(value):
        hour = int(match.group("hour"))
        minute = int(match.group("minute"))
        if hour <= 23 and minute <= 59:
            result.append(time(hour, minute))
    return result

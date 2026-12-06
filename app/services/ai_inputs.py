import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from app.services.kopis_schedule import (
    _SCHEDULE_RULE,
    _TIME,
    SEOUL,
    _date_range,
    _parse_times,
    _parse_weekdays,
)

ConcertType = Literal["concert", "fancon", "fanmeeting"]

MODEL_ARTIST_ALIASES: dict[str, tuple[str, ...]] = {
    "Stray Kids": ("Stray Kids", "스트레이 키즈", "스트레이키즈", "스트롹끼끼즈"),
    "THE BOYZ": ("THE BOYZ", "더보이즈"),
    "EXO": ("EXO", "엑소"),
    "ENHYPEN": ("ENHYPEN", "엔하이픈"),
    "ZEROBASEONE": ("ZEROBASEONE", "제로베이스원"),
}

MODEL_ARTIST_MEMBERS: dict[str, tuple[str, ...]] = {
    "EXO": ("김민석", "김준면", "변백현", "박찬열", "도경수", "김종인", "오세훈"),
    "ENHYPEN": (
        "이희승",
        "박종성",
        "심재윤",
        "박성훈",
        "김선우",
        "양정원",
        "니시무라 리키",
    ),
    "ZEROBASEONE": (
        "성한빈",
        "김지웅",
        "김태래",
        "석우현",
        "김규빈",
        "박건욱",
        "한유진",
    ),
}
MIN_GROUP_MEMBERS = 4

TRAINING_TOUR_ALIASES: dict[tuple[str, str], str] = {
    ("ENHYPEN", "FATE PLUS"): "FATE",
}

_BRACKETS = (
    ("“", "”"),
    ("〈", "〉"),
    ("《", "》"),
    ("「", "」"),
    ("<", ">"),
    ("[", "]"),
    ("‘", "’"),
)
_IGNORED_BRACKET_TEXT = {"dot"}
_TRAILING_QUALIFIERS = re.compile(
    r"(?:\s*[-–]?\s*(?:IN\s+SEOUL|SEOUL|ENCORE|FINAL|SPECIAL|(?:WORLD\s+)?TOUR))+\s*$",
    re.IGNORECASE,
)
_IGNORED_BRACKET_TOKEN = re.compile(r"\[\s*dot\s*\]", re.IGNORECASE)
_LOCATION_BRACKET = re.compile(r"\[[^\]A-Za-z]*\]")
_NUMBER_SIGN = re.compile(r"(?<=\S)#(?=\d)")
_TOUR_PREFIX = re.compile(r"\bTOUR$", re.IGNORECASE)
_DASH = re.compile(r"\s*-+\s*")
_LEADING_YEAR = re.compile(r"^\s*(?:19|20)\d{2}\s+")
_FANCON = re.compile(r"FAN[\s-]?CON|팬콘", re.IGNORECASE)
_FANMEETING = re.compile(r"FAN[\s-]?MEETING|팬미팅", re.IGNORECASE)
_SCHEDULE_SEPARATORS = re.compile(r"[\s,/·및]+")
_SOLO_OR_UNIT = re.compile(r"솔로|유닛|\bSOLO\b|\bUNIT\b", re.IGNORECASE)
_PARENTHESIZED = re.compile(r"\([^)]*\)")
_TRAILING_ETC = re.compile(r"\s*등$")


class AIInputError(ValueError):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class TourSession:
    start_at: datetime
    tour_show_sequence: int
    tour_show_total: int
    day_session_sequence: int
    is_final_show: bool


@dataclass(frozen=True)
class NormalizedName:
    value: str
    source: str


def _nfkc(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip()


def parse_strict_schedule(
    *,
    start_date: date,
    end_date: date,
    schedule: str | None,
) -> list[datetime]:
    text = (schedule or "").strip()
    if not text:
        raise AIInputError(
            "KOPIS_SCHEDULE_INCOMPLETE",
            "KOPIS 공연 일정 안내가 비어 있어 회차를 확정할 수 없습니다.",
        )
    if end_date < start_date:
        raise AIInputError(
            "KOPIS_SCHEDULE_INCOMPLETE",
            "KOPIS 공연 기간이 올바르지 않습니다.",
            {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        )

    matches = list(_SCHEDULE_RULE.finditer(text))
    leftover = _SCHEDULE_SEPARATORS.sub("", _SCHEDULE_RULE.sub("", text))
    if not matches or leftover:
        raise AIInputError(
            "KOPIS_SCHEDULE_INCOMPLETE",
            "KOPIS 공연 일정 안내에 해석할 수 없는 내용이 있어 회차를 확정할 수 없습니다.",
            {"schedule": text},
        )

    sessions: set[datetime] = set()
    dates = list(_date_range(start_date, end_date))
    for match in matches:
        times_text = match.group("times")
        times = _parse_times(times_text)
        if (
            not times
            or len(times) != len(_TIME.findall(times_text))
            or _SCHEDULE_SEPARATORS.sub("", _TIME.sub("", times_text))
        ):
            raise AIInputError(
                "KOPIS_SCHEDULE_INCOMPLETE",
                "KOPIS 공연 일정 안내에 시작 시각이 없거나 해석할 수 없습니다.",
                {"schedule": text, "rule": match.group(0)},
            )
        weekdays = _parse_weekdays(match.group("label"))
        for performance_date in dates:
            if performance_date.weekday() in weekdays:
                for start_time in times:
                    sessions.add(
                        datetime.combine(performance_date, start_time, tzinfo=SEOUL)
                    )

    if not sessions:
        raise AIInputError(
            "KOPIS_SCHEDULE_INCOMPLETE",
            "KOPIS 공연 기간 안에 일정 안내와 일치하는 회차가 없습니다.",
            {"schedule": text},
        )
    ordered = sorted(sessions)
    if ordered[0].date() != start_date or ordered[-1].date() != end_date:
        raise AIInputError(
            "KOPIS_SCHEDULE_INCOMPLETE",
            "KOPIS 공연 기간과 일정 안내의 회차가 맞지 않습니다.",
            {
                "schedule": text,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
        )
    return ordered


def locate_session(sessions: list[datetime], selected: datetime) -> TourSession:
    selected = selected.astimezone(SEOUL)
    if selected not in sessions:
        raise AIInputError(
            "INVALID_PERFORMANCE_SESSION",
            "선택한 회차가 KOPIS 공연 일정에 없습니다.",
            {
                "scheduled_start_at": selected.isoformat(),
                "available_sessions": [session.isoformat() for session in sessions],
            },
        )
    same_day = [session for session in sessions if session.date() == selected.date()]
    index = sessions.index(selected)
    return TourSession(
        start_at=selected,
        tour_show_sequence=index + 1,
        tour_show_total=len(sessions),
        day_session_sequence=same_day.index(selected) + 1,
        is_final_show=index == len(sessions) - 1,
    )


def _contains_alias(haystack: str, alias: str) -> bool:
    alias = _nfkc(alias).casefold()
    if alias.isascii():
        pattern = rf"(?<![0-9a-z-]){re.escape(alias)}(?![0-9a-z-])"
        return re.search(pattern, haystack) is not None
    return alias.replace(" ", "") in haystack.replace(" ", "")


def _name_key(value: str) -> str:
    name = _PARENTHESIZED.sub("", _TRAILING_ETC.sub("", _nfkc(value)))
    return re.sub(r"\s+", "", name).casefold()


def _person_keys(value: str) -> set[str]:
    name = _TRAILING_ETC.sub("", _nfkc(value))
    parts = [_PARENTHESIZED.sub("", name), *re.findall(r"\(([^)]*)\)", name)]
    return {re.sub(r"\s+", "", part).casefold() for part in parts} - {""}


def _artists_in_cast(cast_names: list[str]) -> list[str]:
    keys = {_name_key(name) for name in cast_names} - {""}
    person_keys = set().union(*(_person_keys(name) for name in cast_names))
    by_alias = {
        artist
        for artist, aliases in MODEL_ARTIST_ALIASES.items()
        if {_name_key(alias) for alias in aliases} & keys
    }
    by_members = {
        artist
        for artist, members in MODEL_ARTIST_MEMBERS.items()
        if len({_name_key(member) for member in members} & person_keys)
        >= MIN_GROUP_MEMBERS
    }
    return sorted(by_alias | by_members)


def _artists_in_name(concert_name: str) -> list[str]:
    name = _nfkc(concert_name).casefold()
    return sorted(
        artist
        for artist, aliases in MODEL_ARTIST_ALIASES.items()
        if any(_contains_alias(name, alias) for alias in aliases)
    )


def normalize_artist(*, concert_name: str, cast_names: list[str]) -> NormalizedName:
    if _SOLO_OR_UNIT.search(_nfkc(concert_name)):
        found = []
    elif cast_names:
        found = _artists_in_cast(cast_names)
    else:
        found = _artists_in_name(concert_name)
    if len(found) == 1:
        return NormalizedName(found[0], "model_alias")
    if len(found) > 1:
        raise AIInputError(
            "ARTIST_AMBIGUOUS",
            "공연 정보에서 아티스트가 여러 명으로 확인되어 하나로 정할 수 없습니다.",
            {"candidates": found},
        )
    if not cast_names and not _artists_in_name(concert_name):
        raise AIInputError(
            "ARTIST_UNRESOLVED",
            "KOPIS 공연 정보로 아티스트를 확인할 수 없습니다.",
            {"supported_artists": list(MODEL_ARTIST_ALIASES)},
        )
    raise AIInputError(
        "ARTIST_UNSUPPORTED",
        "종료 시각 예측을 지원하지 않는 아티스트의 공연입니다.",
        {"supported_artists": list(MODEL_ARTIST_ALIASES), "cast": cast_names},
    )


def _strip_qualifiers(value: str) -> str:
    return _TRAILING_QUALIFIERS.sub("", value).strip(" -")


def normalize_tour_name(concert_name: str) -> NormalizedName:
    name = _LOCATION_BRACKET.sub(" ", _IGNORED_BRACKET_TOKEN.sub(" ", concert_name))
    name = _NUMBER_SIGN.sub(" #", _nfkc(name))
    for opening, closing in _BRACKETS:
        if opening == "‘":
            pattern = r"‘(.+)’"
        else:
            pattern = (
                re.escape(opening)
                + "([^"
                + re.escape(closing)
                + "]+)"
                + re.escape(closing)
            )
        candidates = [
            value.strip()
            for value in re.findall(pattern, name)
            if value.strip().casefold() not in _IGNORED_BRACKET_TEXT
        ]
        if len(candidates) == 1:
            tour = _strip_qualifiers(candidates[0])
            if tour:
                return NormalizedName(tour, "bracket")
        if len(candidates) > 1:
            break

    if name.count(":") == 1:
        head, tail = name.split(":", 1)
        tour = _strip_qualifiers(tail)
        if tour:
            return NormalizedName(tour, "colon")
        name = head.strip()

    parts = [part.strip() for part in name.split(",") if part.strip()]
    if len(parts) > 1:
        if _TOUR_PREFIX.search(parts[0]):
            parts = parts[1:]
        tour = _strip_qualifiers(" - ".join(parts))
        if tour:
            return NormalizedName(tour, "comma")

    fallback = _DASH.sub(" - ", _LEADING_YEAR.sub("", name))
    fallback = _strip_qualifiers(_nfkc(fallback))
    return NormalizedName(fallback or name, "concert_name")


def normalize_concert_type(concert_name: str) -> ConcertType:
    name = _nfkc(concert_name)
    if _FANCON.search(name):
        return "fancon"
    if _FANMEETING.search(name):
        return "fanmeeting"
    return "concert"


def apply_training_tour_alias(artist: str, tour: NormalizedName) -> NormalizedName:
    alias = TRAINING_TOUR_ALIASES.get((artist, tour.value))
    return NormalizedName(alias, "training_alias") if alias else tour

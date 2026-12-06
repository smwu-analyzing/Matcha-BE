from datetime import date

import pytest

from app.services.ai_inputs import (
    AIInputError,
    apply_training_tour_alias,
    normalize_artist,
    normalize_tour_name,
    parse_strict_schedule,
)


@pytest.mark.parametrize(
    ("artist", "concert_name", "tour_name"),
    [
        ("EXO", "EXO PLANET#5, EXplOration", "EXO PLANET #5 - EXplOration"),
        ("THE BOYZ", "THE BOYZ WORLD TOUR: ZENERATION Ⅱ", "ZENERATION II"),
        ("ENHYPEN", "ENHYPEN WORLD TOUR: FATE PLUS [서울]", "FATE"),
        ("ENHYPEN", "ENHYPEN WORLD TOUR, WALK THE LINE: FINAL [서울]", "WALK THE LINE"),
    ],
)
def test_kopis_names_match_training_labels(
    artist: str, concert_name: str, tour_name: str
) -> None:
    assert normalize_artist(concert_name=concert_name, cast_names=[]).value == artist
    tour = apply_training_tour_alias(artist, normalize_tour_name(concert_name))
    assert tour.value == tour_name


@pytest.mark.parametrize(
    ("cast", "artist"),
    [
        (["스트레이 키즈"], "Stray Kids"),
        (["엑소(EXO)"], "EXO"),
        (
            ["김준면", "박찬열", "김종인", "도경수", "변백현", "오세훈", "김민석 등"],
            "EXO",
        ),
    ],
)
def test_supported_artist_matches_kopis_cast(cast: list[str], artist: str) -> None:
    assert normalize_artist(concert_name="월드 투어", cast_names=cast).value == artist


@pytest.mark.parametrize(
    ("concert_name", "cast_names", "code"),
    [
        ("성시경 연말 콘서트: 성시경", ["성시경"], "ARTIST_UNSUPPORTED"),
        ("EXO-CBX FAN MEETING", ["첸백시"], "ARTIST_UNSUPPORTED"),
        ("EXO 멤버 수호 솔로 콘서트", ["수호"], "ARTIST_UNSUPPORTED"),
        ("EXO 멤버 수호 솔로 콘서트", ["수호(EXO)"], "ARTIST_UNSUPPORTED"),
        ("콘서트", ["김준면", "김준면", "김준면", "김준면 등"], "ARTIST_UNSUPPORTED"),
        ("콘서트", ["EXO", "이희승", "박종성", "심재윤", "박성훈"], "ARTIST_AMBIGUOUS"),
        ("에픽하이 콘서트", [], "ARTIST_UNRESOLVED"),
    ],
)
def test_unsupported_or_unknown_artists_are_rejected(
    concert_name: str, cast_names: list[str], code: str
) -> None:
    with pytest.raises(AIInputError) as error:
        normalize_artist(concert_name=concert_name, cast_names=cast_names)
    assert error.value.code == code


@pytest.mark.parametrize(
    ("end_date", "schedule"),
    [
        (date(2027, 3, 13), "금요일(19:00, 25:00), 토요일(18:00)"),
        (date(2027, 3, 14), "금요일(19:00), 토요일(18:00)"),
    ],
)
def test_strict_schedule_rejects_partial_schedule(
    end_date: date, schedule: str
) -> None:
    with pytest.raises(AIInputError) as error:
        parse_strict_schedule(
            start_date=date(2027, 3, 12), end_date=end_date, schedule=schedule
        )
    assert error.value.code == "KOPIS_SCHEDULE_INCOMPLETE"

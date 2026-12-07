import asyncio
import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime
from time import monotonic
from typing import Final
from xml.etree import ElementTree

import httpx
from fastapi import status

from app.core.exceptions import APIError
from app.schemas.kopis import (
    KopisPerformanceSearchItemResponse,
    KopisPerformanceSearchMetaResponse,
    KopisPerformanceSearchResponse,
    KopisUpcomingPerformanceMetaResponse,
    KopisUpcomingPerformanceResponse,
)
from app.services.kopis_schedule import parse_kopis_artist_names


@dataclass(frozen=True)
class KopisPerformanceDetail:
    kopis_id: str
    concert_name: str
    start_date: date
    end_date: date
    venue_id: str
    venue_name: str
    cast: str | None
    genre: str
    status: str
    runtime: str | None
    schedule: str | None
    poster_url: str | None
    raw_xml: str


@dataclass(frozen=True)
class KopisVenueDetail:
    kopis_venue_id: str
    name: str
    address: str
    latitude: float
    longitude: float
    raw_xml: str


class KopisClient:
    _PROVIDER: Final[str] = "kopis"
    _PERFORMANCE_SEARCH_SCAN_SIZE: Final[int] = 100
    _PERFORMANCE_SEARCH_MAX_PROVIDER_PAGES: Final[int] = 10

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://kopis.or.kr/openApi/restful",
        timeout_seconds: float = 5.0,
        detail_cache_ttl_seconds: float = 1800.0,
        detail_cache_max_entries: int = 500,
        upcoming_cache_ttl_seconds: float = 900.0,
        detail_concurrency: int = 5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.detail_cache_ttl_seconds = detail_cache_ttl_seconds
        self.detail_cache_max_entries = detail_cache_max_entries
        self.upcoming_cache_ttl_seconds = upcoming_cache_ttl_seconds
        self.detail_concurrency = detail_concurrency
        self.transport = transport
        self._detail_cache: OrderedDict[
            str, tuple[float, KopisPerformanceDetail]
        ] = OrderedDict()
        self._upcoming_cache: dict[
            tuple[date, date],
            tuple[float, tuple[KopisPerformanceSearchItemResponse, ...]],
        ] = {}

    async def search_performances(
        self,
        *,
        query: str,
        date_from: date,
        date_to: date,
        page: int = 1,
        size: int = 20,
        performance_status: str = "ongoing",
        provider_status: str = "02",
    ) -> KopisPerformanceSearchResponse:
        normalized_query = self._normalize_artist_name(query)
        result_start = (page - 1) * size
        result_end = result_start + size
        matches: list[KopisPerformanceSearchItemResponse] = []
        scanned_count = 0
        provider_has_next = True
        provider_page = 1

        while (
            provider_has_next
            and provider_page <= self._PERFORMANCE_SEARCH_MAX_PROVIDER_PAGES
            and len(matches) <= result_end
        ):
            response = await self._get(
                "/pblprfr",
                params={
                    "stdate": date_from.strftime("%Y%m%d"),
                    "eddate": date_to.strftime("%Y%m%d"),
                    "cpage": provider_page,
                    "rows": self._PERFORMANCE_SEARCH_SCAN_SIZE,
                    "prfstate": provider_status,
                },
            )
            root = self._parse_xml(response)
            candidates = [
                self._parse_search_item(item)
                for item in root.findall(".//db")
            ][: self._PERFORMANCE_SEARCH_SCAN_SIZE]
            scanned_count += len(candidates)
            matches.extend(
                item
                for item in candidates
                if normalized_query
                in self._normalize_artist_name(item.concert_name)
            )
            provider_has_next = (
                len(candidates) == self._PERFORMANCE_SEARCH_SCAN_SIZE
            )
            provider_page += 1

        items = matches[result_start:result_end]
        has_next = len(matches) > result_end
        partial = provider_has_next and (
            provider_page > self._PERFORMANCE_SEARCH_MAX_PROVIDER_PAGES
            or len(matches) > result_end
        )
        return KopisPerformanceSearchResponse(
            items=items,
            meta=KopisPerformanceSearchMetaResponse(
                date_from=date_from,
                date_to=date_to,
                page=page,
                size=size,
                has_next=has_next,
                search_by="performance",
                status=performance_status,
                scanned_count=scanned_count,
                partial=partial,
            ),
        )

    async def get_upcoming_performances(
        self,
        *,
        date_from: date,
        date_to: date,
        limit: int,
    ) -> KopisUpcomingPerformanceResponse:
        upcoming = self._get_cached_upcoming(date_from, date_to)
        if upcoming is None:
            response = await self._get(
                "/pblprfr",
                params={
                    "stdate": date_from.strftime("%Y%m%d"),
                    "eddate": date_to.strftime("%Y%m%d"),
                    "cpage": 1,
                    "rows": 100,
                    "shcate": "CCCD",
                    "prfstate": "01",
                },
            )
            root = self._parse_xml(response)
            items = [
                self._parse_search_item(item) for item in root.findall(".//db")
            ]
            upcoming = tuple(
                sorted(
                    (
                        item
                        for item in items
                        if item.genre == "대중음악"
                        and item.status == "공연예정"
                    ),
                    key=lambda item: (
                        item.start_date,
                        item.concert_name,
                        item.kopis_id,
                    ),
                )
            )
            self._cache_upcoming(date_from, date_to, upcoming)
        return KopisUpcomingPerformanceResponse(
            items=list(upcoming[:limit]),
            meta=KopisUpcomingPerformanceMetaResponse(
                date_from=date_from,
                date_to=date_to,
                limit=limit,
            ),
        )

    def _get_cached_upcoming(
        self,
        date_from: date,
        date_to: date,
    ) -> tuple[KopisPerformanceSearchItemResponse, ...] | None:
        key = (date_from, date_to)
        cached = self._upcoming_cache.get(key)
        if cached is None:
            return None
        expires_at, items = cached
        if expires_at <= monotonic():
            self._upcoming_cache.pop(key, None)
            return None
        return items

    def _cache_upcoming(
        self,
        date_from: date,
        date_to: date,
        items: tuple[KopisPerformanceSearchItemResponse, ...],
    ) -> None:
        if self.upcoming_cache_ttl_seconds <= 0:
            return
        self._upcoming_cache[(date_from, date_to)] = (
            monotonic() + self.upcoming_cache_ttl_seconds,
            items,
        )

    async def search_performances_by_artist(
        self,
        *,
        query: str,
        date_from: date,
        date_to: date,
        page: int = 1,
        size: int = 20,
        candidate_limit: int = 20,
        artist_aliases: dict[str, list[str]] | None = None,
        performance_status: str = "ongoing",
        provider_status: str = "02",
        provider_status_label: str = "공연중",
    ) -> KopisPerformanceSearchResponse:
        scan_size = min(size, candidate_limit)
        response = await self._get(
            "/pblprfr",
            params={
                "stdate": date_from.strftime("%Y%m%d"),
                "eddate": date_to.strftime("%Y%m%d"),
                "cpage": page,
                "rows": scan_size,
                "shcate": "CCCD",
                "prfstate": provider_status,
            },
        )
        root = self._parse_xml(response)
        candidates = [
            self._parse_search_item(item) for item in root.findall(".//db")
        ][:scan_size]
        aliases = self._resolve_artist_aliases(query, artist_aliases or {})
        semaphore = asyncio.Semaphore(self.detail_concurrency)

        async def get_detail(kopis_id: str) -> KopisPerformanceDetail:
            async with semaphore:
                return await self.get_performance(kopis_id)

        details = await asyncio.gather(
            *(get_detail(candidate.kopis_id) for candidate in candidates)
        )
        items = [
            candidate
            for candidate, detail in zip(candidates, details, strict=True)
            if candidate.genre == "대중음악"
            and candidate.status == provider_status_label
            and detail.status == provider_status_label
            and self._cast_matches_artist(
                detail.cast,
                aliases,
                concert_name=detail.concert_name,
            )
        ]
        has_next = len(candidates) == scan_size
        return KopisPerformanceSearchResponse(
            items=items,
            meta=KopisPerformanceSearchMetaResponse(
                date_from=date_from,
                date_to=date_to,
                page=page,
                size=size,
                has_next=has_next,
                search_by="artist",
                status=performance_status,
                scanned_count=len(candidates),
                partial=has_next,
            ),
        )

    async def get_performance(
        self,
        kopis_id: str,
        *,
        use_cache: bool = True,
    ) -> KopisPerformanceDetail:
        if use_cache:
            cached = self._get_cached_detail(kopis_id)
            if cached is not None:
                return cached

        response = await self._get(f"/pblprfr/{kopis_id}")
        root = self._parse_xml(response)
        item = root.find(".//db")
        if item is None:
            raise APIError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="KOPIS_PERFORMANCE_NOT_FOUND",
                message="KOPIS에서 공연을 찾을 수 없습니다.",
                details={"provider": self._PROVIDER, "kopis_id": kopis_id},
            )

        try:
            response_id = self._required_text(item, "mt20id")
            if response_id != kopis_id:
                raise ValueError("KOPIS ID mismatch")
            detail = KopisPerformanceDetail(
                kopis_id=response_id,
                concert_name=self._required_text(item, "prfnm"),
                start_date=self._parse_date(self._required_text(item, "prfpdfrom")),
                end_date=self._parse_date(self._required_text(item, "prfpdto")),
                venue_id=self._required_text(item, "mt10id"),
                venue_name=self._required_text(item, "fcltynm"),
                cast=self._optional_text(item, "prfcast"),
                genre=self._required_text(item, "genrenm"),
                status=self._required_text(item, "prfstate"),
                runtime=self._optional_text(item, "prfruntime"),
                schedule=self._optional_text(item, "dtguidance"),
                poster_url=self._optional_text(item, "poster"),
                raw_xml=response.text,
            )
            self._cache_detail(detail)
            return detail
        except (TypeError, ValueError) as exc:
            raise self._invalid_response_error() from exc

    async def get_venue(self, kopis_venue_id: str) -> KopisVenueDetail:
        response = await self._get(f"/prfplc/{kopis_venue_id}")
        root = self._parse_xml(response)
        item = root.find(".//db")
        if item is None:
            raise APIError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="KOPIS_VENUE_NOT_FOUND",
                message="KOPIS에서 공연장을 찾을 수 없습니다.",
                details={
                    "provider": self._PROVIDER,
                    "kopis_venue_id": kopis_venue_id,
                },
            )

        try:
            response_id = self._required_text(item, "mt10id")
            if response_id != kopis_venue_id:
                raise ValueError("KOPIS venue ID mismatch")
            latitude = float(self._required_text(item, "la"))
            longitude = float(self._required_text(item, "lo"))
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                raise ValueError("coordinates out of range")
            return KopisVenueDetail(
                kopis_venue_id=response_id,
                name=self._required_text(item, "fcltynm"),
                address=self._required_text(item, "adres"),
                latitude=latitude,
                longitude=longitude,
                raw_xml=response.text,
            )
        except (TypeError, ValueError) as exc:
            raise self._invalid_response_error() from exc

    async def _get(
        self,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
    ) -> httpx.Response:
        if not self.api_key:
            raise APIError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                code="KOPIS_API_NOT_CONFIGURED",
                message="KOPIS 공연 검색 API가 설정되지 않았습니다.",
                details={"provider": self._PROVIDER},
            )

        request_params = {"service": self.api_key, **(params or {})}
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                transport=self.transport,
                follow_redirects=False,
            ) as client:
                response = await client.get(path, params=request_params)
        except httpx.TimeoutException as exc:
            raise APIError(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                code="KOPIS_API_TIMEOUT",
                message="KOPIS 공연 검색 응답 시간이 초과되었습니다.",
                details={"provider": self._PROVIDER},
            ) from exc
        except httpx.RequestError as exc:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KOPIS_API_UNAVAILABLE",
                message="KOPIS 공연 검색 서비스에 연결할 수 없습니다.",
                details={"provider": self._PROVIDER},
            ) from exc

        if response.is_error or response.is_redirect:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KOPIS_API_ERROR",
                message="KOPIS 공연 검색 중 외부 서비스 오류가 발생했습니다.",
                details={
                    "provider": self._PROVIDER,
                    "upstream_status": response.status_code,
                },
            )
        return response

    def _parse_xml(self, response: httpx.Response) -> ElementTree.Element:
        try:
            root = ElementTree.fromstring(response.content)
        except ElementTree.ParseError as exc:
            raise self._invalid_response_error() from exc

        error_code = self._find_first_text(
            root,
            ("returncode", "returnReasonCode", "errorCode", "code"),
        )
        error_message = self._find_first_text(
            root,
            ("errmsg", "errMsg", "returnAuthMsg", "errorMessage", "message"),
        )
        if error_code == "04":
            return ElementTree.Element("dbs")
        if error_code and error_code not in {"00", "0"}:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KOPIS_API_ERROR",
                message="KOPIS 공연 검색 중 외부 서비스 오류가 발생했습니다.",
                details={"provider": self._PROVIDER, "upstream_code": error_code},
            )
        if error_message and root.find(".//db") is None:
            raise APIError(
                status_code=status.HTTP_502_BAD_GATEWAY,
                code="KOPIS_API_ERROR",
                message="KOPIS 공연 검색 중 외부 서비스 오류가 발생했습니다.",
                details={"provider": self._PROVIDER},
            )
        return root

    def _parse_search_item(
        self, item: ElementTree.Element
    ) -> KopisPerformanceSearchItemResponse:
        try:
            return KopisPerformanceSearchItemResponse(
                kopis_id=self._required_text(item, "mt20id"),
                concert_name=self._required_text(item, "prfnm"),
                start_date=self._parse_date(self._required_text(item, "prfpdfrom")),
                end_date=self._parse_date(self._required_text(item, "prfpdto")),
                venue_name=self._required_text(item, "fcltynm"),
                genre=self._optional_text(item, "genrenm"),
                status=self._required_text(item, "prfstate"),
                poster_url=self._optional_text(item, "poster"),
            )
        except (TypeError, ValueError) as exc:
            raise self._invalid_response_error() from exc

    def _get_cached_detail(self, kopis_id: str) -> KopisPerformanceDetail | None:
        cached = self._detail_cache.get(kopis_id)
        if cached is None:
            return None
        expires_at, detail = cached
        if expires_at <= monotonic():
            self._detail_cache.pop(kopis_id, None)
            return None
        self._detail_cache.move_to_end(kopis_id)
        return detail

    def _cache_detail(self, detail: KopisPerformanceDetail) -> None:
        if self.detail_cache_ttl_seconds <= 0:
            return
        self._detail_cache[detail.kopis_id] = (
            monotonic() + self.detail_cache_ttl_seconds,
            detail,
        )
        self._detail_cache.move_to_end(detail.kopis_id)
        while len(self._detail_cache) > self.detail_cache_max_entries:
            self._detail_cache.popitem(last=False)

    @classmethod
    def _resolve_artist_aliases(
        cls,
        query: str,
        aliases_by_artist: dict[str, list[str]],
    ) -> set[str]:
        normalized_query = cls._normalize_artist_name(query)
        for canonical_name, aliases in aliases_by_artist.items():
            names = {canonical_name, *aliases}
            normalized_names = {cls._normalize_artist_name(name) for name in names}
            if normalized_query in normalized_names:
                return {name for name in normalized_names if name}
        return {normalized_query} if normalized_query else set()

    @classmethod
    def _cast_matches_artist(
        cls,
        cast: str | None,
        aliases: set[str],
        *,
        concert_name: str | None = None,
    ) -> bool:
        if not aliases:
            return False
        artist_names = parse_kopis_artist_names(
            cast,
            concert_name=concert_name,
        )
        cast_names = [
            part
            for artist_name in artist_names
            for part in re.split(r"[()\[\]]+", artist_name)
        ]
        normalized_cast_names = {
            cls._normalize_artist_name(name) for name in cast_names if name.strip()
        }
        return any(
            alias in cast_name
            for alias in aliases
            for cast_name in normalized_cast_names
        )

    @staticmethod
    def _normalize_artist_name(value: str) -> str:
        return "".join(character for character in value.casefold() if character.isalnum())

    @staticmethod
    def _required_text(item: ElementTree.Element, tag: str) -> str:
        value = KopisClient._optional_text(item, tag)
        if value is None:
            raise ValueError(f"missing {tag}")
        return value

    @staticmethod
    def _optional_text(item: ElementTree.Element, tag: str) -> str | None:
        child = item.find(tag)
        if child is None or child.text is None:
            return None
        value = child.text.strip()
        return value or None

    @staticmethod
    def _find_first_text(
        root: ElementTree.Element, tags: tuple[str, ...]
    ) -> str | None:
        for tag in tags:
            child = root.find(f".//{tag}")
            if child is not None and child.text and child.text.strip():
                return child.text.strip()
        return None

    @staticmethod
    def _parse_date(value: str) -> date:
        for pattern in ("%Y.%m.%d", "%Y-%m-%d", "%Y%m%d"):
            try:
                return datetime.strptime(value, pattern).date()
            except ValueError:
                continue
        raise ValueError("invalid date")

    @classmethod
    def _invalid_response_error(cls) -> APIError:
        return APIError(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="KOPIS_API_INVALID_RESPONSE",
            message="KOPIS 공연 검색 응답을 처리할 수 없습니다.",
            details={"provider": cls._PROVIDER},
        )

# Matcha-BE

Matcha 서비스의 FastAPI 백엔드입니다.

## Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/)
- Docker

## Installation

```bash
uv sync --dev
```

환경변수는 프로젝트 루트의 `.env`에 직접 설정합니다. `.env`와 `.env.*` 파일은
민감정보 보호를 위해 Git에서 추적하지 않습니다.
카카오 장소 검색을 사용하려면 카카오 디벨로퍼스의 REST API 키를
`KAKAO_REST_API_KEY`에 설정해야 합니다.
새 카카오 앱은 앱 관리 페이지의 **카카오맵 > 사용 설정**에서 상태를
**ON**으로 활성화해야 합니다. 자세한 절차는
[카카오맵 API 사용 방법](https://developers.kakao.com/docs/ko/kakaomap/common#%EC%82%AC%EC%9A%A9-%EB%B0%A9%EB%B2%95)을 참고하세요.

KOPIS 공연 검색을 사용하려면 KOPIS에서 발급받은 인증키를
`KOPIS_API_KEY`에 설정해야 합니다. 인증키는 요청 URL에 포함되므로 애플리케이션
로그에 전체 외부 요청 URL을 기록하지 마세요.
공연 import는 공유 데이터를 변경하므로 별도의 운영자 키를
`KOPIS_IMPORT_API_KEY`에 설정하고 `X-KOPIS-Import-Key` 헤더로 전달해야 합니다.

아티스트의 한글·영문·그룹명 별칭은 JSON 객체로 설정합니다.

```dotenv
KOPIS_ARTIST_ALIASES={"아이브":["IVE"],"방탄소년단":["BTS"]}
```

애플리케이션과 테스트는 PostgreSQL/PostGIS를 사용합니다. 로컬 DB를 시작하세요.

```bash
docker compose up -d postgres postgres-test
```

상태 확인:

```bash
docker compose ps
```

## Database migration

```bash
uv run alembic upgrade head
```

새 마이그레이션 생성:

```bash
uv run alembic revision --autogenerate -m "describe change"
```

## Run

```bash
uv run fastapi dev
```

- API 문서: http://127.0.0.1:8000/docs
- API 헬스체크: http://127.0.0.1:8000/api/v1/health
- 호환용 헬스체크: http://127.0.0.1:8000/health
- 공연 회차 목록: http://127.0.0.1:8000/api/v1/performances
- KOPIS 공연 검색: http://127.0.0.1:8000/api/v1/performances/search?query=아이돌
- 목적지 장소 검색: http://127.0.0.1:8000/api/v1/places/search?query=서울역

### KOPIS 공연 검색과 가져오기

KOPIS 검색 결과는 DB에 저장하지 않습니다. 사용자가 예측 대상으로 선택한 회차만
가져오기 API를 통해 `performances`와 `venues`에 저장하며, 가져온 KOPIS 원본 XML과
수집 시각은 `data_source_records`에 보관합니다.

검색 기간은 별도 입력을 받지 않습니다. 서버가 `Asia/Seoul` 기준 호출일을 시작일로,
호출일의 29일 뒤를 종료일로 계산해 양 끝 날짜를 포함한 30일을 조회합니다. 실제 적용된
기간은 응답 `meta.date_from`, `meta.date_to`로 반환합니다. 결과는 KOPIS 상태가
`공연중`인 공연만 반환하며 `search_by=performance`는 공연명을 직접 검색합니다.

```http
GET /api/v1/performances/search?query=아이돌&search_by=performance&page=1&size=20
```

`search_by=artist`는 공연중인 대중음악 후보만 조회한 뒤 공연 상세의 출연진을
아티스트 별칭과 비교합니다. 후보 검사 수는 요청 `size`와 서버 후보 한도(기본 20건)
중 작은 값으로 정해 반환 크기보다 많은 일치 결과를 버리지 않습니다.
검사 한도에 도달하면 응답의 `meta.partial`이 `true`입니다.

```http
GET /api/v1/performances/search?query=아이브&search_by=artist
```

상세 응답은 기본 30분, 최대 500건까지 프로세스 메모리에 캐시합니다. 여러 서버
인스턴스가 캐시를 공유해야 하면 추후 Redis 등 공용 캐시로 교체해야 합니다.

검색 결과에서 공연을 선택한 뒤 실제 회차 시작 시각과 서비스에서 사용할 아티스트명을
지정해 가져옵니다. `scheduled_start_at`에는 시간대 오프셋이 필요합니다.

```http
POST /api/v1/performances/import
Content-Type: application/json
X-KOPIS-Import-Key: {운영자 키}

{
  "kopis_id": "PF123456",
  "artist_name": "샘플 아이돌",
  "scheduled_start_at": "2026-12-10T19:00:00+09:00",
  "show_sequence": 1
}
```

처음 저장하면 `201 Created`, 같은 KOPIS 공연과 시작 시각을 다시 가져오면 기존 회차를
갱신하고 `200 OK`를 반환합니다. 이후 조회·예측 API에는 응답의 내부 `id`를 사용합니다.
운영자 키가 없거나 일치하지 않으면 저장 전에 요청을 거부합니다.

## Test

```bash
uv run pytest
```

## Project structure

```text
app/
├── api/          # API 라우터와 엔드포인트
├── core/         # 환경설정 등 공통 구성
├── db/           # DB 엔진, 세션, 모델 베이스
├── models/       # SQLAlchemy 모델
├── schemas/      # 요청/응답 스키마
└── main.py       # FastAPI 애플리케이션 팩토리
```

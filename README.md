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

브라우저에서 API를 호출할 프론트엔드 Origin은 쉼표로 구분합니다. 운영 배포에는
와일드카드(`*`) 대신 실제 주소만 지정합니다.

```dotenv
CORS_ALLOWED_ORIGINS=http://localhost:5173,https://smwu-matcha.vercel.app
```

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

## Azure Container Apps deployment

배포 대상은 `smu-team2` 리소스 그룹의 `Korea Central` 리전이다. 아래 명령은
Container Registry, Container Apps 환경과 앱을 만들 수 있으므로 팀 구독의 리소스
생성 권한과 비용 정책을 먼저 확인한다.

### 1. Azure PostgreSQL 준비

Azure Database for PostgreSQL Flexible Server 17과 `matcha` 데이터베이스를 만든다.
서버 매개 변수 `azure.extensions`에서 `POSTGIS`를 허용한 후 TLS 연결 문자열을
준비한다.

```dotenv
DATABASE_URL=postgresql+psycopg://<user>:<url-encoded-password>@<server>.postgres.database.azure.com:5432/matcha?sslmode=require
```

로컬에서 최초 마이그레이션을 실행할 때만 현재 공인 IP를 DB 방화벽에 허용하고,
작업 후 규칙을 제거한다.

```bash
DATABASE_URL='<azure-database-url>' uv run alembic upgrade head
```

PowerShell에서는 현재 세션에 환경변수를 설정한 뒤 실행한다.

```powershell
$env:DATABASE_URL = '<azure-database-url>'
uv run alembic upgrade head
Remove-Item Env:DATABASE_URL
```

### 2. 컨테이너 앱 생성

Azure CLI와 Container Apps 확장을 설치하고 팀 테넌트에 로그인한다.

```powershell
az login --tenant dscpu.onmicrosoft.com
az account set --subscription '<team-subscription-id>'
az extension add --name containerapp --upgrade
```

프로젝트 루트에서 이미지를 빌드하고 외부 HTTPS ingress가 있는 앱을 만든다.

```powershell
az containerapp up --name matcha-api-dev --resource-group smu-team2 --location koreacentral --environment matcha-dev-env --source . --ingress external --env-vars 'DEBUG=false' 'CORS_ALLOWED_ORIGINS=http://localhost:5173,https://smwu-matcha.vercel.app'
```

Dockerfile의 `EXPOSE 8000`을 기준으로 ingress 대상 포트가 설정된다.

KOPIS 상세 캐시는 프로세스 메모리에 있으므로 공용 캐시를 도입하기 전까지 최대
replica를 1로 제한한다. Swagger 응답의 콜드 스타트를 피하려면 최소 replica도 1로
설정한다.

```powershell
az containerapp update --name matcha-api-dev --resource-group smu-team2 --min-replicas 1 --max-replicas 1
```

### 3. 설정과 비밀값 주입

`DATABASE_URL`, `KAKAO_REST_API_KEY`, `KOPIS_API_KEY`,
`KOPIS_IMPORT_API_KEY`는 Container Apps의 **Secrets**에 등록하고, 같은 이름의
환경변수가 해당 secret을 참조하게 설정한다. 비밀값을 문서, Git 또는 명령 기록에
남기지 않는다. 비밀값이 아닌 설정은 다음과 같이 적용한다.

```powershell
az containerapp update --name matcha-api-dev --resource-group smu-team2 --set-env-vars 'DEBUG=false' 'CORS_ALLOWED_ORIGINS=http://localhost:5173,https://smwu-matcha.vercel.app'
```

Azure Portal에서는 Container App의 **Settings > Secrets**에서 비밀값을 만든 뒤
**Containers > Environment variables**에서 `secretref`로 연결할 수 있다.

### 4. 배포 확인과 프론트 전달

```text
https://<container-app-fqdn>/api/v1/health
https://<container-app-fqdn>/docs
https://<container-app-fqdn>/openapi.json
```

헬스체크, Swagger UI와 실제 카카오·KOPIS 요청을 확인한 뒤 `/docs`와
`/openapi.json` 주소를 프론트엔드 팀에 전달한다. 운영자용
`KOPIS_IMPORT_API_KEY`는 공유하지 않는다.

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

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

환경변수 기본값은 [`.env.example`](.env.example)에서 확인할 수 있습니다.
로컬에서 값을 변경해야 한다면 파일을 복사해 `.env`를 생성하세요.
카카오 장소 검색을 사용하려면 카카오 디벨로퍼스의 REST API 키를
`KAKAO_REST_API_KEY`에 설정해야 합니다.
새 카카오 앱은 앱 관리 페이지의 **카카오맵 > 사용 설정**에서 상태를
**ON**으로 활성화해야 합니다. 자세한 절차는
[카카오맵 API 사용 방법](https://developers.kakao.com/docs/ko/kakaomap/common#%EC%82%AC%EC%9A%A9-%EB%B0%A9%EB%B2%95)을 참고하세요.

```powershell
Copy-Item .env.example .env
```

macOS/Linux에서는 `cp .env.example .env`를 사용합니다.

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
- 목적지 장소 검색: http://127.0.0.1:8000/api/v1/places/search?query=서울역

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

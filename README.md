# Matcha-BE

공연 종료 시각을 예측하고 귀가 경로와 막차 위험 알림을 제공하는 Matcha의 FastAPI 백엔드입니다.

## 주요 기능

- KOPIS 공연 검색, 회차 확정 및 공연장 정보 관리
- AI 기반 공연 종료·퇴장 예상 시각 계산
- 카카오 장소 검색, 대중교통 후보 및 미래 자동차 경로 조회
- ODsay 경로·막차 시간표 기반 권장 퇴장 시각과 위험도 계산
- 브라우저 설치별 FCM 퇴장·막차 위험 알림 예약 및 발송

모든 공개 API는 `/api/v1` 아래에 있으며, 요청과 응답의 상세 계약은 실행 후
[Swagger UI](http://127.0.0.1:8000/docs)에서 확인할 수 있습니다.

## 기술 스택

- Python 3.12+, FastAPI, SQLAlchemy 2.x, Alembic
- PostgreSQL 17, PostGIS 3.5
- `uv` 패키지 관리
- Azure Functions, Firebase Cloud Messaging

## 로컬 실행

필요한 도구는 Python 3.12 이상, [uv](https://docs.astral.sh/uv/), Docker입니다.

```bash
docker compose up -d postgres postgres-test
uv sync --dev
uv run alembic upgrade head
uv run fastapi dev
```

기본 접속 주소:

- API: `http://127.0.0.1:8000`
- Swagger UI: `http://127.0.0.1:8000/docs`
- 상태 확인: `http://127.0.0.1:8000/api/v1/health`

로컬 DB는 `127.0.0.1:5432/matcha`, 테스트 DB는
`127.0.0.1:5433/matcha_test`를 기본으로 사용합니다.

## 환경변수

루트의 `.env`에 필요한 값을 설정합니다. 외부 API를 사용하는 기능만 해당 키가 필요합니다.

```dotenv
DATABASE_URL=postgresql+psycopg://matcha:matcha@127.0.0.1:5432/matcha
TEST_DATABASE_URL=postgresql+psycopg://matcha:matcha@127.0.0.1:5433/matcha_test

KOPIS_API_KEY=
KOPIS_IMPORT_API_KEY=
KAKAO_REST_API_KEY=
ODSAY_API_KEY=

CORS_ALLOWED_ORIGINS=http://localhost:3000
```

| 변수 | 용도 |
|---|---|
| `KOPIS_API_KEY` | 공연 검색 및 상세 조회 |
| `KOPIS_IMPORT_API_KEY` | 운영자용 공연 가져오기 인증 |
| `KAKAO_REST_API_KEY` | 장소 검색, 대중교통 후보 및 미래 자동차 경로 |
| `ODSAY_API_KEY` | 막차 경로와 시간표 분석 |
| `CORS_ALLOWED_ORIGINS` | 허용할 브라우저 Origin. 여러 값은 쉼표로 구분 |

외부 API의 base URL, timeout, cache TTL과 최대 항목 수는
[`app/core/config.py`](app/core/config.py)에서 지원하는 환경변수로 조정할 수 있습니다.
API 키와 서비스 계정 JSON은 저장소에 커밋하지 않습니다.


## 알림 발송 환경

`function_app.py`의 Azure Functions 작업이 발송 시각이 지난 예약을 매분 조회해 FCM으로
전송합니다. Function App에는 API와 같은 `DATABASE_URL`과 다음 설정을 주입합니다.

```dotenv
FIREBASE_PROJECT_ID=
FIREBASE_SERVICE_ACCOUNT_JSON=
NOTIFICATION_DISPATCH_BATCH_SIZE=100
NOTIFICATION_RETRY_DELAY_SECONDS=60
NOTIFICATION_CLAIM_TIMEOUT_SECONDS=300
```

일시적인 발송 실패는 재시도하며, FCM에서 해제된 설치로 판정하면 해당 설치를
비활성화합니다. Firebase 서비스 계정과 FID는 응답이나 로그에 노출하지 않습니다.


## 프로젝트 구조

```text
app/
├── api/routes/  # FastAPI 엔드포인트
├── clients/     # 외부 API와 FCM 클라이언트
├── core/        # 설정과 공통 예외
├── db/          # 엔진, 세션과 모델 베이스
├── models/      # SQLAlchemy 모델
├── schemas/     # Pydantic 요청·응답 모델
└── services/    # 도메인 로직
matcha_ai/       # 종료 시각 예측 모델 코드
alembic/         # DB 마이그레이션
tests/           # API 및 통합 회귀 테스트
function_app.py  # 알림 발송 Azure Functions 진입점
```

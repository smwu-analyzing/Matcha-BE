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

## API

- `GET /api/v1/home/upcoming-performances?limit=3`: KOPIS의 다가오는 대중음악 공연 3~5개 조회
- `GET /api/v1/performances/search`: KOPIS 공연 검색
- `GET /api/v1/performances`: 내부 DB에 등록된 공연 회차 조회

홈 공연 목록은 기본 15분 동안 프로세스 메모리에 캐시하며
`KOPIS_UPCOMING_CACHE_TTL_SECONDS`로 조정할 수 있습니다.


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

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

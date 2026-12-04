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

- `GET /api/v1/performances/upcoming?limit=3`: KOPIS의 다가오는 대중음악 공연 3~5개 조회
- `GET /api/v1/performances/kopis/{kopis_id}`: KOPIS 공연의 날짜·회차 상세 조회
- `GET /api/v1/performances/search`: KOPIS 공연 검색
- `GET /api/v1/notification-preferences/{installation_id}`: 알림 설정 조회
- `PUT /api/v1/notification-preferences/{installation_id}`: 알림 설정 생성·갱신

홈 공연 목록은 기본 15분 동안 프로세스 메모리에 캐시하며
`KOPIS_UPCOMING_CACHE_TTL_SECONDS`로 조정할 수 있습니다.

공연 선택 화면은 `/performances/upcoming` 또는 `/performances/search`에서
`kopis_id`를 받은 뒤 `/performances/kopis/{kopis_id}`로 날짜와 회차를
조회합니다. 예정 공연 검색은 `status=upcoming`을 사용합니다. 사용자가
회차를 선택한 다음 귀가 설정 화면에서는 `/places/search`로 목적지를
검색합니다.

알림 설정은 로그인 기능이 없는 MVP에서 브라우저가 생성해 로컬에 보관하는
UUID를 `installation_id`로 사용합니다. 퇴장 알림과 공연 종료 알림을 각각
켜거나 끌 수 있으며 사전 알림 시간은 UI와 동일하게 5분, 10분, 20분 중에서
선택합니다. 이 API는 설정만 저장하며 FCM 기기 등록, 알림 예약과 실제 발송은
후속 기능에서 연결합니다.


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

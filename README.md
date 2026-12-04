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
- `GET /api/v1/push-installations/{installation_id}`: FCM 설치 등록 상태 조회
- `PUT /api/v1/push-installations/{installation_id}`: FCM Installation ID 등록·갱신
- `DELETE /api/v1/push-installations/{installation_id}`: FCM 설치 등록 해제

홈 공연 목록은 기본 15분 동안 프로세스 메모리에 캐시하며
`KOPIS_UPCOMING_CACHE_TTL_SECONDS`로 조정할 수 있습니다.

공연 선택 화면은 `/performances/upcoming` 또는 `/performances/search`에서
`kopis_id`를 받은 뒤 `/performances/kopis/{kopis_id}`로 날짜와 회차를
조회합니다. 예정 공연 검색은 `status=upcoming`을 사용합니다. 사용자가
회차를 선택한 다음 귀가 설정 화면에서는 `/places/search`로 목적지를
검색합니다.

알림 설정은 로그인 기능이 없는 MVP에서 브라우저가 생성해 로컬에 보관하는
UUID를 `installation_id`로 사용합니다. 퇴장 알림과 막차 위험 알림을 각각
켜거나 끌 수 있으며 사전 알림 시간은 UI와 동일하게 5분, 10분, 20분 중에서
선택합니다. 이 API는 설정만 저장하며 FCM 기기 등록, 알림 예약과 실제 발송은
별도 구성으로 관리합니다.

막차 위험 알림 예약 타입은 `last_train_risk`입니다. 귀가 분석 결과에서 관람을
이어가면 막차를 놓칠 위험이 있다고 판단한 경우, 해당 기준 시각과 함께 내부
`schedule_notification`에 전달합니다.

FCM 등록 API는 Firebase Installation ID(FID)를 저장하지만 응답에는 반환하지
않습니다. 알림 예약은 공개 API로 받지 않고 귀가 분석 서비스가
`schedule_notification`을 호출해 생성합니다. 동일한 중복 방지 키의 미발송 예약은
새 기준 시각으로 갱신됩니다.

Azure Functions의 `function_app.py`는 매분 발송 시각이 지난 예약을 조회해 FCM으로
전송합니다. 일시적인 실패는 1분 후 최대 3회까지 재시도하고, FCM에서 해제된 설치로
판정하면 해당 설치를 비활성화합니다. Function App에는 FastAPI와 동일한
`DATABASE_URL`과 아래 설정을 Secret/App Setting으로 주입합니다.

```text
FIREBASE_PROJECT_ID=<Firebase 프로젝트 ID>
FIREBASE_SERVICE_ACCOUNT_JSON=<서비스 계정 JSON 전체>
NOTIFICATION_DISPATCH_BATCH_SIZE=100
NOTIFICATION_RETRY_DELAY_SECONDS=60
NOTIFICATION_CLAIM_TIMEOUT_SECONDS=300
```

`FIREBASE_SERVICE_ACCOUNT_JSON`과 FID는 로그에 기록하지 않습니다. 실제 브라우저
권한 요청과 FID 발급은 프론트엔드에서 구현해야 합니다.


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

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

## Database migrations

로컬에서는 애플리케이션을 실행하기 전에 현재 `DATABASE_URL`을 대상으로
마이그레이션을 적용합니다.

```bash
uv run alembic upgrade head
```

배포용 컨테이너는 시작할 때 `alembic upgrade head`를 먼저 실행하고, 성공한
경우에만 Uvicorn을 시작합니다. 마이그레이션이 실패하면 새 컨테이너도 기동되지
않으므로 기존 정상 리비전으로 트래픽을 유지한 채 배포 실패를 확인할 수 있습니다.
동시에 여러 컨테이너가 시작되더라도 PostgreSQL advisory lock으로 마이그레이션을
한 번씩 순차 실행합니다.

## API

- `GET /api/v1/performances/upcoming?limit=3`: KOPIS의 다가오는 대중음악 공연 3~5개 조회
- `GET /api/v1/performances/kopis/{kopis_id}`: KOPIS 공연의 날짜·회차 상세 조회
- `GET /api/v1/performances/search`: KOPIS 공연 검색
- `GET /api/v1/routes/public-transit`: 카카오맵 대중교통 경로 후보 조회
- `GET /api/v1/notification-preferences/{installation_id}`: 알림 설정 조회
- `PUT /api/v1/notification-preferences/{installation_id}`: 알림 설정 생성·갱신
- `GET /api/v1/push-installations/{installation_id}`: FCM 설치 등록 상태 조회
- `PUT /api/v1/push-installations/{installation_id}`: FCM Installation ID 등록·갱신
- `DELETE /api/v1/push-installations/{installation_id}`: FCM 설치 등록 해제
- `POST /api/v1/performances/{performance_id}/notifications/exit`: AI 예상 퇴장 시각 알림 예약·갱신
- `DELETE /api/v1/performances/{performance_id}/notifications/exit/{installation_id}`: AI 예상 퇴장 시각 알림 취소
- `POST /api/v1/performances/{performance_id}/notifications/last-train-risk`: ODsay 막차 위험 분석 및 알림 예약·갱신
- `DELETE /api/v1/performances/{performance_id}/notifications/last-train-risk/{installation_id}`: 막차 위험 알림 취소

요청 본문·경로·쿼리 검증 실패는 `422 REQUEST_VALIDATION_ERROR`로 반환합니다.
응답은 다른 API 오류와 동일하게 `code`, `message`, `details` 구조를 사용하며,
민감한 요청 원문은 오류 상세에 포함하지 않습니다.

홈 공연 목록은 기본 15분 동안 프로세스 메모리에 캐시하며
`KOPIS_UPCOMING_CACHE_TTL_SECONDS`로 조정할 수 있습니다.

공연 선택 화면은 `/performances/upcoming` 또는 `/performances/search`에서
`kopis_id`를 받은 뒤 `/performances/kopis/{kopis_id}`로 날짜와 회차를
조회합니다. 상세의 `artist_names`는 KOPIS 출연진을 사용하며, 출연진이 비어 있고
공연명이 명확한 영문 `ARTIST CONCERT` 형식이면 공연명에서 보완합니다. 예정 공연
검색은 `status=upcoming`을 사용합니다. 사용자가
회차를 선택한 다음 귀가 설정 화면에서는 `/places/search`로 목적지를
검색합니다.

알림 설정은 로그인 기능이 없는 MVP에서 브라우저가 생성해 로컬에 보관하는
UUID를 `installation_id`로 사용합니다. 퇴장 알림과 막차 위험 알림을 각각
켜거나 끌 수 있으며 사전 알림 시간은 UI와 동일하게 5분, 10분, 20분 중에서
선택합니다. 이 API는 설정만 저장하며 FCM 기기 등록, 알림 예약과 실제 발송은
별도 구성으로 관리합니다.

막차 위험 알림 예약 타입은 `last_train_risk`입니다. 예약 API는 목적지 좌표를 받아
ODsay의 대중교통 경로 후보와 운행일별 지하철 막차 시간표를 조회하고, AI P50·P80·P90
종료 예상과 공연장 퇴장·첫 역 도보 시간을 비교합니다. `caution`, `warn`, `danger`이면
권장 퇴장 시각을 기준으로 예약하고, 같은 공연·설치 UUID의 미발송 예약은 갱신합니다.
다시 계산한 결과가 `safe`이면 대기 중인 위험 알림을 취소하며 `scheduled=false`를
반환합니다. 경로가 버스뿐이거나 막차 시간표를 확인할 수 없는 `unknown` 결과는 기존
예약을 변경하지 않고 `LAST_TRAIN_RISK_NOT_AVAILABLE` 오류를 반환합니다.

FCM 등록 API는 Firebase Installation ID(FID)를 저장하지만 응답에는 반환하지
않습니다. 예약 생성은 공통 `schedule_notification` 서비스를 사용하며, 동일한 중복 방지
키의 미발송 예약은 새 기준 시각으로 갱신됩니다.

회차 확정과 AI 연동이 끝난 공연은 `POST
/performances/{performance_id}/notifications/exit`로 퇴장 알림을 예약할 수 있습니다.
요청에는 브라우저 `installation_id`와 선택적인 HTTPS `click_url`을 전달합니다. 서버는
AI P90 종료 예상 시각에 공연장 기본 퇴장 소요 시간을 더한 `estimated_exit_at`을 기준으로
설치별 5분·10분·20분 전 설정을 적용합니다. 같은 공연 회차와 설치 UUID로 다시 요청하면
미발송 예약을 중복 생성하지 않고 최신 AI 결과와 설정으로 갱신합니다. 알림 설정이나 활성
FCM 설치가 없거나 퇴장 알림이 꺼져 있으면 `409`를 반환합니다.

막차 위험 예약 요청에는 브라우저 `installation_id`, 목적지의 WGS84 위도·경도·표시명과
선택적인 HTTPS `click_url`을 전달합니다. ODsay 결과는 실시간 열차 위치가 아니라 현재
경로 후보와 날짜별 막차 시간표이므로, 운행 장애나 임시 시간표 변경까지 보장하지 않습니다.
운영 환경에는 `ODSAY_API_KEY`를 주입해야 하며 `ODSAY_API_BASE_URL`,
`ODSAY_TIMEOUT_SECONDS`, `ODSAY_CACHE_TTL_SECONDS`, `ODSAY_CACHE_MAX_ENTRIES`로
공급자 설정과 프로세스 내 경로·시간표 캐시의 보존 시간·최대 항목 수를 조정할 수 있습니다.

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


## 카카오맵 대중교통 경로 조회

장소 검색이나 공연장 정보에서 얻은 출발지·목적지 좌표를 이용해 카카오맵의
대중교통 경로 후보를 조회합니다.

`GET /api/v1/routes/public-transit`

필수 쿼리:

- `origin_latitude`, `origin_longitude`: 출발지 WGS84 좌표
- `destination_latitude`, `destination_longitude`: 목적지 WGS84 좌표

선택 쿼리:

- `origin_name`: 출발지 표시명(기본값 `출발`)
- `destination_name`: 목적지 표시명(기본값 `도착`)

예시:

```http
GET /api/v1/routes/public-transit?origin_latitude=37.5218&origin_longitude=127.1280&origin_name=KSPO%20DOME&destination_latitude=37.5546&destination_longitude=126.9707&destination_name=서울역
```

응답에는 버스·지하철·복합 경로 수와 각 후보의 총 거리, 예상 소요시간, 환승 횟수,
요금, 도보·버스·지하철 단계, 정류장·노선과 경로 좌표가 포함됩니다. 카카오맵에서
경로를 이어 볼 수 있는 `landing_url`도 반환합니다.

이 API는 출발 시각을 입력받지 않는 카카오맵 경로 후보 조회입니다.
`timetable_validated=false`는 서울교통공사 공식 시간표를 이용한 실제 탑승·환승·막차
가능 여부 검증이 아직 수행되지 않았다는 뜻입니다.

환경변수:

- `KAKAO_REST_API_KEY`: 카카오맵 REST API 키
- `KAKAO_TRANSIT_API_BASE_URL`: 기본값 `https://dapi.kakao.com`
- `KAKAO_TRANSIT_TIMEOUT_SECONDS`: 기본값 `8.0`

카카오맵 공식 문서: https://developers.kakao.com/docs/ko/kakaomap/rest-api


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


## AI 퇴장 예상 시각 내부 연동

AI 모델은 별도 예측 API로 공개하지 않습니다. 서버 시작 시 `matcha_model.joblib`을 한 번 로딩하고,
기존 공연 상세 조회 API에서 필요한 투어 정보를 전달받으면 백엔드 내부에서 모델을 호출합니다.

### 기존 API 사용

`GET /api/v1/performances/{performance_id}`

AI 예측값까지 함께 받으려면 아래 쿼리 파라미터를 추가합니다.

- `tour_name`: 투어명 (예: `RUN IT`)
- `concert_type`: `concert`, `fancon`, `fanmeeting` 중 하나
- `is_final_show`: 해당 투어의 마지막 공연인지 여부 (`true` 또는 `false`)

예시:

```http
GET /api/v1/performances/1?tour_name=RUN%20IT&concert_type=concert&is_final_show=false
```

응답의 `exit_estimate`에는 `p50_end_time`, `p80_end_time`, `p90_end_time`,
`default_exit_min`, `estimated_exit_at`이 포함됩니다. `estimated_exit_at`은 P90 종료 예상 시각에
공연장에 저장된 기본 퇴장 소요 시간(`default_exit_min`)을 더한 값입니다.

`tour_name`, `concert_type`, `is_final_show`를 전달하지 않으면 기존 공연 상세 응답만 반환하며
`exit_estimate`는 `null`입니다. 공연 회차(`show_sequence`)는 DB에 등록되어 있어야 합니다.

P50은 대표 종료 시각 표시용, P90은 보수적인 막차 판단용입니다. P90 역시 실제 막차 탑승을 보장하지 않습니다.

### AI 퇴장 예상 시각 기반 경로 조회

공연장 좌표와 목적지 좌표를 이용해 카카오모빌리티의 **미래 자동차 길찾기 API**를 호출합니다.

`GET /api/v1/performances/{performance_id}/route`

필수 쿼리:
- `tour_name`: 투어명
- `concert_type`: `concert`, `fancon`, `fanmeeting`
- `is_final_show`: 마지막 공연 여부
- `destination_latitude`, `destination_longitude`: 목적지 좌표

선택 쿼리:
- `destination_name`: 목적지 표시명 (기본값 `목적지`)

예시:

```http
GET /api/v1/performances/1/route?tour_name=RUN%20IT&concert_type=concert&is_final_show=false&destination_latitude=37.5665&destination_longitude=126.9780&destination_name=서울시청
```

처리 흐름:
1. 내부 공연 상세 데이터에서 공연장 위도·경도를 가져옵니다.
2. 서버 내부 AI 모델로 P50/P80/P90 종료 시각을 예측합니다.
3. P90 종료 예상 시각에 공연장 `default_exit_min`을 더해 `estimated_exit_at`을 계산합니다.
4. 계산한 시각을 카카오모빌리티 미래 길찾기 API의 `departure_time`으로 전달합니다.
5. 응답에 AI 퇴장 예상 정보, 거리·소요 시간·택시/통행 요금, 경로 좌표, 카카오맵 길찾기 URL을 반환합니다.

환경변수:
- `KAKAO_REST_API_KEY`: Kakao Local 및 Kakao Mobility에서 사용할 REST API 키
- `KAKAO_MOBILITY_API_BASE_URL`: 기본값 `https://apis-navi.kakaomobility.com`
- `KAKAO_MOBILITY_TIMEOUT_SECONDS`: 기본값 `8.0`

주의: 카카오모빌리티 미래 길찾기는 **자동차 경로**입니다. 대중교통 환승/지하철·버스 시간표/막차 탑승 가능 여부를 반환하지 않습니다. 막차 판단에는 별도의 대중교통 경로 API와 시간표 데이터 연동이 필요합니다. 또한 미래 운행 경로는 카카오모빌리티가 제공하는 예상치이며 실제 소요 시간은 달라질 수 있습니다.

카카오모빌리티 공식 문서: https://developers.kakaomobility.com/guide/navi-api/future.html

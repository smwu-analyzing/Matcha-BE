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

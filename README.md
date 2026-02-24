# Clothes Finders Monitor

중고/리테일 마켓에서 **신규 등록(NEW)** 과 **가격 하락(PRICE_DROP)** 을 자동 감시하는 FastAPI 기반 웹 애플리케이션입니다.

초기 워치(요청 반영):
- 번개장터: `아워레가시`
- 메루카리: `joone joonam`
- Dover London: `oscar ouyang`
- Dover New York: `oscar ouyang`
- Road Sign: `oscar ouyang`
- Palette Art Alive: `oscar ouyang`
- Blend Market: `oscar ouyang`
- EMPTY: `오스카 오우양`

## 핵심 기능
- 사이트별 에이전트 모듈 분리 (`bunjang`, `mercari`, `dover_london`, `dover_ny`, `roadsign`, `palette`, `blendmarket`, `empty`)
- 기본 20분 주기 스케줄 + 워치별 개별 주기(분) 설정
- 신규/가격하락 이벤트 저장 및 피드 제공
- 사이트별 이전 스냅샷 상태(`watch_states`) 저장 후 비교 기반 이벤트 판정
- 가격 이력 저장(`listing_price_history`)으로 기존 가격 추적 가능
- 워치(쿼리/URL/활성 여부) 웹에서 즉시 수정
- 카카오 알림 발송 소스 선택(체크박스) 지원
- 수동 즉시 크롤링 실행 버튼
- QA 체크(기본 무결성 점검)

## 설치

```bash
cd /Users/mingi/Documents/clothes_finders
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
cp .env.example .env
```

## 실행

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

브라우저에서 `http://127.0.0.1:8000` 접속.

## AWS EC2 배포
`docs/AWS_EC2_DEPLOY.md` 참고.

## Windows 데스크탑 서버 운영
`docs/WINDOWS_DESKTOP_SERVER_GUIDE.md` 참고.

## 환경변수
`.env`에서 조정 가능:
- `POLL_INTERVAL_MINUTES` (기본 `20`)
- `MAX_ITEMS_PER_WATCH` (기본 `80`)
- `REQUEST_TIMEOUT_SECONDS` (기본 `20`)
- `BUNJANG_RECENT_HOURS` (기본 `3`, 번개장터 최근 N시간 아이템만 관리)
- `DISPLAY_TIMEZONE` (기본 `Asia/Seoul`, 대시보드 표시 시간대)
- `KAKAO_REST_API_KEY` (카카오 REST API 키)
- `KAKAO_REDIRECT_URI` (기본 `http://127.0.0.1:8000/kakao/callback`)
- `DB_PATH` (기본 `./data/monitor.db`)

## API
- `GET /api/events?limit=50` : 최신 이벤트 JSON
- `GET /api/listings/{listing_id}/price-history?limit=50` : 가격 이력 JSON

## 카카오 알림 연결
1. 카카오 디벨로퍼스에서 `카카오 로그인` 활성화 후 Redirect URI를 `http://127.0.0.1:8000/kakao/callback`로 등록
2. 앱 실행 후 대시보드의 `카카오 연결` 버튼 클릭
3. 동의 완료 시 refresh token이 로컬 DB(`app_settings`)에 저장되고, 이후 크롤링 주기마다 신규 변경분 요약이 `나에게 메시지`로 자동 발송
4. `카카오 발송 대상 소스` 체크박스로 발송 대상(source) 선택 가능 (기본: 번개장터 제외)
5. 수동 발송은 `지금 요약 전송` 버튼 사용

## 주의사항
- 메루카리는 크롤러용 HTML(`__NEXT_DATA__`)에서 데이터를 읽고, `429/403` 발생 시 쿠키 워밍업 후 재시도합니다.
- Blend Market은 요청 제한 시 텍스트 미러(`r.jina.ai`)로 1회 fallback을 시도합니다.
- 워치의 `query`/`search_url`을 바꾸면 해당 워치의 기존 비교 상태(리스트/이벤트/실행로그/스냅샷)는 자동 초기화됩니다.

## 아키텍처
상세 팀/역할 기반 구조는 `docs/TEAM_ARCHITECTURE.md` 참고.

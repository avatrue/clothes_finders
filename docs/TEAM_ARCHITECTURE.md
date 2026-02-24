# Team Architecture

## 1) Core Orchestrator Team
- 파일: `app/services/coordinator.py`
- 역할:
  - 워치 단위 실행 제어
  - 마켓 에이전트 호출
  - 직전 스냅샷(`watch_states`) 기반 신규/가격하락 이벤트 판정
  - 가격 이력(`listing_price_history`) 저장
  - 실행 로그(`crawl_runs`) 기록

## 2) Marketplace Agent Team
- 공통 인터페이스: `app/agents/base.py`
- 구현체:
  - `app/agents/bunjang_agent.py`
  - `app/agents/mercari_agent.py`
  - `app/agents/dover_london_agent.py`
  - `app/agents/dover_ny_agent.py`
  - `app/agents/roadsign_agent.py`
  - `app/agents/palette_agent.py`
  - `app/agents/blendmarket_agent.py`
  - `app/agents/empty_agent.py`
- 역할:
  - 사이트별 수집/파싱 로직 독립 유지
  - 사이트별 차단/요청제한 대응 로직 분리 (예: Mercari 쿠키 워밍업, Blend Market fallback)
  - 확장 시 동일 인터페이스로 신규 마켓 추가

## 3) Scheduler Team
- 파일: `app/services/scheduler.py`
- 역할:
  - 기본 20분 tick + 워치별 개별 실행 주기 관리
  - 중복 실행 방지(lock)
  - 주기 완료 후 카카오 알림 훅 실행

## 3-1) Notification Team
- 파일:
  - `app/services/kakao.py`
  - `app/services/settings_store.py`
- 역할:
  - 카카오 OAuth 연결/토큰 갱신
  - 마지막 전송 이벤트 기준 증분 요약 발송
  - 발송 대상 소스(source) 선택 저장/적용
  - 발송 상태(`app_settings`) 저장

## 4) QA Team
- 파일: `app/services/qa.py`
- 역할:
  - 수집 데이터 기본 무결성 점검
  - 대시보드 상태 출력

## 5) Product/Web Team
- 파일:
  - `app/main.py`
  - `app/templates/*`
  - `app/static/style.css`
- 역할:
  - 워치 관리 UI
  - 소스별 독립 페이지네이션(10개 단위) + 2열 피드 UI
  - 표시 시간대 변환/상대시간 표시
  - 알림 피드/실행 로그/소스 상태 시각화

## Data Flow
1. Scheduler가 활성 워치 조회
2. Coordinator가 source별 Agent 호출
3. Agent가 `ScrapedItem` 리스트 반환
4. Coordinator가 DB upsert + 이벤트 생성
5. Dashboard/API에서 결과 조회

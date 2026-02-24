# Windows 데스크탑 서버 가이드

목표: 윈도우 데스크탑을 항상 켜두고 이 앱을 서버처럼 운영.

구성:
- 앱 실행: `uvicorn` (PowerShell)
- 자동 시작: Windows Task Scheduler
- 자동 복구: 프로세스 종료 시 자동 재시작 루프
- 데이터 저장: 로컬 `data/monitor.db`

## 1) 사전 준비
1. Windows 10/11 데스크탑
2. Python 3 설치 (python.org, `Add Python to PATH` 체크)
3. Git 설치

PowerShell에서 확인:

```powershell
py -V
git --version
```

## 2) 코드 받기
PowerShell:

```powershell
cd C:\
git clone https://github.com/avatrue/clothes_finders.git
cd C:\clothes_finders
```

원하는 경로가 있으면 `C:\clothes_finders` 대신 해당 경로 사용.

## 3) 자동 시작/복구 설치 (관리자 PowerShell)

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
cd C:\clothes_finders
.\scripts\windows\install_autostart_task.ps1
```

이 스크립트가 수행하는 작업:
1. `.venv` 생성
2. `requirements.txt` 설치
3. `.env` 미존재 시 `.env.example` 복사
4. 방화벽 인바운드 TCP `8000` 규칙 생성
5. 스케줄러 작업 `ClothesFindersMonitor` 생성/실행

## 4) 환경 변수 수정

```powershell
notepad C:\clothes_finders\.env
```

필수:
- `KAKAO_REST_API_KEY=...`
- `KAKAO_REDIRECT_URI=http://<YOUR_PC_IP_OR_DOMAIN>:8000/kakao/callback`

저장 후 작업 재시작:

```powershell
schtasks /Run /TN "ClothesFindersMonitor"
```

## 5) 접속 확인
- 같은 PC: `http://127.0.0.1:8000`
- 같은 와이파이 다른 기기: `http://<PC_LAN_IP>:8000`

LAN IP 확인:

```powershell
ipconfig
```

## 6) 로그/상태 확인
로그 파일:
- `C:\clothes_finders\data\logs\monitor.supervisor.log`
- `C:\clothes_finders\data\logs\monitor.runtime.log`

작업 상태:

```powershell
Get-ScheduledTask -TaskName ClothesFindersMonitor
Get-ScheduledTaskInfo -TaskName ClothesFindersMonitor
```

## 7) 절전 해제 (중요)
PC가 잠들면 서버도 멈춤.

관리자 PowerShell:

```powershell
powercfg /change standby-timeout-ac 0
powercfg /change monitor-timeout-ac 30
```

설정 앱에서도 "전원 사용 시 절전 안 함"으로 설정 권장.

## 8) 외부(집 밖) 접속하려면
기본은 내부망 전용.

집 밖 접속이 필요하면 둘 중 하나:
1. 공유기 포트포워딩(8000) + DDNS
2. Tailscale/Cloudflare Tunnel 사용 (포트포워딩 없이 가능)

보안상 2번 권장.

## 9) 업데이트 배포
코드 업데이트 후:

```powershell
cd C:\clothes_finders
git pull
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
schtasks /Run /TN "ClothesFindersMonitor"
```

## 10) 제거

```powershell
cd C:\clothes_finders
.\scripts\windows\remove_autostart_task.ps1
```

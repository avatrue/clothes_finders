# AWS EC2 배포 가이드 (최소 수작업)

이 프로젝트는 아래 흐름으로 운영하는 것이 가장 단순합니다.

1. 로컬에서 코드 수정 후 GitHub `main`에 push
2. EC2에서 Docker Compose로 앱 실행
3. (선택) GitHub Actions가 push 시 자동 배포

## 1) EC2 생성 (한 번만)
- Ubuntu 24.04 LTS
- 인스턴스 타입: `t3.small` 이상 권장
- 보안그룹 인바운드
  - `22` (내 IP)
  - `8000` (테스트용, 필요 시 전체)
- EBS 20GB 이상

## 2) EC2 초기 부팅 (한 번만)
EC2 접속 후:

```bash
sudo mkdir -p /opt
cd /opt
sudo git clone <YOUR_GITHUB_REPO_URL> clothes_finders
cd /opt/clothes_finders
sudo bash ops/bootstrap_ec2.sh
```

`bootstrap_ec2.sh`가 처음 실행될 때 `.env`가 없으면 생성만 하고 종료합니다.

```bash
sudo nano /opt/clothes_finders/.env
```

최소 수정 항목:
- `KAKAO_REST_API_KEY=...`
- `KAKAO_REDIRECT_URI=http://EC2_PUBLIC_IP:8000/kakao/callback`

저장 후:

```bash
cd /opt/clothes_finders
sudo bash ops/deploy_ec2.sh
```

확인:

```bash
docker compose ps
curl -I http://127.0.0.1:8000
```

브라우저: `http://EC2_PUBLIC_IP:8000`

## 3) 운영 배포 방법
### A. 수동 배포 (가장 단순)
EC2에서 아래 한 줄만 실행:

```bash
cd /opt/clothes_finders && sudo bash ops/deploy_ec2.sh
```

### B. 자동 배포 (권장)
이미 포함된 워크플로우: `.github/workflows/deploy-ec2.yml`

GitHub Repository Secrets 3개만 추가:
- `EC2_HOST`: EC2 퍼블릭 IP 또는 도메인
- `EC2_USER`: 보통 `ubuntu`
- `EC2_SSH_KEY`: 접속용 private key 전체 내용

설정 후 `main` 브랜치 push 시 자동 배포됩니다.

## 4) 장애 확인
```bash
cd /opt/clothes_finders
docker compose logs -f --tail=200
docker compose ps
```

## 5) 선택 사항 (도메인/HTTPS)
현재는 `:8000` 직접 접근 방식입니다.  
도메인 + HTTPS가 필요하면 Caddy/Nginx reverse proxy를 추가하는 방식으로 확장 가능합니다.

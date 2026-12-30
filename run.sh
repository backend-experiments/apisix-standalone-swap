#!/usr/bin/env bash
# 이미지를 만들고 측정 컨테이너를 실행한다. 사용: ./run.sh [measure.py 인자]
#   ./run.sh                전체 측정 (사전 관측 → 대조 회차 → 무작위 순서의 본 측정 → 결과가 갈린 조합만 추가)
#                           끊겼거나 멈춘 뒤 다시 실행하면 끝난 회차를 건너뛰고 이어서 측정
#   ./run.sh stop           지금 회차까지만 측정하고 멈추도록 요청
#   ./run.sh one <배포 방식> <종료 방식> <회차 이름>   한 회차만
set -euo pipefail
cd "$(dirname "$0")"
if [ "${1:-}" = stop ]; then mkdir -p work && touch work/stop; exit; fi
# macOS 에서는 측정하는 동안 자동 잠자기를 막는다 (덮개를 닫으면 막지 못한다)
if command -v caffeinate >/dev/null; then caffeinate -i -w $$ & fi
docker build -q -t swap-lab-app app
docker build -q -t swap-lab-spring spring
docker build -q -t swap-lab-gateway gateway
docker build -q -t swap-lab-runner runner
exec docker run --rm --name swap-lab-runner --network host \
  -v /var/run/docker.sock:/var/run/docker.sock -v "$PWD:/work" \
  -e REPEAT="${REPEAT:-3}" -e SEED="${SEED:-}" -e RESULTS="${RESULTS:-results}" \
  swap-lab-runner python3 experiment/measure.py "${@:-all}"

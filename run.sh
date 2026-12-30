#!/usr/bin/env bash
# 이미지를 만들고 측정 컨테이너를 실행한다. 사용: ./run.sh [measure.py 인자]
#   ./run.sh                전체 측정 (사전 관측 → 대조 회차 → 무작위 순서의 본 측정 → 결과가 갈린 조합만 추가)
#   ./run.sh one <배포 방식> <종료 방식> <회차 이름>   한 회차만
set -euo pipefail
cd "$(dirname "$0")"
docker build -q -t swap-lab-app app
docker build -q -t swap-lab-spring spring
docker build -q -t swap-lab-gateway gateway
docker build -q -t swap-lab-runner runner
exec docker run --rm --name swap-lab-runner --network host \
  -v /var/run/docker.sock:/var/run/docker.sock -v "$PWD:/work" \
  -e REPEAT="${REPEAT:-3}" -e SEED="${SEED:-}" -e RESULTS="${RESULTS:-results}" \
  swap-lab-runner python3 experiment/measure.py "${@:-all}"

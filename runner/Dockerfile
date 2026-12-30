# 다운로드 클라이언트와 배포를 실행하는 컨테이너. 도커 호스트와 같은 시계를 쓴다
FROM docker:29.9.3-cli
RUN apk add --no-cache python3 curl bind-tools \
 && mkdir -p /usr/local/lib/docker/cli-plugins \
 && curl -fsSL https://raw.githubusercontent.com/wowu/docker-rollout/v0.14/docker-rollout -o /usr/local/lib/docker/cli-plugins/docker-rollout \
 && chmod +x /usr/local/lib/docker/cli-plugins/docker-rollout
WORKDIR /work

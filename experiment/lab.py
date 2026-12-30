"""실험 조건과 도커 · 게이트웨이 공통 함수."""
import json
import os
import subprocess
import threading
import time

GATEWAY = "http://127.0.0.1:19080"
NETWORK = "swap-lab_default"
RESULTS = os.environ.get("RESULTS", "results")

DOWNLOAD_BYTES = 15 * 1024 * 1024
DOWNLOAD_RATE = 1024 * 1024          # 한 건에 약 15초
DOWNLOAD_INTERVAL = 0.5              # 0.5초마다 새 다운로드
VERSION_INTERVAL = 0.1               # 0.1초마다 버전 요청
BEFORE_DEPLOY = 17                   # 배포 전 준비 시간. 다운로드 한 건보다 길어 진행 중인 건수가 일정해진다
AFTER_DEPLOY = 10                    # 배포가 끝난 뒤 새 다운로드를 계속 시작하는 시간

# 종료 방식: 이미지, 앱의 유예, docker stop 이 SIGKILL 까지 기다리는 시간
SHUTDOWN = {
    "go-immediate": ("swap-lab-app", "0s", 10),
    "go-grace-5s": ("swap-lab-app", "5s", 10),
    "go-grace-30s": ("swap-lab-app", "30s", 35),
    "spring-grace-30s": ("swap-lab-spring", "", 35),   # Spring Boot 기본값 30초
}
SHUTDOWN_LABEL = {
    "go-immediate": "Go 즉시 종료",
    "go-grace-5s": "Go 5초 유예",
    "go-grace-30s": "Go 30초 유예",
    "spring-grace-30s": "Spring Boot 30초 유예",
}
DEPLOY_LABEL = {
    "recreate": "재생성",
    "rolling": "롤링 교체",
    "bluegreen-drain": "블루/그린(드레이닝)",
    "bluegreen-signal": "블루/그린(종료 신호만)",
    "bluegreen-unconfirmed": "블루/그린(반영 확인 없음)",
    "back-to-back": "연속 배포",
    "gateway-recreate": "APISIX 재생성",
    "no-deploy": "배포 없음",
}
COMPOSE_APP = ("recreate", "rolling")   # compose 서비스 app 을 교체하는 방식


def sh(*args, check=True, env=None, stdin=None):
    r = subprocess.run(args, input=stdin, text=True, capture_output=True, env={**os.environ, **(env or {})})
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} -> {r.returncode}: {r.stderr.strip()[-400:]}")
    return r.stdout.strip()


class Timeline:
    """이벤트 이름과 시각을 기록한다."""

    def __init__(self):
        self.rows = []

    def mark(self, name):
        self.rows.append((time.time(), name))

    def at(self, name):
        return next((t for t, n in self.rows if n == name), None)


def curl(path, timeout, *extra):
    """새 연결로 요청 1건. (HTTP 코드, 받은 바이트, curl 종료 코드, 응답한 릴리스)"""
    out = subprocess.run(
        ["curl", "-s", "-o", "/dev/null", "-m", str(timeout), *extra,
         "-w", "%{http_code},%{size_download},%{exitcode},%header{x-release}", GATEWAY + path],
        text=True, capture_output=True).stdout
    code, size, status, release = (out.split(",") + ["", "", "", ""])[:4]
    return code, size, status, release


def responding_release():
    code, _, _, release = curl("/version", 2)
    return release if code == "200" else None


def write_route(node):
    """라우트 파일을 새로 써서 이름을 바꾼다. 읽는 쪽이 쓰다 만 파일을 보지 않는다."""
    text = ("routes:\n  - id: download\n    uri: /*\n    upstream:\n      type: roundrobin\n"
            f"      nodes:\n        \"{node}:8080\": 1\n#END\n")
    sh("docker", "compose", "exec", "-T", "gateway", "sh", "-c",
       "cat > conf/next.yaml && mv conf/next.yaml conf/apisix.yaml", stdin=text)


def compose_env(shutdown, release, startup_delay="0s"):
    image, grace, stop = SHUTDOWN[shutdown]
    return {"APP_IMAGE": image, "RELEASE": release, "SHUTDOWN_GRACE": grace, "STOP_GRACE": f"{stop}s",
            "STARTUP_DELAY": startup_delay}


def container(release):
    return f"swap-lab-{release}"


def start_release(release, shutdown):
    image, grace, stop = SHUTDOWN[shutdown]
    sh("docker", "run", "-d", "--name", container(release), "--label", "swap-lab=release", "--network", NETWORK,
       "--stop-timeout", str(stop), "-e", f"RELEASE={release}", "-e", f"SHUTDOWN_GRACE={grace}", image)


def wait_healthy(name, limit=60):
    end = time.time() + limit
    while time.time() < end:
        if sh("docker", "inspect", "-f", "{{.State.Health.Status}}", name, check=False) == "healthy":
            return True
        time.sleep(0.1)
    return False


def wait_release(release, hold, limit):
    """새 연결의 응답이 hold 초 동안 모두 release 에서 오면 True."""
    end, since = time.time() + limit, None
    while time.time() < end:
        if responding_release() == release:
            since = since or time.time()
            if time.time() - since >= hold:
                return True
        else:
            since = None
        time.sleep(0.05)
    return False


def remove_all():
    """이 실험이 만든 컨테이너 · 볼륨만 지운다."""
    ids = sh("docker", "ps", "-aq", "--filter", "label=swap-lab=release").split()
    if ids:
        sh("docker", "rm", "-f", *ids)
    sh("docker", "compose", "down", "-v", "-t", "0", "--remove-orphans")


def reset(deploy, shutdown):
    remove_all()
    if deploy in COMPOSE_APP:
        sh("docker", "compose", "up", "-d", "--wait", "gateway", "app", env=compose_env(shutdown, "v1"))
    else:
        sh("docker", "compose", "up", "-d", "--wait", "gateway")
        start_release("v1", shutdown)
        if not wait_healthy(container("v1")):
            raise RuntimeError("v1 not healthy")
        write_route(container("v1"))
    if not wait_release("v1", hold=2, limit=30):
        raise RuntimeError("v1 not reachable through gateway")


class DockerEvents:
    """컨테이너의 시작 · healthy · 종료 신호 · 종료 이벤트."""

    KEEP = ("create", "start", "health_status: healthy", "kill", "die", "destroy")

    def __init__(self):
        self.rows = []
        self.proc = subprocess.Popen(["docker", "events", "--filter", "type=container", "--format", "{{json .}}"],
                                     text=True, stdout=subprocess.PIPE)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            e = json.loads(line)
            attr = e["Actor"]["Attributes"]
            if e["Action"] in self.KEEP and attr.get("name", "").startswith("swap-lab"):
                self.rows.append((e["timeNano"] / 1e9, attr["name"], e["Action"], attr.get("signal", "")))

    def close(self):
        self.proc.terminate()

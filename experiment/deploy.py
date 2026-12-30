"""배포 방식. v1 을 새 릴리스로 교체하고 단계마다 시각을 남긴다."""
import subprocess
import time

from lab import (NETWORK, compose_env, container, sh, start_release, wait_healthy, wait_release, write_route)

CONFIRM_SECONDS = 1.5   # APISIX 워커의 설정 확인 주기(1초)보다 길게 신규 릴리스의 응답만 이어지는지 본다
DRAIN_LIMIT = 60        # 다운로드 한 건(약 15초)보다 충분히 길다


class DeployFailed(Exception):
    pass


def recreate(t, shutdown):
    sh("docker", "compose", "up", "-d", "--no-deps", "app", env=compose_env(shutdown, "v2"))


def rolling(t, shutdown):
    sh("docker", "rollout", "app", env=compose_env(shutdown, "v2"))


def switch(t, shutdown, old, new, confirm=True):
    """신규 릴리스를 옆에 띄우고 라우트를 옮긴다."""
    start_release(new, shutdown)
    t.mark("new_started")
    if not wait_healthy(container(new)):
        sh("docker", "rm", "-f", container(new))
        raise DeployFailed("new release is not healthy")
    t.mark("new_healthy")
    write_route(container(new))
    t.mark("route_written")
    if confirm:
        if not wait_release(new, hold=CONFIRM_SECONDS, limit=15):
            write_route(container(old))
            raise DeployFailed("route change is not visible")
        t.mark("route_confirmed")


def transfers(release):
    ip = sh("docker", "inspect", "-f", f'{{{{(index .NetworkSettings.Networks "{NETWORK}").IPAddress}}}}', container(release))
    r = subprocess.run(["curl", "-s", "-m", "2", f"http://{ip}:8080/transfers"], text=True, capture_output=True)
    return int(r.stdout) if r.stdout.isdigit() else None


def bluegreen_drain(t, shutdown):
    switch(t, shutdown, "v1", "v2")
    end = time.time() + DRAIN_LIMIT
    while transfers("v1") != 0:
        if time.time() > end:
            t.mark("drain_limit_reached")
            break
        time.sleep(0.2)
    else:
        t.mark("drained")
    sh("docker", "stop", container("v1"))
    sh("docker", "rm", container("v1"))


def bluegreen_signal(t, shutdown, old="v1", new="v2"):
    switch(t, shutdown, old, new)
    sh("docker", "kill", "--signal", "SIGTERM", container(old))


def bluegreen_unconfirmed(t, shutdown):
    switch(t, shutdown, "v1", "v2", confirm=False)
    sh("docker", "kill", "--signal", "SIGTERM", container("v1"))


def back_to_back(t, shutdown):
    bluegreen_signal(t, shutdown)
    t.mark("first_deploy_end")
    bluegreen_signal(t, shutdown, old="v2", new="v3")


def gateway_recreate(t, shutdown):
    sh("docker", "compose", "up", "-d", "--no-deps", "--force-recreate", "gateway")


DEPLOYS = {
    "recreate": recreate,
    "rolling": rolling,
    "bluegreen-drain": bluegreen_drain,
    "bluegreen-signal": bluegreen_signal,
    "bluegreen-unconfirmed": bluegreen_unconfirmed,
    "back-to-back": back_to_back,
    "gateway-recreate": gateway_recreate,
    "no-deploy": lambda t, shutdown: None,
}


def deploy(name, t, shutdown):
    """배포 1회. 성공하면 'ok', 되돌렸으면 사유를 돌려준다."""
    t.mark("deploy_start")
    try:
        DEPLOYS[name](t, shutdown)
        result = "ok"
    except DeployFailed as e:
        result = str(e)
    t.mark("deploy_end")
    return result

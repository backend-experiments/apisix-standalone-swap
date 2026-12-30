"""사전 관측: 가설이 전제하는 동작을 본 측정 전에 확인한다. 결과는 observations/ 에 남긴다."""
import csv
import os
import re
import time

from lab import (NETWORK, RESULTS, compose_env, container, curl, remove_all, reset, sh, start_release, wait_healthy,
                 wait_release, write_route)


def dig():
    out = sh("docker", "run", "--rm", "--network", NETWORK, "swap-lab-runner", "dig", "+noall", "+answer", "app")
    return [line.split() for line in out.splitlines()]


def dns(log):
    reset("rolling", "go-immediate")
    answers = dig()
    log(f"DNS TTL: {answers[0][1]}초, 컨테이너 1개일 때 주소 {len(answers)}개")
    began = time.time()
    sh("docker", "compose", "up", "-d", "--no-deps", "--no-recreate", "--scale", "app=2", "app",
       env=compose_env("go-immediate", "v2", startup_delay="5s"))
    count = len(dig())
    seen = time.time() - began
    state = sh("docker", "inspect", "-f", "{{.State.Health.Status}}", "swap-lab-app-2")
    log(f"기동을 5초 늦춘 컨테이너 추가: {seen:.1f}초에 DNS 주소 {count}개, 그때 신규 컨테이너의 상태 {state}")


def two_writes(log):
    """0.3초 간격으로 v2, v1 을 써서 마지막 쓰기(v1)가 반영되는지 본다."""
    missed = 0
    for i in range(10):
        write_route(container("v1"))
        wait_release("v1", hold=2, limit=15)
        time.sleep(1 - time.time() % 1 + i * 0.1)
        write_route(container("v2"))
        first = time.time()
        time.sleep(0.3)
        write_route(container("v1"))
        second = time.time()
        time.sleep(3)
        final = curl("/version", 2)[3]
        missed += final != "v1"
        log(f"연속 쓰기 {i + 1}: 첫 쓰기 {first % 1:.2f}초 지점, 간격 {second - first:.2f}초, "
            f"같은 초 {'예' if int(first) == int(second) else '아니오'}, 최종 응답 {final}")
    log(f"두 번째 쓰기가 반영되지 않은 횟수: {missed}/10")


def worker_lag(log, folder):
    """라우트를 바꾼 뒤 이전 릴리스의 마지막 응답과 신규 릴리스의 첫 응답을 비교한다."""
    current = "v1"
    write_route(container(current))
    wait_release(current, hold=2, limit=15)
    with open(os.path.join(folder, "route-switch.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["trial", "seconds_after_write", "http", "release"])
        for i in range(10):
            target = "v2" if current == "v1" else "v1"
            time.sleep(1 - time.time() % 1 + i * 0.1)
            since = int(time.time())
            write_route(container(target))
            began, rows = time.time(), []
            while time.time() - began < 2.5:
                at = time.time() - began
                code, _, _, release = curl("/version", 2)
                rows.append((at, code, release))
            for at, code, release in rows:
                w.writerow([i + 1, f"{at:.3f}", code, release])
            first_new = min(a for a, _, r in rows if r == target)
            last_old = max((a for a, _, r in rows if r == current), default=0)
            logs = sh("sh", "-c", f"docker compose logs --no-color -t --since {since} gateway 2>&1")
            stamps = [int(m) * 60 + float(s) for m, s in
                      re.findall(r"T\d\d:(\d\d):(\d\d\.\d{6})\d*Z .*apisix\.yaml reloaded", logs)]
            spread = (max(stamps) - min(stamps)) * 1000 if stamps else 0
            log(f"라우트 변경 {i + 1}: 첫 신규 응답 {first_new:.2f}초, 마지막 이전 응답 {last_old:.2f}초, "
                f"다시 읽은 프로세스 {len(stamps)}개, 읽은 시각의 차이 {spread:.0f}ms")
            current = target
            time.sleep(1)


def main():
    folder = os.path.join(RESULTS, "observations")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "observations.md"), "w") as f:
        f.write("# 사전 관측\n\n")

        def log(line):
            print(line, flush=True)
            f.write(f"- {line}\n")
            f.flush()

        dns(log)
        reset("bluegreen-signal", "go-immediate")
        start_release("v2", "go-immediate")
        wait_healthy(container("v2"))
        two_writes(log)
        worker_lag(log, folder)
    remove_all()

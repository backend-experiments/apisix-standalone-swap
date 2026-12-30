"""측정 1회와 전체 측정."""
import csv
import os
import random
import sys
import threading
import time

import observe
import summarize
from deploy import deploy
from lab import (AFTER_DEPLOY, BEFORE_DEPLOY, DEPLOY_LABEL, DOWNLOAD_BYTES, DOWNLOAD_INTERVAL, DOWNLOAD_RATE, RESULTS,
                 SHUTDOWN, SHUTDOWN_LABEL, VERSION_INTERVAL, DockerEvents, Timeline, curl, remove_all, reset, sh)

ALL_SHUTDOWNS = list(SHUTDOWN)
PLAN = [(d, s) for d in ("recreate", "rolling", "bluegreen-drain", "bluegreen-signal", "bluegreen-unconfirmed")
        for s in ALL_SHUTDOWNS] + [("back-to-back", "go-grace-30s"), ("gateway-recreate", "go-grace-30s")]


class Requests:
    """정해진 간격으로 요청을 시작하고 결과를 모은다. 앞 요청이 끝나기를 기다리지 않는다."""

    def __init__(self, path, interval, timeout):
        self.path, self.interval, self.timeout = path, interval, timeout
        self.rows, self.threads, self.stop = [], [], threading.Event()
        self.scheduler = threading.Thread(target=self._schedule)
        self.scheduler.start()

    def _one(self):
        began = time.time()
        result = curl(self.path, self.timeout)
        self.rows.append((began, time.time(), *result))

    def _schedule(self):
        due = time.time()
        while not self.stop.is_set():
            th = threading.Thread(target=self._one)
            th.start()
            self.threads.append(th)
            due += self.interval
            time.sleep(max(0, due - time.time()))

    def finish(self):
        self.stop.set()
        self.scheduler.join()
        for th in self.threads:
            th.join()
        return sorted(self.rows)


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def one(deploy_name, shutdown, name):
    folder = os.path.join(RESULTS, "runs", name)
    os.makedirs(folder, exist_ok=True)
    try:
        reset(deploy_name, shutdown)
    except RuntimeError as e:
        with open(os.path.join(folder, "excluded.txt"), "w") as f:
            f.write(f"초기화 실패: {e}\n")
        return
    events, t = DockerEvents(), Timeline()
    downloads = Requests(f"/download?bytes={DOWNLOAD_BYTES}&rate={DOWNLOAD_RATE}", DOWNLOAD_INTERVAL, 60)
    versions = Requests("/version", VERSION_INTERVAL, 5)
    # 1초 주기의 설정 확인과 배포 시작 시점이 매번 달라지게 한다
    time.sleep(BEFORE_DEPLOY + random.random())
    result = deploy(deploy_name, t, shutdown)
    time.sleep(AFTER_DEPLOY)
    version_rows, download_rows = versions.finish(), downloads.finish()
    time.sleep(1)
    events.close()
    base = t.at("deploy_start")
    rel = lambda x: f"{x - base:.3f}"
    fields = ["http", "bytes", "curl_exit", "release"]
    write_csv(f"{folder}/downloads.csv", ["start", "end", *fields], [(rel(a), rel(b), *r) for a, b, *r in download_rows])
    write_csv(f"{folder}/versions.csv", ["start", "end", *fields], [(rel(a), rel(b), *r) for a, b, *r in version_rows])
    write_csv(f"{folder}/timeline.csv", ["at", "event"], [(rel(a), n) for a, n in t.rows])
    write_csv(f"{folder}/containers.csv", ["at", "container", "event", "signal"], [(rel(a), *r) for a, *r in events.rows])
    write_csv(f"{folder}/run.csv", ["deploy", "shutdown", "result"], [(deploy_name, shutdown, result)])
    print(f"{time.strftime('%H:%M:%S')} {name} {summarize.brief(folder)}", flush=True)


def run_order(order, title):
    """무작위 순서로 실행하고 그 순서를 남긴다."""
    random.shuffle(order)
    with open(os.path.join(RESULTS, "order.txt"), "a") as f:
        f.write(f"{title}\n" + "".join(f"{d} {s} {i}\n" for d, s, i in order))
    for d, s, i in order:
        one(d, s, f"{d}_{s}_{i}")
    return summarize.main()


def environment():
    lines = ["# 측정 환경", ""]
    for title, cmd in (("도커 엔진", "docker version --format '{{.Server.Version}} {{.Server.Os}}/{{.Server.Arch}}'"),
                       ("도커 CLI", "docker version --format '{{.Client.Version}}'"),
                       ("Compose", "docker compose version --short"),
                       ("docker-rollout", "docker rollout --version"),
                       ("커널", "uname -r"),
                       ("CPU 수", "nproc"),
                       ("메모리(MiB)", "free -m | awk '/Mem/{print $2}'"),
                       ("APISIX", "docker run --rm --entrypoint apisix swap-lab-gateway version | tail -n1"),
                       ("APISIX 이미지", "docker image inspect apache/apisix:3.21.0-debian -f '{{index .RepoDigests 0}}'"),
                       ("Java", "docker run --rm --entrypoint java swap-lab-spring --version | head -n1"),
                       ("curl", "curl --version | head -n1 | cut -d' ' -f1-2")):
        lines.append(f"- {title}: {sh('sh', '-c', cmd, check=False)}")
    with open(os.path.join(RESULTS, "environment.md"), "w") as f:
        f.write("\n".join(lines) + "\n")


def everything():
    if os.path.exists(os.path.join(RESULTS, "runs")):
        sys.exit(f"{RESULTS}/runs 가 이미 있습니다. 옮기거나 지운 뒤 실행하세요")
    os.makedirs(os.path.join(RESULTS, "runs"))
    repeat, seed = int(os.environ["REPEAT"]), int(os.environ.get("SEED") or time.time())
    random.seed(seed)
    environment()
    observe.main()
    for shutdown in ("go-immediate", "spring-grace-30s"):
        for i in (1, 2):
            name = f"no-deploy_{shutdown}_{i}"
            one("no-deploy", shutdown, name)
            if summarize.failures(os.path.join(RESULTS, "runs", name)):
                sys.exit("배포 없는 회차에서 실패가 나왔습니다. 측정 도구부터 고칩니다")
    done = run_order([(d, s, i) for d, s in PLAN for i in range(1, repeat + 1)], f"본 측정 seed={seed} repeat={repeat}")
    split = summarize.split_results(done)
    more = [(d, s) for d, s in PLAN if (DEPLOY_LABEL[d], SHUTDOWN_LABEL[s]) in split]
    if more:
        run_order([(d, s, i) for d, s in more for i in range(repeat + 1, 2 * repeat + 1)], "추가 회차 (결과가 갈린 조합)")


if __name__ == "__main__":
    command = sys.argv[1]
    try:
        if command == "all":
            everything()
        elif command == "one" and sys.argv[2] in DEPLOY_LABEL and sys.argv[3] in SHUTDOWN:
            one(sys.argv[2], sys.argv[3], sys.argv[4])
        elif command == "observe":
            observe.main()
        elif command == "summarize":
            summarize.main()
        else:
            sys.exit(f"알 수 없는 인자: {sys.argv[1:]}")
    finally:
        if command != "summarize":
            remove_all()

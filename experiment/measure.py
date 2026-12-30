"""측정 1회와 전체 측정."""
import csv
import glob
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

STOP_FILE = "work/stop"   # 있으면 지금 회차까지만 측정하고 멈춘다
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


class SleepWatch:
    """1초마다 시각을 확인해 노트북이 잠자기에 들어갔던 회차를 찾는다."""

    GAP = 5        # 확인 간격이 이보다 벌어지면 멈췄던 것으로 본다
    LIMIT = 180    # 초기화부터 끝까지의 상한. 동작 확인에서는 2분을 넘지 않았다

    def __init__(self):
        self.began = self.last = time.time()
        self.reason, self.stop = None, threading.Event()
        threading.Thread(target=self._watch, daemon=True).start()

    def _check(self):
        now = time.time()
        if abs(now - self.last) > self.GAP:
            self.reason = self.reason or f"시각이 {now - self.last:.0f}초 건너뜀 (잠자기)"
        self.last = now

    def _watch(self):
        while not self.stop.wait(1):
            self._check()

    def finish(self, limit=LIMIT):
        """버릴 사유. 정상이면 None."""
        self.stop.set()
        self._check()
        took = time.time() - self.began
        if not self.reason and limit and took > limit:
            self.reason = f"회차가 {took:.0f}초 걸림 (상한 {limit}초, 잠자기로 판단)"
        return self.reason


def discard(folder, reason):
    """회차를 버린다. 기록은 discarded/ 로 옮기고 사유를 남긴다."""
    name, target = os.path.basename(folder), os.path.join(RESULTS, "discarded")
    os.makedirs(target, exist_ok=True)
    number = len(glob.glob(os.path.join(target, f"{name}__*"))) + 1
    os.rename(folder, os.path.join(target, f"{name}__{number}"))
    path = os.path.join(target, "discarded.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["시각", "회차", "버린 순번", "사유"])
        w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), name, number, reason])
    print(f"버림: {name} {reason}", flush=True)


def finished(folder):
    return any(os.path.exists(os.path.join(folder, f)) for f in ("run.csv", "excluded.txt"))


def ensure(deploy_name, shutdown, name):
    """끝난 회차는 건너뛰고, 끊긴 회차는 버린 뒤 다시 측정한다."""
    folder = os.path.join(RESULTS, "runs", name)
    if finished(folder):
        return
    if os.path.exists(folder):
        discard(folder, "측정 중 끊김")
    for _ in range(3):
        if os.path.exists(STOP_FILE):
            os.remove(STOP_FILE)
            sys.exit("멈춤 요청을 받아 회차 사이에서 멈췄습니다. ./run.sh 로 이어서 측정합니다")
        random.seed(f"{name}-{seed()}")
        watch = SleepWatch()
        one(deploy_name, shutdown, name)
        reason = watch.finish()
        if not reason:
            return
        discard(folder, reason)
    sys.exit(f"{name} 회차를 연달아 3번 버렸습니다. 환경을 확인한 뒤 이어서 측정합니다")


def seed():
    with open(os.path.join(RESULTS, "seed.txt")) as f:
        return f.read().strip()


def planned(title):
    """order.txt 에 남긴 순서. 아직 정하지 않았으면 None."""
    path, order, inside = os.path.join(RESULTS, "order.txt"), [], False
    if not os.path.exists(path):
        return None
    for line in open(path).read().splitlines():
        if line.startswith("# "):
            inside = line == f"# {title}"
        elif inside:
            order.append(tuple(line.split()))
    return order or None


def run_order(combinations, title):
    """무작위 순서를 한 번만 정해 남기고, 끝나지 않은 회차만 실행한다."""
    order = planned(title)
    if order is None:
        order = [(d, s, str(i)) for d, s, i in combinations]
        random.seed(f"{title}-{seed()}")
        random.shuffle(order)
        with open(os.path.join(RESULTS, "order.txt"), "a") as f:
            f.write(f"# {title}\n" + "".join(f"{d} {s} {i}\n" for d, s, i in order))
    for d, s, i in order:
        ensure(d, s, f"{d}_{s}_{i}")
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
    text, path = "\n".join(lines) + "\n", os.path.join(RESULTS, "environment.md")
    if os.path.exists(path) and open(path).read() != text:
        sys.exit("처음 측정할 때와 환경이 다릅니다. results/environment.md 와 비교하세요\n" + text)
    with open(path, "w") as f:
        f.write(text)


def observations():
    folder = os.path.join(RESULTS, "observations")
    if os.path.exists(os.path.join(folder, "observations.md")):
        return
    partial = os.path.join(RESULTS, "observations-partial")
    if os.path.exists(partial):
        discard(partial, "사전 관측 중 끊김")
    watch = SleepWatch()
    observe.main(partial)
    reason = watch.finish(limit=None)
    if reason:
        discard(partial, reason)
        sys.exit("사전 관측을 버렸습니다. ./run.sh 로 다시 시작합니다")
    os.rename(partial, folder)


def everything():
    """처음부터 측정하거나, 이전에 멈춘 곳부터 이어서 측정한다."""
    os.makedirs(os.path.join(RESULTS, "runs"), exist_ok=True)
    if not os.path.exists(os.path.join(RESULTS, "seed.txt")):
        with open(os.path.join(RESULTS, "seed.txt"), "w") as f:
            f.write((os.environ.get("SEED") or str(int(time.time()))) + "\n")
    if os.path.exists(STOP_FILE):
        os.remove(STOP_FILE)
    repeat = int(os.environ["REPEAT"])
    environment()
    observations()
    for shutdown in ("go-immediate", "spring-grace-30s"):
        for i in (1, 2):
            name = f"no-deploy_{shutdown}_{i}"
            ensure("no-deploy", shutdown, name)
            if summarize.failures(os.path.join(RESULTS, "runs", name)):
                sys.exit("배포 없는 회차에서 실패가 나왔습니다. 측정 도구부터 고칩니다")
    done = run_order([(d, s, i) for d, s in PLAN for i in range(1, repeat + 1)], "본 측정")
    more = "추가 회차 (결과가 갈린 조합)"
    if planned(more) is None:
        split = summarize.split_results(done)
        extra = [(d, s, i) for d, s in PLAN if (DEPLOY_LABEL[d], SHUTDOWN_LABEL[s]) in split
                 for i in range(repeat + 1, 2 * repeat + 1)]
    else:
        extra = []
    if extra or planned(more):
        run_order(extra, more)
    print("측정 완료", flush=True)


if __name__ == "__main__":
    command = sys.argv[1]
    try:
        if command == "all":
            everything()
        elif command == "one" and sys.argv[2] in DEPLOY_LABEL and sys.argv[3] in SHUTDOWN:
            one(sys.argv[2], sys.argv[3], sys.argv[4])
        elif command == "observe":
            observe.main(os.path.join(RESULTS, "observations"))
        elif command == "summarize":
            summarize.main()
        else:
            sys.exit(f"알 수 없는 인자: {sys.argv[1:]}")
    finally:
        if command != "summarize":
            remove_all()

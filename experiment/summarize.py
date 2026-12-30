"""회차 기록으로 회차별 표(runs.csv)와 조합별 표(summary.md)를 만든다. 판정은 이 파일의 분류로만 낸다."""
import csv
import glob
import os
from collections import defaultdict

from lab import DEPLOY_LABEL, DOWNLOAD_BYTES, RESULTS, SHUTDOWN_LABEL


def rows(folder, name):
    with open(os.path.join(folder, name)) as f:
        return list(csv.DictReader(f))


def interrupted(r):
    """HTTP 200 으로 시작했지만 끝까지 받지 못한 다운로드."""
    return r["http"] == "200" and not (r["bytes"] == str(DOWNLOAD_BYTES) and r["curl_exit"] == "0")


def refused(r):
    """HTTP 200 을 받지 못한 요청."""
    return r["http"] != "200"


def span(values):
    return f"{min(values):.1f} ~ {max(values):.1f}" if values else ""


def read(folder):
    d, v = rows(folder, "downloads.csv"), rows(folder, "versions.csv")
    info = rows(folder, "run.csv")[0]
    t = {}
    for r in rows(folder, "timeline.csv"):
        t.setdefault(r["event"], r["at"])
    c = rows(folder, "containers.csv")
    first = lambda event, **want: next((r["at"] for r in c if float(r["at"]) > 0 and r["event"] == event
                                        and all(r[k] == x for k, x in want.items())), "")
    return {
        "회차": os.path.basename(folder), "배포 방식": DEPLOY_LABEL[info["deploy"]],
        "종료 방식": SHUTDOWN_LABEL[info["shutdown"]], "배포 결과": info["result"],
        "다운로드": len(d), "배포 시작 때 진행 중": sum(float(r["start"]) < 0 < float(r["end"]) for r in d),
        "전송 중단": sum(map(interrupted, d)), "새 다운로드 실패": sum(map(refused, d)),
        "버전 요청": len(v), "버전 요청 실패": sum(map(refused, v)),
        "전송 중단 시각": span([float(r["end"]) for r in d if interrupted(r)]),
        "새 다운로드 실패 시각": span([float(r["start"]) for r in d if refused(r)]),
        "버전 요청 실패 시각": span([float(r["start"]) for r in v if refused(r)]),
        "신규 컨테이너 시작": first("start"), "신규 컨테이너 healthy": first("health_status: healthy"),
        "라우트 쓰기": t.get("route_written", ""), "라우트 반영 확인": t.get("route_confirmed", ""),
        "드레이닝 완료": t.get("drained", ""), "드레이닝 상한 도달": t.get("drain_limit_reached", ""),
        "SIGTERM": first("kill", signal="15"), "기존 컨테이너 종료": first("die"), "배포 완료": t["deploy_end"],
    }


def failures(folder):
    if not os.path.exists(os.path.join(folder, "run.csv")):
        return 1
    r = read(folder)
    return r["전송 중단"] + r["새 다운로드 실패"] + r["버전 요청 실패"]


def brief(folder):
    r = read(folder)
    return " ".join(f"{k}={r[k]}" for k in ("배포 결과", "전송 중단", "새 다운로드 실패", "버전 요청 실패", "배포 완료"))


def split_results(done):
    """회차마다 발생 여부가 갈린 (배포 방식, 종료 방식) 조합."""
    groups = defaultdict(list)
    for r in done:
        groups[r["배포 방식"], r["종료 방식"]].append(r)
    return [key for key, rs in groups.items()
            if any(len({r[k] > 0 for r in rs}) == 2 for k in ("전송 중단", "새 다운로드 실패", "버전 요청 실패"))]


def main():
    folders = sorted(glob.glob(os.path.join(RESULTS, "runs", "*")))
    done = [read(f) for f in folders if os.path.exists(os.path.join(f, "run.csv"))]
    with open(os.path.join(RESULTS, "runs.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(done[0]))
        w.writeheader()
        w.writerows(done)
    groups = defaultdict(list)
    for r in done:
        groups[r["배포 방식"], r["종료 방식"]].append(r)
    cell = lambda rs, k: f"{sum(r[k] > 0 for r in rs)} / {sum(r[k] for r in rs)}"
    out = ["# 조합별 결과", "", "실패 칸은 「발생 회차 / 합계 건수」입니다.", "",
           "| 배포 방식 | 종료 방식 | 회차 | 다운로드 | 전송 중단 | 새 다운로드 실패 | 버전 요청 실패 | 되돌린 배포 | 드레이닝 상한 도달 |",
           "|---|---|---|---|---|---|---|---|---|"]
    names, stops = list(DEPLOY_LABEL.values()), list(SHUTDOWN_LABEL.values())
    for key in sorted(groups, key=lambda k: (names.index(k[0]), stops.index(k[1]))):
        rs = groups[key]
        out.append(f"| {key[0]} | {key[1]} | {len(rs)} | {sum(r['다운로드'] for r in rs)} | {cell(rs, '전송 중단')} | "
                   f"{cell(rs, '새 다운로드 실패')} | {cell(rs, '버전 요청 실패')} | "
                   f"{sum(r['배포 결과'] != 'ok' for r in rs)} | {sum(r['드레이닝 상한 도달'] != '' for r in rs)} |")
    left_out = [f for f in folders if os.path.exists(os.path.join(f, "excluded.txt"))]
    out += ["", f"제외한 회차: {len(left_out)}"]
    for f in left_out:
        out.append(f"- {os.path.basename(f)}: {open(os.path.join(f, 'excluded.txt')).read().strip()}")
    thrown = os.path.join(RESULTS, "discarded", "discarded.csv")
    thrown = list(csv.DictReader(open(thrown))) if os.path.exists(thrown) else []
    out += ["", f"버리고 다시 측정한 회차: {len(thrown)}"]
    out += [f"- {r['회차']}: {r['사유']}" for r in thrown]
    with open(os.path.join(RESULTS, "summary.md"), "w") as f:
        f.write("\n".join(out) + "\n")
    print("\n".join(out))
    return done

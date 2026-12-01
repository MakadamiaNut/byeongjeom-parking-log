# -*- coding: utf-8 -*-
"""
GitHub Actions용 병점역 주차장 점유율 수집기 (화성시 통합주차포털, 인증키 불필요)
- 10분 정각 칸마다 allOperating.json 1회 호출 → 대상 6곳만 data/raw_YYYYMMDD.csv 에 append → 바로 커밋·푸시
- 한 작업은 최대 MAX_MIN분 돌고 끝남. 다음 작업은 워크플로 concurrency 대기열에서 이어서 시작
- 로컬 수집기(07_collect_byeongjeom.py)와 같은 열 구조 + collector 열("gha")
"""
import csv, datetime as dt, json, os, ssl, subprocess, sys, time, urllib.request

URL = "https://smartparking.hscity.go.kr/api/parking/allOperating.json"
UNTIL = dt.datetime(2026, 12, 5, 0, 0)
MAX_MIN = int(os.environ.get("MAX_MIN", "340"))
INTERVAL = 10
TARGETS = {  # PARKING_ID: (lot_id, lot_name)  — 로컬 match_log.csv 매칭 결과와 동일
    641: ("BJ_TOWER", "병점역 복합환승센터 주차타워"),
    16: ("BJ_TRANSFER", "병점역 환승주차장"),
    102: ("BJ_GOGA", "병점고가 무료주차장"),
    52: ("BJ_P52", "병점 1동"),
    6: ("DT_TEMP", "동탄역 임시 환승주차장"),
    4: ("NB_HANBIT_B", "한빛 북광장 지하주차장"),
}
HEADER = ["collected_at", "lot_id", "lot_name", "lat", "lon", "total_spaces", "available_spaces", "occupancy_rate", "source", "status", "portal_id", "portal_name", "collector"]
CTX = ssl.create_default_context()
CTX.load_verify_locations(os.path.join(os.path.dirname(os.path.abspath(__file__)), "certs", "globalsign_gcc_r6_alphassl_2025.pem"))

def kst(): return dt.datetime.utcnow() + dt.timedelta(hours=9)

def fetch():
    last = None
    for _ in range(3):
        try:
            req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 (research data collector)"})
            with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
                return {x["PARKING_ID"]: x for x in json.loads(r.read().decode("utf-8"))["operating"]}, None
        except Exception as e:
            last = f"{type(e).__name__}: {e}"[:200]; time.sleep(10)
    return {}, last

def git(*a): return subprocess.run(["git", *a], capture_output=True, text=True)

def save(ts):
    portal, err = fetch()
    stamp = f"{ts:%Y-%m-%d %H:%M}"
    rows = []
    for pid, (lot, name) in TARGETS.items():
        x = portal.get(pid)
        if x is None:
            rows.append([stamp, lot, name, "", "", "", "", "", "portal", "통신이상", pid, "", "gha"]); continue
        tot, av = int(x["CELL_CNT"]), int(x["CURRENT_CNT"])
        st = "정상" if x.get("OPEN_YN") == "Y" and 0 <= av <= tot else "통신이상"
        rows.append([stamp, lot, name, x["LAT"], x["LNG"], tot, av, round(1 - av / tot, 3) if tot else "", "portal", st, pid, x["PARKING_NM"], "gha"])
    logline = f"{kst():%Y-%m-%d %H:%M:%S} {stamp} {len(rows)}행" + (f" | 실패 {err}" if err else "") + "\n"
    print(stamp, "ok" if not err else err, flush=True)
    # 원격이 앞서 있으면 덮어쓰지 않고: 원격 최신으로 맞춘 뒤 이번 칸 행만 다시 붙여 커밋 (기존 행은 절대 안 지움)
    for _ in range(5):
        sync()
        append_rows(ts, rows, logline)
        git("add", "data"); git("commit", "-q", "-m", f"data {stamp}")
        if git("push", "-q").returncode == 0: return
        time.sleep(5)
    print("push 실패", stamp, flush=True)

def sync():
    git("fetch", "-q", "origin", "main"); git("reset", "-q", "--hard", "origin/main")

def append_rows(ts, rows, logline):
    os.makedirs("data", exist_ok=True)
    fn = f"data/raw_{ts:%Y%m%d}.csv"
    new = not os.path.exists(fn)
    with open(fn, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new: w.writerow(HEADER)
        w.writerows(rows)
    with open("data/collect_log.txt", "a", encoding="utf-8") as f: f.write(logline)

def done_slots():
    s = set()
    for fn in os.listdir("data") if os.path.isdir("data") else []:
        if fn.startswith("raw_"):
            with open(os.path.join("data", fn), encoding="utf-8-sig") as f:
                s |= {r[0] for r in csv.reader(f) if r and r[0][:2] == "20"}
    return s

start = time.time()
sync()  # 대기열에 오래 있던 실행도 시작 시 원격 최신 상태에서 출발
done = done_slots()
while time.time() - start < MAX_MIN * 60:
    now = kst()
    if now >= UNTIL: print("기간 종료"); break
    ts = now.replace(minute=now.minute // INTERVAL * INTERVAL, second=0, microsecond=0)
    if f"{ts:%Y-%m-%d %H:%M}" not in done:
        save(ts); done.add(f"{ts:%Y-%m-%d %H:%M}")
    nxt = ts + dt.timedelta(minutes=INTERVAL)
    wait = (nxt - kst()).total_seconds() + 3
    if time.time() - start + wait > MAX_MIN * 60: break
    time.sleep(max(5, wait))
print("작업 종료 (다음 작업이 이어받음)")

# -*- coding: utf-8 -*-
"""Heuristic-learning environment: runs policy.py, scores it, remembers it, files the result.

  hl.py check  [WORKSPACE]    score policy.py, plan unchanged
  hl.py accept [WORKSPACE]    adopt it if nothing regressed
  hl.py review [WORKSPACE]    serve the review page (--port)
  hl.py apply  [WORKSPACE]    file the units: dry run; --go, --move, --confirmed-only
"""
import sys, os, re, json, shutil, argparse, datetime, threading, traceback, types, urllib.parse, webbrowser, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates", "review.html")
MANIFEST = ".archive_classifier_leaves.json"
SHOW = 30

posix = lambda s: s.replace("\\", "/").strip("/")
norm = lambda s: posix(s.strip()).lower()          # 比较叶子时忽略分隔符和大小写
now = lambda: f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}"

def load(path, default=None):
    if not os.path.isfile(path):
        return default
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)

def save(path, obj):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)                # 中途出错不会留下半个文件

def append(path, obj):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")

def lineage(path):
    """path 自身及所有上级目录，由近到远。"""
    yield path
    while "/" in path:
        path = path.rsplit("/", 1)[0]
        yield path

class Workspace:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        cfg = load(self.path("config.json")) or sys.exit(f"no config.json in {self.root}")
        self.src, self.dst = os.path.abspath(cfg["src"]), os.path.abspath(cfg["dst"])
        for d in (self.src, self.dst):
            if not os.path.isdir(d):
                sys.exit(f"not a directory: {d}")
        self.name = cfg.get("name") or os.path.basename(self.src) or "plan"
        self.big = int(cfg.get("big") or 500)
        self.manifest = os.path.join(self.dst, MANIFEST)
        leaves = self.scan_leaves()
        known = set(map(norm, leaves))
        self.new_leaves = [l for l in map(posix, cfg.get("new_leaves", [])) if norm(l) not in known]
        for l in self.new_leaves:
            if ".." in l.split("/") or ":" in l or any(norm(a) in known for a in lineage(l)):
                sys.exit(f"new_leaves: {l!r} is unsafe or sits under an existing leaf")
        self.leaves = sorted(leaves + self.new_leaves)
        self.legal = {norm(l): l for l in self.leaves}

    def path(self, *p):
        return os.path.join(self.root, *p)

    def scan_leaves(self):
        """叶子只扫描一次，之后读清单：归档进来的文件夹不能被误认成类目。"""
        leaves = load(self.manifest)
        if leaves is None:
            leaves = sorted(posix(os.path.relpath(d, self.dst)) for d, sub, _ in os.walk(self.dst) if not sub and d != self.dst)
            if not leaves:
                sys.exit(f"target tree has no category folders: {self.dst}")
            save(self.manifest, leaves)
        return leaves

    def files(self):
        """源目录全部文件；目标树和工作区若在源目录内则排除，并记入 excluded。"""
        real = lambda p: os.path.normcase(os.path.realpath(p))
        skip, out, self.excluded = {real(self.dst), real(self.root)}, [], []
        def fail(e):
            sys.exit(f"cannot read part of the source: {e}")
        for d, sub, names in os.walk(self.src, onerror=fail):
            pre = "" if d == self.src else posix(os.path.relpath(d, self.src)) + "/"
            for s in [s for s in sub if real(os.path.join(d, s)) in skip]:
                sub.remove(s)
                self.excluded.append(pre + s)
            out += [pre + n for n in names]
        return sorted(out)

# ===== 学习：运行、打分、采纳 =====

def run_policy(ws, files):
    """返回 (说明, {单元: (叶子, 是否有把握, 备注)}, 重复单元)。"""
    path = ws.path("policy.py")
    with open(path, encoding="utf-8-sig") as f:
        code = f.read()
    mod = types.ModuleType("policy")               # 直接编译源码，避免快速连改时误用 .pyc 缓存
    mod.__file__ = path
    exec(compile(code, path, "exec"), mod.__dict__)
    units, dups = {}, []
    for unit, leaf, sure, note in mod.policy(list(files), list(ws.leaves), ws.src):
        unit = posix(unit)
        if unit in units:
            dups.append(unit)
        units[unit] = posix(leaf), bool(sure), str(note or "")
    return (mod.__doc__ or "").strip(), units, dups

def structure(ws, files, units, dups):
    """每个文件恰好属于一个单元，目标是真实叶子。返回 ({单元: 文件数}, {问题: 明细})。"""
    count, missing, nested, outer = dict.fromkeys(units, 0), [], set(), set()
    for f in files:
        own = [p for p in lineage(f) if p in units]
        if own:
            count[own[0]] += 1
            nested.update(f"{own[0]}  inside  {o}" for o in own[1:])
            outer.update(own[1:])
        else:
            missing.append(f)
    protected = {a for x in ws.excluded for a in lineage(x)}
    return count, {
        "files not in any unit": missing,
        "units listed twice": dups,
        "nested units": sorted(nested),
        "units containing no source file": [u for u, n in count.items() if not n and u not in outer],
        "units containing the target tree or workspace": [u for u in units if u in protected],
        "targets that are not leaves": sorted({l for l, _, _ in units.values() if norm(l) not in ws.legal}),
    }

def answer(raw, src):
    """策略给 src 的叶子；若被并入上级或拆到多处，返回说明。"""
    for p in lineage(src):
        if p in raw:
            return raw[p] if p == src else f"(merged into {p})"
    got = sorted({l for u, l in raw.items() if u.startswith(src + "/")})
    return got[0] if len(got) == 1 else f"(split: {' | '.join(got)})"

def show(title, items):
    if items:
        print(f"\n{title}: {len(items)}")
    for it in items[:SHOW]:
        print(f"  {it}" if isinstance(it, str) else f"  {it[0]}\n      {it[1]}  ->  {it[2]}" + (f"   ({it[3]})" if it[3:] and it[3] else ""))
    if len(items) > SHOW:
        print(f"  ... {len(items) - SHOW} more")

def step(ws, adopt):
    os.makedirs(ws.path("trials"), exist_ok=True)
    n = 1 + max((int(f[:-3]) for f in os.listdir(ws.path("trials")) if re.fullmatch(r"\d+\.py", f)), default=0)
    shutil.copy2(ws.path("policy.py"), ws.path("trials", f"{n:03}.py"))
    trial = {"n": n, "time": now()}
    def finish(result):
        append(ws.path("trials.jsonl"), {**trial, "result": result})
        print(f"\ntrial {n:03}: {result.upper()}")
        sys.exit(result in ("rejected", "crashed"))

    files = ws.files()
    try:
        trial["idea"], units, dups = run_policy(ws, files)
    except Exception as e:
        traceback.print_exc()
        trial["error"] = f"{type(e).__name__}: {e}"
        finish("crashed")
    count, errors = structure(ws, files, units, dups)
    raw = {u: l for u, (l, _, _) in units.items()}

    # 人工反馈：ok 成为标签，redo 撤销标签
    old = load(ws.path("plan.json"), {"rows": [], "raw": {}})
    before = {r["src"]: r for r in old["rows"]}
    labels, feedback = load(ws.path("labels.json"), {}), load(ws.path("feedback.json"), [])
    new = {posix(f["src"]): posix(f["leaf"]) for f in feedback if f["verdict"] == "ok"}
    redo = {posix(f["src"]): f.get("why", "") for f in feedback if f["verdict"] != "ok"}
    fresh = [s for s, l in new.items() if norm(labels.get(s, "")) != norm(l)]
    labels = {s: l for s, l in {**labels, **new}.items() if s not in redo}
    exists = {p for f in files for p in lineage(f)}
    live = {s: l for s, l in labels.items() if s in exists}
    errors["human answers whose target is not a leaf (ask the user)"] = [s for s, l in live.items() if norm(l) not in ws.legal]

    # 打分：只看策略自己的输出
    right = lambda raw, s: bool(raw) and norm(answer(raw, s)) == norm(live[s])
    regress, wrong, silent = [], [], 0
    for s in live:
        if not right(raw, s):
            got = answer(raw, s)
            (regress if right(old["raw"], s) or got.startswith("(merged") else wrong).append((s, live[s], got))
            silent += s in units and units[s][1]
    fresh = [s for s in fresh if s in live]
    first = sum(right(old["raw"], s) for s in fresh)

    # 计划：人工答案优先，其余采用策略输出；目标变化或被退回的单元 rev+1，重新待审
    rows = {s: dict(src=s, leaf=l, status="normal", note="人工确认", rev=before.get(s, {}).get("rev", 0), count=0) for s, l in live.items()}
    for f in files:
        for p in lineage(f):
            if p in rows:
                rows[p]["count"] += 1
    changed, stuck = [], []
    for u, (leaf, sure, note) in units.items():
        if any(p in live for p in lineage(u)):
            continue
        was = before.get(u, {"leaf": leaf, "rev": 0})
        moved = norm(was["leaf"]) != norm(leaf)
        if moved:
            changed.append((u, was["leaf"], leaf))
        elif u in redo:
            stuck.append((u, was["leaf"], leaf, redo[u]))
        rows[u] = dict(src=u, leaf=leaf, status="normal" if sure else "uncertain", note=note,
                       rev=was["rev"] + (moved or u in redo), count=count[u])
    rows = sorted(rows.values(), key=lambda r: r["src"])

    errors = {t: i for t, i in errors.items() if i}
    with open(ws.path("policy.py"), encoding="utf-8-sig") as f:
        lines = len(f.readlines())
    ok, unsure = len(live) - len(regress) - len(wrong), sum(not s for _, s, _ in units.values())
    trial.update(first_try=[first, len(fresh)], confirmed=[ok, len(live)], regressions=[r[0] for r in regress], silent=silent,
                 units=len(units), unsure=unsure, changed=len(changed), lines=lines, errors={t: len(i) for t, i in errors.items()})
    print(f"files {len(files)} | units {len(units)} | unsure {unsure} | policy {lines} lines")
    if fresh and old["raw"]:
        print(f"first try : {first}/{len(fresh)} new human answers were already right before this edit")
    print(f"confirmed : {ok}/{len(live)} human answers reproduced by the policy | silent errors {silent}")
    for title, items in errors.items():
        show("INVALID - " + title, items)
    show("REGRESSIONS (human -> policy)", regress)
    show("still wrong (human -> policy); the plan keeps the human answer", wrong)
    show("sent back by the human but target unchanged", stuck)
    show("side effects: unconfirmed units whose target changed", changed)
    if errors or regress:
        finish("rejected")
    if not adopt:
        finish("check")

    page = render(ws, rows)
    save(ws.path("labels.json"), labels)
    save(ws.path("plan.json"), {"rows": rows, "raw": raw})
    with open(ws.path("review.html"), "w", encoding="utf-8") as f:
        f.write(page)
    if feedback:
        os.replace(ws.path("feedback.json"), ws.path("trials", f"{n:03}_feedback.json"))
    if os.path.abspath(__file__) != ws.path("hl.py"):
        shutil.copy2(__file__, ws.path("hl.py"))   # 没有 skill 也能 review / apply
    finish("accepted")

# ===== 审阅 =====

def render(ws, rows):
    data = {"LEAVES": ws.leaves, "UNITS": rows, "META": {"name": ws.name, "srcRoot": ws.src, "dstRoot": ws.dst, "big": ws.big}}
    with open(TEMPLATE, encoding="utf-8") as f:
        return re.sub("__(LEAVES|UNITS|META)__", lambda m: json.dumps(data[m[1]], ensure_ascii=False).replace("</", "<\\/"), f.read())

def view(path):
    """用默认程序打开；可执行文件只打开所在文件夹，避免误运行。"""
    ext = os.path.splitext(path)[1].lower()
    risky = (ext in os.environ.get("PATHEXT", "").lower().split(";") + [".ps1", ".lnk", ".reg", ".msi", ".hta", ".scr", ".url"]
             if os.name == "nt" else os.access(path, os.X_OK))
    if risky and os.path.isfile(path):
        path = os.path.dirname(path)
    if os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])

def make_handler(ws):
    root = os.path.realpath(ws.src)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def reply(self, code, body="", ctype="text/plain"):
            body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def foreign(self):                         # 拒绝其他网站发来的请求
            return self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none")

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            if url.path == "/":
                with open(ws.path("review.html"), encoding="utf-8") as f:
                    return self.reply(200, f.read(), "text/html")
            if url.path != "/open":
                return self.reply(404, "not found")
            rel = urllib.parse.parse_qs(url.query).get("src", [""])[0]
            path = os.path.realpath(os.path.join(root, rel))
            if self.foreign() or not rel or not os.path.normcase(path).startswith(os.path.normcase(os.path.join(root, ""))):
                return self.reply(403, "not allowed")
            if not os.path.exists(path):
                return self.reply(404, "no longer exists")
            view(path)
            self.reply(204)

        def do_POST(self):
            if self.path != "/feedback" or self.foreign():
                return self.reply(403, "not allowed")
            try:
                items = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                items = [{k: str(i.get(k, "")) for k in ("src", "leaf", "verdict", "why")} for i in items]
            except Exception:
                return self.reply(400, "expected a JSON array")
            save(ws.path("feedback.json"), items)
            print(f"{now()} feedback received: {len(items)}", flush=True)
            self.reply(200, json.dumps({"count": len(items)}), "application/json")
    return H

def review(ws, port):
    if not os.path.isfile(ws.path("review.html")):
        sys.exit("no review.html yet - run accept first")
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(ws))
    url = f"http://127.0.0.1:{srv.server_port}/"
    print(f"review page: {url}   (Ctrl+C to stop)", flush=True)
    threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass

# ===== 归档 =====

def apply(ws, go, move, confirmed_only):
    """把单元整体放进目标叶子：不覆盖、不合并，已归档的跳过。"""
    if os.path.isfile(ws.path("feedback.json")):
        sys.exit("feedback.json is pending - run accept first so the plan includes it")
    plan = load(ws.path("plan.json")) or sys.exit("no plan.json yet - run accept first")
    labels, log, done = load(ws.path("labels.json"), {}), ws.path("applied.jsonl"), set()
    if os.path.isfile(log):
        with open(log, encoding="utf-8") as f:
            done = {json.loads(line)["src"] for line in f}
    todo = [r for r in plan["rows"] if r["src"] not in done and (r["src"] in labels or not confirmed_only)]
    taken, failed = set(), 0
    for r in todo:
        src, leaf = os.path.join(ws.src, r["src"]), ws.legal.get(norm(r["leaf"]))
        try:
            if not leaf or not os.path.exists(src):
                raise ValueError("source missing" if leaf else "target is not a leaf")
            folder, name = os.path.join(ws.dst, leaf), os.path.basename(src)
            stem, ext = (name, "") if os.path.isdir(src) else os.path.splitext(name)
            dest, i = os.path.join(folder, name), 2
            while os.path.exists(dest) or os.path.normcase(dest) in taken:
                dest, i = os.path.join(folder, f"{stem} ({i}){ext}"), i + 1
            taken.add(os.path.normcase(dest))
            print(f"{'MOVE' if move else 'COPY'}  {r['src']}  ->  {posix(os.path.relpath(dest, ws.dst))}"
                  + "   [unconfirmed]" * (r["src"] not in labels) + "   [unsure]" * (r["status"] == "uncertain"))
            if not go:
                continue
            os.makedirs(folder, exist_ok=True)
            (shutil.move if move else shutil.copytree if os.path.isdir(src) else shutil.copy2)(src, dest)
        except Exception as e:
            print(f"FAILED  {r['src']}: {e}")
            failed += 1
            continue
        append(log, {"time": now(), "src": r["src"], "dest": dest, "mode": "move" if move else "copy"})
        if leaf in ws.new_leaves:                  # 新类目真正建好后才登记
            save(ws.manifest, sorted({*load(ws.manifest), leaf}))
    print(f"\n{'filed' if go else 'DRY RUN, would file'} {len(todo) - failed} | already filed {len(done)} | failed {failed}"
          f" | never confirmed by a human {sum(r['src'] not in labels for r in todo)}")
    sys.exit(failed > 0)

def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["check", "accept", "review", "apply"])
    ap.add_argument("workspace", nargs="?", default=".")
    ap.add_argument("--port", type=int, default=8765)
    for flag in ("--go", "--move", "--confirmed-only"):
        ap.add_argument(flag, action="store_true")
    a = ap.parse_args()
    ws = Workspace(a.workspace)
    if a.command == "review":
        review(ws, a.port)
    elif a.command == "apply":
        apply(ws, a.go, a.move, a.confirmed_only)
    else:
        step(ws, a.command == "accept")

if __name__ == "__main__":
    main()

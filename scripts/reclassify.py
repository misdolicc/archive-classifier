# -*- coding: utf-8 -*-
"""Learn from review feedback: gate a rule change, then merge it into the review HTML.

One learning step (the "policy" is classify() in your run.py; the update is a code edit):
  1. In the review page, mark rows reviewed / fix targets / tick "需要重新分类" -> 提交审阅反馈
     (backend writes <name>_reclassify_queue.json; file-mode downloads the same JSON).
  2. Edit the rules in run.py.
  3. `reclassify.py --check` scores the edit and changes no plan data. Iterate until it passes.
  4. `reclassify.py --note "why"` accepts it: updates units.json, rebuilds the HTML.
     A rule edit that breaks any previously-correct, human-confirmed unit is REJECTED.

State kept next to units.json:
  <units>_golden.json      human-confirmed {src: leaf}; regression tests, and always win in the plan
  <units>_trials.jsonl     one line per attempt, including rejected ones
  <units>_accepted_run.py  the driver as last accepted (diff or roll back against it)

Every unit is re-run, not just the queued ones, so units.json never drifts from run.py.
OVERRIDES (src -> leaf) are treated as human-confirmed labels.

    PYTHONIOENCODING=utf-8 python reclassify.py [--check] [--note "ASCII note"]
"""
import sys, os, re, json, shutil, argparse, datetime, importlib.util
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import units_lib as U
import build_review_html as B

# ===== EDIT-ME ================================================================
DRIVER = "./run.py"        # your classify driver (defines classify(rel)); == the first-pass logic
UNITS  = "./units.json"    # the plan units.json to update in place
DST    = "./target-tree"   # target tree (leaf validity check + HTML rebuild)
HTML   = "./review.html"   # the review page to rebuild
QUEUE  = ""                # blank => <name>_reclassify_queue.json next to HTML (from the backend)
OVERRIDES = {}             # optional manual placements, e.g. {"02_行业装备/华为": "01_物料手册/华为/Datasheet"}

SHOW = 30                  # max rows printed per section

_key = lambda s: s.replace("\\", "/").strip("/")

def load_driver(path):
    """动态加载分类驱动脚本（如 run.py），返回其模块对象，用于复用其中的 classify() 函数。

    参数：
        path (str): 驱动脚本文件路径（DRIVER 常量）。
    返回：
        module: 加载后的模块对象；没有定义 classify 函数时直接报错退出。
    """
    spec = importlib.util.spec_from_file_location("driver", path)
    m = importlib.util.module_from_spec(spec)
    # 直接编译源码，绕过 .pyc 缓存：缓存只看“修改时间(秒)+文件大小”，快速连改时会误用旧规则。
    with open(path, "rb") as f:
        exec(compile(f.read(), os.path.abspath(path), "exec"), m.__dict__)
    if not hasattr(m, "classify"):
        sys.exit(f"{path} has no classify(rel) function.")
    return m

def read_meta(html_path):
    """从审阅 HTML 中提取内嵌的 __META__ JSON（与 review_server.py 的 load_meta 作用相同）。

    参数：
        html_path (str): 审阅 HTML 文件路径。
    返回：
        dict: 解析出的 meta 信息（name/srcRoot/dstRoot/big），找不到时为空字典。
    """
    m = re.search(r'id="metaData">(.*?)</script>', open(html_path, encoding="utf-8").read(), re.S)
    return json.loads(m.group(1)) if m else {}

def show(title, items):
    """打印一组 (源单元, A, B) 明细，最多 SHOW 条；为空则不打印。"""
    if not items:
        return
    print(f"\n{title}: {len(items)}")
    for src, a, b in items[:SHOW]:
        print(f"  {src}\n      {a}  ->  {b}")
    if len(items) > SHOW:
        print(f"  ... {len(items) - SHOW} more")

def main():
    """入口函数：收集反馈 -> 用当前规则重跑全部单元 -> 打分 -> 通过闸门才写盘。

    说明：
        1. 读取队列（可以没有，例如只是精简规则）。verdict=ok 是人工确认的答案，
           并入标签集；其余（redo，含旧格式队列）表示当前目标是错的，会撤销该单元已有的标签。
        2. 先用“改规则之前”的输出给新标签打分。规则当时没见过这些答案，
           所以这个数字反映真实泛化能力；在标签集上的得分则会随着改规则越来越乐观。
        3. 用当前 classify() 重跑所有单元，由 U.carry_over 对照标签集打分。
        4. 闸门：出现回归（以前答对的人工标签现在答错）或非法叶子则拒绝，不改任何计划数据。
        5. 通过且非 --check 时写入标签集、units.json、HTML 和已接受的规则快照，并归档队列。
        6. 无论结果如何都往 trials.jsonl 追加一行，失败的尝试同样是经验。
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="score only; do not update the plan")
    ap.add_argument("--note", default="", help="what this rule edit tries and why (logged)")
    args = ap.parse_args()
    if not os.path.isfile(HTML):  sys.exit(f"HTML not found: {HTML!r} (build it first).")
    if not os.path.isfile(UNITS): sys.exit(f"units.json not found: {UNITS!r}")
    meta = read_meta(HTML)
    queue_path = QUEUE or os.path.join(os.path.dirname(os.path.abspath(HTML)),
                                       f"{meta.get('name','plan')}_reclassify_queue.json")
    has_queue = os.path.isfile(queue_path)
    queue = json.load(open(queue_path, encoding="utf-8")) if has_queue else []
    if not has_queue:
        print(f"note: no new feedback ({os.path.basename(queue_path)} not found); re-scoring the rules only.")

    prev, golden = U.load_state(UNITS)
    old = {r["src"]: r for r in prev}
    by_key = {_key(s): s for s in old}
    # 用可信清单而不是实时扫描 DST（见 units_lib.stable_leaf_dirs 的说明）。
    leaves = {U.norm_leaf(l) for l in U.stable_leaf_dirs(DST)}

    # --- 收集反馈 ---
    labels = {_key(it["src"]): it["leaf"] for it in queue if it.get("verdict") == "ok"}
    labels.update({_key(k): v for k, v in OVERRIDES.items()})
    redo = {by_key[k] for k in (_key(it["src"]) for it in queue if it.get("verdict") != "ok")
            if k in by_key and k not in labels}
    bad_labels = sorted(k for k, v in labels.items() if k not in by_key or U.norm_leaf(v) not in leaves)
    if bad_labels:
        sys.exit("feedback names an unknown unit or a non-leaf target:\n  " + "\n  ".join(bad_labels))
    labels = {by_key[k]: v for k, v in labels.items()}
    fresh = {s: l for s, l in labels.items()
             if s not in golden or U.norm_leaf(golden[s]) != U.norm_leaf(l)}
    golden = {s: l for s, l in {**golden, **labels}.items() if s not in redo}
    raw_before = lambda s: old[s].get("rule", old[s]["leaf"])
    fresh_right = sum(U.norm_leaf(raw_before(s)) == U.norm_leaf(l) for s, l in fresh.items())

    # --- 用当前规则重跑全部单元并打分 ---
    classify = load_driver(DRIVER).classify
    rows = U.build_rows([(r["src"], r["count"]) for r in prev], classify)
    unc = sum(r["status"] == "uncertain" for r in rows)
    invalid = sorted({r["leaf"] for r in rows if U.norm_leaf(r["leaf"]) not in leaves})
    rep = U.carry_over(rows, prev, golden)
    stuck = []
    for r in rows:
        if r["src"] in redo:
            if U.norm_leaf(old[r["src"]]["leaf"]) == U.norm_leaf(r["leaf"]):
                stuck.append((r["src"], old[r["src"]]["leaf"], r["leaf"]))
            r["rev"] = int(old[r["src"]].get("rev", 0)) + 1    # 要求重分的单元必定重新待审
            r["note"] = (r["note"] + " · " if r["note"] else "") + "已重新分类"
    hits = U.rule_hits(classify, [r["src"] for r in rows])

    if fresh:
        print(f"fresh feedback : {fresh_right}/{len(fresh)} already right BEFORE this edit (honest generalization)")
    print(f"confirmed set  : {rep['right']}/{rep['labeled']} right | fixed {len(rep['fixed'])}"
          f" | broken {len(rep['broken'])} | silent errors {len(rep['silent'])}")
    print(f"all units      : {len(rows)} | rules uncertain {unc} | unconfirmed targets changed {len(rep['changed'])}")
    print(f"rules          : {len(hits)} returns | dead (0 hits) at lines {[l for l, n in hits.items() if n == 0]}"
          f" | single-unit at lines {[l for l, n in hits.items() if n == 1]}")
    if rep["orphaned"]:
        print(f"orphaned labels: {len(rep['orphaned'])} (no such unit any more)")
    show("REGRESSIONS (human -> rules now)", rep["broken"])
    show("still wrong (human -> rules); the plan uses the human answer", rep["wrong"])
    show("marked 需要重新分类 but target unchanged", stuck)
    show("unconfirmed units whose target changed (old -> new) - sanity-check these", rep["changed"])
    if invalid:
        print("\nINVALID LEAVES:\n  " + "\n  ".join(invalid))

    rejected = bool(rep["broken"] or invalid)
    result = "rejected" if rejected else "check" if args.check else "accepted"
    stem = os.path.splitext(UNITS)[0]
    snapshot = stem + "_accepted_run.py"
    with open(stem + "_trials.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "time": f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}", "result": result, "note": args.note,
            "fresh": [fresh_right, len(fresh)], "confirmed": [rep["right"], rep["labeled"]],
            "fixed": len(rep["fixed"]), "broken": [b[0] for b in rep["broken"]],
            "silent": len(rep["silent"]), "uncertain": unc, "changed": len(rep["changed"]),
            "invalid": invalid, "returns": len(hits)}, ensure_ascii=False) + "\n")
    print(f"\nRESULT: {result.upper()}")
    if rejected:
        sys.exit("plan not updated - narrow or reorder the rule"
                 + (f", or revert to {snapshot}" if os.path.isfile(snapshot) else ""))
    if args.check:
        return

    U.dump_json(golden, U.golden_path(UNITS))
    U.dump_json(rows, UNITS)
    shutil.copy2(DRIVER, snapshot)
    # rebuild the HTML preserving the dataset's srcRoot / name / big
    sys.argv = ["build_review_html.py", UNITS, meta.get("srcRoot", ""), DST, HTML,
                meta.get("name", "plan"), str(int(meta.get("big", 500) or 500))]
    B.main()
    # queue consumed -> archive so a stale queue isn't re-applied
    if has_queue:
        try: os.replace(queue_path, queue_path + ".done")
        except OSError: pass
    print("# refresh the page: confirmed rows stay reviewed, changed or requeued rows need review again.")

if __name__ == "__main__":
    main()

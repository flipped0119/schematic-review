#!/usr/bin/env python3
"""从 OrCAD .DSN 读连线，完整数据落盘，每次只打印一小段。

  sch_net.py load 图.DSN -o OUT/net        解析、检查完整性，写 OUT/net/model.json，打印概况
  sch_net.py erc  OUT/net [规则名]          电气规则检查：不带规则名看数量，带规则名看明细
  sch_net.py net  OUT/net 网络名...         某网络连了哪些引脚
  sch_net.py part OUT/net 位号...           某元件每个引脚接到哪里
  sch_net.py find OUT/net 正则              按名字找网络和元件
  sch_net.py diff 新OUT/net 旧OUT/net       两版连线差异
通用：--max N 每段最多行数（默认 30）。退出码 3 = 数据残缺，不能用来下连线结论。
"""
import argparse
import collections
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from netnames import lookalikes, read, write  # noqa: E402

TOOL = Path(__file__).resolve().parent / "vendor" / "universal-netlist.mjs"
AUTO = re.compile(r"^(N\d{4,}|NC(_\w*)?|Net-?\(.*|UNNAMED.*)$", re.I)


def natural(s):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", str(s))]


def call(cache, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("OTEL_")}
    env.update(OTEL_SDK_DISABLED="true", UNIVERSAL_NETLIST_CACHE_DIR=cache)
    p = subprocess.run(["node", str(TOOL), *map(str, args)], capture_output=True, encoding="utf-8", errors="replace", env=env, cwd=cache)
    try:
        d = json.loads(p.stdout)
    except ValueError:
        sys.exit(f"解析失败（{args[0]}）：{(p.stderr or p.stdout).strip()[-400:]}")
    if "error" in d:
        sys.exit(f"解析失败（{args[0]}）：{str(d['error'])[:400]}")
    return d


def show(rows, limit, unit="条"):
    for r in rows[:limit]:
        print(r)
    if len(rows) > limit:
        print(f"… 还有 {len(rows) - limit} {unit}，加 --max {len(rows)} 看全部")


def pins_of(model, net):
    return sorted((f"{r}.{p}" for r, ps in model["nets"][net].items() for p in ps), key=natural)


def pages_of(model, net):
    return "p" + ",".join(map(str, model["net_pages"].get(net, []))) if model["net_pages"].get(net) else "页未知"


def cmd_load(a):
    src = Path(a.design).resolve()
    if not src.is_file():
        sys.exit(f"找不到文件：{src}")
    ver = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip() if shutil.which("node") else "没有安装"
    if [int(x) for x in re.findall(r"\d+", ver)[:2]] < [22, 15]:
        sys.exit(f"需要 Node.js 22.15 以上，当前：{ver}")
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        pages = call(tmp, "list_pages", src, "--cache")["pages"]
        variant = ["--design_variant", a.variant] if a.variant else []
        call(tmp, "export_schematic", src, "--output", f"{tmp}/x.netlist.json", "--cache", *variant)
        d = json.loads(read(Path(tmp, "x.netlist.json")))

        def page(i):
            got, off = [], 0
            while True:
                r = call(tmp, "query_page", src, "--page", pages[i]["page"], "--offset", off, "--cache")
                got.append(r)
                off = r.get("next_offset")
                if not off:
                    return got

        with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as ex:
            drawn = list(ex.map(page, range(len(pages))))
        erc, off = {"errors": {}, "warnings": {}}, 0
        while off is not None:
            r = call(tmp, "run_erc", src, "--offset", off, "--cache", *variant)
            for level in erc:
                for rule, found in r.get(level, {}).items():
                    if isinstance(found, list):
                        found = {str(x): [] for x in found}
                    erc[level].setdefault(rule, {}).update(found)
            nxt = r.get("next_offset")
            off = nxt if nxt and nxt > off else None

    # 图上画了、但没进网表的元件：位号带 ? 的会被解析器直接丢掉，必须自己查
    place, net_pages, notes = collections.defaultdict(set), collections.defaultdict(set), []
    known = {re.sub(r"~\d+$", "", k) for k in d["components"]}
    lost = collections.Counter()
    for i, chunks in enumerate(drawn):
        for c in chunks:
            for p in c.get("parts", []):
                ref = p.get("refdes") or "（空位号）"
                place[ref].add(i + 1)
                if ref not in known:
                    lost[(ref, i + 1)] += 1
                for q in p.get("pins", []):
                    if q.get("net"):
                        net_pages[q["net"]].add(i + 1)
            for kind in ("net_labels", "globals", "off_page_connectors", "ports"):
                for x in c.get(kind, []):
                    n = x.get("net") or x.get("name")
                    if n in d["nets"]:
                        net_pages[n].add(i + 1)
            notes += [{"page": i + 1, "text": n.get("text", "")} for n in c.get("text_notes", [])]
    nets = {n: {r: [str(p) for p in (ps if isinstance(ps, list) else [ps])] for r, ps in v.items()} for n, v in d["nets"].items()}
    model = {"design": str(src), "complete": not lost, "lost": [[r, p, n] for (r, p), n in sorted(lost.items(), key=lambda x: (x[0][1], natural(x[0][0])))],
             "pages": [{"n": i + 1, "name": p["page"], "title": p.get("title"), "parts": p.get("parts")} for i, p in enumerate(pages)],
             "nets": nets, "net_pages": {k: sorted(v) for k, v in net_pages.items()},
             "parts": {r: {"value": c.get("value"), "mpn": c.get("mpn"), "desc": c.get("description"), "dns": bool(c.get("dns")),
                           "pages": sorted(place.get(re.sub(r"~\d+$", "", r), [])), "pins": c.get("pins", {})} for r, c in d["components"].items()},
             "erc": erc, "notes": notes}
    write(out / "model.json", json.dumps(model, ensure_ascii=False))

    print(f"{src.name}：{len(pages)} 页，{len(model['parts'])} 个元件，{len(nets)} 个网络")
    if lost:
        n = sum(lost.values())
        by = collections.Counter()
        for (_, p), k in lost.items():
            by[p] += k
        print(f"\n❌ 数据残缺：图上有 {n} 个元件没进网表，连线不可信。")
        show([f"  p{p} {pages[p - 1]['page']}：{k} 个" for p, k in sorted(by.items())], 12, "页")
        print("  例：" + "、".join(dict.fromkeys(r for r, _ in lost)) [:120])
        if any("?" in r for r, _ in lost):
            print("  原因是没编位号。请用户另存一份工程，用 Tools → Annotate 编号并保存后重新上传。")
        sys.exit(3)
    print("✅ 图上的元件都进了网表")
    print("\n电气规则检查（明细：erc 命令加规则名）")
    cmd_erc(argparse.Namespace(dir=a.out, rule=None, max=a.max, force=False), model)
    single = [n for n, v in nets.items() if sum(map(len, v.values())) == 1 and not AUTO.match(n)]
    if single:
        print(f"\n只有一个引脚的命名网络 {len(single)} 个")
        show([f"  {n}（{pages_of(model, n)}）{pins_of(model, n)[0]}" for n in sorted(single, key=natural)], a.max, "个")
    alike = lookalikes(n for n in nets if not AUTO.match(n))
    if alike:
        print(f"\n名字相近、疑似应为同一网络 {len(alike)} 组（要人工确认）")
        show(["  " + " ↔ ".join(f"{n}（{pages_of(model, n)}，{len(pins_of(model, n))} 脚）" for n in g) for g in alike], a.max, "组")


def load_model(d, force):
    f = Path(d) / "model.json"
    if not f.is_file():
        sys.exit(f"没有 {f}，先运行 load")
    m = json.loads(read(f))
    if not m["complete"]:
        print("❌ 数据残缺（有元件没进网表），结果不能用来下连线结论", file=sys.stderr)
        if not force:
            sys.exit(3)
    return m


def cmd_erc(a, m=None):
    m = m or load_model(a.dir, a.force)
    if not a.rule:
        rows = [f"  {'错误' if lv == 'errors' else '警告'} {r}：{len(v)}" for lv in ("errors", "warnings") for r, v in m["erc"][lv].items()]
        show(rows or ["  没有发现"], 40)
        return
    found = {k: v for lv in m["erc"].values() for r, x in lv.items() if r == a.rule for k, v in x.items()}
    if not found:
        sys.exit(f"没有这条规则的结果：{a.rule}")
    rows = []
    for k, v in sorted(found.items(), key=lambda x: natural(x[0])):
        items = [str(x) for x in v] if isinstance(v, list) else [json.dumps(v, ensure_ascii=False)]
        where = f"（{pages_of(m, k)}）" if k in m["nets"] else ""
        rows.append(f"{k}{where} " + " ".join(items[:8]) + (f" …共 {len(items)}" if len(items) > 8 else ""))
    show(rows, a.max)


def label(m, ref):
    p = m["parts"].get(ref, {})
    return f"{p.get('value') or p.get('mpn') or '?'}" + ("，不贴" if p.get("dns") else "")


def pick(names, wanted, what):
    low = {n.lower(): n for n in names}
    for w in wanted:
        hit = w if w in names else low.get(w.lower())
        if hit:
            yield hit
        else:
            near = [n for n in names if w.lower() in n.lower()][:8]
            print(f"没有{what} {w}" + (f"；相近：{', '.join(near)}" if near else ""))


def cmd_net(a):
    m = load_model(a.dir, a.force)
    for n in pick(m["nets"], a.names, "网络"):
        rows = []
        for r in sorted(m["nets"][n], key=natural):
            for p in m["nets"][n][r]:
                q = m["parts"].get(r, {}).get("pins", {}).get(p)
                name = q.get("name") if isinstance(q, dict) else None
                rows.append(f"  {r}.{p}" + (f" {name}" if name and name != p else "") + f"（{label(m, r)}）")
        print(f"{n}：{len(rows)} 脚，{pages_of(m, n)}")
        show(rows, a.max, "脚")


def cmd_part(a):
    m = load_model(a.dir, a.force)
    for r in pick(m["parts"], a.names, "元件"):
        p = m["parts"][r]
        rows = [f"  {k} {v.get('name', '') if isinstance(v, dict) else ''} → {(v.get('net') if isinstance(v, dict) else v) or '未连接'}"
                for k, v in sorted(p["pins"].items(), key=lambda x: natural(x[0]))]
        print(f"{r}：{label(m, r)}" + (f"，{p['mpn']}" if p.get("mpn") else "") + f"，p{','.join(map(str, p['pages']))}，{len(rows)} 脚")
        show(rows, a.max, "脚")


def cmd_find(a):
    m = load_model(a.dir, a.force)
    try:
        x = re.compile(a.pattern, re.I)
    except re.error as e:
        sys.exit(f"正则有误：{e}")
    rows = [f"网络 {n}（{pages_of(m, n)}，{len(pins_of(m, n))} 脚）" for n in sorted(m["nets"], key=natural) if x.search(n)]
    rows += [f"元件 {r}（{label(m, r)}，p{','.join(map(str, p['pages']))}）" for r, p in sorted(m["parts"].items(), key=lambda i: natural(i[0]))
             if any(x.search(str(v)) for v in (r, p.get("value"), p.get("mpn"), p.get("desc")) if v)]
    show(rows or ["没有匹配"], a.max)


def cmd_diff(a):
    new, old = load_model(a.dir, a.force), load_model(a.old, a.force)
    kept = len(set(new["parts"]) & set(old["parts"])) / max(1, len(old["parts"]))
    if kept < 0.6:
        print(f"⚠️ 两版只有 {kept:.0%} 的位号对得上，可能重新编过号，下面的差异不可靠")
    sets = [{n: frozenset(pins_of(m, n)) for n in m["nets"]} for m in (new, old)]
    back = {v: k for k, v in sets[1].items()}
    renamed = {back[v]: n for n, v in sets[0].items() if v and v in back and back[v] != n}
    plus, minus = sorted(set(new["parts"]) - set(old["parts"]), key=natural), sorted(set(old["parts"]) - set(new["parts"]), key=natural)
    print(f"元件：新增 {len(plus)}，删除 {len(minus)}；网络改名 {len(renamed)}")
    for t, v, m in (("新增", plus, new), ("删除", minus, old)):
        if v:
            print(f"  {t}：" + "、".join(f"{r}({label(m, r)})" for r in v[:a.max]) + (f" …共 {len(v)}" if len(v) > a.max else ""))
    show([f"  改名 {o} → {n}（{pages_of(new, n)}）" for o, n in sorted(renamed.items(), key=lambda x: natural(x[0]))], a.max)
    skip = set(renamed.values())
    rows = []
    for n in sorted(set(sets[0]) | set(sets[1]) - set(renamed), key=natural):
        x, y = sets[0].get(n, frozenset()), sets[1].get(n, frozenset())
        if x == y or n in skip:
            continue
        cut = lambda v: " ".join(sorted(v, key=natural)[:8]) + (f" …共 {len(v)}" if len(v) > 8 else "")
        tag = "新网络" if not y else "已删除" if not x else "有变化"
        rows.append(f"  {tag} {n}（{pages_of(new if x else old, n)}）" + (f" +[{cut(x - y)}]" if x - y else "") + (f" -[{cut(y - x)}]" if y - x else ""))
    values = [f"  改值 {r}：{old['parts'][r]['value']} → {new['parts'][r]['value']}" for r in sorted(set(new["parts"]) & set(old["parts"]), key=natural)
              if new["parts"][r]["value"] != old["parts"][r]["value"]]
    print(f"连线有变化的网络 {len(rows)} 个；改值 {len(values)} 个")
    show(rows, a.max, "个")
    show(values, a.max, "个")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    for name in ("load", "erc", "net", "part", "find", "diff"):
        q = s.add_parser(name)
        if name == "load":
            q.add_argument("design")
            q.add_argument("-o", "--out", required=True)
            q.add_argument("--variant", help="工程有多个装配变体时指定")
        else:
            q.add_argument("dir")
            q.add_argument("--force", action="store_true", help="数据残缺也查，只供参考")
        if name == "erc":
            q.add_argument("rule", nargs="?")
        if name in ("net", "part"):
            q.add_argument("names", nargs="+")
        if name == "find":
            q.add_argument("pattern")
        if name == "diff":
            q.add_argument("old")
        q.add_argument("--max", type=int, default=30)
    a = p.parse_args()
    globals()[f"cmd_{a.cmd}"](a)


if __name__ == "__main__":
    main()

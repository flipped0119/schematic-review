#!/usr/bin/env python3
"""原理图 PDF 评审准备：比对版本、挑出要看的页、按需出图。

  schematic_prep.py prep NEW.pdf [--old OLD.pdf] -o OUT   比对并出图，只打印要点；明细在 OUT/summary.md，
                                                         每批的任务说明在 OUT/batch-N.md，直接交给子任务
  schematic_prep.py crop NEW.pdf PAGE X0 Y0 X1 Y1 -o F.webp [--dpi 300]   局部放大，坐标为页面比例 0~1
  schematic_prep.py page NEW.pdf PAGE -o F.webp [--dpi 170]   单页整图
  schematic_prep.py find 手册.pdf 正则 [--max 30]              在 PDF 里搜文字，打印页码和所在行

依赖 pypdfium2 和 Pillow（Windows、macOS、Linux 通用）；缺少时自动改用 uv 运行。
图片存为无损 WebP：像素不变，只减小请求体积；token 只由尺寸决定。
"""
import argparse
import collections
import ctypes
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from netnames import PY, canonical, lookalikes, read, write  # noqa: E402

try:
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    from PIL import Image, ImageChops, ImageDraw
except ImportError:
    if shutil.which("uv") and not os.environ.get("SCHEMATIC_PREP_UV"):
        cmd = ["uv", "run", "--no-project", "-q", "--with", "pillow", "--with", "pypdfium2", "python", __file__, *sys.argv[1:]]
        sys.exit(subprocess.run(cmd, env={**os.environ, "SCHEMATIC_PREP_UV": "1"}).returncode)
    sys.exit("缺少依赖，请运行：" + PY + " -m pip install pillow pypdfium2")

DIFF_DPI = 110      # 比对用
CELL = 12           # 差异聚类的格子（像素）
MAX_EDGE = 2576     # 超过会被模型端缩小
MAX_TOKENS = 4784
DATE_WORD = re.compile(
    r"^(mon|tues|wednes|thurs|fri|satur|sun)day,?$|^(january|february|march|april|may|june|july|august|"
    r"september|october|november|december),?$|^\d{1,2},?$|^(19|20)\d\d$|^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}$|^\d{1,2}:\d\d(:\d\d)?$", re.I)


LOCK = threading.Lock()     # pdfium 不能多线程同时调用
DOCS = {}


def doc(pdf):
    if pdf not in DOCS:
        try:
            DOCS[pdf] = pdfium.PdfDocument(pdf)
        except pdfium.PdfiumError as e:
            sys.exit(f"打不开 {pdf}：{e}")
    return DOCS[pdf]


def tokens(w, h):
    return math.ceil(w / 28) * math.ceil(h / 28)


def page_count(pdf):
    return len(doc(pdf))


def render(pdf, page, dpi, gray=False):
    with LOCK:
        im = doc(pdf)[page - 1].render(scale=dpi / 72, grayscale=gray).to_pil()
        return im.convert("L" if gray else "RGB")


def words(pdf):
    """每页的 [(文字, x0, y0, x1, y1)]，坐标为页面比例，左上角为原点。"""
    pages, size = [], 100000
    box, dx, dy = raw.FS_RECTF(), ctypes.c_int(), ctypes.c_int()

    def ratio(page, x, y):     # 顺带处理页面旋转和裁剪
        raw.FPDF_PageToDevice(page, 0, 0, size, size, 0, x, y, dx, dy)
        return dx.value / size, dy.value / size

    for page in doc(pdf):
        text, found, last = page.get_textpage(), [], None
        for i in range(text.count_chars()):
            ch = chr(raw.FPDFText_GetUnicode(text, i))
            if ch.isspace() or ch < " " or ch in "\ufffe\uffff" or not raw.FPDFText_GetLooseCharBox(text, i, box):
                last = None
                continue
            b, cjk = (box.left, box.bottom, box.right, box.top), ch >= "\u2e80"
            # 离得远、或中英文切换，都算新词
            if last and cjk == last[1]:
                a = last[0]
                gap = max(b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3])
                near = gap < 0.2 * min(max(a[2] - a[0], a[3] - a[1]), max(b[2] - b[0], b[3] - b[1]))
            else:
                near = False
            if near:
                w = found[-1]
                found[-1] = [w[0] + ch, min(w[1], b[0]), min(w[2], b[1]), max(w[3], b[2]), max(w[4], b[3])]
            else:
                found.append([ch, *b])
            last = b, cjk
        out = []
        for t, x0, y0, x1, y1 in found:
            (ax, ay), (bx, by) = ratio(page, x0, y0), ratio(page, x1, y1)
            out.append((t, min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
        pages.append(out)
    return pages


def layout(page):
    """按位置把文字排成行，隔得远的用两个空格分开。"""
    rows = []
    for w in sorted(page, key=lambda w: (w[2] + w[4]) / 2):
        mid = (w[2] + w[4]) / 2
        if rows and mid - rows[-1][0] < 0.004:
            rows[-1][1].append(w)
        else:
            rows.append([mid, [w]])
    out = []
    for _, r in rows:
        r.sort(key=lambda w: w[1])
        out.append(r[0][0] + "".join(("  " if b[1] - a[3] > 0.01 else " ") + b[0] for a, b in zip(r, r[1:])))
    return "\n".join(out) + "\n"


def similarity(a, b):
    ca, cb = (collections.Counter(w[0] for w in p if len(w[0]) > 2) for p in (a, b))
    total = sum((ca | cb).values())
    return sum((ca & cb).values()) / total if total else 0.0


def match_pages(new, old, floor=0.35):
    """按文字相似度做保序对齐，中间插页或删页时后面不会错位。"""
    n, m = len(new), len(old)
    sim = [[similarity(a, b) for b in old] for a in new]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            take = sim[i][j] + best[i + 1][j + 1] if sim[i][j] >= floor else -1
            best[i][j] = max(take, best[i + 1][j], best[i][j + 1])
    pairs, i, j = {}, 0, 0
    while i < n and j < m:
        if sim[i][j] >= floor and best[i][j] == sim[i][j] + best[i + 1][j + 1]:
            pairs[i] = j
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def regions(diff, pad=26, join=5):
    """把差异像素聚成矩形，返回像素坐标。"""
    w, h = diff.size
    gw, gh = math.ceil(w / CELL), math.ceil(h / CELL)
    canvas = Image.new("L", (gw * CELL, gh * CELL))
    canvas.paste(diff)
    data = canvas.reduce(CELL).point(lambda v: 255 if v else 0).tobytes()
    # reduce 取平均会丢掉单个像素，再用 bbox 兜底
    todo = {(k % gw, k // gw) for k, v in enumerate(data) if v}
    boxes = []
    while todo:
        stack = [todo.pop()]
        x0, y0 = x1, y1 = stack[0]
        while stack:
            x, y = stack.pop()
            x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
            near = {(a, b) for a in range(x - join, x + join + 1) for b in range(y - join, y + join + 1)} & todo
            todo -= near
            stack.extend(near)
        boxes.append([x0 * CELL - pad, y0 * CELL - pad, (x1 + 1) * CELL + pad, (y1 + 1) * CELL + pad])
    if not boxes and diff.getbbox():
        a, b, c, d = diff.getbbox()
        boxes = [[a - pad, b - pad, c + pad, d + pad]]
    return [[max(0, a), max(0, b), min(w, c), min(h, d)] for a, b, c, d in boxes]


def compare(new_pdf, old_pdf, i, j, nw, ow):
    a, b = render(new_pdf, i + 1, DIFF_DPI, True), render(old_pdf, j + 1, DIFF_DPI, True)
    cn, co = (collections.Counter(w[0] for w in p) for p in (nw, ow))
    plus, minus = cn - co, co - cn
    if a.size != b.size:
        return {"kind": "full", "why": "页面尺寸变了", "added": sorted(plus), "removed": sorted(minus)}
    diff = ImageChops.difference(a, b).point(lambda v: 255 if v > 50 else 0)
    # 只抹掉标题栏一带（右下角）的日期文字，其余差异一律保留
    draw, w, h = ImageDraw.Draw(diff), *diff.size
    for page in (nw, ow):
        for t, x0, y0, x1, y1 in page:
            if x0 > 0.5 and y0 > 0.8 and DATE_WORD.match(t):
                draw.rectangle((x0 * w - 3, y0 * h - 3, x1 * w + 3, y1 * h + 3), fill=0)
    footer = {t for p in (nw, ow) for t, x0, y0, _, _ in p if x0 > 0.5 and y0 > 0.8 and DATE_WORD.match(t)}
    added, removed = (sorted(t for t in c if t not in footer) for c in (plus, minus))
    boxes = regions(diff)
    if not boxes and not added and not removed:
        return {"kind": "same", "added": [], "removed": []}
    area = sum((c - a) * (d - b) for a, b, c, d in boxes) / (w * h)
    if not boxes or area > 0.3 or len(boxes) > 6:
        return {"kind": "full", "why": f"改动 {len(boxes)} 处，约占 {area:.0%}", "added": added, "removed": removed}
    return {"kind": "crop", "boxes": [[a / w, b / h, c / w, d / h] for a, b, c, d in boxes], "added": added, "removed": removed}


def save(im, path):
    if max(im.size) > MAX_EDGE:
        im.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)
    while tokens(*im.size) > MAX_TOKENS:
        im = im.resize((int(im.width * 0.97), int(im.height * 0.97)), Image.LANCZOS)
    im.save(path, "WEBP", lossless=True)
    return {"file": Path(path).as_posix(), "size": list(im.size), "tokens": tokens(*im.size), "bytes": os.path.getsize(path)}


def cut(im, box):
    w, h = im.size
    return im.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))


def widen(boxes, least=0.32, grow=0.05):
    """局部图至少占页宽高的 least，保证看得到相邻引脚；重叠的合并。"""
    def span(a, b):
        need = min(1.0, max(b - a + 2 * grow, least))
        a = min(max(0.0, (a + b - need) / 2), 1 - need)
        return a, a + need

    todo, done = [], []
    for x0, y0, x1, y1 in boxes:
        (a, c), (b, d) = span(x0, x1), span(y0, y1)
        todo.append([a, b, c, d])
    while todo:
        q = todo.pop()
        hit = next((r for r in todo + done if q[0] < r[2] and r[0] < q[2] and q[1] < r[3] and r[1] < q[3]), None)
        if hit is None:
            done.append(q)
            continue
        (todo if hit in todo else done).remove(hit)
        todo.append([min(q[0], hit[0]), min(q[1], hit[1]), max(q[2], hit[2]), max(q[3], hit[3])])
    return sorted(done, key=lambda b: (b[1], b[0]))


def cmd_prep(a):
    out = Path(a.out).resolve()
    (out / "img").mkdir(parents=True, exist_ok=True)
    (out / "text").mkdir(exist_ok=True)
    total, nw = page_count(a.new), words(a.new)
    for i, p in enumerate(nw):
        write(out / "text" / f"p{i + 1:02d}.txt", layout(p))
    ow = words(a.old) if a.old else []
    pairs = match_pages(nw, ow) if a.old else {}

    def one(i):
        j = pairs.get(i)
        r = {"kind": "full", "why": "新增页" if a.old else "首次评审", "added": [], "removed": []} if j is None else \
            compare(a.new, a.old, i, j, nw[i], ow[j])
        r.update(page=i + 1, old_page=None if j is None else j + 1, images=[], scan=len(nw[i]) < 5)
        if r["kind"] == "same" and a.all:
            r["kind"], r["why"] = "full", "与旧版相同，按要求全看"
        if r["kind"] == "full":
            r["images"].append(save(render(a.new, i + 1, a.dpi), out / "img" / f"p{i + 1:02d}.webp"))
        elif r["kind"] == "crop":
            hi = render(a.new, i + 1, 220)
            r["boxes"] = widen(r["boxes"])
            for k, box in enumerate(r["boxes"], 1):
                r["images"].append(save(cut(hi, box), out / "img" / f"p{i + 1:02d}-c{k}.webp"))
            if sum(x["tokens"] for x in r["images"]) >= tokens(*[int(v * a.dpi / 220) for v in hi.size]):
                for x in r["images"]:
                    os.unlink(x["file"])
                r["kind"], r["why"] = "full", "局部图合计不比整页省"
                r["images"] = [save(render(a.new, i + 1, a.dpi), out / "img" / f"p{i + 1:02d}.webp")]
        return r

    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as ex:
        rows = list(ex.map(one, range(total)))

    # 分批：每批不超过 8 页、约 2.5 万图片 token
    batches, cur, used = [], [], 0
    for r in rows:
        t = sum(x["tokens"] for x in r["images"])
        if not r["images"]:
            continue
        if cur and (len(cur) >= 8 or used + t > 25000):
            batches.append(cur)
            cur, used = [], 0
        cur.append(r["page"])
        used += t
    if cur:
        batches.append(cur)

    gone = sorted(set(range(len(ow))) - set(pairs.values()))
    where = collections.defaultdict(list)
    for i, p in enumerate(nw):
        for t in {w[0] for w in p if re.match(r"^[A-Za-z+][\w+\-/#.\[\]]{2,}$", w[0]) and re.search("[A-Z]", w[0])}:
            where[t].append(i + 1)
    write(out / "names.tsv", "".join(f"{k}\t{','.join(map(str, v))}\n" for k, v in sorted(where.items())))
    imgs = [x for r in rows for x in r["images"]]
    m = {"new": Path(a.new).resolve().as_posix(), "old": Path(a.old).resolve().as_posix() if a.old else None, "pages": rows, "batches": batches,
         "old_pages_removed": [j + 1 for j in gone],
         "total": {"images": len(imgs), "tokens": sum(x["tokens"] for x in imgs), "bytes": sum(x["bytes"] for x in imgs)}}
    write(out / "manifest.json", json.dumps(m, ensure_ascii=False, indent=1))

    short = lambda v: "、".join(v[:12]) + (f" 等 {len(v)} 个" if len(v) > 12 else "") if v else "无"
    lines = [f"# {Path(a.new).name}" + (f" 对比 {Path(a.old).name}" if a.old else "（无旧版）"), "",
             f"- 共 {total} 页；要看 {len(imgs)} 张图，约 {m['total']['tokens']:,} token，请求体积约 {m['total']['bytes'] * 4 / 3 / 1e6:.1f} MB"]
    for kind, name in (("same", "未变（仅日期不同或完全相同）"), ("crop", "小改，看局部"), ("full", "看整页")):
        ps = [str(r["page"]) for r in rows if r["kind"] == kind]
        lines.append(f"- {name}：{len(ps)} 页" + (f"（{', '.join(ps)}）" if ps else ""))
    if gone:
        lines.append(f"- 旧版有、新版没对上的页：{', '.join(str(j + 1) for j in gone)}")
    scans = [str(r["page"]) for r in rows if r["scan"]]
    if scans:
        lines.append(f"- 几乎没有文字层，只能靠看图：{', '.join(scans)}")
    lines += ["- 建议分批：" + "；".join(f"第 {k} 批 " + ",".join(map(str, b)) for k, b in enumerate(batches, 1)), ""]
    for r in rows:
        if r["kind"] != "same":
            old = f"旧 p{r['old_page']}" if r["old_page"] else "无对应旧页"
            lines.append(f"- p{r['page']}（{old}，{r.get('why') or '局部 ' + str(len(r['images'])) + ' 处'}）"
                         + (f" 新增文字：{short(r['added'])}；删除：{short(r['removed'])}" if a.old and r["old_page"] else ""))
    # 只用文字就能查出来的线索
    clues = []
    for r in rows:
        for n in r["removed"]:
            if n in where and r["page"] not in where[n] and re.search(r"[\d_+#]", n) and not re.fullmatch(r"[A-Z]{1,3}\d+[A-Z]?", n):
                clues.append(f"- p{r['page']} 删掉了 {n}，但 p{','.join(map(str, where[n]))} 还有")
    # 只有大小写不同的多半是普通单词；电压名最值得看，排前面
    groups = [g for g in lookalikes(n for n in where if "." not in n[-4:-3]) if len({n.upper() for n in g}) > 1]
    groups.sort(key=lambda g: not canonical(g[0])[0])
    alike = ["- " + " ↔ ".join(f"{n}（p{','.join(map(str, where[n]))}）" for n in g) for g in groups]
    if clues:
        lines += ["", f"## 本页删了、别的页还在用的名字（{len(clues)}）", *clues]
    if alike:
        lines += ["", f"## 写法相近的名字（{len(alike)} 组，可能本该是同一个网络）", *alike]
    write(out / "summary.md", "\n".join(lines) + "\n")

    root = Path(__file__).resolve().parent
    guide = read(root.parent / "references" / "page-review.md")
    net = out / "net" / "model.json"
    has_net = net.is_file() and json.loads(read(net))["complete"]
    for k, b in enumerate(batches, 1):
        t = [f"# 第 {k} 批：{Path(a.new).name}", "", guide.strip(), "", "## 命令", "",
             f"- 搜手册：`{PY} \"{(root / 'schematic_prep.py').as_posix()}\" find 手册.pdf \"关键词\"`",
             f"- 放大：`{PY} \"{(root / 'schematic_prep.py').as_posix()}\" crop \"{m['new']}\" 页码 X0 Y0 X1 Y1 -o \"{out.as_posix()}/img/x.webp\"`"]
        if has_net:
            t.append(f"- 查连线：`{PY} \"{(root / 'sch_net.py').as_posix()}\" net \"{net.parent.as_posix()}\" 网络名`，查元件把 `net` 换成 `part`。它的页码是工程里的顺序，可能与 PDF 不同")
        t += ["", f"结论写到 `{out.as_posix()}/findings-{k}.md`", "", "## 这批的页", ""]
        for r in (rows[n - 1] for n in b):
            t.append(f"- **p{r['page']}**（{r.get('why') or '只改了局部'}{'，旧版 p' + str(r['old_page']) if r['old_page'] else ''}）文字 `{out.as_posix()}/text/p{r['page']:02d}.txt`")
            t += [f"  - 图 `{x['file']}`" for x in r["images"]]
            if r["old_page"]:
                t.append(f"  - 新增文字：{' '.join(r['added'][:60]) or '无'}；删除：{' '.join(r['removed'][:60]) or '无'}")
        write(out / f"batch-{k}.md", "\n".join(t) + "\n")

    # 屏幕上只留决定下一步需要的内容
    head = lines[2:next(i for i, x in enumerate(lines) if x.startswith("- 建议分批"))]
    print("\n".join(head))
    for k, b in enumerate(batches, 1):
        print(f"- 第 {k} 批 p{','.join(map(str, b))} → {out.as_posix()}/batch-{k}.md")
    for title, v in (("删了但别处还在用的名字", clues), ("写法相近的名字", alike)):
        if v:
            print(f"\n{title}：{len(v)}" + ("（前 10 条，其余见 summary.md）" if len(v) > 10 else ""))
            print("\n".join(x if len(x) < 160 else x[:160] + "…" for x in v[:10]))


def cmd_one(a, box=None):
    if not 1 <= a.page <= page_count(a.new):
        sys.exit("页码超出范围")
    if box and not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
        sys.exit("坐标要用 0~1 的比例，且 X0<X1、Y0<Y1")
    im = render(a.new, a.page, a.dpi)
    print(json.dumps(save(cut(im, box) if box else im, Path(a.out)), ensure_ascii=False))


def cmd_find(a):
    try:
        x = re.compile(a.pattern, re.I)
    except re.error as e:
        sys.exit(f"正则有误：{e}")
    pages = words(a.new)
    if not any(pages):
        sys.exit("这份 PDF 没有文字层，搜不了")
    hits = [f"p{i}: {line[:200]}" for i, p in enumerate(pages, 1) for line in layout(p).splitlines() if x.search(line)]
    print("\n".join(hits[:a.max]) or "没有匹配")
    if len(hits) > a.max:
        print(f"… 还有 {len(hits) - a.max} 行，加 --max {len(hits)} 看全部")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    q = s.add_parser("prep")
    q.add_argument("new")
    q.add_argument("--old")
    q.add_argument("-o", "--out", required=True)
    q.add_argument("--dpi", type=int, default=170)
    q.add_argument("--all", action="store_true", help="没变的页也出图（从头全面复查）")
    for name, dpi in (("crop", 300), ("page", 170)):
        q = s.add_parser(name)
        q.add_argument("new")
        q.add_argument("page", type=int)
        if name == "crop":
            q.add_argument("box", type=float, nargs=4)
        q.add_argument("-o", "--out", required=True)
        q.add_argument("--dpi", type=int, default=dpi)
    q = s.add_parser("find")
    q.add_argument("new")
    q.add_argument("pattern")
    q.add_argument("--max", type=int, default=30)
    a = p.parse_args()
    for f in (a.new, getattr(a, "old", None)):
        if f and not os.path.isfile(f):
            sys.exit(f"找不到文件：{f}")
    if a.cmd == "prep":
        cmd_prep(a)
    elif a.cmd == "find":
        cmd_find(a)
    else:
        cmd_one(a, getattr(a, "box", None))


if __name__ == "__main__":
    main()

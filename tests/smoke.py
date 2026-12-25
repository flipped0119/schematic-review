"""端到端冒烟测试：自造两版 PDF 做比对；下载公开的 OrCAD 工程，和它自带的官方网表核对。"""
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "schematic-review" / "scripts"
SAMPLE = "https://raw.githubusercontent.com/Telecominfraproject/OpenCellular/0d5d7b005327e4378bd5c7fd44d7b8dc5ab796f6/electronics/sync/schematics/"


def run(script, *args, code=0):
    p = subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, encoding="utf-8")
    assert p.returncode == code, f"{script} {args[0]} 退出码 {p.returncode}，应为 {code}\n{p.stdout}\n{p.stderr}"
    return p.stdout


def pdf(path, pages):
    """每页是 [(文字, x, y)]，外加一个固定方框。"""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Count {len(pages)} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, words in enumerate(pages):
        body = "1 w 40 40 760 510 re S " + " ".join(f"BT /F1 12 Tf {x} {y} Td ({t}) Tj ET" for t, x, y in words)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>")
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
    out, at = b"%PDF-1.4\n", []
    for n, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{n} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{a:010d} 00000 n \n".encode() for a in at)
    path.write_bytes(out + f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())


def test_pdf(tmp):
    base = [(f"SIG{i}_{k}", 80 + 110 * (i % 6), 100 + 60 * (i // 6)) for k in (1,) for i in range(24)]
    other = [(f"DDR_A{i}", 80 + 110 * (i % 6), 100 + 60 * (i // 6)) for i in range(24)]
    pdf(tmp / "旧版.pdf", [base + [("P1V8", 100, 500)], other + [("P1V8", 100, 500)]])
    pdf(tmp / "新版.pdf", [base + [("VCC_1V8", 100, 500)], other + [("P1V8", 100, 500)]])
    out = tmp / "out"
    text = run("schematic_prep.py", "prep", tmp / "新版.pdf", "--old", tmp / "旧版.pdf", "-o", out)
    m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert [p["kind"] for p in m["pages"]] == ["crop", "same"], m["pages"]
    assert m["pages"][0]["added"] == ["VCC_1V8"] and m["pages"][0]["removed"] == ["P1V8"]
    assert "P1V8（p2） ↔ VCC_1V8（p1）" in text, text
    brief = (out / "batch-1.md").read_text(encoding="utf-8")
    assert all(Path(f).is_file() for f in re.findall(r"图 `([^`]+)`", brief)) and "findings-1.md" in brief
    assert "p2: " in run("schematic_prep.py", "find", tmp / "新版.pdf", "DDR_A7")
    run("schematic_prep.py", "crop", tmp / "新版.pdf", 1, 0, 0, 0.5, 0.5, "-o", tmp / "x.webp")


def fetch(url, path):
    for k in range(4):
        try:
            path.write_bytes(urllib.request.urlopen(url, timeout=60).read())
            return
        except OSError:
            if k == 3:
                raise
            time.sleep(3)


def test_dsn(tmp):
    dsn, dat = tmp / "图 纸.DSN", tmp / "pstxnet.dat"
    fetch(SAMPLE + "dsn/FB_CONNECT1_SYNC_LIFE-3_V1P1.DSN", dsn)
    fetch(SAMPLE + "Netlist/pstxnet.dat", dat)
    run("sch_net.py", "load", dsn, "-o", tmp / "net")
    nets, name, expect = {}, None, False
    for line in dat.read_text(errors="replace").splitlines():
        if line == "NET_NAME":
            expect = True
        elif expect:
            name, expect = line.strip(), False
            nets[name] = set()
        elif line.startswith("NODE_NAME"):
            nets[name].add(tuple(line.split()[1:3]))
    model = json.loads((tmp / "net" / "model.json").read_text(encoding="utf-8"))
    mine = {frozenset((r, p) for r, ps in v.items() for p in ps) for v in model["nets"].values()}
    assert len(nets) == 175 and mine == {frozenset(v) for v in nets.values()}, "连线与官方网表不一致"
    assert "GND" in run("sch_net.py", "net", tmp / "net", "GND")

    # 把位号改回 R?，必须被拦下
    def blank(m):
        ref = m[2]
        if m[1][0] != len(ref):
            return m[0]
        head = re.match(rb"[A-Z]+", ref)[0]
        return m[1] + head + b"?" * (len(ref) - len(head)) + b"\0"
    bad = tmp / "未编号.DSN"
    bad.write_bytes(re.sub(rb"([\x02-\x06]\x00)((?:R|C|L|U|D|J|Q|TP|FB|Y)\d{1,4})\x00", blank, dsn.read_bytes()))
    assert "Annotate" in run("sch_net.py", "load", bad, "-o", tmp / "bad", code=3)
    run("sch_net.py", "net", tmp / "bad", "GND", code=3)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="原理图 ") as d:
        for t in (test_pdf, test_dsn):
            t(Path(d))
            print("通过", t.__name__)

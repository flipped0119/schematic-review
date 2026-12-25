"""两个脚本共用：UTF-8 读写，以及找出「可能是同一个网络、名字写法不同」的网络名。只是线索，不是结论。"""
import collections
import os
import re
import sys
from pathlib import Path

PY = "python" if os.name == "nt" else "python3"
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")     # Windows 默认不是 UTF-8


def read(path):
    return Path(path).read_text(encoding="utf-8")


def write(path, text):
    Path(path).write_text(text, encoding="utf-8", newline="\n")


GROUND = {"VSS": "GND", "DGND": "GND"}


def canonical(name):
    """返回 (电压, 其余词)；写法不同但含义相同的名字得到同一个键。"""
    s = name.upper().strip("/")
    volts = []

    def take(m):
        volts.append(f"{int(m[1])}.{(m[2] or '0').rstrip('0') or '0'}")
        return "_"
    s = re.sub(r"(?<![0-9.])(\d{1,2})[V.](\d{1,2})V?(?![0-9])", take, s) if re.search(r"\dV|V\d", s) else s
    s = re.sub(r"(?<![0-9.])(\d{1,2})()V(?![A-Z0-9])", take, s)
    words = []
    for w in re.findall(r"[A-Z0-9]+", s):
        if volts:
            w = re.sub(r"^(VCC|VDD|PWR|P|V)(?=$|[A-Z])", "", w) if w in ("VCC", "VDD", "PWR", "P", "V") or w.startswith(("VCC", "VDD")) else w
        w = GROUND.get(w, w)
        if w:
            words.append(w)
    return tuple(volts), tuple(words)


def lookalikes(names):
    """names: 可迭代的网络名。返回 [[名字, ...], ...]。"""
    groups = collections.defaultdict(set)
    for n in names:
        volts, rest = canonical(n)
        if volts or len("".join(rest)) >= 4:
            # 差分对的 +/- 结尾有含义，不能当成写法不同
            tail = re.search(r"[+\-]$", n)
            # 两个数字之间的分隔有含义：GPIO1_2 不是 GPIO12
            key = re.sub(r"(?<!\d)_|_(?!\d)", "", "_".join(rest))
            groups[(volts, key, tail.group() if tail else "")].add(n)
    return sorted((sorted(g) for g in groups.values() if len(g) > 1), key=lambda g: g[0])

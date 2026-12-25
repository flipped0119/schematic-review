# 用 OrCAD 工程查连线

`$N` = `scripts/sch_net.py`。需要 Node.js 22.15 以上。只读 OrCAD Capture 的 `.DSN`，离线运行，不改原文件。

```bash
python3 $N load 图.DSN -o $O/net        # 先跑这个
python3 $N net  $O/net P1V8 GND         # 网络连了哪些脚
python3 $N part $O/net U12 --max 60     # 元件每个脚接到哪
python3 $N find $O/net '1V8|SYS1'       # 按名字、型号找
python3 $N erc  $O/net 规则名           # 某条电气规则的明细
python3 $N diff $O/net $O/net-old       # 旧版先 load 到 net-old
```

- 每次最多打印 30 行，要更多加 `--max`。不要直接读 `model.json`，它很大。
- **退出码 3 = 数据残缺**：有元件没进网表，多半是位号还是 `R?`。停下来告诉用户，不要拿它下连线结论：
  > 请先另存一份工程，在 Capture 里用 Tools → Annotate 编好位号并保存，再上传 `.DSN`。
- 电气规则的警告只是线索。`net.unnamed` 多数正常；`pin.output_contention` 常是引脚类型画错。逐条确认后再写进结论。
- 「写法相近」也是线索：`VCC_1V8` 和 `P1V8` 可能是同一路，也可能故意分开。
- `diff` 按位号比对。两版之间重新编过号时会提示不可靠，改用 PDF 比对。
- 打不开 `.DSN` 时，请用户在 Capture 用 Tools → Create Netlist 导出网表，直接在文本里搜。
- 手册、封装、布线问题网表查不出来。

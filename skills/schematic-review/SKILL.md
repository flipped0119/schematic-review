---
name: schematic-review
description: 评审原理图（电路图 PDF、OrCAD .DSN）：查连线、比对两版、分批看图。用户上传原理图并要求评审、检查、对比改动，或问某个网络、元件怎么接时使用。不用于 PCB 布局和普通 PDF。
---

# 原理图评审

图片会留在会话里，每轮都重发，看多了会撑爆。所以：**能用网表和文字查的先查；图片只给子任务看；主会话只收结论。**

`$S` = 本技能目录，`$O` = 本次任务的临时目录（如 `~/scratch/<任务>/`）。Windows 上把 `python3` 换成 `python`，路径用正斜杠。

1. **要数据。** 有 OrCAD 的 `.DSN` 最好，和 PDF 一起要；没有就只用 PDF，不要等。
2. **查连线**（有 `.DSN` 时）：`python3 $S/scripts/sch_net.py load 图.DSN -o $O/net`。退出码 3 表示数据残缺，按提示告诉用户，不能用它下结论。其他查询见 `references/netlist.md`。
3. **比对出图**：`python3 $S/scripts/schematic_prep.py prep 新版.pdf --old 上次评审的那版.pdf -o $O`。首次评审去掉 `--old`；要求从头全查加 `--all`。
4. **写 `$O/known.md`**：已确认的约定、上次的结论、相关手册路径。没有就跳过。
5. **看图。** 每批开一个子任务，同时最多 3 个，说明只需一句：「读 `$O/batch-N.md` 并照做」。主会话不要打开图片；只有复核严重问题时，可以用 `crop` 放大一两处。没有子任务功能时，一次只做一批，写完 `findings-N.md` 再做下一批；图片多了就请用户新开会话接着做。
6. **汇总。** 合并子任务的回复，严重问题逐条复核，然后给出：
   - 必须改、建议改、待确认
   - 上次的问题：已改、未改、改错
   - 覆盖范围：哪些页看了整页，哪些只看了局部，哪些没变、沿用上次结论。没看的不能写「无问题」

用户纠正过的判断记进 `known.md`，下一版不再提。

**需要时才读：**

| 什么时候 | 读 |
|---|---|
| 查网络、元件、两版连线差异 | `references/netlist.md` |
| 首次评审，或要求全面检查 | `references/checklist.md` |
| 报错、请求过大、比对结果反常 | `references/troubleshooting.md` |

`summary.md`、`names.tsv`、`text/` 用 grep 查，不要整份读。

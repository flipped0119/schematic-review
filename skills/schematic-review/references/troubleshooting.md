# 出问题时

- **会话里图片已经很多，或报「请求过大」「request body exceeds」**：重发没有用。把已有结论写进 `$O/findings.md`，请用户新开会话，从这个文件接着做。
- **没有文字层（扫描件）**：文字比对和名字检查都无效，只能看图。
- **每页都显示改动很大**：多半是两版导出方式不同。去掉 `--old`，按首次评审处理。
- **旧版页没对上**：可能删了或大改了，用 `page` 命令出旧版那页单独看。
- **子任务没写结论文件**：只重跑那一批，不要在主会话里补看图。
- **缺依赖**：`python3 -m pip install pillow pypdfium2`（Windows 用 `python`），或装 `uv` 后重跑。
- **Windows 上 `python` 打开了应用商店**：没装 Python。从 python.org 安装，勾选 Add to PATH，重开终端。

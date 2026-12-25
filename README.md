# schematic-review：原理图评审技能

给 Codex、Claude Code 等 AI agent 用的技能，用来评审硬件原理图。支持 Windows、macOS、Linux。

- **比对两版 PDF**：只挑出改过的页和局部，不用整本重看。
- **查真实连线**：读 OrCAD Capture 的 `.DSN`，查网络、元件、两版差异和电气规则警告。
- **找命名问题**：例如 `VCC_1V8` 和 `P1V8` 可能本该是同一路电源。
- **省上下文**：图片分批交给子任务看，主会话只收文字结论。

## 安装：复制这段话发给你的 agent

```text
请帮我安装 schematic-review 技能，仓库：https://github.com/flipped0119/schematic-review

1. 把仓库下载到临时目录，再把其中的 skills/schematic-review 整个文件夹复制到你的用户技能目录：
   - Codex：~/.agents/skills/schematic-review
   - Claude Code：~/.claude/skills/schematic-review
   - 其他 agent：用你自己的技能目录；没有就放到 ~/.agents/skills/schematic-review
   Windows 上 ~ 是 %USERPROFILE%。没有 git 就下载 https://github.com/flipped0119/schematic-review/archive/refs/heads/main.zip 解压。
   复制后 SKILL.md 应该直接在 schematic-review 文件夹里。如果已经有旧版，先问我再替换。装好后删掉你下载的临时文件。
2. 检查 Python 3.10 以上和 Node.js 22.15 以上（Node.js 只在读 OrCAD .DSN 时需要）。缺了就告诉我怎么装，不要自行安装。
3. 安装 Python 包 pillow 和 pypdfium2：Windows 用 python -m pip install，其他系统用 python3 -m pip install。
   如果报 externally-managed-environment：本机有 uv 就跳过这步，脚本首次运行会联网自动下载；没有 uv 就停下来问我，不要用 --break-system-packages 强装。
4. 进入安装好的 schematic-review 文件夹验证（Windows 把 python3 换成 python），三条都要正常：
   python3 scripts/schematic_prep.py --help
   python3 scripts/sch_net.py --help
   node scripts/vendor/universal-netlist.mjs --version（显示 v0.0.0-dev 是正常的；没装 Node.js 就跳过）
5. 告诉我装在哪里和验证结果，并提醒我：新开一个会话再用；如果还是找不到这个技能，就重启程序。
```

## 使用：复制后改文件名

```text
用 schematic-review 技能评审原理图。
新版：新版.pdf
上一版：旧版.pdf（没有就删掉这行）
OrCAD 工程：图.DSN（没有就删掉这行）
按「必须改、建议改、待确认」列出问题，每条写清页码、位置和依据，最后说明哪些页看过、哪些没看。
```

你的 agent 不支持技能时，在前面加一句：「先读 `<安装位置>/schematic-review/SKILL.md`，按里面的流程做。」

## 用之前要知道

- **`.DSN` 要先编好位号。** 另存一份工程，在 Capture 里用 Tools → Annotate 编号并保存。位号还是 `R?` 时连线读不全，脚本会停下提醒。
- **图纸会不会外传**：脚本只在本机处理文件；但 agent 看图和读文字时，内容会发给你所用的模型服务。保密图纸请先确认能不能这样用。
- **结论要人工复核。** 它帮你找线索，不能代替硬件工程师签字。
- `.DSN` 解析已用公开工程和官方网表核对过，但没有覆盖所有 OrCAD 版本。

## 手动运行脚本

Windows 把 `python3` 换成 `python`：

```sh
cd skills/schematic-review
python3 scripts/schematic_prep.py prep 新版.pdf --old 旧版.pdf -o out
python3 scripts/sch_net.py load 图.DSN -o out/net
python3 scripts/sch_net.py net out/net GND
```

## 测试

`python3 tests/smoke.py`。每次提交会在 Windows、macOS、Linux 上自动运行。

## 许可

本仓库代码用 [MIT](LICENSE)。`skills/schematic-review/scripts/vendor/universal-netlist.mjs` 由 [universal-netlist](https://github.com/IntelligentElectron/universal-netlist) 2.0.2 打包而成，用 Apache-2.0，相关许可证在同目录。

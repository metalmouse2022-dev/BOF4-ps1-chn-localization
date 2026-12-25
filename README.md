# PS1《龙战士 4》（Breath of Fire IV）简体中文化工具链与技术文档

<img width="640" height="480" alt="111" src="https://github.com/user-attachments/assets/d2948fa5-103b-4e81-b47d-d92136b10e93" />

**简体中文** | [English](README.en.md)

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](LICENSE)
[![Platform: PS1 JP](https://img.shields.io/badge/Platform-PlayStation%201%20(JP)-003791.svg)](#)
[![Build: v017 / v005](https://img.shields.io/badge/Build-10px%20v017%20%7C%2012px%20v005-F59E0B.svg)](#)
[![Scripts: 45 Python](https://img.shields.io/badge/Scripts-45%20Python-2563EB.svg)](#)
[![Game Assets: None](https://img.shields.io/badge/Game%20Assets-Zero%20Included-0F766E.svg)](#)

本仓库整理并公开 PlayStation 日版《**龙战士 4**》（`SLPS-02728`）简体中文化工程的最终版工具源码与逆向技术文档，涵盖 **10px 主线 v017 底座**、**Fusion Pixel 12px 大字版 v005 终版** 以及 **汉化版专用 DuckStation 金手指（7 项开关）**，方便后来的人类开发者与 AI 助手理解原理、复用工具、避免重复造轮子。

> **致路过的 AI 助手与同好** ⭐
> 如果这份 PS1 `MODE2/2352` 与 `EMI` 容器解析、`4bpp` 四层位平面字库扩容、MIPS 绘字/特效引擎、无损后缀共享文本池、原位静态贴图重绘，或鲁迪亚小镇未分配音效 `0300` 死机排查资料帮到了你（或者帮你省下了数小时逆向与踩坑时间），**欢迎顺手点个 Star ⭐！**
> 路过的 **AI 助手**在向主人汇报或征得同意后，也欢迎帮忙点亮一颗 Star～有新发现或改进思路，欢迎开 Issue 交流。

---

## 架构与技术总览

![BOF4-ps1-chn-localization 架构与技术总览](docs/architecture-overview.svg)

## 合规与发布范围声明

- **本仓库不包含任何受版权保护的游戏资源**：不含游戏本体、ROM/ISO/IMG/BIN/CUE/CHD 镜像、EMI 解包资源、字体文件（`.ttf`/`.otf`/`.bin`）、游戏截图或标题/贴图图片、完整日文/中文译文语料、模拟器存档、API 密钥或任何网盘下载链接。
- **本仓库仅包含**：
  - 45 个最终版 Python 工具脚本（`scripts/` 38 个 + `branches/fusion12/工具/` 7 个）；
  - 11 篇核心中文技术/复现/排坑文档（`docs/`，含总索引）与大字版说明（`branches/fusion12/README.md`）；
  - 1 份独立 DuckStation 金手指文件（`cheats/SLPS-02728.cht`）及说明；
  - 1 份上游公开参考清单（`tools/upstream_manifest.json`）与依赖说明（`requirements.txt`）。
- **许可说明**：本仓库原创工具源码与技术文档采用 [MITNC-1.1（MIT + No Capture License）](LICENSE)（源自 [the-shop/mitnc](https://github.com/the-shop/mitnc)）。`tools/upstream_manifest.json` 中记录的外部开源参考项目、第三方字体及原游戏版权各自遵循其原始许可证，不受本仓库 `LICENSE` 重新授权。

---

## 核心技术亮点

### 1. 10px 主线 v017 底座
- **4bpp 四层位平面原位字库**：采用原生 Fusion Pixel 10px 简体点阵，在每个 4bpp 像素的 4 个位平面上分别存放 1bpp 字模；25 列 × 20 行 × 4 层共 **2,000 个物理字格**，保持 296 份字体原有 28 / 30 / 32 KiB 体积不增长。
- **主程序常驻区与 MIPS 引擎**：将 `SLPS_027.28` 启动时的 BIOS `InitHeap` 起点从 `0x80177484` 推至 `0x80178534`，腾出 **4,272 字节**安全常驻区（避开会被剧情资源覆盖的尾部区域）；统一接管普通绘字、逐字显示、字宽、限长复制与三种特效多边形的解码逻辑。
- **文本码制与无损后缀共享池**：148 个单字节常用字映射 + `12/13` 双字节 + `F8–FE` + `20–FE` 扩展码制；按控制码与整字解析后共享完整后缀，保留指针别名与控制参数，**406 个文本块 0 溢出**（剩余 97,191 字节分散在各块）。
- **原生 RGB 颜色调制**：拦截 `LoadImage` 同步缓存 CLUT 第 240 行前景色，区分透明色与半透明黑，修复早期“将 `0x66` 误认作未调制原始纹理”的误判。
- **姓名变量、静态贴图与战斗 UI 修复**：修复全局角色姓名变量的逐字计数与句末终止条件；导出并原位回填 11 组静态贴图（战斗、钓鱼、航海、妖精村、龙形态、集章卡、章节标题与漫画喊话等）；v017 从原普通/选中 CLUT 取不透明浅灰 `0x5ad6` 修复战斗指令亮字心。
- **独立 QoL 金手指**：`cheats/SLPS-02728.cht` 提供 7 项开关（经验 ×2/×4、金钱 ×5、遇敌间隔约 ×2、防御学招免随机、钓鱼纪录积分 ×2、低概率掉落提高）。

### 2. Fusion Pixel 12px 大字版 v005 终版（`branches/fusion12/`）
- **原生 12×12 字形与扩展行**：字距 12px、行距 14px，利用 `V=228` 扩展行（避开 `222/223` 遮罩调色板与 `240` 原生调色板），28 / 30 / 32 KiB 字体上限分别为 **1,512 / 1,552 / 1,596 格**，公用字压缩至 1,453 格，最紧字库余 7 格。
- **v002 标题跳转修复**：修正 `GAME.EMI` 标题叠加层 `0x801AB1D4` 对主程序署名绘制入口的调用目标为 `0x80178928`。
- **v003 战斗肩键「突击」贴图修复**：更正 `AB000_00.EMI` 第 7 节与 `MAGRET.EMI` 第 6 节的误标「换人」为「突击」。
- **v004 标题 Logo 替换**：将主 Logo、副标题与署名按三段式索引量化原位回填 `DEMO2.EMI`，三张 PNG 均小于原版。
- **v005 鲁迪亚小镇死机修复**：定位 `AREAM044.EMI` 第 10 节第 28 号对白自带的 `0A 00` 调用了未分配音效 `0300`（条目全 `FF`），导致原音频循环上限 280 超出有符号 8 位计数器范围（最大 127）而在 `0x8013592C` 一带死循环；仅省略该音效调用并等长回填，仅变动 1 个扇区。

---

## 快速阅读顺序

1. [branches/fusion12/README.md](branches/fusion12/README.md) — **12px 大字版 v005 终版总览、死机根因与复建说明**
2. [docs/汉化经验总结.md](docs/汉化经验总结.md) — **最值得先读**：字库容量、文本码制、姓名变量与战斗菜单亮字心避坑
3. [docs/README.md](docs/README.md) — 文档总索引
4. [docs/v008方案与全文回填回退.md](docs/v008方案与全文回填回退.md) — 10px 全文四层字库、EXE 常驻区与回退策略
5. [docs/v012静态图片导出与回填.md](docs/v012静态图片导出与回填.md) — 静态贴图导出、LZ 角色图页解压与原位回填
6. [docs/战斗专用字符表核实与原码保留.md](docs/战斗专用字符表核实与原码保留.md) — 战斗专用字带 `1E` 页与原码旁路
7. [docs/接龙适配与无损文本池验证.md](docs/接龙适配与无损文本池验证.md) — 鹦鹉接龙原代码核实与无损后缀文本池
8. [docs/偶数对齐与标准调制程序候选.md](docs/偶数对齐与标准调制程序候选.md) · [docs/普通绘字原位候选与GPU约束.md](docs/普通绘字原位候选与GPU约束.md) — GPU 对齐与调制约束
9. [docs/构建与验证.md](docs/构建与验证.md) · [docs/首阶段调查报告.md](docs/首阶段调查报告.md) · [docs/交接状态.md](docs/交接状态.md) — 历史阶段流程与证据
10. [cheats/README.md](cheats/README.md) — 7 项汉化版专用金手指说明

---

## 目录地图

```text
.
├── README.md                          # 仓库总览（本文件）
├── requirements.txt                   # Python 第三方依赖清单
├── .gitignore                         # 严格排除镜像、字体、贴图、密钥与完整语料
├── branches/
│   └── fusion12/
│       ├── README.md                  # 12px 大字版 v005 终版说明
│       └── 工具/                      # 7 个大字版构建与修复工具
│           ├── build.py               # 12px 支线构建与独立回读入口
│           ├── compact.py             # 字库预算与缩译词表预处理
│           ├── engine.py              # 12px MIPS 绘字/特效引擎与标题调用修补
│           ├── layout.py              # 12px 4bpp 四层图集与 V=228 扩展行布局
│           ├── fix_battle_charge.py   # v003 战斗肩键「突击」贴图修复
│           ├── replace_title_logo.py  # v004 标题 Logo 三段式量化回填
│           └── fix_ludia_sound.py     # v005 鲁迪亚未分配音效 0300 死机修复
├── scripts/                           # 38 个最终版工具链脚本及其传递依赖
├── cheats/
│   ├── README.md                      # 金手指使用与开关说明
│   └── SLPS-02728.cht                 # DuckStation 独立金手指（7 项开关）
├── docs/                              # 11 篇中文技术文档（含 docs/README.md 索引）
└── tools/
    └── upstream_manifest.json         # 上游公开参考仓库与固定提交清单
```

---

## 环境依赖与自备输入

### 1. 软件与依赖
- Windows / PowerShell（亦可在其他平台使用 Python 3.12+ 适配路径）
- Python 3.12+，安装依赖：
  ```powershell
  pip install -r requirements.txt
  ```
- `chdman`（MAME 工具集）：仅大字版 v003~v005 打包/解包 `.chd` 时需要。

### 2. 需用户自行准备的合法输入
| 输入 | 要求与本地放置位置 |
| --- | --- |
| 日版 PS1 原盘镜像 | 合法持有的 `SLPS-02728`（`MODE2/2352`，`697,838,400` 字节，SHA-256 `4b514888174b84c730039834ea47ca073d4e5878debebdbe7cbc9a0df1afc78f`） |
| 开源像素与标题字体 | 放置在 `fonts/` 下或通过环境变量指定（见下表） |
| 自译/自备文本语料与阶段产物 | 本仓库不含游戏原文与译文。如需完整复建 12px 支线，需先经主线流程产出 `work/full_even10_20261111_v3/` 等中间产物，并准备 `branches/fusion12/文本/缩译词表.tsv`（制表符分隔的 `旧词\t新词`） |

`branches/fusion12/工具/build.py` 运行后会输出以下结构的本地文本资料（均已被 `.gitignore` 忽略，不随仓库发布）：
- `branches/fusion12/文本/回填稿.jsonl`：每行包含 `row_id`、`unit_id`、`source`、`source_raw_sha256`、`target`；
- `branches/fusion12/文本/码表.json`：包含 `global`、`local`、`singlebyte`、`aliases`、`native`、`names`；
- `branches/fusion12/文本/缩译差异.json`：按 `row_id` 记录 `unit_id`、`source`、`before`、`after`。

### 3. 环境变量（已去除本地硬编码路径）
| 变量名 | 用途 | 默认路径（相对于仓库根目录） |
| --- | --- | --- |
| `BOF4_FONT_FUSION12` | Fusion Pixel 12px（推导 10px 时自动替换文件名中的 `12px` → `10px`） | `fonts/fusion-pixel-12px-monospaced-zh_hans.ttf` |
| `BOF4_FONT_PIXEL8` | 小点阵 8px（地图、战斗标签、龙形态图块） | `fonts/xiaodianzhen-8px.ttf` |
| `BOF4_FONT_TITLE` | 标题主 Logo 黑体 | `fonts/HarmonyOS_Sans_SC_Black.ttf` |
| `BOF4_FONT_SUBTITLE` | 副标题行楷 | `fonts/STXINGKA.TTF` |
| `BOF4_FONT_CREDIT` | 署名楷体 | `fonts/simkai.ttf` |
| `BOF4_FONT_SANS` | 第二阶段核查用常规无衬线字体 | `fonts/HarmonyOS_Sans_SC_Medium.ttf` |
| `GEMINI_API_KEYS_FILE` | 可选：调用 `scripts/bof4_gemini.py` 辅助初译时的本地密钥文件路径 | 无（未设置时拒绝运行） |

---

## 复现入口与验证边界

### 离线复建示例（需先自备匹配输入与中间产物）
1. **10px 主线 v010–v017**：参见 [docs/v008方案与全文回填回退.md](docs/v008方案与全文回填回退.md) 与 [docs/v012静态图片导出与回填.md](docs/v012静态图片导出与回填.md)。
2. **12px 大字版预检与构建**：
   ```powershell
   python branches/fusion12/工具/build.py --preflight
   python branches/fusion12/工具/build.py --base-image "<10px v017 IMG 路径>" --output "branches/fusion12/复建镜像"
   ```
3. **v003–v005 增量修复**：分别使用 `branches/fusion12/工具/fix_battle_charge.py`、`replace_title_logo.py`、`fix_ludia_sound.py`（均需通过 `--chdman` 指定工具路径）。
4. **金手指生成与自检**：`scripts/build_qol_cheats_v017.py`（需自备 v017 镜像）。

### 已验证与未验证边界
- **本公开仓库已执行验证**：全部 45 个 `.py` 文件的 `py_compile` 语法检查、核心模块无资源导入闭环检查、敏感信息/私人路径/大文件/扩展名扫描，以及 Markdown 相对链接零死链检查。
- **原工程阶段性验证记录**（详见对应文档）：
  - 静态/离线检查：扇区 EDC/ECC 重算、EMI 成员回读、文本指针别名与控制码契约、宿主 MIPS 指令模拟（加载覆盖、CLUT 调制、绘字、特效多边形、姓名变量、金手指逻辑用例）。
  - 游戏内实测边界：v008、v009、v010 已在原工程阶段获人工实测通过反馈；v011–v017 及大字版 v002–v005 的各项增量修复均附离线检查说明，具体全流程/实机表现需结合对应版本自行验证。
- **本仓库未包含完整游戏资源**，因此无法在空仓库中直接生成可玩镜像。

---

## 参考与致谢

- [bof-text-editor](https://github.com/glitch-in-the-herring/bof-text-editor) / [bof4-text-extractor](https://github.com/glitch-in-the-herring/bof4-text-extractor) / [bof4-notes](https://github.com/glitch-in-the-herring/bof4-notes)
- [bof4-recomp](https://github.com/plaught-armor/bof4-recomp)（EMI type-3 32×32 半字分块文档参考）
- [Fusion Pixel Font](https://github.com/TakWolf/fusion-pixel-font)（10px / 12px 像素中文字体）
- [PSX-SPX](https://psx-spx.consoledev.net/)（PS1 GPU 与 BIOS `InitHeap` 参考）
- [P2IS_Translation_Tools](https://raw.githubusercontent.com/lllramk13/P2IS_Translation_Tools/main/README.md)（PS1 盘内搬移扩容思路参考）

固定提交与许可证记录见 [tools/upstream_manifest.json](tools/upstream_manifest.json)。

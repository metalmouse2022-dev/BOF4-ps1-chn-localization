# Documentation Index

[简体中文](README.md) | **English**

Core technical documentation for the PS1 Japanese *Breath of Fire IV* (`SLPS-02728`) Simplified Chinese localization project (**10px mainline v017** + **Fusion Pixel 12px v005 final**).

## Core English Docs

1. [../branches/fusion12/README.en.md](../branches/fusion12/README.en.md) ([中文](../branches/fusion12/README.md)) — **12px v005 final**: layout/engine changes, v002 title jump, v003 charge texture, v004 logo replacement, and v005 Ludia Town `0300` SFX freeze fix.
2. [LESSONS_LEARNED.en.md](LESSONS_LEARNED.en.md) ([中文](汉化经验总结.md)) — **Master summary**: 4bpp 4-bitplane capacity, resident vs. scene allocation, single/double-byte encoding, name-variable length bugs, and battle UI bright core fix.
3. [BUILD_AND_VERIFY.en.md](BUILD_AND_VERIFY.en.md) ([中文](构建与验证.md)) — Historical Phase 1–v006 offline build & verification workflow.

## Specialty & Stage Records (Chinese)

- [`v008方案与全文回填回退.md`](v008方案与全文回填回退.md) (Chinese) — 10px full-game 4-bitplane atlas, EXE resident heap shift (`InitHeap`), CLUT RGB modulation, bounded copy, and rollback policy.
- [`v012静态图片导出与回填.md`](v012静态图片导出与回填.md) (Chinese) — Exporting 1,231 deduplicated EMI type-3 texture pages, LZ battle character sheets, and even-aligned in-place writeback.
- [`战斗专用字符表核实与原码保留.md`](战斗专用字符表核实与原码保留.md) (Chinese) — Verifying the battle floating-text `1E` glyph page inside `AREAB000.EMI` and bypassing 63 English entries.
- [`接龙适配与无损文本池验证.md`](接龙适配与无损文本池验证.md) (Chinese) — Parrot word-chain adaptation (10 lines) and lossless suffix-sharing text pool validation.
- [`偶数对齐与标准调制程序候选.md`](偶数对齐与标准调制程序候选.md) (Chinese) — PS1 GPU even U/V alignment, 460 condensed display lines, and standard color modulation candidates.
- [`普通绘字原位候选与GPU约束.md`](普通绘字原位候选与GPU约束.md) (Chinese) — Correcting earlier assumptions around GPU `0x66`/`0x64` semi-transparency vs. color modulation.
- [`首阶段调查报告.md`](首阶段调查报告.md) (Chinese) — Initial PS1 ISO/EMI vs. PC DAT survey and upstream tool evaluation.
- [`交接状态.md`](交接状态.md) (Chinese) — Stage-by-stage handoff status through v017 and 12px v005.

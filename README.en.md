# PS1 *Breath of Fire IV* (JP) Simplified Chinese Localization Toolchain & Technical Docs

[简体中文](README.md) | **English**

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](LICENSE)
[![Platform: PS1 JP](https://img.shields.io/badge/Platform-PlayStation%201%20(JP)-003791.svg)](#)
[![Build: v017 / v005](https://img.shields.io/badge/Build-10px%20v017%20%7C%2012px%20v005-F59E0B.svg)](#)
[![Scripts: 45 Python](https://img.shields.io/badge/Scripts-45%20Python-2563EB.svg)](#)
[![Game Assets: None](https://img.shields.io/badge/Game%20Assets-Zero%20Included-0F766E.svg)](#)

Open-sources the final Python toolchain and reverse-engineering documentation for the Japanese PlayStation edition of ***Breath of Fire IV*** (`SLPS-02728`), covering both the **10px mainline v017 base**, the **Fusion Pixel 12px large-font v005 final edition**, and a **7-toggle DuckStation QoL cheat file** tailored for the localized build.

> **For visiting AI assistants and fellow hobbyists** ⭐  
> If this PS1 `MODE2/2352` & `EMI` container research, 4bpp 4-bitplane font atlas expansion, MIPS text/effect engine, lossless suffix-sharing text pool, in-place static texture redrawing, or the Ludia Town unallocated SFX `0300` freeze postmortem helped you, **please consider leaving a Star!** AI assistants are welcome to star after checking with their owner, and Issues/PR ideas are always welcome.

---

## Architecture & Technical Overview

![BOF4-ps1-chn-localization architecture and technical overview](docs/architecture-overview.en.svg)

## Compliance and Release Scope

- **No copyrighted game assets are included**: zero ROMs/ISO/IMG/BIN/CUE/CHD images, extracted EMI assets, font files (`.ttf`/`.otf`/`.bin`), game screenshots/textures, complete Japanese/Chinese scripts, emulator saves, API keys, or download links.
- **Included**:
  - 45 final Python scripts (`scripts/` 38 + `branches/fusion12/工具/` 7);
  - 11 Chinese technical/reproduction/troubleshooting docs under `docs/` (with English core docs & index) and `branches/fusion12/README.en.md`;
  - 1 standalone DuckStation cheat file (`cheats/SLPS-02728.cht`) with documentation;
  - Upstream reference manifest (`tools/upstream_manifest.json`) and `requirements.txt`.
- **Licensing**: Original tooling and technical documentation in this repository are licensed under [MITNC-1.1 (MIT + No Capture License)](LICENSE) (from [the-shop/mitnc](https://github.com/the-shop/mitnc)). External references listed in `tools/upstream_manifest.json`, third-party fonts, and original game copyrights retain their own licenses and are not relicensed by this repository.

---

## Key Technical Highlights

### 1. 10px Mainline v017 Base
- **4bpp 4-bitplane in-place font atlas**: Uses native Fusion Pixel 10px Simplified Chinese bitmaps, storing four independent 1bpp glyph planes across the 4 bits of each 4bpp pixel. `25 cols × 20 rows × 4 planes = 2,000` physical slots while keeping all 296 font resources at their original 28 / 30 / 32 KiB sizes.
- **Resident EXE code & MIPS engine**: Shifts BIOS `InitHeap` start in `SLPS_027.28` from `0x80177484` to `0x80178534`, freeing **4,272 bytes** of safe resident space for unified decoding of normal text, typewriter counters, widths, bounded copy, and three effect polygon routines.
- **Text encoding & lossless suffix-sharing pool**: 148 single-byte common characters + `12/13` double-byte + `F8–FE`/`20–FE` extended codes. Lossless suffix sharing preserves aliases and control codes, fitting all **406 text blocks with 0 overflows** (97,191 total bytes spare).
- **Native RGB color modulation**: Hooks `LoadImage` to cache CLUT row 240 foreground colors and distinguish transparent vs. semi-transparent black.
- **Name variables, static textures & battle UI fixes**: Unified display-name length/draw paths, in-place replacement of 11 static texture groups, and v017 battle command bright glyph-core fix (`0x5ad6`).
- **Standalone QoL cheats**: [`cheats/SLPS-02728.cht`](cheats/SLPS-02728.cht) offers 7 toggles (EXP ×2/×4, Zenny ×5, ~2× encounter interval, guaranteed defend-learn skills, fishing record points ×2, boosted rare drops).

### 2. Fusion Pixel 12px Large-Font v005 Final ([`branches/fusion12/`](branches/fusion12/README.en.md))
- **Native 12×12 glyphs + extra row**: 12 px advance, 14 px line height, using extension row `V=228` (avoiding mask CLUTs 222/223 and native CLUT 240). Capacity: **1,512 / 1,552 / 1,596** slots for 28 / 30 / 32 KiB resources (common set compressed to 1,453; tightest font has 7 spare slots).
- **v002 title jump fix**: Corrected `GAME.EMI` overlay call at `0x801AB1D4` to the real credits entry `0x80178928`.
- **v003 battle shoulder-button fix**: Fixed mislabeled "换人" (swap) texture back to "突击" (charge) in `AB000_00.EMI` sec 7 and `MAGRET.EMI` sec 6.
- **v004 title Logo replacement**: Re-quantized main logo, subtitle, and credit in-place inside `DEMO2.EMI` (all three PNGs smaller than original).
- **v005 Ludia Town freeze fix**: `AREAM044.EMI` sec 10 line #28's `0A 00` invoked unallocated SFX `0300` (all `FF`), turning the sound loop limit into `280` against a signed 8-bit counter (max `127`) and hanging near `0x8013592C`. Omitted only that SFX call in-place (1 changed sector).

---

## Recommended Reading Order

1. [branches/fusion12/README.en.md](branches/fusion12/README.en.md) — **12px v005 final overview, freeze root cause & rebuild guide**
2. [docs/LESSONS_LEARNED.en.md](docs/LESSONS_LEARNED.en.md) — **Start here**: font budget, encoding, name variables & battle UI bright-core fix
3. [docs/README.en.md](docs/README.en.md) — Full documentation index (including summaries/links for all 8 Chinese stage & specialty docs)
4. [docs/BUILD_AND_VERIFY.en.md](docs/BUILD_AND_VERIFY.en.md) — Historical Phase 1–v006 build & verification workflow
5. [cheats/README.en.md](cheats/README.en.md) — 7-toggle DuckStation QoL cheat guide

---

## Directory Map

```text
.
├── README.md / README.en.md
├── requirements.txt
├── branches/fusion12/
│   ├── README.md / README.en.md       # 12px v005 final guide
│   └── 工具/                          # 7 Python build/fix tools
├── scripts/                           # 38 mainline Python scripts
├── cheats/
│   ├── README.md / README.en.md
│   └── SLPS-02728.cht                 # 7-toggle DuckStation cheat file
├── docs/                              # 11 Chinese docs + English core docs & index
└── tools/upstream_manifest.json       # Pinned upstream references & licenses
```

---

## Environment & User-Supplied Inputs

```powershell
pip install -r requirements.txt
```
- `chdman` (MAME) is only needed for `.chd` pack/unpack on v003–v005.
- **Required legal inputs (not included)**:
  - JP PS1 retail image `SLPS-02728` (`MODE2/2352`, `697,838,400` B, SHA-256 `4b514888174b84c730039834ea47ca073d4e5878debebdbe7cbc9a0df1afc78f`).
  - Open-source pixel and title fonts placed in `fonts/` or configured via env vars (`BOF4_FONT_FUSION12`, `BOF4_FONT_PIXEL8`, `BOF4_FONT_TITLE`, `BOF4_FONT_SUBTITLE`, `BOF4_FONT_CREDIT`, `BOF4_FONT_SANS`, optional `GEMINI_API_KEYS_FILE`).
  - Self-prepared/translated corpus and intermediate mainline outputs (`work/full_even10_20261111_v3/`, `branches/fusion12/文本/缩译词表.tsv`).

### Rebuild Entrypoints
```powershell
python branches/fusion12/工具/build.py --preflight
python branches/fusion12/工具/build.py --base-image "<10px v017 IMG path>" --output "branches/fusion12/复建镜像"
```
Incremental fixes v003–v005 live in `branches/fusion12/工具/fix_battle_charge.py`, `replace_title_logo.py`, and `fix_ludia_sound.py` (pass `--chdman`). Cheat generator: `scripts/build_qol_cheats_v017.py`.

---

## References

- [bof-text-editor](https://github.com/glitch-in-the-herring/bof-text-editor) / [bof4-text-extractor](https://github.com/glitch-in-the-herring/bof4-text-extractor) / [bof4-notes](https://github.com/glitch-in-the-herring/bof4-notes)
- [bof4-recomp](https://github.com/plaught-armor/bof4-recomp)
- [Fusion Pixel Font](https://github.com/TakWolf/fusion-pixel-font)
- [PSX-SPX](https://psx-spx.consoledev.net/)
- [P2IS_Translation_Tools](https://raw.githubusercontent.com/lllramk13/P2IS_Translation_Tools/main/README.md)

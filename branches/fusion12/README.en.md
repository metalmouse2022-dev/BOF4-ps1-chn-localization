# *Breath of Fire IV* — Fusion Pixel 12px Large-Font Edition

[简体中文](README.md) | **English**

> **Public repository note**: Only the 7 Python tools and documentation for the 12px v005 final branch are published here. Disc images (`.chd`/`.img`), preview images, `build_manifest.json`, and full `文本/` scripts are excluded—supply legal inputs locally to rebuild.

## Release History (v002 → v005 Final)

- **v005 (Ludia Town freeze fix)**: Targets dialogue #28 ("咕噜哇。") in `AREAM044.EMI` section 10. A savestate confirmed the original Japanese script's `0A 00` invoked unallocated sound effect `0300` (all eight entry bytes `FF`), driving the audio loop bound to `280` against a signed 8-bit counter (max `127`) and hanging around `0x8013592C`. Omitted only that SFX call in-place while preserving text pointers and audio code (exactly 1 changed sector across the entire disc).
- **v004 (Title logo replacement)**: Replaced the main logo, subtitle, and credit in `DEMO2.EMI` using three-segment palette quantization while keeping original coordinates/dimensions. All three PNGs and the resulting CHD are smaller than v003.
- **v003 (Battle shoulder-button fix)**: Original JP texture reads "突撃" (charge — auto-attack with weapon). Earlier v012 notes mistakenly labeled it "交替" (swap), displaying "换人". Both `AB000_00.EMI` section 7 and `MAGRET.EMI` section 6 were corrected back to "突击" using the native 8px pixel font and bright core (2 changed sectors).
- **v002 (Title credits jump fix)**: After relocating the main executable in v001, `GAME.EMI` at `0x801AB1D4` still called old address `0x80178620`. Updated it to the real entry `0x80178928` (1 changed sector in `GAME.EMI`).

## Technical Details

- Uses native 12×12 `fusion-pixel-12px-monospaced-zh_hans.ttf` bitmaps (12 px advance, 14 px line height).
- Tightened phrasing across 667 contextual text units, reducing the shared glyph pool from `1,665` to `1,453` cells. Resource caps are `1,512 / 1,552 / 1,596` for 28 / 30 / 32 KiB fonts (tightest font retains 7 spare cells).
- Extra rows beyond the base page use only `V=228`, staying clear of mask palettes (rows 222/223) and native palette (row 240).
- Offline verification checked 296 equal-length fonts, 406 text blocks, 108,348 pointers, 389 member readbacks, and EDC/ECC across 4,841 changed sectors relative to the base image.
- Note on desert merchant passcode report: readback from `AREAE020.EMI` and `AREAE044.EMI` confirmed both variants contain the translated Chinese strings and decode cleanly offline; retest from a cold boot of v003+/memory-card save if reproducing.

## Rebuild Commands

Run from repository root using a locally built 10px v017 IMG base:

```powershell
python 'branches/fusion12/工具/build.py' --preflight
python 'branches/fusion12/工具/build.py' --base-image '<10px v017 IMG path>' --output 'branches/fusion12/复建镜像'
```

Revert by cold-booting the original 10px CUE.

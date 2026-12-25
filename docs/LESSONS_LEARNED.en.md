# PS1 *Breath of Fire IV* (JP) Localization Lessons Learned

[简体中文](汉化经验总结.md) | **English**

Applies to `SLPS-02728`. v009 and v010 passed user playtests; v015 (name variables, map labels, battle enemy names) and v017 (battle command bright glyph core) passed offline verification (see [`交接状态.md`](交接状态.md) (Chinese)).

## How the Full Script Fits Into the Font Atlas

Pixel budget, text byte budget, screen width, and runtime RAM are separate constraints. The final solution addressed all four together:

| Layer | Implementation |
| --- | --- |
| Glyphs & storage | Native Fusion Pixel 10px Simplified Chinese; 10×10 draw rect/UV step, 12 px screen advance. Four independent 1bpp glyph planes packed inside each 4bpp pixel (`25 cols × 20 rows × 4 planes = 2,000` physical slots, plane stride `512`). CLUT rows 222/223 hold plane masks so all 296 fonts stay at 28 / 30 / 32 KiB. |
| Resident vs. scene | Kept 349 base glyph identities. Placed system/cross-scene glyphs + 148 single-byte common characters at identical indices across every font (`1,618` shared slots). `AREAD143` was verified as a scene graphic (preserved verbatim) rather than a font. |
| Text encoding | 148 single-byte common chars via a 512 B lookup table + `12/13` double-byte + `F8–FE`/`20–FE` continuation codes. Lossless suffix sharing preserves aliases, terminators, and control codes; all 406 blocks fit with `97,191` spare bytes total. |
| Display & runtime | Unified decode entry for normal text, typewriter count, width, copy, and 3 effect polygons. Hooks CLUT upload to cache row 240 foreground colors for native RGB modulation. Shifts `InitHeap` start to carve out safe resident code space while checking EMI load ranges and BSS. |

Earlier 12px 4-bitplane base capacity (`1,512` slots, up to `1,680` on 30/32 KiB variants) was too small for mainline; 10px gained `+488` slots (`278` spare on v010, `231` spare after adding 47 name glyphs in v011).

## Two Easy-to-Miss Display Paths

- **Character name variables**: Typewriter counting and drawing must read the same display name. Because Japanese default names are longer than Chinese names, old counting prematurely revealed trailing text. Fixed via a shared entrypoint and top-level terminator check across 7 default names (covering `1,697` uses). Battle `Enemy(s)` list used a separate 8px path and was routed to the Chinese 10px path in v015.
- **Static 8px labels & CLUT luminance**: Always inspect actual active CLUTs (normal **and** selected states) for background, core, and outline—not just palette indices. v017 restored readable bright glyph cores (`0x5ad6`) across 14 tiles in both battle command atlases while keeping dark outlines and backgrounds intact.

## Polishing & Maintenance Notes

- Keep raw Japanese dumps separate from display edits (`8,767 / 9,459` contextual units reviewed, ~92.7%).
- When editing text, check new glyph count, tightest affected font cap, block byte budget, and line wrapping.
- When changing fonts, check bitplane boundaries and fallback codes; when patching branches, check delay slots and entry edges; when patching images, read back final pixels and exact palette indices from the rebuilt disc.

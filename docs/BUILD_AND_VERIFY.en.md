# Build and Verification (Historical Phase 1–v006)

[简体中文](构建与验证.md) | **English**

> **Note**: This file records the historical Phase 1 through v006 build/verification workflow. For the final **10px mainline v017** and **Fusion Pixel 12px v005**, start with [`../README.en.md`](../README.en.md) and [`../branches/fusion12/README.en.md`](../branches/fusion12/README.en.md).

## Environment & Inputs

- Python 3.12.10 (stdlib for format/extraction/readback, `Pillow` for font previews; Phase 2 additionally uses `numpy`, ONNX Runtime, `pefile`, `capstone`, and offline RapidOCR models).
- Public upstream mapping tables follow pinned commits recorded in [`../tools/upstream_manifest.json`](../tools/upstream_manifest.json).

## Phase 1 Inventory & Extraction

```powershell
$env:PYTHONIOENCODING = 'utf-8'
python scripts/phase1_inventory.py
python scripts/extract_text.py
python scripts/render_font_probe.py
python scripts/verify_phase1.py
```

RAW Mode 2 Form 1 file-to-image offset formula:

```text
raw_offset = (file_lba + file_offset // 2048) * 2352 + 24 + file_offset % 2048
```

Never apply Form 1 readers to `STR`/`XA` sectors.

## Phase 2 Offline Recovery & Probes (v001 → v006)

```powershell
python scripts/pc_charmap_review.py
python scripts/recover_text_phase2.py
python scripts/verify_recovery_phase2.py

# v002 probe
python scripts/build_probe_v001.py --version 2
python scripts/verify_probe_v001.py --version 2
python scripts/verify_probe_layout.py --version 2

# v003–v006 probes (immutable output folders; builders refuse to overwrite)
python scripts/build_probe_v003.py
python scripts/build_probe_v004.py
python scripts/build_probe_v005.py
python scripts/build_probe_v006.py --prepare-only
python scripts/build_probe_v006.py
```

Key offline checks recorded across v002–v006:
- Full 296,700-sector comparison confirming only registered sectors changed with valid recalculated EDC/ECC.
- Resource/interval/line-width/control-code readback verification.
- Cross-context UI glyph consistency checks (`verify_menu_contexts_v003.py`) and unused-slot reclamation checks (`verify_font_reclaim_v005.py`).
- All runtime/emulator verification is tracked separately from offline checks.

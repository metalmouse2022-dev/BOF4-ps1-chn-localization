"""Export confirmed text blocks losslessly; unresolved glyphs remain explicit.

This is an investigation exporter, not an injector or a complete game decoder.
Japanese lookup data: glitch-in-the-herring/bof4-text-extractor (MIT).
"""

from collections import Counter
import hashlib
import json
from pathlib import Path

from bof4_formats import RawImage, u16, u32
from phase1_inventory import ROOT, save

UPSTREAM = ROOT / "tools/upstream/bof4-text-extractor"
def _load_table(filename):
    path = UPSTREAM / filename
    return path.read_text("utf-8").splitlines() if path.exists() else []


HIRAGANA = _load_table("hiragana.src")
KATAKANA = _load_table("katakana.src")
KANJI = _load_table("kanji.src")
JP_CONTROL_LENGTHS = {0x00: 1, 0x01: 1, 0x02: 1, 0x04: 2, 0x05: 2,
    0x06: 1, 0x07: 2, 0x09: 3, 0x0B: 1, 0x0C: 2, 0x0D: 1,
    0x0E: 1, 0x0F: 2, 0x10: 2, 0x14: 4, 0x15: 2, 0x16: 2,
    0x17: 3, 0x18: 3, 0x19: 3, 0x1C: 2}
JP_PUNCT = {0x20: "　", 0x21: "！", 0x23: "。", 0x24: "、",
    0x3C: "「", 0x3E: "」", 0x3F: "？", 0x40: "・", 0x5B: "‥", 0x5D: "ー"}


def split_block(data):
    """Retain every pointer/alias and every byte, including table fillers."""
    table_size = u16(data)
    if table_size < 2 or table_size % 2 or table_size > len(data):
        raise ValueError("Invalid text pointer table size")
    pointers = [u16(data, offset) for offset in range(0, table_size, 2)]
    if any(p < table_size or p >= len(data) for p in pointers):
        raise ValueError("Text pointer outside section")
    # Do not assume pointers are monotonically ordered: shared strings may recur.
    positions = sorted(set(pointers) | {len(data)})
    next_pos = dict(zip(positions, positions[1:]))
    rows = []
    for pos in positions[:-1]:
        raw = data[pos:next_pos[pos]]
        rows.append({"offset": pos, "pointer_indices": [i for i, p in enumerate(pointers) if p == pos],
                     "byte_length": len(raw), "raw_hex": raw.hex(),
                     "terminal_filler_candidate": pos == len(data) - 1 and raw == b"\x00"})
    restored = data[:table_size] + b"".join(bytes.fromhex(r["raw_hex"]) for r in rows)
    if restored != data:
        raise ValueError("Text split/reassembly mismatch")
    return {"pointer_table_size": table_size, "pointer_table_hex": data[:table_size].hex(),
            "pointer_count": len(pointers), "pointers": pointers,
            "sha256": hashlib.sha256(data).hexdigest(), "rows": rows}


def decode_jp(raw):
    if not (HIRAGANA and KATAKANA and KANJI):
        raise FileNotFoundError(
            "Missing upstream tables under tools/upstream/bof4-text-extractor; see tools/upstream_manifest.json"
        )
    tokens = []
    pos = 0
    while pos < len(raw):
        start = pos
        code = raw[pos]
        pos += 1
        if code in (0x12, 0x13):
            if pos == len(raw):
                kind, text = "truncated_glyph", f"<RAW:{code:02X}>"
            else:
                charcode = code * 256 + raw[pos]
                pos += 1
                idx = charcode - 0x1200
                kind = "glyph" if idx < len(KANJI) else "unresolved_glyph"
                text = KANJI[idx] if idx < len(KANJI) else f"<GLYPH:{charcode:04X}>"
        elif code in JP_CONTROL_LENGTHS:
            end = start + JP_CONTROL_LENGTHS[code]
            kind = "control" if end <= len(raw) else "truncated_control"
            pos = min(end, len(raw))
            text = f"<C:{raw[start:pos].hex().upper()}>"
        elif 0x5E <= code <= 0xAD:
            kind, text = "glyph", HIRAGANA[code - 0x5E]
        elif 0xAE <= code <= 0xFE:
            kind, text = "glyph", KATAKANA[code - 0xAE]
        elif code in JP_PUNCT:
            kind, text = "glyph", JP_PUNCT[code]
        elif 0x20 <= code <= 0x5D:
            kind, text = "glyph", chr(code)
        else:
            kind, text = "unknown_byte", f"<RAW:{code:02X}>"
        tokens.append({"offset": start, "kind": kind, "hex": raw[start:pos].hex(), "text": text})
    if b"".join(bytes.fromhex(t["hex"]) for t in tokens) != raw:
        raise ValueError("JP token reassembly mismatch")
    return tokens


def pc_glyph_probe(raw):
    """Provisional glyph indices, not Unicode. PC control lengths are unresolved.

    Preserve low control bytes independently. F0-F7 second bytes are always
    consumed together, even when the low byte is 00. This view must not be used
    for automatic control-code matching or insertion.
    """
    tokens = []
    pos = 0
    while pos < len(raw):
        start = pos
        code = raw[pos]
        pos += 1
        glyph = None
        if 0xF0 <= code <= 0xF7 and pos < len(raw):
            glyph = 0xD0 + (code - 0xF0) * 256 + raw[pos]
            pos += 1
        elif 0x20 <= code <= 0xEF:
            glyph = code - 0x20
        text = f"<G:{glyph:03X}>" if glyph is not None else f"<RAW:{code:02X}>"
        tokens.append({"offset": start, "hex": raw[start:pos].hex(), "text": text})
    return tokens


def export_block(data, platform, path, section):
    block = split_block(data)
    block.update({"platform": platform, "source": path, "section": section,
                  "decoding_status": "partial_japanese" if platform == "ps1_jp" else "glyph_indices_only"})
    for row in block["rows"]:
        bank = f":b{section['bank']:02d}" if "bank" in section else ""
        row["id"] = f"{platform}:{path}:s{section['index']:02d}{bank}:p{row['pointer_indices'][0]:03d}"
        raw = bytes.fromhex(row["raw_hex"])
        row["tokens"] = decode_jp(raw) if platform == "ps1_jp" else pc_glyph_probe(raw)
        row["text"] = "".join(t["text"] for t in row["tokens"])
    return block


def export_resource_blocks(payload, platform, path, section):
    # AB000_00 has a verified two-entry u32 outer table, not a u16 string table.
    if Path(path).stem != "AB000_00" or section.get("signature", "00000180") != "00000180":
        return [export_block(payload, platform, path, section)]
    if u32(payload) != 8 or not 8 < u32(payload, 4) < len(payload):
        raise ValueError("AB000_00 outer table differs from verified layout")
    positions = [8, u32(payload, 4), len(payload)]
    blocks = []
    for bank in range(2):
        start, end = positions[bank:bank + 2]
        block = export_block(payload[start:end], platform, path,
            {**section, "bank": bank, "bank_offset": start, "bank_size": end - start})
        block["outer_table_hex"] = payload[:8].hex()
        blocks.append(block)
    restored = payload[:8] + b"".join(bytes.fromhex(b["pointer_table_hex"]) +
        b"".join(bytes.fromhex(r["raw_hex"]) for r in b["rows"]) for b in blocks)
    if restored != payload:
        raise ValueError("AB000_00 outer table reassembly mismatch")
    return blocks


def main():
    image_path = next(ROOT.glob("*.img"))
    image = RawImage(image_path)
    emi_catalog = json.loads((ROOT / "work/phase1/ps1_emi_catalog.json").read_text("utf-8"))
    pc_manifest = json.loads((ROOT / "original/source_manifest.json").read_text("utf-8"))["pc_files"]
    pc_by_name = {Path(e["path"]).stem: e for e in pc_manifest if "sections" in e}
    japanese, chinese, errors, matches = [], [], [], []
    signatures = {"00000180", "00600180", "00c81e80"}
    for entry in emi_catalog:
        targets = [s for s in entry["sections"] if s["signature"] in signatures]
        if not targets:
            continue
        data = image.read(entry["lba"], entry["size"])
        for section in targets:
            payload = data[section["offset"]:section["offset"] + section["size"]]
            try:
                blocks = export_resource_blocks(payload, "ps1_jp", entry["path"], section)
            except ValueError as error:
                errors.append({"platform": "ps1_jp", "source": entry["path"], "section": section, "error": str(error)})
                continue
            japanese.extend(blocks)
            # Known scene text signatures only; system blocks have different addresses.
            if section["signature"] != "00000180":
                continue
            pc_entry = pc_by_name.get(Path(entry["path"]).stem)
            if pc_entry is None:
                matches.append({"ps1": entry["path"], "status": "pc_resource_not_supplied"})
                continue
            candidates = [s for s in pc_entry["sections"] if s["flags"] == "00000000" and s["address"] == "00000000"]
            if len(candidates) != 1:
                matches.append({"ps1": entry["path"], "status": "ambiguous_pc_section"})
                continue
            pc_section = candidates[0]
            pc_data = (ROOT / pc_entry["path"]).read_bytes()
            payload = pc_data[pc_section["offset"]:pc_section["offset"] + pc_section["size"]]
            try:
                pc_blocks = export_resource_blocks(payload, "pc_cn", pc_entry["path"], pc_section)
            except ValueError as error:
                errors.append({"platform": "pc_cn", "source": pc_entry["path"], "section": pc_section, "error": str(error)})
                continue
            chinese.extend(pc_blocks)
            if len(blocks) != len(pc_blocks):
                raise ValueError("Two platforms have different text bank counts")
            for block, pc_block in zip(blocks, pc_blocks):
                jp_aliases = [r["pointer_indices"] for r in block["rows"]]
                pc_aliases = [r["pointer_indices"] for r in pc_block["rows"]]
                matches.append({"ps1": entry["path"], "pc": pc_entry["path"],
                    "ps1_section": section["index"], "pc_section": pc_section["index"],
                    "bank": block["section"].get("bank"),
                    "ps1_pointer_count": block["pointer_count"], "pc_pointer_count": pc_block["pointer_count"],
                    "same_alias_groups": jp_aliases == pc_aliases,
                    "status": "structural_candidate_needs_text_review",
                    "automatic_injection_allowed": False})
    image.close()
    save(ROOT / "extracted/ps1_jp/text_blocks.json", japanese)
    save(ROOT / "pc_cn/text_blocks_glyphs.json", chinese)
    save(ROOT / "translations/mapping_candidates.json", matches)
    provided = {m["ps1"] for m in matches if m["status"] == "structural_candidate_needs_text_review"}
    missing = {m["ps1"] for m in matches if m["status"] == "pc_resource_not_supplied"}
    by_hash = {}
    for block in japanese:
        if block["source"] in provided and block["section"]["signature"] == "00000180":
            by_hash.setdefault(block["sha256"], []).append(block["source"])
    duplicates = [{"ps1": b["source"], "same_raw_text_block_as": by_hash[b["sha256"]],
                   "requires_font_and_context_verification": True}
                  for b in japanese if b["source"] in missing and b["sha256"] in by_hash]
    save(ROOT / "work/phase1/missing_pc_duplicate_candidates.json", duplicates)
    for platform, blocks, base in [("ps1_jp", japanese, ROOT / "extracted/ps1_jp/txt"),
                                   ("pc_cn", chinese, ROOT / "pc_cn/txt_glyphs")]:
        base.mkdir(parents=True, exist_ok=True)
        for block in blocks:
            lines = [f"# {block['source']} section={block['section']['index']} status={block['decoding_status']}"]
            for row in block["rows"]:
                if not row["terminal_filler_candidate"]:
                    lines.extend([f"# {row['id']} offset=0x{row['offset']:x} bytes={row['byte_length']} aliases={row['pointer_indices']}", row["text"], ""])
            bank = f"_b{block['section']['bank']:02d}" if "bank" in block["section"] else ""
            filename = Path(block["source"]).stem + f"_s{block['section']['index']:02d}{bank}.txt"
            (base / filename).write_text("\n".join(lines), encoding="utf-8")
    unknown = Counter(t["hex"] for b in japanese for r in b["rows"] for t in r["tokens"] if t["kind"] in ("unresolved_glyph", "unknown_byte", "truncated_glyph", "truncated_control"))
    report = {"date": "2026-11-10", "japanese_blocks": len(japanese), "pc_scene_blocks": len(chinese),
        "japanese_non_filler_spans": sum(not r["terminal_filler_candidate"] for b in japanese for r in b["rows"]),
        "japanese_pointer_slots": sum(b["pointer_count"] for b in japanese),
        "jp_unresolved_token_occurrences": sum(unknown.values()), "jp_unresolved_codes": dict(unknown),
        "mapping_status": dict(Counter(x["status"] for x in matches)),
        "mapping_same_alias_groups": sum(x.get("same_alias_groups", False) for x in matches),
        "errors": errors, "lossless_block_reassembly": True, "lossless_token_reassembly": True,
        "complete_game_text_extraction": False, "unicode_pc_text_complete": False,
        "runtime_tested": False, "source_image_modified": False}
    save(ROOT / "work/phase1/text_extraction_report.json", report)
    print(json.dumps({k: v for k, v in report.items() if k not in ("jp_unresolved_codes", "errors")}, ensure_ascii=False))
    print("parse_errors", len(errors), "unique_unresolved_codes", len(unknown))


if __name__ == "__main__":
    main()

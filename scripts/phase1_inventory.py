"""Create source hashes and resource catalogs without modifying any input."""

from collections import Counter
import hashlib
import json
from pathlib import Path

from bof4_formats import RawImage, emi_sections, dat_sections

ROOT = Path(__file__).resolve().parents[1]


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def hashes(path):
    digests = {name: hashlib.new(name) for name in ("md5", "sha1", "sha256")}
    with path.open("rb") as handle:
        while block := handle.read(4 * 1024 * 1024):
            for digest in digests.values():
                digest.update(block)
    return {name: digest.hexdigest() for name, digest in digests.items()}


def main():
    images = list(ROOT.glob("*.img"))
    if len(images) != 1:
        raise ValueError("Expected exactly one original IMG in project root")
    image = RawImage(images[0])
    catalog = image.catalog()
    manifest = {"date": "2026-11-10", "image": {"path": images[0].name,
                "size": images[0].stat().st_size, **hashes(images[0])},
                "volume": image.pvd[40:72].decode("ascii").strip(),
                "sector_format": "MODE2/2352", "iso_file_count": len(catalog),
                "runtime_tested": False, "pc_files": []}
    containers = []
    for entry in catalog:
        if not entry["path"].endswith(".EMI"):
            continue  # STR/XA have different sector payloads; do not read as Form 1.
        data = image.read(entry["lba"], entry["size"])
        try:
            sections = emi_sections(data)
            containers.append({**entry, "sha256": hashlib.sha256(data).hexdigest(), "sections": sections})
        except ValueError as error:
            containers.append({**entry, "error": str(error)})
    for path in sorted((ROOT / "Breath of Fire IV").rglob("*")):
        if not path.is_file():
            continue
        entry = {"path": path.relative_to(ROOT).as_posix(), "size": path.stat().st_size,
                 "sha256": hashes(path)["sha256"]}
        if path.parent.name == "DAT":
            try:
                entry["sections"] = dat_sections(path.read_bytes())
            except ValueError as error:
                entry["error"] = str(error)
        manifest["pc_files"].append(entry)
    boot = next(e for e in catalog if e["path"] == "SYSTEM.CNF")
    manifest["system_cnf"] = image.read(boot["lba"], boot["size"]).decode("ascii")
    image.close()
    manifest["summary"] = {"ps1_emi": len(containers),
        "ps1_emi_parse_errors": sum("error" in x for x in containers),
        "ps1_signatures": dict(Counter(s["signature"] for x in containers for s in x.get("sections", []))),
        "pc_files": len(manifest["pc_files"]),
        "pc_dat": sum("sections" in x for x in manifest["pc_files"]),
        "pc_dat_parse_errors": sum("error" in x for x in manifest["pc_files"])}
    save(ROOT / "original/source_manifest.json", manifest)
    save(ROOT / "work/phase1/ps1_iso_catalog.json", catalog)
    save(ROOT / "work/phase1/ps1_emi_catalog.json", containers)
    print(json.dumps({"image": manifest["image"], "summary": manifest["summary"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()

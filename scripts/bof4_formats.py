"""Read-only helpers for this project's PS1 RAW image and PC DAT resources."""

from pathlib import Path
import struct


def u16(data, offset=0):
    return struct.unpack_from("<H", data, offset)[0]


def u32(data, offset=0):
    return struct.unpack_from("<I", data, offset)[0]


class RawImage:
    """ISO9660 reader restricted to single-extent Mode 2 Form 1 files."""

    def __init__(self, path):
        self.path = Path(path)
        self.handle = self.path.open("rb")
        self.sectors = self.path.stat().st_size // 2352
        if self.path.stat().st_size % 2352:
            raise ValueError("Image is not a whole number of RAW 2352 sectors")
        self.pvd = self.read(16, 2048)
        if self.pvd[:7] != b"\x01CD001\x01":
            raise ValueError("Expected ISO9660 primary volume descriptor")

    def close(self):
        self.handle.close()

    def read(self, lba, size):
        if lba < 0 or size < 0 or lba + (size + 2047) // 2048 > self.sectors:
            raise ValueError("RAW read outside image")
        out = bytearray()
        while size:
            self.handle.seek(lba * 2352)
            raw = self.handle.read(2352)
            if (len(raw) != 2352 or raw[:12] != b"\x00" + b"\xff" * 10 + b"\x00"
                    or raw[15] != 2 or raw[16:20] != raw[20:24] or raw[18] & 0x20):
                raise ValueError(f"Not a Mode 2 Form 1 sector at LBA {lba}")
            count = min(size, 2048)
            out.extend(raw[24:24 + count])
            size -= count
            lba += 1
        return bytes(out)

    def catalog(self):
        files = []
        visited = set()

        def walk(record, prefix):
            extent, length = u32(record, 2), u32(record, 10)
            if (extent, length) in visited:
                raise ValueError("Repeated ISO directory extent")
            visited.add((extent, length))
            data = self.read(extent, length)
            offset = 0
            while offset < len(data):
                count = data[offset]
                if not count:
                    offset = (offset // 2048 + 1) * 2048
                    continue
                entry = data[offset:offset + count]
                if len(entry) != count or count < 34 or 33 + entry[32] > count:
                    raise ValueError("Invalid ISO directory record")
                if u32(entry, 2) != int.from_bytes(entry[6:10], "big") or u32(entry, 10) != int.from_bytes(entry[14:18], "big"):
                    raise ValueError("ISO little/big endian metadata disagree")
                offset += count
                name = entry[33:33 + entry[32]]
                if name in (b"\x00", b"\x01"):
                    continue
                name = name.decode("ascii").split(";")[0]
                if name in (".", "..") or "/" in name or "\\" in name:
                    raise ValueError("Unsafe ISO filename")
                path = f"{prefix}/{name}".lstrip("/")
                if entry[25] & 0x80:
                    raise ValueError("Multi-extent file unsupported")
                if entry[25] & 2:
                    walk(entry, path)
                else:
                    files.append({"path": path, "lba": u32(entry, 2), "size": u32(entry, 10), "flags": entry[25]})

        walk(self.pvd[156:156 + self.pvd[156]], "")
        return files


def emi_sections(data):
    if data[8:16] != b"MATH_TBL":
        raise ValueError("EMI MATH_TBL signature missing")
    count = u32(data)
    if count > 127 or 16 + count * 16 > min(2048, len(data)):
        raise ValueError("Invalid EMI section count")
    start = 2048
    sections = []
    for index in range(count):
        toc = 16 + index * 16
        size = u32(data, toc)
        if start + size > len(data):
            raise ValueError(f"EMI section {index} outside file")
        sections.append({"index": index, "offset": start, "size": size,
                         "signature": data[toc + 4:toc + 8].hex(),
                         "metadata": data[toc:toc + 16].hex()})
        start += (size + 2047) // 2048 * 2048
    return sections


def dat_sections(data):
    """PC DAT: first payload offset also gives the 16-byte directory size."""
    start = u32(data)
    if start < 16 or start % 16 or start > len(data):
        raise ValueError("Invalid PC DAT directory size")
    sections = []
    end = start
    for index in range(start // 16):
        offset, size, flags, address = struct.unpack_from("<4I", data, index * 16)
        if offset != end or offset + size > len(data):
            raise ValueError(f"PC DAT section {index} overlap/gap/outside file")
        sections.append({"index": index, "offset": offset, "size": size,
                         "flags": f"{flags:08x}", "address": f"{address:08x}"})
        end = offset + size
    if end != len(data):
        raise ValueError("Unaccounted bytes after PC DAT sections")
    return sections

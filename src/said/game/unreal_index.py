"""Full-directory, path-hash PAK v11 indexes. No sparse or encrypted inputs."""
import hashlib
import struct

from said.game.loose_assets import _safe

MASK = (1 << 64) - 1


def path_hash(name, seed):
    value = (0xcbf29ce484222325 + seed) & MASK
    for byte in name.lower().encode("utf-16-le"):
        value = ((value ^ byte) * 0x100000001b3) & MASK
    return value


class Cursor:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def unpack(self, fmt):
        try:
            values = struct.unpack_from(fmt, self.data, self.pos)
        except struct.error as exc:
            raise ValueError("Truncated Unreal index") from exc
        self.pos += struct.calcsize(fmt)
        return values

    def number(self, small=True):
        return self.unpack("<I" if small else "<Q")[0]

    def text(self):
        from said.game.unrealpak_assets import _fstring

        name, self.pos = _fstring(self.data, self.pos, len(self.data))
        if "\ufffd" in name or "\0" in name or ":" in name:
            raise ValueError("Invalid Unreal path")
        return name

    def finish(self):
        if self.pos != len(self.data):
            raise ValueError("Unexpected Unreal index size")


def _compact(cur, end):
    bits = cur.number()
    method = (bits >> 23) & 63
    count = (bits >> 6) & 65535
    if bits & (1 << 22) or bool(method) != bool(count):
        raise ValueError("Encrypted or unsupported compact entry")
    if bits & 63 == 63:
        cur.number()
    offset = cur.number(bits & (1 << 31))
    usize = cur.number(bits & (1 << 30))
    size = cur.number(bits & (1 << 29)) if method else usize
    span = 53 + (4 + 16 * count if method else 0)
    if offset + span + size > end:
        raise ValueError("Compact entry outside payload")
    blocks = []
    pos = span
    for _ in range(count):
        length = size if count == 1 else cur.number()
        if not length or pos + length > span + size:
            raise ValueError("Bad compressed block")
        blocks.append((pos, pos + length))
        pos += length
    if count and pos != span + size:
        raise ValueError("Bad compression length")
    return {"offset": offset, "size": size, "usize": usize, "method": method, "blocks": blocks,
            "encrypted": False, "span": span, "sha1": None}


def read(stream, footer, data, binding, limit, max_count):
    if not footer["valid_index"] or len(footer["names"]) != 5:
        raise ValueError("Bad PAK v11 index")
    main = Cursor(data)
    mount = main.text()
    count, seed = main.unpack("<IQ")
    if count > max_count:
        raise ValueError("Too many PAK entries")
    position = footer["offset"] + len(data)
    sections = []
    budget = limit - len(data)
    for _ in range(2):
        present, where, size, digest = main.unpack("<IQQ20s")
        if (present != 1 or where != position or size > budget
                or where + size > footer["footer_start"]):
            raise ValueError("Expected bounded contiguous full secondary indexes")
        stream.seek(where)
        section = stream.read(size)
        if len(section) != size or hashlib.sha1(section).digest() != digest:
            raise ValueError("PAK secondary index digest mismatch")
        sections.append(Cursor(section))
        binding.update(section)
        budget -= size
        position += size
    if position != footer["footer_start"]:
        raise ValueError("Unexpected data after secondary indexes")
    footer.update(index_pin=binding.hexdigest(), index_end=position, path_seed=seed)
    table_size = main.number()
    if main.pos + table_size + 4 != len(data):
        raise ValueError("Unexpected compact table size")
    table = Cursor(memoryview(data)[main.pos:main.pos + table_size])
    main.pos += table_size
    if main.number():
        raise ValueError("Non-compact entries are unsupported")
    records = {}
    ranges = []
    for _ in range(count):
        loc = table.pos
        record = _compact(table, footer["offset"])
        records[loc] = record
        ranges.append((record["offset"], record["offset"] + record["span"] + record["size"]))
    table.finish()
    ranges.sort()
    if any(ranges[i][0] < ranges[i - 1][1] for i in range(1, count)):
        raise ValueError("Overlapping PAK payloads")
    paths, directories = sections
    if paths.number() != count:
        raise ValueError("Wrong path count")
    lookup = {}
    for _ in range(count):
        key, loc = paths.unpack("<QI")
        if key in lookup or loc not in records:
            raise ValueError("Bad path hash or entry offset")
        lookup[key] = loc
    if paths.number():
        raise ValueError("Pruned indexes are unsupported")
    paths.finish()
    prefix = [part for part in mount.replace("\\", "/").split("/") if part not in ("", ".", "..")]
    rows = []
    seen = set()
    folders = directories.number()
    if folders > max_count:
        raise ValueError("Too many directories")
    for _ in range(folders):
        directory = directories.text()
        if (directory.casefold() in seen or not directory.endswith("/")
                or (directory != "/" and not _safe(directory[:-1]))):
            raise ValueError("Invalid PAK directory")
        seen.add(directory.casefold())
        children = directories.number()
        if children > len(records):
            raise ValueError("Too many directory entries")
        for _ in range(children):
            filename = directories.text()
            if "/" in filename or not _safe(filename):
                raise ValueError("Invalid PAK filename")
            raw = filename if directory == "/" else directory + filename
            loc = directories.number()
            if loc not in records or lookup.pop(path_hash(raw, seed), None) != loc:
                raise ValueError("PAK path and directory indexes disagree")
            rows.append(("/".join([*prefix, raw]), raw, records.pop(loc)))
    directories.finish()
    if records or lookup:
        raise ValueError("Incomplete PAK directory")
    return rows


def encode(base, prefix, seed, files, string):
    """Return the main and two secondary sections for uncompressed voice data."""
    table = bytearray()
    paths = bytearray(struct.pack("<I", len(files)))
    folders = {"/": {}}
    hashes = set()
    for raw, offset, size in files:
        key = path_hash(raw, seed)
        if key in hashes:
            raise ValueError("PAK hash collision")
        hashes.add(key)
        paths += struct.pack("<QI", key, len(table))
        directory, _, filename = raw.rpartition("/")
        parent = ""
        if directory:
            for part in directory.split("/"):
                parent += part + "/"
                folders.setdefault(parent, {})
        folders[parent or "/"][filename] = len(table)
        table += struct.pack("<III", 0xe0000000, offset, size)
    paths += bytes(4)
    tree = bytearray(struct.pack("<I", len(folders)))
    for directory, children in sorted(folders.items()):
        tree += string(directory) + struct.pack("<I", len(children))
        for filename, loc in sorted(children.items()):
            tree += string(filename) + struct.pack("<I", loc)
    main = bytearray(prefix + struct.pack("<Q", seed))
    start = base + len(main) + 2 * struct.calcsize("<IQQ20s") + 8 + len(table)
    for section in (paths, tree):
        main += struct.pack("<IQQ20s", 1, start, len(section), hashlib.sha1(section).digest())
        start += len(section)
    main += struct.pack("<I", len(table)) + table + bytes(4)
    return main, (paths, tree)

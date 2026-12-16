"""Bounded read-only ISO 9660 primary volume. No mounts or executable content."""
from collections import deque

BLOCK = 2048
MAX_ENTRIES = 200_000
MAX_DIRECTORY_BYTES = 64 * 1024**2


def check(ok):
    if not ok:
        raise ValueError("invalid_disc_structure")


def read_at(stream, offset, length):
    stream.seek(offset)
    data = stream.read(length)
    check(len(data) == length)
    return data


def both(buf, start, width=4):
    a = int.from_bytes(buf[start:start+width], "little")
    b = int.from_bytes(buf[start+width:start+2*width], "big")
    check(a == b)
    return a


def record(buf, limit):
    check(len(buf) >= 34 and buf[0] == len(buf) and buf[1] == 0)
    check(not buf[26] and not buf[27] and not (buf[25] & 0xFC))
    check(both(buf, 28, 2) == 1)
    n = buf[32]
    check(n > 0 and 33+n <= len(buf))
    where = both(buf, 2)*BLOCK
    length = both(buf, 10)
    check(where + length <= limit and (length == 0 or where >= 16*BLOCK))
    return buf[33:33+n], where, length, bool(buf[25] & 2)


def iter_files(stream, size):
    primary = None
    for i in range(16, 80):
        block = read_at(stream, i*BLOCK, BLOCK)
        if block[1:6] != b"CD001" or block[6] != 1:
            raise ValueError("unsupported_disc_format")
        if block[0] == 1:
            check(primary is None)
            primary = block
        if block[0] == 255:
            break
    else:
        raise ValueError("unterminated_volume")
    check(primary is not None and both(primary, 128, 2) == BLOCK)
    limit = both(primary, 80)*BLOCK
    check((i+1)*BLOCK <= limit <= size)
    name, offset, count, directory = record(primary[156:190], limit)
    check(directory and name == b"\0")
    todo = deque([("", offset, count)])
    seen = set()
    entries = total = 0
    while todo:
        prefix, start, length = todo.popleft()
        total += length
        check(length > 0 and total <= MAX_DIRECTORY_BYTES and start not in seen)
        check(prefix.count("/") < 32 and len(prefix) <= 1024)
        seen.add(start)
        pos = 0
        while pos < length:
            sector = read_at(stream, start+pos, min(BLOCK, length-pos))
            pos += len(sector)
            j = 0
            while j < len(sector) and sector[j]:
                n = sector[j]
                raw, offset, count, directory = record(sector[j:j+n], limit)
                j += n
                if raw in (b"\0", b"\1"):
                    check(directory)
                    continue
                entries += 1
                check(entries <= MAX_ENTRIES)
                part = raw.decode("ascii")
                if part.endswith(";1") and not directory:
                    part = part[:-2].removesuffix(".")
                check(part not in ("", ".", "..") and "/" not in part and "\\" not in part)
                path = prefix + part
                if directory:
                    todo.append((path+"/", offset, count))
                else:
                    yield path, offset, count

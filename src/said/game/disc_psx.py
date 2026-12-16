"""Profile-bound raw MODE2 track and separate CDDA. Expose data and intact XA sectors."""
from contextlib import contextmanager
import hashlib
import os
import re

from ..core.pack_catalog import plain_path
from ..core.packs import PackStore
from .disc_iso import BLOCK, both, iter_files, read_at

RAW = 2352
SYNC = b"\0" + b"\xff" * 10 + b"\0"
_LAYOUT = ("FILE", "TRACK 01 MODE2/2352", "INDEX 01 00:00:00", "FILE",
           "TRACK 02 AUDIO", "INDEX 00 00:00:00", "INDEX 01 00:02:00")


def paths(cue):
    from .disc import checked_name

    if plain_path(cue).st_size > 16384:
        raise ValueError("invalid_cue")
    with cue.open("rb") as f:
        raw = f.read(16385)
    lines = [line.strip() for line in raw.decode("utf-8-sig").splitlines() if line.strip()]
    if len(lines) != len(_LAYOUT):
        raise ValueError("invalid_cue")
    tracks = []
    for expected, line in zip(_LAYOUT, lines, strict=True):
        if expected != "FILE":
            if " ".join(line.upper().split()) != expected:
                raise ValueError("invalid_cue")
            continue
        match = re.fullmatch(r'FILE\s+"([^"/\\]+\.bin)"\s+BINARY', line, re.I)
        if not match:
            raise ValueError("invalid_cue")
        checked_name(match[1])
        tracks.append(cue.parent / match[1])
    if os.path.samestat(*(plain_path(path) for path in tracks)):
        raise ValueError("invalid_cue")
    return tracks


class Track:
    """Logical Form1 view, with a second virtual range for bit-exact raw sector reads."""

    def __init__(self, stream, size, audio_size):
        self.stream = stream
        self.end = size // RAW * BLOCK
        self.size = self.end + size
        self.audio_size = audio_size
        self.position = 0

    def seek(self, offset):
        if not 0 <= offset <= self.size:
            raise ValueError("invalid_disc_entry")
        self.position = offset

    def read(self, length):
        if length < 0 or self.position + length > self.size:
            raise ValueError("invalid_disc_entry")
        if self.position >= self.end:
            data = read_at(self.stream, self.position - self.end, length)
            self.position += length
            return data
        if self.position + length > self.end:
            raise ValueError("invalid_disc_entry")
        chunks = bytearray()
        while len(chunks) < length:
            lba, skip = divmod(self.position, BLOCK)
            sector = read_at(self.stream, lba * RAW, RAW)
            if (sector[:12] != SYNC or sector[15] != 2 or sector[16:20] != sector[20:24]
                    or sector[18] & 0x20):
                raise ValueError("invalid_form1_sector")
            n = min(length - len(chunks), BLOCK - skip)
            chunks.extend(sector[24 + skip:24 + skip + n])
            self.position += n
        return bytes(chunks)

    def entries(self, serial):
        declared = both(read_at(self, 16 * BLOCK + 80, 8), 0) * BLOCK
        if declared != self.end + self.audio_size // RAW * BLOCK:
            raise ValueError("invalid_psx_volume")
        files = []
        # Directories and the volume descriptors must be on the data track.
        class Data:
            def seek(_, offset):
                self.seek(offset)

            def read(_, count):
                if self.position + count > self.end:
                    raise ValueError("invalid_psx_directory")
                return self.read(count)

        for name, pos, size in iter_files(Data(), declared):
            if (name == "ZNULL.DAT" and pos == self.end + 150 * BLOCK and pos + size == declared):
                continue  # Disc TOC placeholder for track 2, never a data asset.
            if pos + size > self.end:
                raise ValueError("invalid_psx_extent")
            if name.upper().endswith(".XA"):
                if size % BLOCK:
                    raise ValueError("unaligned_xa")
                pos, size = self.end + pos // BLOCK * RAW, size // BLOCK * RAW
            files.append((name, pos, size))
        if not any(path == serial for path, _, _ in files):
            raise ValueError("disc_changed")
        return files


@contextmanager
def open_cue(cue):
    from .disc import stamp

    data, audio = paths(cue)
    before = [stamp(plain_path(p)) for p in (cue, data, audio)]
    sizes = [item[2] for item in before[1:]]
    if any(n <= 0 or n % RAW or n > 1024**3 for n in sizes):
        raise ValueError("invalid_psx_size")
    with data.open("rb") as first, audio.open("rb") as second:
        def identity():
            hashes = []
            for stream, expected in zip((first, second), before[1:], strict=True):
                # Windows fstat and path stat can disagree about ctime. Compare
                # path timestamps separately and verify both full payloads.
                if stamp(os.fstat(stream.fileno()))[:4] != expected[:4]:
                    raise ValueError("disc_changed")
                stream.seek(0)
                hashes.append(hashlib.file_digest(stream, "sha256").hexdigest())
            return hashes

        pins = identity()
        matches = [p for p in PackStore().game_signatures(psx=True)
                   if p["hashes"] == pins and p["audio_bytes"] == sizes[1]]
        if len(matches) != 1:
            raise ValueError("unverified_psx_disc")
        yield Track(first, *sizes), matches[0]
        if (identity() != pins or paths(cue) != [data, audio]
                or before != [stamp(plain_path(p)) for p in (cue, data, audio)]):
            raise ValueError("disc_changed")

"""Native LOCRES v0-v2 codec preserving ordered entries and stored hashes.

Unedited documents retain their original bytes, including string-pool layout
and per-string encoding. Edited output is checked through a semantic round
trip. Source files are read-only; save requires a separate destination.
"""
from __future__ import annotations
import shutil
import struct
import zlib
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
MAGIC = bytes((14, 20, 116, 117, 103, 74, 3, 252, 74, 21, 144, 157, 195, 55, 127, 27))
MAX_LOCRES_BYTES = 256 * 1024 * 1024
MAX_LOCRES_ENTRIES = 2000000

class LocresVersion(IntEnum):
    LEGACY = 0
    COMPACT = 1
    OPTIMIZED = 2
    OPTIMIZED_CITY_HASH64_UTF16 = 3

class LocresError(ValueError):
    pass

def str_crc32(text: str) -> int:
    return zlib.crc32(text.encode('utf-32-le')) & 4294967295

@dataclass
class LocresEntry:
    key: str
    value: str
    key_hash: int = 0
    source_string_hash: int = 0

    def with_value(self, value: str) -> 'LocresEntry':
        return LocresEntry(self.key, value, self.key_hash, self.source_string_hash)

@dataclass
class LocresFile:
    version: LocresVersion = LocresVersion.OPTIMIZED
    namespaces: list[tuple[str, int, list[LocresEntry]]] = field(default_factory=list)
    source_path: Path | None = None
    legacy_dialect: str = 'engine'
    wide_strings: bool = False
    _original_bytes: bytes | None = field(default=None, repr=False)
    _original_state: tuple | None = field(default=None, repr=False)

    def _state(self):
        return (int(self.version), self.legacy_dialect, self.wide_strings,
                tuple((name, checksum, tuple((e.key, e.value, e.key_hash, e.source_string_hash)
                                            for e in entries))
                      for name, checksum, entries in self.namespaces))

    @classmethod
    def from_bytes(cls, data: bytes, *, source_path: Path | None = None):
        document = cls._decode_bytes(data, source_path=source_path)
        document._original_bytes = bytes(data)
        document._original_state = document._state()
        return document

    @classmethod
    def load(cls, path: str | Path) -> 'LocresFile':
        path = Path(path)
        size = path.stat().st_size
        if size > MAX_LOCRES_BYTES:
            raise LocresError(f'{path.name} is larger than the supported {MAX_LOCRES_BYTES} bytes')
        return cls.from_bytes(path.read_bytes(), source_path=path)

    @classmethod
    def _decode_bytes(cls, data: bytes, *, source_path: Path | None=None) -> 'LocresFile':
        if data[:len(MAGIC)] != MAGIC:
            return cls._read_legacy(data, source_path=source_path)
        reader = _Reader(data)
        reader.skip(len(MAGIC))
        raw_version = reader.uint8()
        if raw_version not in (1, 2):
            raise LocresError(f"Unsupported LOCRES version {raw_version}; supported: 0, 1, 2")
        try:
            version = LocresVersion(raw_version)
        except ValueError as error:
            raise LocresError(f'unknown .locres version {raw_version}') from error
        offset = reader.int64()
        if offset < 0 or offset > len(data):
            raise LocresError('the string array offset points outside the file')
        if version >= LocresVersion.OPTIMIZED:
            reader.int32()
        namespace_count = reader.int32()
        if namespace_count < 0 or namespace_count > MAX_LOCRES_ENTRIES:
            raise LocresError('implausible namespace count, is this a .locres?')
        hashed = version >= LocresVersion.OPTIMIZED
        indexed: list[tuple[str, int, list[tuple[LocresEntry, int]]]] = []
        for _ in range(namespace_count):
            namespace_hash = reader.uint32() if hashed else 0
            namespace = reader.string()
            key_count = reader.int32()
            if key_count < 0 or key_count > MAX_LOCRES_ENTRIES:
                raise LocresError(f'implausible key count in namespace {namespace!r}')
            rows: list[tuple[LocresEntry, int]] = []
            for _ in range(key_count):
                key_hash = reader.uint32() if hashed else 0
                key = reader.string()
                stored = reader.uint32()
                if hashed:
                    source_hash = stored
                else:
                    key_hash, source_hash = (stored, 0)
                rows.append((LocresEntry(key, '', key_hash, source_hash), reader.int32()))
            indexed.append((namespace, namespace_hash, rows))
        strings, array_reader = _read_string_array_at(data, offset, reader.position, version)
        wide = reader.wide_strings + array_reader.wide_strings > reader.narrow_strings + array_reader.narrow_strings
        namespaces: list[tuple[str, int, list[LocresEntry]]] = []
        for namespace, namespace_hash, rows in indexed:
            entries: list[LocresEntry] = []
            for entry, index in rows:
                if not 0 <= index < len(strings):
                    raise LocresError(f'key {namespace}/{entry.key} points at string {index} of {len(strings)}')
                entries.append(entry.with_value(strings[index]))
            namespaces.append((namespace, namespace_hash, entries))
        return cls(version=version, namespaces=namespaces, source_path=source_path, wide_strings=wide)

    @classmethod
    def _read_legacy(cls, data: bytes, *, source_path: Path | None) -> 'LocresFile':
        for dialect in ('engine', 'lua'):
            reader = _Reader(data)
            try:
                namespaces = _read_legacy_namespaces(reader, dialect)
            except LocresError:
                continue
            if reader.position == len(data):
                return cls(version=LocresVersion.LEGACY, namespaces=namespaces, source_path=source_path, legacy_dialect=dialect, wide_strings=reader.wide_strings > reader.narrow_strings)
        reader = _Reader(data)
        _read_legacy_namespaces(reader, 'engine')
        raise LocresError(f'{len(data) - reader.position} byte(s) left after the last entry, neither a version 0 .locres nor the Lua dialect')

    def entries(self) -> list[tuple[str, LocresEntry]]:
        return [(namespace, entry) for namespace, _, entries in self.namespaces for entry in entries]

    def as_mapping(self) -> dict[tuple[str, str], str]:
        mapping: dict[tuple[str, str], str] = {}
        for namespace, entry in self.entries():
            mapping.setdefault((namespace, entry.key), entry.value)
        return mapping

    def get(self, key: str, namespace: str | None=None) -> str | None:
        for candidate_namespace, entry in self.entries():
            if entry.key == key and (namespace is None or candidate_namespace == namespace):
                return entry.value
        return None

    def find(self, needle: str, *, limit: int=50) -> list[tuple[str, str, str]]:
        lowered = needle.casefold()
        hits: list[tuple[str, str, str]] = []
        for namespace, entry in self.entries():
            if lowered in entry.key.casefold() or lowered in entry.value.casefold():
                hits.append((namespace, entry.key, entry.value))
                if len(hits) >= limit:
                    break
        return hits

    def set_string(self, key: str, value: str, namespace: str | None=None) -> int:
        changed = 0
        for index, (candidate_namespace, namespace_hash, entries) in enumerate(self.namespaces):
            if namespace is not None and candidate_namespace != namespace:
                continue
            updated = list(entries)
            for position, entry in enumerate(updated):
                if entry.key == key and entry.value != value:
                    updated[position] = entry.with_value(value)
                    changed += 1
            if changed:
                self.namespaces[index] = (candidate_namespace, namespace_hash, updated)
        return changed

    def add_entry(self, namespace: str, key: str, value: str, *, source_string: str | None=None) -> None:
        if self.version >= LocresVersion.OPTIMIZED_CITY_HASH64_UTF16:
            raise LocresError("version 3 hashes keys with CityHash64 over UTF-16, which this module does not compute; edit existing keys or add the key with the engine's own tooling")
        entry = LocresEntry(key=key, value=value, key_hash=str_crc32(key) if self.version >= LocresVersion.COMPACT else 0, source_string_hash=str_crc32(source_string if source_string is not None else value) if self.version != LocresVersion.COMPACT else 0)
        for index, (candidate_namespace, namespace_hash, entries) in enumerate(self.namespaces):
            if candidate_namespace == namespace:
                self.namespaces[index] = (candidate_namespace, namespace_hash, [*entries, entry])
                return
        namespace_hash = str_crc32(namespace) if self.version >= LocresVersion.OPTIMIZED else 0
        self.namespaces.append((namespace, namespace_hash, [entry]))

    def apply(self, edits: dict[str, str] | dict[tuple[str, str], str]) -> tuple[int, list[str]]:
        changed = 0
        unknown: list[str] = []
        for target, value in edits.items():
            namespace, key = target if isinstance(target, tuple) else (None, target)
            hits = self.set_string(key, value, namespace)
            if hits == 0 and self.get(key, namespace) != value:
                unknown.append(f'{namespace}/{key}' if namespace else key)
            changed += hits
        return (changed, unknown)

    def to_bytes(self) -> bytes:
        if self.version not in (LocresVersion.LEGACY, LocresVersion.COMPACT, LocresVersion.OPTIMIZED):
            raise LocresError(f"Unsupported LOCRES version {int(self.version)}")
        if self._original_bytes is not None and self._state() == self._original_state:
            return self._original_bytes
        if self.version == LocresVersion.LEGACY:
            wide = self.wide_strings
            body = struct.pack('<i', len(self.namespaces))
            for namespace, _, entries in self.namespaces:
                body += _write_string(namespace, wide=wide) + struct.pack('<i', len(entries))
                for entry in entries:
                    body += _write_string(entry.key, wide=wide)
                    body += struct.pack('<I', entry.source_string_hash & 4294967295)
                    if self.legacy_dialect == 'lua':
                        body += struct.pack('<i', -1)
                    body += _write_string(entry.value, wide=wide)
            return body
        index_of: dict[str, int] = {}
        strings: list[str] = []
        refcounts: list[int] = []
        for _, entry in self.entries():
            index = index_of.get(entry.value)
            if index is None:
                index = len(strings)
                index_of[entry.value] = index
                strings.append(entry.value)
                refcounts.append(0)
            refcounts[index] += 1
        body = b''
        if self.version >= LocresVersion.OPTIMIZED:
            body += struct.pack('<i', sum((len(entries) for _, _, entries in self.namespaces)))
        body += struct.pack('<i', len(self.namespaces))
        hashed = self.version >= LocresVersion.OPTIMIZED
        wide = self.wide_strings
        for namespace, namespace_hash, entries in self.namespaces:
            if hashed:
                body += struct.pack('<I', namespace_hash & 4294967295)
            body += _write_string(namespace, wide=wide) + struct.pack('<i', len(entries))
            for entry in entries:
                if hashed:
                    body += struct.pack('<I', entry.key_hash & 4294967295)
                body += _write_string(entry.key, wide=wide)
                body += struct.pack('<I', (entry.source_string_hash if hashed else entry.key_hash) & 4294967295)
                body += struct.pack('<i', index_of[entry.value])
        array = struct.pack('<i', len(strings))
        for index, value in enumerate(strings):
            array += _write_string(value, wide=wide)
            if self.version >= LocresVersion.OPTIMIZED:
                array += struct.pack('<i', refcounts[index])
        header_size = len(MAGIC) + 1 + 8
        return MAGIC + bytes((int(self.version),)) + struct.pack('<q', header_size + len(body)) + body + array

    def save(self, path: str | Path | None=None, *, backup: bool=True) -> dict[str, object]:
        target = Path(path) if path is not None else self.source_path
        if target is None:
            raise LocresError('no path to save to')
        if self.source_path is not None and target.resolve() == self.source_path.resolve():
            raise LocresError('Source files are read-only; provide a new destination')
        payload = self.to_bytes()
        reloaded = LocresFile.from_bytes(payload)
        if reloaded.as_mapping() != self.as_mapping():
            raise LocresError('the written bytes do not read back as the same strings, refusing to save')
        backup_path: Path | None = None
        before = ''
        if target.exists():
            existing = target.read_bytes()
            before = f'{zlib.crc32(existing) & 4294967295:08x}'
            if backup:
                backup_path = target.with_suffix(target.suffix + '.bak')
                shutil.copy2(target, backup_path)
        target.write_bytes(payload)
        return {'path': str(target), 'backup': str(backup_path) if backup_path else None, 'version': int(self.version), 'namespaces': len(self.namespaces), 'entries': sum((len(entries) for _, _, entries in self.namespaces)), 'bytes': len(payload), 'crc32_before': before, 'crc32_after': f'{zlib.crc32(payload) & 4294967295:08x}'}

    def hash_agreement(self) -> dict[str, int]:
        checked = 0
        matched = 0
        for namespace, namespace_hash, entries in self.namespaces:
            if self.version >= LocresVersion.OPTIMIZED:
                checked += 1
                matched += int(str_crc32(namespace) == namespace_hash)
            if self.version >= LocresVersion.COMPACT:
                for entry in entries:
                    checked += 1
                    matched += int(str_crc32(entry.key) == entry.key_hash)
        return {'checked': checked, 'matched': matched, 'version': int(self.version)}

    def summary(self) -> dict[str, object]:
        entries = self.entries()
        return {'version': int(self.version), 'version_name': self.version.name.lower() + (f' ({self.legacy_dialect})' if self.version == LocresVersion.LEGACY else ''), 'namespaces': len(self.namespaces), 'entries': len(entries), 'distinct_strings': len({entry.value for _, entry in entries}), 'non_ascii_entries': sum((1 for _, entry in entries if not entry.value.isascii())), 'empty_entries': sum((1 for _, entry in entries if not entry.value)), 'hash_agreement': self.hash_agreement(), 'source': str(self.source_path) if self.source_path else None}

def _write_string(value: str, *, wide: bool=False) -> bytes:
    if not value:
        return struct.pack('<i', 0)
    if value.isascii() and (not wide):
        return struct.pack('<i', len(value) + 1) + value.encode('ascii') + b'\x00'
    encoded = value.encode('utf-16-le')
    return struct.pack('<i', -(len(encoded) // 2 + 1)) + encoded + b'\x00\x00'

class _Reader:

    def __init__(self, data: bytes, position: int=0) -> None:
        self.data = data
        self.position = position
        self.wide_strings = 0
        self.narrow_strings = 0

    def _take(self, count: int) -> bytes:
        end = self.position + count
        if count < 0 or end > len(self.data):
            raise LocresError('the file ends in the middle of a field')
        chunk = self.data[self.position:end]
        self.position = end
        return chunk

    def skip(self, count: int) -> None:
        self._take(count)

    def uint8(self) -> int:
        return self._take(1)[0]

    def int32(self) -> int:
        return struct.unpack('<i', self._take(4))[0]

    def uint32(self) -> int:
        return struct.unpack('<I', self._take(4))[0]

    def int64(self) -> int:
        return struct.unpack('<q', self._take(8))[0]

    def string(self) -> str:
        length = self.int32()
        if length == 0:
            return ''
        if length > 0:
            raw = self._take(length)
            if not raw.endswith(b'\x00'):
                raise LocresError('FString has no trailing NUL')
            self.narrow_strings += 1
            try:
                return raw[:-1].decode('utf-8')
            except UnicodeDecodeError as exc:
                raise LocresError('Invalid UTF-8 FString') from exc
        raw = self._take(-length * 2)
        if not raw.endswith(b'\x00\x00'):
            raise LocresError('FString has no trailing NUL')
        self.wide_strings += 1
        try:
            return raw[:-2].decode('utf-16-le')
        except UnicodeDecodeError as exc:
            raise LocresError('Invalid UTF-16 FString') from exc

def _read_legacy_namespaces(reader: '_Reader', dialect: str) -> list[tuple[str, int, list[LocresEntry]]]:
    namespace_count = reader.int32()
    if namespace_count < 0 or namespace_count > MAX_LOCRES_ENTRIES:
        raise LocresError('implausible namespace count, is this a .locres?')
    namespaces: list[tuple[str, int, list[LocresEntry]]] = []
    for _ in range(namespace_count):
        namespace = reader.string()
        key_count = reader.int32()
        if key_count < 0 or key_count > MAX_LOCRES_ENTRIES:
            raise LocresError(f'implausible key count in namespace {namespace!r}')
        entries: list[LocresEntry] = []
        for _ in range(key_count):
            key = reader.string()
            source_hash = reader.uint32()
            if dialect == 'lua':
                marker = reader.int32()
                if marker >= 0:
                    raise LocresError('Lua dialect with pooled strings is not supported')
            entries.append(LocresEntry(key, reader.string(), 0, source_hash))
        namespaces.append((namespace, 0, entries))
    return namespaces

def _read_string_array_at(data: bytes, offset: int, after_entries: int, version: LocresVersion) -> tuple[list[str], '_Reader']:
    for candidate in (offset, after_entries):
        if not 0 <= candidate < len(data):
            continue
        reader = _Reader(data, candidate)
        try:
            return (_read_string_array(reader, version), reader)
        except LocresError:
            continue
    raise LocresError('the localized string array is neither at the stated offset nor behind the entries')

def _read_string_array(reader: _Reader, version: LocresVersion) -> list[str]:
    count = reader.int32()
    if count < 0 or count > MAX_LOCRES_ENTRIES:
        raise LocresError('implausible string count in the localized string array')
    strings: list[str] = []
    for _ in range(count):
        strings.append(reader.string())
        if version >= LocresVersion.OPTIMIZED:
            reader.int32()
    return strings

def load_locres(path: str | Path) -> LocresFile:
    return LocresFile.load(path)

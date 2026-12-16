import struct

import pytest

from said.text import job as jobs
from said.text.locres import LocresError, LocresFile, LocresVersion, _Reader, _write_string


@pytest.mark.parametrize('version', [0, 1, 2])
@pytest.mark.parametrize('wide', [False, True])
def test_native_locres_job_roundtrip_preserves_duplicates_and_hashes(tmp_path, version, wide):
    document = LocresFile(version=LocresVersion(version), wide_strings=wide)
    document.add_entry('menu', 'a', 'First')
    document.add_entry('menu', 'b', 'Other')
    document.add_entry('menu', 'a', 'First')
    source = tmp_path / 'source.locres'
    document.save(source, backup=False)
    original = source.read_bytes()
    job = tmp_path / 'job'
    jobs.create_job(job, source, 'locres', 'en', 'fr')
    target = tmp_path / 'unchanged.locres'
    receipt = jobs.export(job, target)
    assert target.read_bytes() == original
    assert receipt['roundtrip_levels']['noop_byte_identical']
    assert receipt['roundtrip_levels']['independent_reader'] == 'not_checked'
    assert jobs.status(job)['entries'] == 2
    jobs.accept(job, {'menu/a': 'Replacement'}, 'reviewer')
    target = tmp_path / 'edited.locres'
    jobs.export(job, target)
    loaded = LocresFile.load(target)
    assert [entry.value for _, entry in loaded.entries()] == ['Replacement', 'Other', 'Replacement']
    assert loaded.hash_agreement() == document.hash_agreement()
    assert source.read_bytes() == original
    with pytest.raises(LocresError, match='read-only'):
        LocresFile.load(source).save(source)


def test_noop_preserves_unused_string_pool_entries():
    document = LocresFile(version=LocresVersion.COMPACT)
    document.add_entry('menu', 'a', 'First')
    raw = bytearray(document.to_bytes())
    offset = struct.unpack_from('<q', raw, 17)[0]
    struct.pack_into('<i', raw, offset, 2)
    raw.extend(_write_string('Unused pool member'))
    loaded = LocresFile.from_bytes(bytes(raw))
    assert loaded.to_bytes() == bytes(raw)
    assert loaded.get('a', 'menu') == 'First'
    loaded.set_string('a', 'Changed', 'menu')
    assert LocresFile.from_bytes(loaded.to_bytes()).get('a', 'menu') == 'Changed'


def test_noop_preserves_mixed_string_encodings():
    raw = (struct.pack('<i', 1) + _write_string('menu') + struct.pack('<i', 1) +
           _write_string('a', wide=True) + struct.pack('<I', 123) + _write_string('First'))
    assert LocresFile.from_bytes(raw).to_bytes() == raw


def test_unsupported_version_and_truncated_data_fail_closed():
    document = LocresFile(version=LocresVersion.COMPACT)
    document.add_entry('menu', 'a', 'First')
    raw = bytearray(document.to_bytes())
    raw[16] = 3
    with pytest.raises(LocresError, match='Unsupported LOCRES version'):
        LocresFile.from_bytes(bytes(raw))
    with pytest.raises(LocresError):
        LocresFile.from_bytes(document.to_bytes()[:-3])


@pytest.mark.parametrize('raw', [struct.pack('<i', 2) + b'AX', struct.pack('<i', -1) + b'AB',
                               struct.pack('<i', 2) + b'\xff\x00'])
def test_malformed_string_encodings_fail_closed(raw):
    with pytest.raises(LocresError):
        _Reader(raw).string()

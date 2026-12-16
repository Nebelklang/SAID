import json
from pathlib import Path

import pytest

from said.core.jobs import read_json
from said.core.provenance import hash_file
from said.text import job as jobs
from said.text.migration import PATHS


def legacy_job(tmp_path):
    source = tmp_path / 'source.json'
    source.write_text(json.dumps({'menu/a': 'Open {0}'}), encoding='utf-8')
    fixture = json.loads((Path(__file__).parent / 'fixtures/locales/de/legacy-text-job.json').read_text(encoding='utf-8'))
    fixture = json.loads(json.dumps(fixture).replace('__SOURCE__', str(source).replace('\\', '\\\\')).replace('__HASH__', hash_file(source)))
    job = tmp_path / 'job'
    for relative, value in fixture.items():
        target = job / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(value), encoding='utf-8')
    return job, source, {relative: (job / relative).read_bytes() for relative in fixture}


def test_legacy_read_is_nonmutating_and_explicit_migration_preserves_originals(tmp_path):
    job, source, originals = legacy_job(tmp_path)
    assert jobs.status(job)['translated'] == 1
    assert jobs.check(job)['ok']
    assert jobs.config(job)['source']['path'] == str(source)
    assert jobs.rows(job)[0]['source'] == 'Open {0}'
    assert all((job / relative).read_bytes() == raw for relative, raw in originals.items())
    assert not (job / 'migration').exists()
    result = jobs.migrate_job(job)
    assert result['status'] == 'migrated'
    assert read_json(job / PATHS['config'])['schema'] == 'said.text.job.v1'
    assert len(result['preserved']) == len(originals)
    for relative, raw in originals.items():
        assert (job / 'migration/original' / relative).read_bytes() == raw
    assert jobs.migrate_job(job)['status'] == 'unchanged'
    assert jobs.check(job)['ok']
    assert jobs.answers(job)[0]['scope'] == {'kind': 'term', 'source': 'Open {0}'}
    assert jobs.accept(job, {'menu/a': 'Unlock {0}'}, 'reviewer')['unchanged'] == ['menu/a']
    jobs.export(job, tmp_path / 'out.json')
    assert read_json(tmp_path / 'out.json') == {'menu/a': 'Unlock {0}'}


def test_legacy_mutation_migrates_before_writing_new_receipts(tmp_path):
    job, _, originals = legacy_job(tmp_path)
    jobs.accept(job, {'menu/a': 'Unlock {0}'}, 'reviewer')
    assert read_json(job / PATHS['config'])['schema'] == 'said.text.job.v1'
    assert (job / 'migration/original/text-job.json').read_bytes() == originals['text-job.json']


def test_migration_refuses_conflicting_new_receipt(tmp_path):
    job, _, originals = legacy_job(tmp_path)
    destination = job / PATHS['translations']
    destination.parent.mkdir(parents=True)
    destination.write_text('{"translations":{"other":{"text":"Different"}}}', encoding='utf-8')
    before = destination.read_bytes()
    with pytest.raises(ValueError, match='destination differs'):
        jobs.migrate_job(job)
    assert destination.read_bytes() == before
    assert (job / 'text-job.json').read_bytes() == originals['text-job.json']

    from said.ui.progress import snapshot
    from said.ui.workspaces import Workspace

    progress = snapshot(Workspace(job), {"state": "unmeasured"})
    rows = {row["stage"]: row for row in progress["stages"]}
    original_paths = {relative.split("-", 1)[0]: relative for relative in originals if "/" in relative}
    for stage_name, number in (("inventory", "01"), ("questions", "02"), ("translation", "03")):
        assert rows[stage_name]["receipt"] == original_paths[number] != PATHS["translations" if stage_name == "translation" else stage_name]
    assert rows["translation"]["done"] == 1
    assert rows["export"]["receipt"] == "04-export/receipt.json"
    assert rows["export"]["state"] == "missing"


def test_interrupted_migration_can_resume_without_touching_originals(tmp_path, monkeypatch):
    from said.text import migration
    job, _, originals = legacy_job(tmp_path)
    write = migration.write_receipt

    def fail(path, payload):
        if str(path).replace('\\', '/').endswith(PATHS['translations']):
            raise OSError('injected migration failure')
        return write(path, payload)

    monkeypatch.setattr(migration, 'write_receipt', fail)
    with pytest.raises(OSError, match='injected migration failure'):
        jobs.migrate_job(job)
    assert (job / 'text-job.json').read_bytes() == originals['text-job.json']
    monkeypatch.setattr(migration, 'write_receipt', write)
    assert jobs.migrate_job(job)['status'] == 'migrated'
    assert jobs.check(job)['ok']

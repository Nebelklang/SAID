import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from said.core.jobs import read_json
from said.text import job as jobs
from said.text.locres import LocresFile


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    return path


def setup_job(tmp_path, reference=True):
    source = put(tmp_path / 'source.json', {'menu/a': 'Open', 'menu/b': 'Open', 'menu/c': 'Fire {0}'})
    ref = put(tmp_path / 'reference.json', {'menu/a': 'Activate', 'menu/b': 'Unlock'}) if reference else None
    job = tmp_path / 'job'
    jobs.create_job(job, source, 'json', 'en-US', 'en-GB', ref)
    return job, source


def test_workflow_scope_precedence_rework_and_restart(tmp_path):
    job, source = setup_job(tmp_path)
    before_source = source.read_bytes()
    assert jobs.create_job(job, source, 'json', 'en-US', 'en-GB', tmp_path / 'reference.json')['status'] == 'existing'
    brief = jobs.briefing(job)
    assert [row['id'] for row in brief['entries']] == ['menu/c']
    question = brief['questions'][0]
    assert question['kind'] == 'ambiguous' and len(question['candidates']) == 2
    assert 'menu/a' in jobs.accept(job, {'menu/a': 'Activate'}, 'reviewer')['rejected']
    jobs.answer(job, question['question_id'], 'Activate', 'term', 'reviewer')
    before_answers = (job / 'answers.json').read_bytes()
    assert jobs.answer(job, question['question_id'], 'Activate', 'term', 'reviewer')['status'] == 'unchanged'
    assert (job / 'answers.json').read_bytes() == before_answers
    values = {'menu/a': 'Activate', 'menu/b': 'Activate', 'menu/c': 'Launch ⟦0⟧'}
    assert len(jobs.accept(job, values, 'reviewer')['accepted']) == 3
    jobs.answer(job, question['question_id'], 'Unlock', 'term', 'reviewer')
    assert jobs.status(job)['rework'] == 2
    assert {row['id'] for row in jobs.briefing(job)['entries']} == {'menu/a', 'menu/b'}
    with pytest.raises(jobs.TextJobError):
        jobs.export(job, tmp_path / 'invalid.json')
    jobs.answer(job, question['question_id'], 'Activate', {'kind': 'entry', 'ids': ['menu/a']}, 'reviewer')
    assert set(jobs.accept(job, {'menu/a': 'Activate', 'menu/b': 'Unlock'}, 'reviewer')['unchanged']) == {'menu/a'}
    result = subprocess.run([sys.executable, '-B', '-c',
        'import json,sys; from said.text.job import status; print(json.dumps(status(sys.argv[1])))', str(job)],
        capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['rework'] == 0
    target = tmp_path / 'out.json'
    assert jobs.export(job, target)['roundtrip']
    assert read_json(target) == {'menu/a': 'Activate', 'menu/b': 'Unlock', 'menu/c': 'Launch {0}'}
    assert source.read_bytes() == before_source
    with pytest.raises(jobs.TextJobError):
        jobs.export(job, target)
    put(source, {'changed': 'Changed'})
    assert not jobs.status(job)['source_fresh']
    assert not jobs.check(job)['ok']
    assert jobs.check(job)['errors'] == ['Source has changed']
    with pytest.raises(jobs.TextJobError, match='Source has changed'):
        jobs.accept(job, {}, 'reviewer')
    with pytest.raises(jobs.TextJobError, match='Source has changed'):
        jobs.export(job, tmp_path / 'stale.json')


def test_json_duplicate_ids_and_metadata_are_preserved(tmp_path):
    source = put(tmp_path / 'source.json', [
        {'id': 'a', 'text': 'First', 'extra': {'index': 1}},
        {'id': 'a', 'text': 'First'}, {'id': 'b', 'text': 'Other'}])
    job = tmp_path / 'job'
    jobs.create_job(job, source, 'json', 'en', 'fr')
    assert read_json(job / jobs.INVENTORY)['count'] == 2
    assert read_json(job / jobs.INVENTORY)['warnings']
    jobs.accept(job, {'a': 'Replacement'}, 'reviewer')
    jobs.export(job, tmp_path / 'out.json')
    assert read_json(tmp_path / 'out.json') == [
        {'id': 'a', 'text': 'Replacement', 'extra': {'index': 1}},
        {'id': 'a', 'text': 'Replacement'}, {'id': 'b', 'text': 'Other'}]
    raw = tmp_path / 'raw.json'
    raw.write_text('{"a":"One","a":"Two"}', encoding='utf-8')
    with pytest.raises(jobs.TextJobError, match='conflicting source'):
        jobs.create_job(tmp_path / 'conflict-job', raw, 'json', 'en', 'fr')


@pytest.mark.parametrize('field', ['source', 'fmt', 'source_language', 'target_language', 'profile', 'reference'])
def test_creation_checks_complete_configuration_identity(tmp_path, field):
    job, source = setup_job(tmp_path)
    args = dict(job=job, source=source, fmt='json', source_language='en-US',
                target_language='en-GB', reference=tmp_path / 'reference.json')
    if field == 'source':
        put(source, {'different': 'Different'})
    else:
        args[field] = {'fmt': 'locres', 'source_language': 'fr', 'target_language': 'ja',
                       'profile': 'unity', 'reference': None}[field]
    with pytest.raises(jobs.TextJobError, match='different configuration'):
        jobs.create_job(**args)


def test_accepted_token_masks_and_rejected_attempts_are_durable(tmp_path):
    job, _ = setup_job(tmp_path, False)
    result = jobs.accept(job, {'menu/c': 'Launch', 'unknown': 'Anything'}, 'reviewer')
    assert set(result['rejected']) == {'menu/c', 'unknown'}
    assert read_json(job / 'translations/rejected.json')['attempts'][0]['author'] == 'reviewer'
    result = jobs.accept(job, {'menu/c': 'Launch ⟦0⟧'}, 'reviewer')
    assert result['accepted']['menu/c']['text'] == 'Launch {0}'
    before = (job / jobs.TRANSLATIONS).read_bytes()
    assert jobs.accept(job, {'menu/c': 'Launch {0}'}, 'reviewer')['unchanged'] == ['menu/c']
    assert (job / jobs.TRANSLATIONS).read_bytes() == before
    assert jobs.briefing(job, 0)['entries'] == []


def test_failed_export_never_publishes_invalid_file(tmp_path, monkeypatch):
    job, source = setup_job(tmp_path, False)
    before = source.read_bytes()
    real_load = jobs._load_source

    def corrupted(path, fmt, **kwargs):
        rows, document = real_load(path, fmt, **kwargs)
        return (rows[:-1], document) if str(path).endswith('.part') else (rows, document)

    monkeypatch.setattr(jobs, '_load_source', corrupted)
    with pytest.raises(jobs.TextJobError, match='Roundtrip'):
        jobs.export(job, tmp_path / 'broken.json')
    assert not (tmp_path / 'broken.json').exists()
    assert not list(tmp_path.glob('*.part'))
    assert source.read_bytes() == before


def test_receipt_failure_quarantines_published_export(tmp_path, monkeypatch):
    job, _ = setup_job(tmp_path, False)
    write = jobs.write_receipt

    def fail(project, relative, payload):
        if relative == 'export/receipt.json':
            raise OSError('injected receipt failure')
        return write(project, relative, payload)

    monkeypatch.setattr(jobs, 'write_receipt', fail)
    with pytest.raises(jobs.TextJobError, match='injected receipt failure'):
        jobs.export(job, tmp_path / 'broken.json')
    assert not (tmp_path / 'broken.json').exists()
    assert (tmp_path / 'broken.json.rejected').is_file()


def test_export_cli_rejects_a_published_target_that_differs_from_the_roundtrip(tmp_path, monkeypatch, capsys):
    from said.cli import main
    from said.core.provenance import hash_file

    job, source = setup_job(tmp_path, False)
    original = source.read_bytes()
    target = tmp_path / "target.json"
    real_publish = jobs.atomic_new

    def change_after_publish(path, writer):
        real_publish(path, writer)
        path.write_bytes(b'{"synthetic": "swapped"}')

    with monkeypatch.context() as patch:
        patch.setattr(jobs, "atomic_new", change_after_publish)
        assert main(["text", "export", "--job", str(job), "--output", str(target)]) == 1
    assert "Published target" in json.loads(capsys.readouterr().out)["error"]["message"]
    assert not target.exists()
    assert not (job / "export/receipt.json").exists()
    assert target.with_name("target.json.rejected").is_file()
    assert source.read_bytes() == original

    target = tmp_path / "verified.json"
    assert main(["text", "export", "--job", str(job), "--output", str(target)]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["source_sha256"] == hash_file(source)
    assert receipt["target_sha256"] == hash_file(target)
    assert read_json(job / "export/receipt.json")["target_sha256"] == receipt["target_sha256"]


def test_export_cli_rejects_a_source_snapshot_that_differs_from_the_approved_bytes(tmp_path, monkeypatch, capsys):
    from said.cli import main

    job, source = setup_job(tmp_path, False)
    original = source.read_bytes()
    substituted = b'{"menu/a": "Swapped", "menu/b": "Open", "menu/c": "Fire {0}"}'
    target = tmp_path / "target.json"
    read_bytes, read_text = Path.read_bytes, Path.read_text

    def swap_bytes(path):
        return substituted if path == source else read_bytes(path)

    def swap_text(path, *args, **kwargs):
        return substituted.decode("utf-8") if path == source else read_text(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", swap_bytes)
        patch.setattr(Path, "read_text", swap_text)
        assert main(["text", "export", "--job", str(job), "--output", str(target)]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "stale"
    assert not target.exists()
    assert not (job / "export/receipt.json").exists()
    assert source.read_bytes() == original


def test_core_text_imports_are_standard_library_only():
    script = '''
import json,sys
import said.core.bible, said.text.job
forbidden = ("game_dubbing_pipeline", "numpy", "scipy", "soundfile", "torch", "psutil", "pydantic", "yaml")
print(json.dumps([name for name in sys.modules if name.split(".")[0] in forbidden]))
'''
    result = subprocess.run([sys.executable, '-S', '-B', '-c', script],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == []


def test_check_reports_unanswered_and_partially_answered_questions(tmp_path):
    job, _ = setup_job(tmp_path)
    question = jobs.briefing(job)['questions'][0]
    for remaining in (['menu/a', 'menu/b'], ['menu/b']):
        validation = jobs.check(job)
        assert not validation['ok']
        assert 'Unanswered questions' in '; '.join(validation['errors'])
        assert validation['questions'] == [{**question, 'ids': remaining}]
        assert validation['checks'] == {}
        jobs.answer(job, question['question_id'], 'Activate',
                    {'kind': 'entry', 'ids': ['menu/a']}, 'reviewer')
    jobs.answer(job, question['question_id'], 'Activate', 'term', 'reviewer')
    assert jobs.check(job)['ok']
    assert jobs.check(job)['questions'] == []


@pytest.mark.parametrize('fmt', ['json', 'locres'])
def test_export_blocks_questions_until_answered_in_fresh_cli_processes(tmp_path, fmt):
    source, reference = (tmp_path / f'{name}.{fmt}' for name in ('source', 'reference'))
    source_values = {'menu/a': 'Clear', 'menu/b': 'Clear'}
    reference_values = {'menu/a': 'Understood', 'menu/b': 'Empty'}
    for path, values in ((source, source_values), (reference, reference_values)):
        if fmt == 'json':
            put(path, values)
        else:
            document = LocresFile()
            for identifier, text in values.items():
                namespace, key = identifier.split('/')
                document.add_entry(namespace, key, text)
            document.save(path, backup=False)
    originals = source.read_bytes(), reference.read_bytes()
    job = tmp_path / 'job'

    def cli(*args):
        result = subprocess.run([sys.executable, '-S', '-B', '-m', 'said', 'text',
                                 *map(str, args)], capture_output=True, text=True, timeout=20)
        return result.returncode, json.loads(result.stdout)

    assert cli('init', '--job', job, '--source', source, '--reference', reference,
               '--format', fmt, '--source-language', 'en-US', '--target-language', 'en-GB')[0] == 0
    code, state = cli('status', '--job', job)
    assert code == 0
    assert (state['open_questions'], state['blocked'], state['translated']) == (1, 2, 0)
    target = tmp_path / f'localized.{fmt}'
    code, result = cli('export', '--job', job, '--output', target)
    assert code == 1, result
    assert result['error']['kind'] == 'validation'
    assert 'Unanswered questions' in result['error']['message']
    assert not target.exists()
    assert not target.with_name(target.name + '.rejected').exists()
    assert not (job / 'export/receipt.json').exists()
    assert not list(tmp_path.glob('*.part'))
    code, validation = cli('check', '--job', job)
    assert code == 1 and not validation['ok']
    question = validation['questions'][0]
    assert cli('answer', '--job', job, '--question', question['question_id'],
               '--value', 'Understood', '--scope', 'term', '--by', 'reviewer')[0] == 0
    translations = put(tmp_path / 'translations.json', dict.fromkeys(source_values, 'Understood'))
    assert cli('accept', '--job', job, '--file', translations, '--by', 'reviewer')[0] == 0
    code, validation = cli('check', '--job', job)
    assert code == 0 and validation['ok'] and validation['questions'] == []
    code, exported = cli('export', '--job', job, '--output', target)
    assert code == 0 and exported['roundtrip'] and target.is_file()
    actual, _ = jobs._load_source(target, fmt)
    assert {identifier: text for identifier, _, _, text in actual} == dict.fromkeys(source_values, 'Understood')
    assert (source.read_bytes(), reference.read_bytes()) == originals


def test_documented_export_command_parses():
    from said.cli import build_parser
    root = Path(__file__).resolve().parents[1]
    document = root / 'release/public/docs/text-job.md'
    if not document.exists():
        document = root / 'docs/text-job.md'
    commands = re.findall(r'`(said text export [^`]+)`', document.read_text(encoding='utf-8'))
    assert commands
    for command in commands:
        parsed = build_parser().parse_args(shlex.split(command)[1:])
        assert parsed.job == Path('project')
        assert parsed.output == Path('localized.json')


def test_import_main_does_not_run_cli():
    result = subprocess.run([sys.executable, '-S', '-B', '-c',
        'import sys; sys.argv = ["said", "--version"]; import said.__main__; print("imported")'],
        capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stdout == 'imported\n'


def test_complete_retranslation(tmp_path):
    source, old = tmp_path / "source.json", tmp_path / "old.json"
    previous = "Dies ist eine sehr lange Zeile aus der alten Version des Spiels."
    source.write_text(json.dumps({"a":"Start", "b":"<color=red>Red</color>", "c":"Go", "d":"Long line", "e":"End"}))
    old.write_text(json.dumps({"c":"Los", "d":previous}))
    root = tmp_path / "job"
    jobs.create_job(root, source, "json", "en", "de", old)
    jobs.accept(root, {"a":"Start", "b":"<color=blue>Rot</color>", "c":"Los!", "d":previous.replace("Spiels","Spiel")}, "editor")
    report = jobs.checked_state(root, retranslate=True)
    assert report["coverage"]["missing"] == 1
    assert report["retranslation_review"] == {"a":["same_as_source"], "b":["color_codes_changed"],
                                               "c":["same_as_reference"], "d":["minor_reference_edit"]}
    jobs.accept(root, {"e":"Ende"}, "editor")
    assert jobs.checked_state(root, require_complete=True)["ok"]
    assert jobs.checked_state(root, retranslate=True)["check_id"] is None
    jobs.accept(root, {"a":"Anfang","b":"<color=red>Rot</color>", "c":"Weiter", "d":"Eine lange Zeile"}, "editor")
    assert jobs.checked_state(root, retranslate=True)["check_id"]

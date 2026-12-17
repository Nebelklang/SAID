"""Receipt-driven text localization with scoped decisions and native round trips.

The source inventory, ambiguous-reference questions, decision precedence,
masked token acceptance, rejected attempts, and export proofs share one job.
"""
from __future__ import annotations
import json
import stat
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from said.core.project import canonical_locale
from said.core.decisions import applies as _applies, effective as _effective
from .locres import MAX_LOCRES_BYTES, LocresFile
from said.core.jobs import read_json, write_receipt, atomic_new
from said.core.provenance import (
    hash_bytes,
    hash_file as _hash,
    hash_json as _digest,
    now as _now,
    read_content,
    require_sha256,
)
from .migration import PATHS, SCHEMAS, read_state, receipt_paths, migrate_job
from said.core.jobs import JobLockedError, LOCK_NAME, LOCK_GUARD, holder_alive, project_lock
from .metrics import syllable_count, syllable_ratio
from .protection import FORMAT_PROFILE, PROFILES, compare, mask, unmask
INVENTORY = 'inventory/receipt.json'
QUESTIONS = 'questions/questions.json'
TRANSLATIONS = 'translations/translations.json'
INIT_RECEIPT = '.said-text-init.json'
INIT_SCHEMA = 'said.text.init.v1'
INIT_SECTIONS = {'inventory': ('entries', list), 'questions': ('questions', list),
                 'answers': ('answers', list), 'translations': ('translations', dict)}

class TextJobError(ValueError):

    def __init__(self, text, kind='input'):
        super().__init__(text)
        self.kind = kind

class _SourceObject(dict):

    def __init__(self, pairs):
        super().__init__(pairs)
        self.pairs = pairs

def _source_bytes(path, fmt, expected_sha256=None):
    limit = MAX_LOCRES_BYTES if fmt == 'locres' else None
    return read_content(path, max_bytes=limit, expected_sha256=expected_sha256)


def _load_source(path, fmt, *, expected_sha256=None):
    return _parse_source(path, fmt, _source_bytes(path, fmt, expected_sha256))


def _parse_source(path, fmt, data):
    if fmt == 'locres':
        doc = LocresFile.from_bytes(data, source_path=Path(path))
        return ([(f'{ns}/{e.key}', ns, e.key, e.value) for ns, e in doc.entries()], doc)
    if fmt != 'json':
        raise TextJobError('Supported formats: locres, json')
    doc = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_SourceObject)
    if isinstance(doc, dict):
        pairs = doc.pairs
    elif isinstance(doc, list) and all((isinstance(r, dict) and 'id' in r and ('text' in r) for r in doc)):
        if any(len(r) != len(r.pairs) for r in doc):
            raise TextJobError("Duplicate JSON field within a source entry")
        pairs = [(r['id'], r['text']) for r in doc]
    else:
        raise TextJobError('JSON requires {"id": "text"} or [{"id": ..., "text": ...}]')
    rows = []
    for identifier, text in pairs:
        if not isinstance(identifier, str) or not identifier or (not isinstance(text, str)):
            raise TextJobError('IDs must be nonempty strings and texts must be strings')
        ns, _, key = identifier.rpartition('/')
        rows.append((identifier, ns, key, text))
    return (rows, doc)

def _config(job):
    config = read_state(job, 'config')
    if not config or config.get('schema') != 'said.text.job.v1':
        raise TextJobError('Invalid text job: ' + str(job))
    return config

def _rows(job):
    return read_state(job, 'inventory')['entries']

def _answers(job):
    return read_state(job, 'answers').get('answers', [])

def _questions(job):
    answers = _answers(job)
    rows = {r['id']: r for r in _rows(job)}
    questions = read_state(job, 'questions').get('questions', [])
    open_questions = []
    for q in questions:
        remaining = [i for i in q['ids'] if not any((a['question_id'] == q['question_id'] and _applies(a, rows[i]) for a in answers))]
        if remaining:
            open_questions.append({**q, 'ids': remaining})
    return (open_questions, len(questions) - len(open_questions))

def _init_node(path, *, directory=False):
    """Check a job path without following its final component."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise TextJobError(f"Unsafe text job path: {path}")
    return True


def _check_init_contents(job, allowed):
    if any(entry.name not in allowed for entry in job.iterdir()):
        raise TextJobError("Text job destination contains unrelated or incomplete state")


def _inventory_fingerprint(config):
    reference = config.get("reference")
    inputs = {"source": config["source"]["sha256"], "reference": reference and reference["sha256"],
              "profile": config["profile"]}
    return {**inputs, "digest": _digest(inputs)}


def _require_fresh_init_inputs(config):
    for role in ("source", "reference"):
        binding = config.get(role)
        if binding:
            try:
                require_sha256(_hash(binding["path"]), binding["sha256"], subject=f"Text job {role}")
            except (OSError, ValueError) as exc:
                raise TextJobError(f"Text job {role} is stale", "stale") from exc


def _publish_initial(job, receipts):
    # The intent owns one exact plan. The config still publishes completion.
    intent_path = job / INIT_RECEIPT
    if _init_node(job / LOCK_NAME):
        raise TextJobError("Text job destination contains an existing lock receipt")
    fingerprint = _digest(receipts)
    if _init_node(intent_path):
        intent = read_json(intent_path)
        if (not isinstance(intent, dict) or intent.get("schema") != INIT_SCHEMA
                or intent.get("fingerprint") != fingerprint
                or not isinstance(intent.get("created_at"), str) or not intent["created_at"]):
            raise TextJobError("Text job initialization differs from the interrupted import")
    else:
        _check_init_contents(job, {LOCK_GUARD})
        intent = {"schema": INIT_SCHEMA, "fingerprint": fingerprint, "created_at": _now()}
        write_receipt(intent_path, intent, create_only=True)

    # Check every already published receipt before adding missing files.
    pending = []
    for relative, payload in receipts.items():
        path = job / relative
        _init_node(path.parent, directory=True)
        record = {**payload, "written_at": intent["created_at"]}
        if relative == PATHS["config"]:
            record["created_at"] = intent["created_at"]
        if not _init_node(path):
            pending.append((path, record))
        elif read_json(path) != record:
            raise TextJobError(f"Interrupted text job receipt differs: {relative}")
    for path, record in pending:
        if path.name == PATHS["config"]:
            write_receipt(path, record, create_only=True, before_publish=lambda: _require_fresh_init_inputs(record))
        else:
            write_receipt(path, record, create_only=True)


def create_job(job, source, fmt, source_language, target_language, reference=None, profile=None, *,
               expected_source_sha256=None, existing_only=False):
    job, source = (Path(job), Path(source).resolve())
    target = job.absolute()
    # Check existing ancestors before the guard can create or open any files.
    for directory in reversed((target, *target.parents)):
        _init_node(directory, directory=True)
    profile = profile or FORMAT_PROFILE.get(fmt, 'generic')
    if profile not in PROFILES:
        raise TextJobError('Unknown profile: ' + str(profile))
    if fmt not in {'locres', 'json'}:
        raise TextJobError('Supported formats: locres, json')
    languages = [canonical_locale(x) for x in (source_language, target_language)]
    source_hash = _hash(source)
    if expected_source_sha256 is not None and source_hash != expected_source_sha256:
        raise TextJobError("Text job source changed after it was selected", "stale")
    reference_input = reference
    reference, ref_mapping = (None, {})
    if reference_input is not None:
        ref_path = Path(reference_input).resolve()
        reference = {'path': str(ref_path), 'sha256': _hash(ref_path), 'format': fmt}
    expected = {'source.sha256': source_hash, 'format': fmt, 'source_locale': languages[0], 'target_locale': languages[1], 'profile': profile, 'reference.sha256': reference and reference['sha256']}

    def same_config():
        old = _config(job)
        if expected_source_sha256 is not None and Path(old["source"]["path"]) != source:
            raise TextJobError("Job exists with a different source path")
        actual = {'source.sha256': old['source']['sha256'], 'format': old['source']['format'], 'source_locale': old['source_locale'], 'target_locale': old['target_locale'], 'profile': old['profile'], 'reference.sha256': old.get('reference') and old['reference']['sha256']}
        for field in expected:
            if actual[field] != expected[field]:
                raise TextJobError('Job exists with different configuration: ' + field)
        paths = receipt_paths(job)
        for section, (key, kind) in INIT_SECTIONS.items():
            path = job / paths[section]
            if not _init_node(path.parent, directory=True) or not _init_node(path):
                raise TextJobError(f"Text job is incomplete: {paths[section]}")
            state = read_state(job, section)
            if (not isinstance(state, dict) or state.get("schema") != SCHEMAS[section]
                    or not isinstance(state.get(key), kind)):
                raise TextJobError(f"Invalid text job receipt: {paths[section]}")
            if section == "inventory":
                if state.get("source_sha256") != old["source"]["sha256"]:
                    raise TextJobError("Text job inventory belongs to a different source")
                # Historical and explicitly migrated inventories may predate the fingerprint.
                if (("input_fingerprint" in state or _init_node(job / INIT_RECEIPT))
                        and state.get("input_fingerprint") != _inventory_fingerprint(old)):
                    raise TextJobError("Text job inventory fingerprint does not match the configuration")
        _require_fresh_init_inputs(old)

    if _init_node(job / PATHS["config"]):
        same_config()
        return {'status': 'existing', 'job': str(job), 'source_fresh': True}
    if existing_only:
        return None
    guard = _init_node(job / LOCK_GUARD)
    if job.is_dir() and not guard and not _init_node(job / INIT_RECEIPT):
        _check_init_contents(job, {LOCK_GUARD})
    rows, _ = _load_source(source, fmt, expected_sha256=source_hash)
    by_id, conflicts = ({}, set())
    for identifier, _, _, text in rows:
        if identifier in by_id and by_id[identifier] != text:
            conflicts.add(identifier)
        by_id[identifier] = text
    if conflicts:
        raise TextJobError('Duplicate IDs with conflicting source text: ' + ', '.join(sorted(conflicts)))
    if reference:
        ref_rows, _ = _load_source(ref_path, fmt, expected_sha256=reference['sha256'])
        for identifier, _, _, text in ref_rows:
            ref_mapping.setdefault(identifier, text)
    with project_lock(job, 'text-init', write_status=False):
        if _init_node(job / PATHS["config"]):
            same_config()
            return {'status': 'existing', 'job': str(job), 'source_fresh': True}
        if expected_source_sha256 is not None and _hash(source) != source_hash:
            raise TextJobError("Text job source changed after it was selected", "stale")
        unique, warnings = ({}, [])
        groups, namespaces = (defaultdict(list), defaultdict(list))
        for identifier, ns, key, text in rows:
            if identifier in unique:
                warnings.append('Duplicate key, first wins: ' + identifier)
                continue
            unique[identifier] = {'id': identifier, 'namespace': ns, 'key': key, 'source': text, 'tokens': mask(text, profile)[1], 'reference': ref_mapping.get(identifier), 'source_syllables': syllable_count(text, languages[0])}
            groups[text].append(identifier)
            namespaces[ns].append(identifier)
        for ids in namespaces.values():
            for index, identifier in enumerate(ids):
                row = unique[identifier]
                peers = groups[row['source']]
                context = {'before': ids[index - 1] if index else None,
                           'after': ids[index + 1] if index + 1 < len(ids) else None}
                # Repeated labels and barks can occur thousands of times. The
                # ordered inventory already contains every text and key once.
                if len(peers) > 16:
                    context['same_source_count'] = len(peers) - 1
                else:
                    context['same_source'] = [i for i in peers if i != identifier]
                row['context'] = context
        questions = []
        for text, ids in groups.items():
            candidates = defaultdict(list)
            for identifier in ids:
                if identifier in ref_mapping:
                    candidates[ref_mapping[identifier]].append(identifier)
            if len(candidates) > 1:
                questions.append({'kind': 'ambiguous', 'question_id': _digest(text), 'source': text, 'ids': ids, 'candidates': [{'text': t, 'ids': ii} for t, ii in candidates.items()], 'suggested_scope': 'term'})
        config = {
            "schema": SCHEMAS["config"], "source": {"path": str(source), "sha256": source_hash, "format": fmt},
            "reference": reference, "source_locale": languages[0], "target_locale": languages[1], "profile": profile,
        }
        receipts = {
            INVENTORY: {
                "schema": SCHEMAS["inventory"], "entries": list(unique.values()), "source_sha256": source_hash,
                "count": len(unique), "warnings": warnings,
                "input_fingerprint": _inventory_fingerprint(config),
            },
            QUESTIONS: {"schema": SCHEMAS["questions"], "questions": questions},
            PATHS["answers"]: {"schema": SCHEMAS["answers"], "answers": []},
            TRANSLATIONS: {"schema": SCHEMAS["translations"], "translations": {}},
            PATHS["config"]: config,
        }
        _publish_initial(job, receipts)
        return {'status': 'created', 'job': str(job), 'entries': len(unique), 'questions': len(questions),
                'source_fresh': True}

def _fresh(config):
    try:
        return _hash(config['source']['path']) == config['source']['sha256']
    except OSError:
        return False

def status(job):
    job = Path(job)
    config, rows = (_config(job), _rows(job))
    questions, answered = _questions(job)
    texts = read_state(job, 'translations').get('translations', {})
    blocked = {i for q in questions for i in q['ids']}
    lock = None
    if (job / '.said-project.lock').exists():
        try:
            lock = read_json(job / '.said-project.lock')
            if not isinstance(lock, dict) or 'pid' not in lock:
                raise ValueError('Lock has no PID')
            lock = {**lock, 'holder_alive': holder_alive(lock)}
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            lock = {'invalid': True, 'errors': str(exc)}
    rework = sum((not result['ok'] for result in check(job)['checks'].values()))
    count = len(set(texts) & {r['id'] for r in rows})
    return {'schema': 'said.text.status.v1', 'source_fresh': _fresh(config), 'entries': len(rows), 'translated': count, 'rework': rework, 'pending': len(rows) - count, 'blocked': len(blocked), 'open_questions': len(questions), 'answered_questions': answered, 'lock': lock, 'next_step': 'said text ' + ('brief' if count < len(rows) or questions or rework else 'check') + f' --job "{job}"'}

def briefing(job, limit=20, *, compact=False, question_limit=None, question_offset=0):
    if not isinstance(limit, int) or limit < 0:
        raise TextJobError('limit must be nonnegative')
    if question_offset < 0 or question_limit is not None and question_limit < 0:
        raise TextJobError('question pagination must be nonnegative')
    config = _config(job)
    questions, _ = _questions(job)
    blocked = {i for q in questions for i in q['ids']}
    texts = read_state(job, 'translations').get('translations', {})
    answers, result = (_answers(job), [])
    checks = check(job)['checks']
    rework = {i: c['errors'] for i, c in checks.items() if not c['ok']}
    inventory = _rows(job)
    rows = sorted(inventory, key=lambda row: row['id'] not in rework)
    for row in rows:
        if row['id'] not in rework and (row['id'] in blocked or row['id'] in texts):
            continue
        masked, kept = mask(row['source'], config['profile'])
        result.append({**row, 'masked': masked, 'tokens': kept, 'decisions': _effective(answers, row), 'hint': f'Keep sentinels unchanged or insert original tokens; accept resolves sentinels; target locale {config['target_locale']}; preserve digits.'})
        if row['id'] in rework:
            result[-1]['rework'] = {'reason': rework[row['id']], 'previous': texts[row['id']]['text']}
        if len(result) >= limit:
            break
    # Expand only the requested page. Preserve original order even if
    # rework has just moved entries to the front of the briefing.
    repeated = {row['source']: [] for row in result if 'same_source_count' in row.get('context', {})}
    if repeated:
        for entry in inventory:
            if entry['source'] in repeated:
                repeated[entry['source']].append(entry['id'])
        for row in result:
            if 'same_source_count' in row.get('context', {}):
                context = row['context'].copy()
                peers = repeated[row['source']]
                if context.pop('same_source_count') != len(peers) - 1:
                    raise TextJobError('Inconsistent repeated-source group')
                context['same_source'] = [key for key in peers if key != row['id']]
                row['context'] = context
    from said.core.bible import enrich_briefing
    end = None if question_limit is None else question_offset + question_limit
    payload = enrich_briefing(job, {'schema': 'said.text.briefing.v1',
                                    'questions': questions[question_offset:end], 'entries': result[:limit]})
    from said.core.address_policy import policy, resolve
    personal=policy(job)[0] if config["target_locale"].lower().split("-")[0]=="de" else None
    from .brief_view import address_direction
    for row in payload["entries"]:
        cue = address_direction(row.get("context", {}).get("bible"), row["source"], config["target_locale"])
        if personal and (rule:=resolve(personal,row["id"])):
            row["personal_address"]=rule
        if cue:
            row["address_direction"] = cue
    if compact:
        from .brief_view import compact_briefing
        payload = compact_briefing(payload, config)
    if question_offset or end is not None and end < len(questions):
        payload['question_page'] = {'offset': question_offset, 'total': len(questions)}
        if end is not None and 0 < question_limit and end < len(questions):
            payload['question_page']['next_offset'] = end
    return payload

def answer(job, question_id, value, scope, author, *, review=None):
    job = Path(job)
    config = _config(job)
    with project_lock(job, 'text-answer'):
        migrate_job(job)
        _config(job)
        questions = read_state(job, 'questions')['questions']
        question = next((q for q in questions if q['question_id'] == question_id), None)
        if question is None or not isinstance(value, str) or (not value.strip()) or (not author):
            raise TextJobError('Unknown question or missing value/author')
        parity = compare(question['source'], value, config['profile'])
        if not parity['ok']:
            raise TextJobError('; '.join(parity['errors']), 'validation')
        scope = dict(scope) if isinstance(scope, dict) else {'kind': scope}
        if scope.get('kind') not in {'entry', 'term', 'project'}:
            raise TextJobError('Invalid scope')
        if scope['kind'] == 'entry':
            ids = scope.get('ids')
            if not isinstance(ids, list) or not ids or any((i not in question['ids'] for i in ids)):
                raise TextJobError('Entry scope requires IDs from the question')
            scope = {'kind': 'entry', 'ids': sorted(set(ids))}
        else:
            if scope.get('source', question['source']) != question['source']:
                raise TextJobError('Scope source does not match question')
            scope = {'kind': scope['kind'], 'source': question['source']}
        answers = _answers(job)
        row = {'question_id': question_id, 'value': value, 'scope': scope, 'author': author}
        previous = next((a for a in reversed(answers) if a['question_id'] == question_id and a['scope'] == scope), None)
        if not review and previous and all((previous[k] == v for k, v in row.items())):
            return {'status': 'unchanged'}
        answers.append({**row, 'created_at': _now(), **({'review': review} if review else {})})
        write_receipt(job, 'answers.json', {'schema': 'said.text.answers.v1', 'answers': answers}, replace_wait=0.25)
        return {'status': 'answered', 'question_id': question_id}

def _validate(row, text, profile, answers, blocked, source_locale, target_locale):
    if not isinstance(text, str):
        return {'ok': False, 'errors': ['Text must be a string'], 'warnings': []}
    result = compare(row['source'], text, profile)
    if row['id'] in blocked:
        result['errors'].append('blocked')
    for decision in _effective(answers, row):
        if _applies(decision, row) and text != decision['value']:
            result['errors'].append('Term decision violated: ' + decision['question_id'])
    ratio = syllable_ratio(row['source'], text, source_locale, target_locale)
    if ratio is not None and (ratio > 2.0 or ratio < 0.4):
        result['warnings'].append(f'Syllable ratio {ratio:.2f}')
    result['ok'] = not result['errors']
    return result

def _validation_state(job):
    questions, _ = _questions(job)
    return (_config(job), {r['id']: r for r in _rows(job)}, _answers(job), {i for q in questions for i in q['ids']}, questions)

def _validate_candidate(job, identifier, text, state, *, context_receipts=None):
    config, rows, answers, blocked, _ = state
    try:
        if identifier in rows and isinstance(text, str):
            text = unmask(text, rows[identifier]['tokens'])
        result = _validate(rows[identifier], text, config['profile'], answers, blocked,
                           config['source_locale'], config['target_locale']) if identifier in rows else {
                               'ok': False, 'errors': ['Unknown ID'], 'warnings': []}
    except ValueError as exc:
        result = {'ok': False, 'errors': [str(exc)], 'warnings': []}
    from said.core.bible import validate_results
    validate_results(job, {identifier: result}, {identifier: text}, context_receipts=context_receipts)
    return text, result


def entry_choices(job, identifiers):
    """Offer one-entry decisions only for unresolved or individually decided occurrences."""
    wanted = set(identifiers)
    questions = read_state(job, 'questions').get('questions', [])
    related = {i: q for q in questions if q['kind'] == 'ambiguous' for i in q['ids'] if i in wanted}
    if not related:
        return {}
    answers = defaultdict(list)
    for record in _answers(job):
        answers[record['question_id']].append(record)
    choices = {}
    for key, q in related.items():
        row = {'id': key, 'source': q['source']}
        current = _effective(answers[q['question_id']], row)
        if current and current[0]['scope'] != {'kind': 'entry', 'ids': [key]}:
            continue
        choices[key] = {'question': q['question_id'], 'ticket': _digest([key, q, current]),
                        'occurrences': len(q['ids']), 'individual': bool(current)}
    return choices


def preview_entry(job, identifier, text, ticket):
    """Validate a proposed entry answer without changing the ledger or skipping other decisions."""
    choice = entry_choices(job, [identifier]).get(identifier)
    if not choice or ticket != choice['ticket']:
        raise TextJobError('The decision changed', 'stale')
    config, rows, answers, blocked, questions = _validation_state(job)
    if not _fresh(config):
        raise TextJobError('Source has changed', 'stale')
    other = [q for q in questions if q['question_id'] != choice['question']]
    pending = {i for q in other for i in q['ids']}
    answers = [a for a in answers if a['question_id'] != choice['question']]
    candidate, check = _validate_candidate(job, identifier, text, (config, rows, answers, pending, other))
    return candidate, check, choice['question']


def preview_candidate(job, identifier, text):
    state = _validation_state(job)
    if not _fresh(state[0]):
        raise TextJobError('Source has changed', 'stale')
    return _validate_candidate(job, identifier, text, state)


def accept(job, translations, author=None, *, by=None, review=None, context_receipts=None):
    author = author or by
    job = Path(job)
    _config(job)
    if not isinstance(translations, dict) or not author:
        raise TextJobError('Translations object and author are required')
    if context_receipts is not None and (not isinstance(context_receipts, dict) or set(context_receipts) - translations.keys()):
        raise TextJobError('Context receipts must match supplied translation IDs')
    with project_lock(job, 'text-accept'):
        migrate_job(job)
        state = _validation_state(job)
        if not _fresh(state[0]):
            raise TextJobError('Source has changed', 'stale')
        receipt = read_state(job, 'translations')
        texts = receipt.get('translations', {})
        target = review.get('target') if review else None
        prior_review_text = texts.get(target, {}).get('text')
        accepted, rejected, unchanged = ({}, {}, [])
        context_updated = False
        snapshot_sha256 = None
        for identifier, text in translations.items():
            text, result = _validate_candidate(job, identifier, text, state, context_receipts=context_receipts)
            binding = result.pop('context_consumption', None)
            if not result['ok']:
                rejected[identifier] = {'text': text, 'validation': result}
                continue
            if texts.get(identifier, {}).get('text') == text:
                unchanged.append(identifier)
            else:
                texts[identifier] = {'text': text, 'author': author, 'created_at': _now(), 'validation': result}
                if review:
                    texts[identifier]['review_id'] = review['id']
                accepted[identifier] = texts[identifier]
            if binding:
                if snapshot_sha256 is None:
                    snapshot_sha256 = bible.active_snapshot_sha256_locked(job, binding['bible_revision'])
                binding['bible_content_sha256'] = snapshot_sha256
                versions = texts[identifier].get('context_consumptions', [])
                if not versions or versions[-1] != binding:
                    texts[identifier]['context_consumptions'] = [*versions, binding]
                    context_updated = True
        if accepted or context_updated or (review and not rejected):
            update = {'schema': 'said.text.translations.v1', 'translations': texts}
            if review:
                # The review and the accepted text become visible in one replacement.
                review_record = {key: value for key, value in review.items() if key != 'translation_change'}
                if (review.get('schema') == 'said.inbox.decision.v1' and review.get('choice') == 'approve'
                        and target in accepted and review.get('value') == accepted[target]['text']):
                    review_record['translation_change'] = {
                        'before_sha256': hash_bytes(prior_review_text.encode('utf-8'))
                        if prior_review_text is not None else None,
                        'after_sha256': hash_bytes(accepted[target]['text'].encode('utf-8')),
                    }
                update['review_history'] = [*receipt.get('review_history', []), review_record]
            write_receipt(job, TRANSLATIONS, update, replace_wait=0.25)
        if rejected:
            history = read_json(job / 'translations/rejected.json', {}).get('attempts', [])
            history.append({'author': author, 'created_at': _now(), 'rejected': rejected})
            write_receipt(job, 'translations/rejected.json', {'schema': 'said.text.rejected.v1', 'attempts': history})
        return {'accepted': accepted, 'rejected': rejected, 'unchanged': unchanged}

def check(job, *, require_complete=False):
    config, rows, answers, blocked, questions = _validation_state(job)
    texts = read_state(job, 'translations').get('translations', {})
    checks = {i: _validate(rows[i], t['text'], config['profile'], answers, blocked, config['source_locale'], config['target_locale']) if i in rows else {'ok': False, 'errors': ['Unknown ID'], 'warnings': []} for i, t in texts.items()}
    from said.core.bible import validate_results
    validate_results(job, checks, {i: t['text'] for i, t in texts.items()})
    fresh = _fresh(config)
    errors = [] if fresh else ['Source has changed']
    if questions:
        errors.append('Unanswered questions: ' + ', '.join(q['question_id'] for q in questions))
    missing = rows.keys() - texts.keys()
    if require_complete and missing:
        errors.append(f'{len(missing)} of {len(rows)} entries have no accepted translation')
    return {'schema': 'said.text.check.v1', 'ok': not errors and all((c['ok'] for c in checks.values())),
            'coverage': {'total': len(rows), 'accepted': len(rows) - len(missing), 'missing': len(missing)},
            'source_fresh': fresh, 'errors': errors, 'questions': questions, 'checks': checks}

def _roundtrip_levels(config, source_data):
    levels = {'structural': True, 'semantic': True, 'independent_reader': 'not_checked', 'target_application': 'not_checked'}
    if config['source']['format'] == 'locres':
        levels['noop_byte_identical'] = LocresFile.from_bytes(source_data).to_bytes() == source_data
    else:
        levels['noop_byte_identical'] = 'not_promised'
    return levels

def _text_overrides(source_texts, translations):
    """Project the edits that change serialized text, without ledger metadata."""
    edits = {}
    for identifier, original in source_texts:
        if identifier in translations:
            text = translations[identifier]['text']
            if text != original:
                edits[identifier] = text
    return edits


def export_receipt_version(receipt):
    """Version a download by its target and any strictly accepted context."""
    if not isinstance(receipt, dict):
        return None
    target = receipt.get('target_sha256')
    context = receipt.get('accepted_context_sha256')
    return _digest([target, context]) if context is not None else target


def verify_export_target(job, receipt, *, source_fresh, resolve_target, read_target=None):
    """Verify an accepted export against the current source, text edits and target.

    The caller supplies its target path policy and its source freshness result.
    A supplied reader returns the exact verified bytes to the caller.
    The text, receipt and target are read-only. Strict verification uses the project lock.
    """
    if (not isinstance(receipt, dict) or receipt.get('schema') != SCHEMAS['export']
            or receipt.get('roundtrip') is not True):
        raise TextJobError('Invalid export receipt', 'unverified')
    pin = receipt.get('accepted_context_sha256')
    if pin is None:
        return _verify_export_payload(job, receipt, source_fresh, resolve_target, read_target)
    if not isinstance(pin, str) or len(pin) != 64:
        raise TextJobError('Invalid export context digest', 'unverified')
    try:
        # A download, the receipt event and the browser's own refresh may all
        # verify one export at once. Contention is not evidence of stale data.
        with project_lock(job, 'text-export-verification', write_status=False, thread_wait=2.0):
            if _digest(context_consumptions(job)) != pin:
                raise TextJobError('Accepted context has changed since export', 'stale')
            texts = read_state(job, 'translations').get('translations', {})
            try:
                bible.require_current_context_locked(job, texts)
            except ValueError as exc:
                raise TextJobError(str(exc), 'stale') from exc
            return _verify_export_payload(job, receipt, source_fresh, resolve_target, read_target)
    except JobLockedError as exc:
        raise TextJobError('Export verification is busy', 'locked') from exc


def _verify_export_payload(job, receipt, source_fresh, resolve_target, read_target):
    target, expected = receipt.get('target'), receipt.get('target_sha256')
    if not isinstance(target, str) or not target or not isinstance(expected, str) or not expected:
        raise TextJobError('Export receipt lacks a target or target digest', 'unverified')
    text_sha256 = receipt.get('text_overrides_sha256')
    if not isinstance(text_sha256, str) or not text_sha256:
        raise TextJobError('Export receipt lacks an effective text digest', 'unverified')
    if not source_fresh or receipt.get('source_sha256') != _config(job)['source']['sha256']:
        raise TextJobError('Export receipt belongs to a different source revision', 'stale')
    current = _text_overrides(((row['id'], row['source']) for row in _rows(job)),
                              read_state(job, 'translations').get('translations', {}))
    if _digest(current) != text_sha256:
        raise TextJobError('Accepted translations have changed since export', 'stale')
    try:
        path = resolve_target(Path(target))
    except (OSError, ValueError) as exc:
        raise TextJobError('Export target is outside the permitted paths', 'unverified') from exc
    try:
        if not path.is_file():
            raise FileNotFoundError
        if read_target is not None:
            payload = read_target(path)
            require_sha256(hash_bytes(payload), expected, subject='Export target')
            return payload
        require_sha256(_hash(path), expected, subject='Export target')
    except (OSError, ValueError) as exc:
        raise TextJobError('Export target is unreadable or has changed', 'stale') from exc


def export_revision(job):
    """Fingerprint the existing accepted inputs reviewed by a workspace operator."""
    from said.core.bible import STATE as BIBLE_STATE
    bible = Path(job) / BIBLE_STATE
    return _digest([_config(job)['source'], read_state(job, 'translations').get('translations', {}),
                    _hash(bible) if bible.is_file() else None])


def _context_pin(job, texts, validation, required):
    if not required or not texts:
        return None
    from said.core.bible import require_current_context_locked
    require_current_context_locked(job, texts, text_checks=validation['checks'])
    return _digest(context_consumptions(job))


def _check_id(job, config):
    # A content precondition, not an authorization or a command to write.
    personal = None
    if config['target_locale'].split('-')[0].lower() == 'de':
        from said.core.address_policy import policy
        personal = policy(job)[0]['revision']
    return _digest(['said.text.check-id.v1', str(Path(job).resolve()), config,
                    export_revision(job), _answers(job), personal])


def retranslation_flags(source, target, old):
    import re
    from difflib import SequenceMatcher
    colors = re.compile(r"</?color(?:[ =][^<>]*|\([^<>]*\))?>|<#[0-9a-f]{6,8}>|\[(?:[0-9a-f]{6,8}|-)\]", re.I)

    def wording(value):
        return " ".join(re.findall(r"\w+", colors.sub("", value).casefold()))

    reasons = []
    if colors.findall(source) != colors.findall(target):
        reasons.append("color_codes_changed")
    new = wording(target)
    if new and new == wording(source):
        reasons.append("same_as_source")
    if old and new:
        previous = wording(old)
        if previous == new:
            reasons.append("same_as_reference")
        elif 40 <= len(previous) <= 1500 and len(new) <= 1500 and SequenceMatcher(
                None, previous, new).ratio() >= 0.94:
            reasons.append("minor_reference_edit")
    return reasons


def _retranslation_review(job, report):
    accepted = read_state(job, "translations").get("translations", {})
    flagged = {}
    for row in _rows(job):
        key = row["id"]
        if key not in accepted:
            continue
        target = accepted[key]["text"]
        source, old = row["source"], row.get("reference")
        reasons = retranslation_flags(source, target, old)
        if reasons:
            flagged[key] = reasons
    report["retranslation_review"] = flagged
    if flagged:
        report["ok"] = False
        report["errors"].append(f"{len(flagged)} entries need review. Keep verified names intact.")


def checked_state(job, *, require_complete=False, retranslate=False):
    """Guide a client without treating a successful partial validation as delivery."""
    from said.core.bible import STATE as BIBLE_STATE
    job = Path(job)
    _config(job)  # Do not create a directory for an unknown job.
    with project_lock(job, 'text-check', write_status=False, thread_wait=2.0):
        report = check(job, require_complete=require_complete or retranslate)
        if retranslate:
            _retranslation_review(job, report)
        check_id = None
        if not report['source_fresh']:
            action = 'review_source'
        elif report['questions']:
            action = 'resolve_questions'
        elif any(not item['ok'] for item in report['checks'].values()):
            action = 'review_translations'
        elif report['coverage']['missing']:
            action = 'complete_translations'
        elif report.get('retranslation_review'):
            action = 'review_translations'
        elif not report['ok'] or not report['coverage']['total']:
            action = 'review_job'
        elif not (require_complete or retranslate):
            action = 'check_complete'
        else:
            try:
                _context_pin(job, read_state(job, 'translations')['translations'],
                             report, (job / BIBLE_STATE).is_file())
            except ValueError as exc:
                report['ok'] = False
                report['errors'].append(str(exc))
                action = 'review_context'
            else:
                check_id = _check_id(job, _config(job))
                action = 'await_export_request'
        # A check cannot grant consent. Keep the decision separate from remediation advice.
        report.update(check_id=check_id, next_action=action, auto_retry=False,
                      allowed_actions=['WAIT_FOR_REQUEST' if check_id else 'STOP'])
        return report


def export(job, target, *, require_current_context=False, require_ready=False, expected_revision=None,
           check_id=None):
    job, target = (Path(job), Path(target).resolve())
    _config(job)
    with project_lock(job, 'text-export'):
        if check_id is not None:
            require_ready = True
            if check_id != _check_id(job, _config(job)):
                raise TextJobError('Text check is stale. Run a new complete check.', 'stale')
        if expected_revision is not None and export_revision(job) != expected_revision:
            raise TextJobError('The workspace changed before export', 'stale')
        migrate_job(job)
        config = _config(job)
        source = Path(config['source']['path'])
        if not _fresh(config):
            raise TextJobError('Source has changed', 'stale')
        if target == source or target.exists() or target.with_name(target.name + '.rejected').exists():
            raise TextJobError('Export requires a new destination path')
        validation = check(job)
        if not validation['ok']:
            raise TextJobError('; '.join(validation['errors']) or 'Accepted translations fail validation', 'validation')
        texts = read_state(job, 'translations')['translations']
        if require_ready:
            if validation['coverage']['missing']:
                raise TextJobError('The workspace has unfinished translations', 'validation')
            from said.core.bible import STATE as BIBLE_STATE
            require_current_context = require_current_context or (job / BIBLE_STATE).is_file()
        try:
            accepted_context_sha256 = _context_pin(job, texts, validation, require_current_context)
        except ValueError as exc:
            raise TextJobError(str(exc), 'validation') from exc
        source_sha256 = config['source']['sha256']
        try:
            source_data = _source_bytes(source, config['source']['format'], source_sha256)
        except (OSError, ValueError) as exc:
            raise TextJobError('Source has changed', 'stale') from exc
        rows, doc = _parse_source(source, config['source']['format'], source_data)
        overrides = _text_overrides(((i, text) for i, _, _, text in rows), texts)
        expected = [(i, ns, key, overrides.get(i, text)) for i, ns, key, text in rows]
        wrote = False
        reloaded = None
        hashes = None
        try:
            if config['source']['format'] == 'locres':
                hashes = doc.hash_agreement()
                namespaces = [(ns, h, len(entries)) for ns, h, entries in doc.namespaces]
                doc.apply({(ns, key): overrides[i] for i, ns, key, _ in rows if i in overrides})
                payload = doc.to_bytes()
            elif isinstance(doc, dict):
                output = '{\n' + ',\n'.join(
                    '  ' + json.dumps(i, ensure_ascii=False) + ': ' +
                    json.dumps(overrides.get(i, text), ensure_ascii=False)
                    for i, text in doc.pairs) + '\n}\n'
                payload = output.encode('utf-8')
            else:
                output = [{**r, 'text': overrides.get(r['id'], r['text'])} for r in doc]
                payload = (json.dumps(output, ensure_ascii=False, indent=2) + '\n').encode('utf-8')

            target_sha256 = hash_bytes(payload)

            def stage(path):
                nonlocal reloaded
                path.write_bytes(payload)
                actual, reloaded = _load_source(path, config['source']['format'], expected_sha256=target_sha256)
                if actual != expected:
                    raise TextJobError('Roundtrip entries or texts differ', 'validation')
                if config['source']['format'] == 'locres':
                    if (reloaded.hash_agreement() != hashes or
                            [(ns, h, len(es)) for ns, h, es in reloaded.namespaces] != namespaces):
                        raise TextJobError('Roundtrip namespaces or hashes differ', 'validation')
                if not _fresh(config):
                    raise TextJobError('Source has changed', 'stale')

                if check_id is not None and check_id != _check_id(job, _config(job)):
                    raise TextJobError('Text check changed during export.', 'stale')

            if require_ready:
                target.parent.mkdir(exist_ok=True)
            atomic_new(target, stage)
            wrote = True
            result = {'schema': SCHEMAS['export'], 'source_sha256': source_sha256,
                      'target': str(target), 'target_sha256': target_sha256, 'validation': validation,
                      'text_overrides_sha256': _digest(overrides),
                      'roundtrip': True, 'entries': len(expected)}
            if config['source']['format'] == 'locres':
                result['hash_agreement'] = {'source': hashes, 'target': reloaded.hash_agreement()}
                result['namespaces'] = len(reloaded.namespaces)
                result['format'] = {'locres_version': int(doc.version),
                                    'version_name': doc.version.name.lower(), 'wide_strings': doc.wide_strings}
            result['roundtrip_levels'] = _roundtrip_levels(config, source_data)
            require_sha256(_hash(target), target_sha256, subject='Published target')
            if accepted_context_sha256 is not None:
                result['accepted_context_sha256'] = accepted_context_sha256
            # The receipt writer merges keys. A later plain export clears strict evidence.
            if check_id is not None:
                result['check_id'] = check_id
            write_receipt(job, PATHS['export'], {'accepted_context_sha256': None, 'check_id': None, **result})
            return result
        except Exception as exc:
            if wrote:
                target.rename(target.with_name(target.name + '.rejected'))
            if isinstance(exc, TextJobError):
                raise
            raise TextJobError(str(exc), 'validation') from exc


def context_acceptances(root):
    """Read the whole latest context acceptance alongside the wording it governs."""
    texts = read_state(root, 'translations').get('translations', {})
    return {unit: (row['context_consumptions'][-1], row['text'])
            for unit, row in texts.items() if row.get('context_consumptions')}


def context_consumptions(root):
    return {unit: receipt for unit, (receipt, _) in context_acceptances(root).items()}


@contextmanager
def bind_accepted_context(job, unit, text, receipt_sha256):
    """Pin the whole current context acceptance under the job lock through publication."""
    with bind_accepted_contexts(job, {unit: (text, receipt_sha256)}) as bindings:
        yield bindings[unit]


@contextmanager
def bind_accepted_contexts(job, expected):
    """Validate all requested units with a single source hash and Bible review."""
    job = Path(job)
    _config(job)
    with project_lock(job, 'text-context-binding', thread_wait=2.0):
        config = _config(job)
        if not _fresh(config):
            raise TextJobError('Source has changed', 'stale')
        translations = read_state(job, 'translations').get('translations', {})
        bindings = {}
        for unit, (text, receipt_sha256) in expected.items():
            row = translations.get(unit)
            if row is None or row['text'] != text:
                raise TextJobError('Plan text differs from the accepted wording for this unit', 'validation')
            consumed = row.get('context_consumptions')
            if not consumed or _digest(consumed[-1]) != receipt_sha256:
                raise TextJobError('Accepted context receipt differs for this unit', 'validation')
            bindings[unit] = {'unit_id': unit, 'source_sha256': config['source']['sha256'],
                              'target_locale': config['target_locale'],
                              'accepted_text_sha256': hash_bytes(text.encode('utf-8')),
                              'receipt_sha256': receipt_sha256}
        bible.require_current_context_locked(job, tuple(bindings))
        yield bindings


# The Bible receives this module as a consumer; core never imports text.
config = _config
rows = _rows
answers = _answers
lock = project_lock

def append_answer(job, decision):
    with project_lock(job, "text-decision"):
        migrate_job(job)
        history = _answers(job)
        history.append(dict(decision))
        write_receipt(Path(job) / "answers.json", {"schema": "said.text.answers.v1", "answers": history})

from said.core import bible
import sys
bible.configure_consumer(sys.modules[__name__])

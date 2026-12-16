"""Fixed-span replacement of selected, fully embedded Wwise PCM16 media."""

import hashlib
import json
import mmap
import os
import uuid
from pathlib import Path

from said.core.jobs import rename_exclusive
from said.core.pack_catalog import plain_path
from said.core.provenance import hash_bytes, hash_file
from said.game import mod, wwise_assets
from said.review.audio import _wave_parts, overlay_grid

MAX_CHANGE = 128 * 1024 * 1024


def _index(data):
    try:
        from game_dubbing_pipeline.adapters.middleware.wwise import _parse_soundbank
    except ImportError as exc:
        raise ValueError("Wwise export requires the full SAID installation") from exc

    found = wwise_assets._sections(data, len(data))
    if (
        b"DIDX" not in found
        or b"DATA" not in found
        or b"HIRC" not in found
        or found[b"DIDX"][1] > 12 * wwise_assets.MAX_ENTRIES
    ):
        raise ValueError("Missing or oversized embedded Wwise index")
    parsed = _parse_soundbank(data, 0, len(data))
    if (
        not parsed
        or parsed.endian != "little"
        or not parsed.bank_id
        or parsed.bank_id == 1355168291
        or not parsed.embedded_media_count
    ):
        raise ValueError("Unsupported or ambiguous Wwise bank")
    return parsed, {
        key: (at, size)
        for key, at, size in wwise_assets._entries(data, len(data), spans=True)
    }


def _localized(bank, info, parsed):
    from game_dubbing_pipeline.domain.wwise_metadata import import_wwise_soundbanks_info

    plain_path(info)
    doc = import_wwise_soundbanks_info(
        info, source_location_ref="GAME_ROOT:/" + info.name
    )
    relative = (
        bank.resolve(strict=True)
        .relative_to(info.parent.resolve(strict=True))
        .as_posix()
    )
    choices = [
        item for item in doc.banks if item.path.casefold() == relative.casefold()
    ]
    if (
        len(choices) != 1
        or choices[0].bank_id != parsed.bank_id
        or doc.soundbank_version != parsed.version
        or doc.platform.casefold() != "windows"
    ):
        raise ValueError("SoundBanksInfo path, bank ID, version or platform differs")
    rows = {}
    external = {m.media_id for m in doc.global_media}
    for media in choices[0].media:
        key = media.media_id
        if key in rows:
            raise ValueError("Ambiguous Wwise metadata for one ID")
        location = (media.location or "").casefold()
        embedded = media.relationship in (
            "included_full",
            "included_memory",
        ) and location in ("", "memory")
        if media.relationship == "bank_media":
            embedded = location == "memory" and media.streaming is False
        language = media.language or choices[0].language
        rows[key] = (
            language
            if embedded
            and not media.streaming
            and not media.prefetch_milliseconds
            and key not in external
            and language.casefold() not in ("sfx", "unknown", "neutral")
            and language.casefold() == choices[0].language.casefold()
            else None
        )
    return rows, doc.source_sha256, choices[0]


def _voice(raw):
    chunks = []
    grid = overlay_grid(raw)
    if grid[:2] != (1, 16) or grid[3:] not in ((1, 4), (2, 3)):
        raise ValueError("Only mono or stereo PCM16 WEM is supported")
    *_, pcm = _wave_parts(raw, strict=True, chunks=chunks)
    if any(tag not in (b"fmt ", b"data", b"JUNK", b"PAD ") for tag, _, _ in chunks):
        raise ValueError("Unsupported WEM metadata or loop markers")
    start = next(at for tag, at, _ in chunks if tag == b"data")
    return grid, start, pcm


def _label(value):
    """Keep local paths and invisible direction overrides out of the display."""
    name = (value or "").replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(c for c in name if c.isprintable())[:192].strip()


def _search(index, bank, query):
    if (
        not isinstance(query, str)
        or len(query) > 160
        or any(not c.isprintable() for c in query)
    ):
        raise ValueError("Invalid Wwise search")
    text = query.strip().casefold()
    names = {
        m.media_id: _label(m.short_name) for m in bank.media if m.media_id in index
    }
    if not text:
        return sorted(index), names, set()
    if text.isascii() and text.isdigit():
        number = int(text)
        return ([number] if number in index else []), names, set()
    matched = {key for key, name in names.items() if text in name.casefold()}
    events = set()
    for event in bank.events:
        if text in _label(event.name).casefold():
            events.add(event.event_id)
            matched.update(key for key in event.media_refs if key in index)
    return sorted(matched), names, events


def _describe(entries, bank, names, matching):
    # Bound output on banks with a large fan-out. Only the displayed page is expanded.
    by_id = {row["id"]: row for row in entries}
    for key, row in by_id.items():
        row.update(short_name=names.get(key, ""), events=[], event_count=0)
    for wanted in (True, False) if matching else (False,):
        for event in bank.events:
            if (event.event_id in matching) != wanted:
                continue
            label = _label(event.name)
            for key in event.media_refs:
                if key in by_id:
                    row = by_id[key]
                    row["event_count"] += 1
                    if len(row["events"]) < 3:
                        row["events"].append({"id": event.event_id, "name": label})


def _inputs(specs):
    selected = {}
    for spec in specs:
        key, sep, path = spec.partition("=")
        if (
            not sep
            or not path
            or not key.isascii()
            or not key.isdigit()
            or len(key) > 10
            or not 0 < int(key) <= 0xFFFFFFFF
            or int(key) in selected
            or Path(path).suffix.lower() != ".wav"
        ):
            raise ValueError("Select each media ID once with ID=voice.wav")
        selected[int(key)] = Path(path)
    if len(selected) > 256:
        raise ValueError("Select at most 256 voices")
    return selected


def _plan(data, args):
    parsed, index = _index(data)
    local, metadata, bank = _localized(args.bank, args.info, parsed)
    selected = _inputs(args.replace)
    if selected.keys() - index.keys():
        raise ValueError("Unknown Wwise media ID")
    report = {
        "schema": "said.wwise.review.v1",
        "bank_id": parsed.bank_id,
        "version": parsed.version,
        "bank_sha256": hash_bytes(data),
        "info_sha256": metadata,
        "media_count": len(index),
        "adapt_wav": args.adapt_wav,
        "entries": [],
        "payload_bytes": 0,
    }
    changes = []
    query = getattr(args, "query", "")
    if not selected:
        if not 0 <= args.offset or not 1 <= args.limit <= 250 or args.adapt_wav:
            raise ValueError("Invalid Wwise inventory options")
        hits, names, matching = _search(index, bank, query)
        report["match_count"] = len(hits)
        keys = hits[args.offset : args.offset + args.limit]
    else:
        if args.offset or args.limit != 100 or query:
            raise ValueError("Pagination only applies to the inventory")
        keys = sorted(selected)
    for key in keys:
        start, size = index[key]
        row = {"id": key, "bytes": size, "eligible": False}
        report["entries"].append(row)
        try:
            if not local.get(key) or size > mod.MAX_TAKE:
                raise ValueError("Unconfirmed localized in-memory media")
            original = data[start : start + size]
            grid, within, pcm = _voice(original)
        except ValueError:
            if selected:
                raise ValueError(
                    f"Wwise ID {key} is not a verified embedded PCM16 target"
                ) from None
            row["reason"] = (
                "metadata"
                if not local.get(key)
                else "size"
                if size > mod.MAX_TAKE
                else "format"
            )
            continue
        row.update(
            eligible=True,
            language=local[key],
            rate=grid[2],
            channels=grid[3],
            frames=len(pcm) // (2 * grid[3]),
        )
        if not selected:
            continue
        if report["payload_bytes"] + len(pcm) > MAX_CHANGE:
            raise ValueError("Replacement budget exceeded")
        path = selected[key]
        if plain_path(path).st_size > mod.MAX_TAKE:
            raise ValueError("Voice exceeds the take budget")
        pin = hash_file(path)
        stats = {"payload_bytes": path.stat().st_size, "revision": pin}
        source, digest, _ = mod.prepare_wave(
            original,
            path,
            pin,
            str(key),
            stats,
            pcm_only=True,
            adapt_wav=args.adapt_wav,
        )
        converted = mod.overlay_take(source)
        if hash_bytes(converted) != digest or overlay_grid(converted) != grid:
            raise mod.ArchiveChanged("Input voice changed")
        *_, replacement = _wave_parts(converted, strict=True)
        if len(replacement) != len(pcm) or pcm == replacement:
            raise ValueError(
                f"Wwise ID {key} requires a changed take of exactly {row['frames']} frames"
            )
        row.update(
            source_sha256=pin,
            pcm_sha256=hash_bytes(replacement),
            adapted=bool(stats.get("conversions")),
        )
        changes.append((start + within, replacement))
        report["payload_bytes"] += len(pcm)
    report["revision"] = hash_bytes(json.dumps(report, sort_keys=True).encode())
    if selected:
        names = {
            m.media_id: _label(m.short_name)
            for m in bank.media
            if m.media_id in selected
        }
        matching = set()
    _describe(report["entries"], bank, names, matching)
    return report, sorted(changes)


def _emit(data, stage, changes):
    digest = hashlib.sha256()
    cursor = 0
    with stage.open("xb") as target:

        def write(raw):
            if target.write(raw) != len(raw):
                raise ValueError("Short Wwise write")
            digest.update(raw)

        for pos, replacement in [*changes, (len(data), b"")]:
            if pos < cursor:
                raise ValueError("Overlapping replacements")
            while cursor < pos:
                end = min(cursor + 1024 * 1024, pos)
                write(data[cursor:end])
                cursor = end
            write(replacement)
            cursor = pos + len(replacement)
    return digest.hexdigest()


def run(args):
    bank = args.bank
    if bank.suffix.lower() != ".bnk" or not plain_path(bank).st_size:
        raise ValueError("Select a regular Wwise BNK")
    if bool(args.out) != bool(args.revision) or (args.out and not args.replace):
        raise ValueError(
            "Use --replace and review before supplying --out and --revision together"
        )
    with (
        bank.open("rb") as handle,
        mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data,
    ):
        report, changes = _plan(data, args)
        if not args.out:
            return report
        if args.revision != report["revision"]:
            raise mod.ArchiveChanged("Bank, metadata or takes changed since review")
        out = args.out.parent.resolve(strict=True) / args.out.name
        if (
            out.suffix.lower() != ".bnk"
            or out.is_relative_to(args.info.parent.resolve())
            or os.path.lexists(out)
        ):
            raise ValueError("Select a new BNK outside the SoundBanksInfo tree")
        stage = out.with_name(uuid.uuid4().hex + ".pending")
        digest = _emit(data, stage, changes)
        with (
            stage.open("rb") as f,
            mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as result,
        ):
            if (
                len(result) != len(data)
                or _index(result) != _index(data)
                or hash_bytes(result) != digest
            ):
                raise ValueError("Output bank verification failed")
            cursor = 0
            for pos, pcm in [*changes, (len(result), b"")]:
                while cursor < pos:
                    end = min(pos, cursor + 1024 * 1024)
                    if result[cursor:end] != data[cursor:end]:
                        raise ValueError("Unexpected change outside selected voice")
                    cursor = end
                cursor = pos + len(pcm)
                if result[pos:cursor] != pcm:
                    raise ValueError("Output voice verification failed")
        if (
            _plan(data, args)[0] != report
            or hash_file(bank) != report["bank_sha256"]
            or mod.is_linked(stage)
            or hash_file(stage) != digest
        ):
            raise mod.ArchiveChanged("Bank or inputs changed during export")
    rename_exclusive(stage, out)
    return {
        **report,
        "schema": "said.wwise.export.v1",
        "output_sha256": digest,
        "runtime": "unverified",
    }

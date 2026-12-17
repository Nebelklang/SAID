"""Cross-adapter Telltale regressions using generated assets."""
import hashlib
import io
import json
import math
import struct
import wave
from pathlib import Path

import pytest

from said.game import adapters, telltale_audio, telltale_lipsync
from said.ui import disc_session, edition_restore, media_preview


def _nctt(members):
    names=bytearray()
    records=[]
    payload=bytearray()
    for name,data in members.items():
        records.append(struct.pack("<QQIIHH",0,len(payload),len(data),0,0,len(names)))
        names.extend(name.encode("ascii")+b"\0")
        payload.extend(data)
    index=struct.pack("<4sII",b"4ATT",65536,len(records))+b"".join(records)
    body=index+names.ljust(65536,b"\0")+payload
    return struct.pack("<4sQ",b"NCTT",len(body))+body


def _pcm(freq):
    out=io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,32000,0,"NONE",""))
        stream.writeframes(b"".join(struct.pack("<h",int(9000*math.sin(2*math.pi*freq*i/32000)))
                                   for i in range(32000)))
    return out.getvalue()


@pytest.mark.parametrize("target_in_archive",[False,True])
def test_native_edition_archive_voice_and_animation(tmp_path,monkeypatch,target_in_archive):
    from test_said_telltale_audio import _voice,_tools,_legacy_library
    from test_said_telltale_dialogue import _document,_record
    from test_said_telltale_lipsync import _animation
    _tools(b"libspeex")
    _legacy_library()
    target=tmp_path/"destination"; target.mkdir()
    donor=tmp_path/"earlier"; donor.mkdir()
    target_name="12345678.vox"
    animation_name="12345678.anm"
    template=_voice(51)
    original=telltale_audio.encode(template,_pcm(250))
    replacement=telltale_audio.encode(template,_pcm(500))
    animation,_,_=_animation()
    langdb=_document(_record(12345678,"Example line"))
    target_animation=telltale_lipsync.retime_animation(animation,voice_id="12345678",
                            source_frames=32000,source_rate=32000,target_frames=38400,target_rate=32000)
    bank_members={animation_name:target_animation,"english.langdb":langdb}
    if target_in_archive:
        bank_members[target_name]=original
    else:
        (target/"Voice").mkdir()
        (target/"Voice"/target_name).write_bytes(original)
    target_bank=target/"game_english.ttarch2"
    target_bank.write_bytes(_nctt(bank_members))
    donor_bank=donor/"game_german.ttarch2"
    donor_bank.write_bytes(_nctt({target_name:replacement,animation_name:animation,"english.langdb":langdb}))
    originals=[target_bank,donor_bank]+([] if target_in_archive else [target/"Voice"/target_name])
    before={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in originals}
    session=disc_session.DiscSession(target,tmp_path/"output")
    session.picker=True
    monkeypatch.setattr(edition_restore,"choose",lambda kind:str(donor))
    rev=session.current.revision
    result=session.action(dict(revision=rev,edition="pick"))
    assert result["total"]==1 and result["matched"]==1
    assert result["rows"][0]["basis"]=="resource_id"
    assert result["target_animation_language"]=="en" and result["donor_animation_language"]=="de"
    token=result["token"]
    selected=result["rows"][0]["id"]
    heard=session.action(dict(revision=rev,edition="listen",token=token,target=selected))
    assert heard["lip_curve"]["frames"]==32000
    result=session.action(dict(revision=rev,edition="export",token=token,targets="all",confirmed=True))
    assert result["native_animations"]==result["lip_curves"]==result["archive_candidates"]==1
    assert (result["prepared"],result["review"])==((0,1) if target_in_archive else (1,0))
    folder=tmp_path/"output/Edition-restorations"/result["folder"]
    row,=json.loads((folder/"edition.json").read_bytes())["rows"]
    assert row["native_encoding"]=="copied"
    assert (folder/row["file"]).read_bytes()==replacement
    assert (folder/row["native_animation"]).read_bytes()==animation
    assert json.loads((folder/row["lip_curve"]).read_bytes())["native"] is False
    with pytest.raises(ValueError):
        session.action(dict(revision=rev,edition="build_archives",token=token,confirmed=False))
    archive_result=session.action(dict(revision=rev,edition="build_archives",token=token,confirmed=True))
    assert archive_result["archives"]==1 and archive_result["members"]==(2 if target_in_archive else 1)
    new_bank=folder/"Archives/game_english.ttarch2"
    entries={member["name"]:member for member in telltale_audio.archive_index(new_bank)}
    assert telltale_audio.read_entry(new_bank,entries[animation_name])==animation
    assert telltale_audio.read_entry(new_bank,entries["english.langdb"])==langdb
    if target_in_archive:
        assert telltale_audio.read_entry(new_bank,entries[target_name])==replacement
    with pytest.raises(ValueError):
        session.action(dict(revision=rev,edition="build_archives",token=token,confirmed=True))
    meta=media_preview.bank_tracks(donor_bank)
    track,=meta["tracks"]
    kind,wav=media_preview.play(donor_bank,track,0,False)
    assert kind=="audio/wav"
    assert telltale_lipsync.voice_curve(wav)["frames"]==32000
    inventory=adapters.assets(donor,auto_install=False)
    text,= [row for row in inventory["assets"] if row["kind"]=="text"]
    voice,= [row for row in inventory["assets"] if row["kind"]=="audio"]
    assert json.loads(adapters.read_text(donor,text["id"],record=text))=={"12345678":"Example line"}
    assert adapters.read_bytes(donor,voice["id"],max_bytes=1<<20,record=voice)[1]=="12345678.wav"
    assert {p:hashlib.sha256(p.read_bytes()).hexdigest() for p in before}==before

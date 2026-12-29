"""Local Edge acceptance with synthetic files and a deterministic speech response."""
import base64
import io
import os
import threading
import wave
from pathlib import Path

import pytest


def test_private_mod_workspace(tmp_path, monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch)


def test_large_mod_project(tmp_path, monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_large_project)


def test_large_mod_source(tmp_path, monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_large_source)


def test_mod_private_voice(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_private_voice)


def verify_private_voice(page,pw,tmp_path,original):
    import json
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    voice=dict(format="SAID-voice-1",role="Mira",words="Vertrauliche Probe",audio=base64.b64encode(original).decode())
    foreign='{"format":"other","description":"SAID-voice-1","nested":{"format":"SAID-voice-1"}}\r\n'
    page.evaluate("""async ([voice,foreign])=>{
      const root=await navigator.storage.getDirectory(),folders=[];
      for(const name of ["safe","voice","renamed","export"]){
        const dir=await root.getDirectoryHandle(name,{create:true});
        folders.push(dir);
        async function put(folder,path,content){
          const handle=await folder.getFileHandle(path,{create:true}),writer=await handle.createWritable();
          await writer.write(content);await writer.close();
        }
        if(name==="safe")await put(dir,"dialog.voice.json",foreign);
        if(name==="voice"||name==="renamed"){
          await put(dir,"other.txt","Must not leak");
          const inner=await dir.getDirectoryHandle("samples",{create:true});
          if(name==="voice")await put(inner,"Mira.VOICE.JSON",JSON.stringify(voice));
          else await put(inner,"sample.json",JSON.stringify({audio:voice.audio,words:voice.words,role:voice.role,
                                                             format:voice.format},null,2));
        }
      }
      window.picks=0;window.showDirectoryPicker=async()=>folders[picks++];
    }""",[voice,foreign])
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    path=mod.get_by_label("Relativer Pfad")
    note=mod.locator("[role=status]")
    add.click()
    pw.expect(path).to_have_value("dialog.voice.json")
    for filename in ["Mira.VOICE.JSON","sample.json"]:
        add.click()
        pw.expect(note).to_contain_text("SAID-Stimmdatei im Mod-Ordner")
        pw.expect(note).to_contain_text("samples/"+filename)
        pw.expect(note).not_to_contain_text(voice["words"])
        pw.expect(path.locator("option")).to_have_count(1)
    mod.get_by_text("Text korrigieren",exact=True).click()
    box=mod.locator("textarea")
    box.fill(json.dumps(voice))
    pw.expect(box).to_have_attribute("aria-invalid","true")
    export=mod.get_by_text("Arbeitskopie separat exportieren",exact=True)
    export.click()
    pw.expect(note).to_contain_text("SAID-Stimmdatei im Mod-Ordner")
    pw.expect(box).to_be_focused()
    assert page.evaluate("()=>picks")==3
    page.once("dialog",lambda d:d.accept())
    mod.get_by_text("Originaltext wiederherstellen",exact=True).click()
    pw.expect(box).to_have_attribute("aria-invalid","false")
    export.click()
    pw.expect(note).to_contain_text("1/1")
    assert page.evaluate("""async folder=>{
      const root=await navigator.storage.getDirectory(),out=await root.getDirectoryHandle("export");
      const result=await out.getDirectoryHandle(folder),names=[];
      for await(const name of result.keys())names.push(name);
      const file=await (await result.getFileHandle("dialog.voice.json")).getFile();
      return [names,Array.from(new Uint8Array(await file.arrayBuffer()))];
    }""",note.inner_text().split(" · ")[0])==[["dialog.voice.json"],list(foreign.encode())]


def test_mod_verified_backup(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_backup)


def verify_backup(page,pw,tmp_path,original):
    import json
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      const dir=await root.getDirectoryHandle("source",{create:true});
      const file=await dir.getFileHandle("a.txt",{create:true});
      const w=await file.createWritable();await w.write("Original");await w.close();
      const meta=await dir.getFileHandle("unrelated.mod.json",{create:true});
      const metadata=await meta.createWritable();await metadata.write('{"schema":"other"}');await metadata.close();
      const out=await root.getDirectoryHandle("saves",{create:true});
      const inside=await dir.getDirectoryHandle("inside",{create:true});
      const choices=[dir,inside,out,out,out,out,dir];
      window.showDirectoryPicker=async()=>choices.shift();
      window.readBackups=async()=>{
        const results={};
        for await(const folder of out.values()){
          const names=[];
          for await(const child of folder.values())names.push(child.name);
          const data=await (await folder.getFileHandle("SAID.mod.json")).getFile();
          results[folder.name]={names,text:await data.text()};
        }
        return results;
      };
      const read=FileSystemFileHandle.prototype.getFile;
      FileSystemFileHandle.prototype.getFile=async function(){
        const result=await read.call(this);
        if(this.name==="SAID.mod.json"&&window.fault){
          const fault=window.fault;window.fault=null;
          if(fault==="pause")await new Promise(resolve=>window.releaseBackup=resolve);
          if(fault==="change"){
            const bytes=new Uint8Array(await result.arrayBuffer());
            bytes[bytes.length-1]^=1;
            const writer=await this.createWritable();await writer.write(bytes);await writer.close();
            return read.call(this);
          }
        }
        return result;
      };
    }""")
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    add.click()
    edit=mod.get_by_text("Text korrigieren",exact=True)
    edit.click()
    box=mod.locator("textarea")
    box.fill("Sicherung A")
    draft=mod.locator(".mod-draft")
    draft.locator("summary").click()
    backup=draft.get_by_text("Projekt in neuem Ordner sichern und prüfen",exact=True)
    status=mod.locator("[role=status]")
    warning=mod.get_by_text("Ungespeicherte Mod-Änderungen.",exact=False)
    backup.click()
    pw.expect(status).to_contain_text("Außerhalb aller Quellordner")
    pw.expect(warning).to_be_visible()
    assert page.evaluate("()=>readBackups()")=={}
    page.evaluate("()=>window.fault='change'")
    backup.click()
    pw.expect(status).to_contain_text("Datei weicht nach dem Schreiben ab")
    pw.expect(warning).to_be_visible()
    page.evaluate("()=>window.fault='pause'")
    backup.click()
    page.wait_for_function("()=>typeof releaseBackup==='function'")
    stop_with_keyboard(page,pw,mod.get_by_text("Sicherung stoppen",exact=True))
    page.evaluate("()=>releaseBackup()")
    pw.expect(status).to_contain_text("Sicherung gestoppt")
    pw.expect(warning).to_be_visible()
    failed=page.evaluate("()=>readBackups()")
    assert len(failed)==2 and all("SAID-INCOMPLETE.txt" in item["names"] for item in failed.values())
    def verified():
        backup.click()
        pw.expect(status).to_contain_text("Projekt gespeichert und geprüft")
        pw.expect(warning).to_be_hidden()
        pw.expect(mod.get_by_text("Projektdatei erhalten",exact=True)).to_be_hidden()
        assert not page.evaluate("async()=> (await import('/dom.js')).draftsPending()")
        return status.inner_text().split(" · ")[1].split("/")[0]
    first=verified()
    box.fill("Sicherung B")
    pw.expect(warning).to_be_visible()
    second=verified()
    files=page.evaluate("()=>readBackups()")
    assert first!=second and len(files)==4
    assert all(files[name]==failed[name] for name in failed)
    for folder,text in [(first,"Sicherung A"),(second,"Sicherung B")]:
        assert files[folder]["names"]==["SAID.mod.json"]
        assert json.loads(files[folder]["text"])["changes"][0]["text"]==text
    with page.expect_download() as downloaded:
        draft.get_by_text("Kompaktes Projekt speichern",exact=True).click()
    compact=downloaded.value.path().read_bytes()
    page.once("dialog",lambda dialog:dialog.accept())
    mod.get_by_text("Arbeitskopie schließen",exact=True).click()
    page.evaluate("""async name=>{
      const root=await navigator.storage.getDirectory(),out=await root.getDirectoryHandle("saves");
      const backup=await out.getDirectoryHandle(name),pick=window.showDirectoryPicker;
      window.showDirectoryPicker=async()=>{window.showDirectoryPicker=pick;return backup};
    }""",first)
    add.click()
    pw.expect(status).to_contain_text("SAID-Projektdatei im Mod-Ordner")
    pw.expect(status).to_contain_text("SAID.mod.json")
    pw.expect(mod.get_by_label("Relativer Pfad")).to_be_hidden()
    page.evaluate("""async bytes=>{
      const root=await navigator.storage.getDirectory(),dir=await root.getDirectoryHandle("compact",{create:true});
      const file=await dir.getFileHandle("test.saidmod",{create:true});
      const writer=await file.createWritable();await writer.write(new Uint8Array(bytes));await writer.close();
      const pick=window.showDirectoryPicker;
      window.showDirectoryPicker=async()=>{window.showDirectoryPicker=pick;return dir};
    }""",list(compact))
    add.click()
    pw.expect(status).to_contain_text("test.saidmod")
    pw.expect(mod.get_by_label("Relativer Pfad")).to_be_hidden()
    draft.locator("summary").click()
    draft.get_by_label("Projektdatei laden",exact=True).set_input_files(dict(
        name="SAID.mod.json",mimeType="application/json",buffer=files[first]["text"].encode()))
    pw.expect(draft).to_contain_text("Nächster Ordner · source")
    add.click()
    pw.expect(status).to_contain_text("Projekt geladen")
    edit.click()
    pw.expect(box).to_have_value("Sicherung A")
    assert page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory(),dir=await root.getDirectoryHandle("source");
      const inside=await dir.getDirectoryHandle("inside");
      for await(const name of inside.keys())return name;
      return (await (await dir.getFileHandle("a.txt")).getFile()).text();
    }""")=="Original"


def test_mod_draft_guard(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_draft_guard)


def verify_draft_guard(page,pw,tmp_path,original):
    mod=page.locator(".mod-workspace")
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    def open_source():
        mod.locator(":scope > summary").click()
        page.evaluate("""async()=>{
          const root=await navigator.storage.getDirectory();
          const dir=await root.getDirectoryHandle("draft",{create:true});
          const file=await dir.getFileHandle("a.txt",{create:true});
          if(!(await file.getFile()).size){
            const w=await file.createWritable();await w.write("Anfang");await w.close();
          }
          window.showDirectoryPicker=async()=>dir;
        }""")
    def pending():
        return page.evaluate("()=>!window.dispatchEvent(new Event('beforeunload',{cancelable:true}))")
    def app_pending():
        return page.evaluate("async()=> (await import('/dom.js')).draftsPending()")
    def download():
        with page.expect_download() as downloaded:
            mod.get_by_text("Projektdatei speichern",exact=True).click()
        return downloaded.value.path().read_bytes()
    open_source()
    add.click()
    edit=mod.get_by_text("Text korrigieren",exact=True)
    edit.click()
    box=mod.locator("textarea")
    pw.expect(box).to_have_value("Anfang")
    assert not pending() and not app_pending()
    box.fill("Entwurf")
    assert pending()
    warning=mod.get_by_text("Ungespeicherte Mod-Änderungen.",exact=False)
    pw.expect(warning).to_be_visible()
    assert app_pending()
    box.fill("Anfang")
    pw.expect(warning).to_be_hidden()
    assert not pending() and not app_pending()
    box.fill("Erster Text")
    download()
    received=mod.get_by_text("Projektdatei erhalten",exact=True)
    pw.expect(received).to_be_visible()
    assert pending() and app_pending()
    box.fill("Zweiter Text")
    pw.expect(received).to_be_hidden()
    assert pending()
    page.evaluate("()=>{location.hash='#/models'}")
    pw.expect(mod).to_have_count(0)
    assert pending()
    page.evaluate("()=>{location.hash='#/projects'}")
    pw.expect(box).to_have_value("Zweiter Text")
    # A successful local TXT import replaces the start form in this same session.
    mod.locator(":scope > summary").click()
    form=page.locator(".browser-start")
    form.locator("input[name=work]").fill("Testspiel")
    form.locator("input[name=source]").fill("en")
    form.locator("input[name=target]").fill("de")
    form.locator("input[type=file]:visible").set_input_files(dict(
        name="synthetic.txt",mimeType="text/plain",buffer=b"One test sentence."))
    with page.expect_response("**/api/project-import") as imported:
        form.get_by_text("Projekt anlegen",exact=True).click()
    assert imported.value.ok
    pw.expect(form).to_have_count(0)
    page.evaluate("()=>{location.hash='#/projects'}")
    page.locator(".start-types button[value=game]").click()
    mod.locator(":scope > summary").click()
    pw.expect(box).to_have_value("Zweiter Text")
    assert pending() and app_pending()
    dialogs=[]
    page.once("dialog",lambda dialog:(dialogs.append(dialog.type),dialog.dismiss()))
    with page.expect_event("dialog"):
        page.evaluate("()=>{setTimeout(()=>location.reload(),0)}")
    assert dialogs==["beforeunload"]
    pw.expect(box).to_have_value("Zweiter Text")
    saved=download()
    received.click()
    pw.expect(received).to_be_hidden()
    assert not pending() and not app_pending()
    box.fill("Dritter Text")
    pw.expect(warning).to_be_visible()
    box.fill("Zweiter Text")
    pw.expect(warning).to_be_hidden()
    assert not pending()
    page.reload()
    page.locator(".start-types button[value=game]").click()
    open_source()
    mod.locator(".mod-draft summary").click()
    mod.get_by_label("Projektdatei laden",exact=True).set_input_files(dict(
        name="guard.mod.json",mimeType="application/json",buffer=saved))
    pw.expect(mod).to_contain_text("Nächster Ordner · draft")
    add.click()
    pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
    assert not pending()
    edit.click()
    pw.expect(box).to_have_value("Zweiter Text")
    assert not pending()
    close=mod.get_by_text("Arbeitskopie schließen",exact=True)
    box.fill("Noch nicht gesichert")
    pw.expect(warning).to_be_visible()
    messages=[]
    page.once("dialog",lambda dialog:(messages.append(dialog.message),dialog.dismiss()))
    close.click()
    assert "Ungespeicherte Änderungen verwerfen?" in messages[0] and "1 · draft" in messages[0]
    pw.expect(box).to_have_value("Noch nicht gesichert")
    assert pending() and app_pending()
    page.once("dialog",lambda dialog:dialog.accept())
    close.click()
    pw.expect(add).to_be_focused()
    pw.expect(box).to_have_count(0)
    pw.expect(close).to_be_hidden()
    assert not pending() and not app_pending()
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      const dir=await root.getDirectoryHandle("fresh",{create:true});
      const file=await dir.getFileHandle("a.txt",{create:true});
      const w=await file.createWritable();await w.write("Anderes Projekt");await w.close();
      window.showDirectoryPicker=async()=>dir;
    }""")
    add.click()
    pw.expect(mod).to_contain_text("1 · fresh")
    pw.expect(mod).not_to_contain_text("1 · draft")
    edit.click()
    pw.expect(box).to_have_value("Anderes Projekt")
    assert not pending() and not app_pending()
    page.once("dialog",lambda dialog:(messages.append(dialog.message),dialog.accept()))
    close.click()
    assert "Arbeitskopie schließen?" in messages[-1] and "verwerfen" not in messages[-1]
    pw.expect(add).to_be_focused()
    assert page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory(),dir=await root.getDirectoryHandle("draft");
      return (await (await dir.getFileHandle("a.txt")).getFile()).text();
    }""")=="Anfang"
    assert not pending() and not app_pending()


def test_mod_source_move(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_source_move)


def verify_source_move(page,pw,tmp_path,original):
    import json
    mod=page.locator(".mod-workspace")
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    draft=mod.locator(".mod-draft")
    loader=draft.get_by_label("Projektdatei laden",exact=True)
    complete=draft.get_by_label("Beim Speichern alle Quelldateien prüfen")
    note=mod.locator("[role=status]")

    def open_project(folders):
        mod.locator(":scope > summary").click()
        draft.locator(":scope > summary").click()
        page.evaluate("""async names=>{
          const root=await navigator.storage.getDirectory(),folders=[];
          const read=FileSystemFileHandle.prototype.getFile;
          FileSystemFileHandle.prototype.getFile=async function(){
            const file=await read.call(this);
            return new File([file],file.name,{lastModified:window.stamp});
          };
          for(const name of names){
            const parent=await root.getDirectoryHandle(name,{create:true});
            const dir=await parent.getDirectoryHandle("Dialog",{create:true});
            for(const path of ["a.txt","keep.bin"]){
              const file=await dir.getFileHandle(path,{create:true});
              const w=await file.createWritable();
              await w.write(path==="a.txt"?"Hallo":name==="bad"?"1235":"1234");await w.close();
            }
            folders.push([dir,name==="base"?1000:2000]);
          }
          window.showDirectoryPicker=async()=>{
            const [dir,stamp]=folders.shift();window.stamp=stamp;return dir;
          };
        }""",folders)

    def reload(folders):
        page.reload()
        page.locator(".start-types button[value=game]").click()
        open_project(folders)

    def save(name):
        with page.expect_download() as downloaded:
            mod.get_by_text("Projektdatei speichern",exact=True).click()
        downloaded.value.save_as(tmp_path/name)
        return json.loads((tmp_path/name).read_bytes())

    open_project(["base"])
    add.click()
    path=mod.get_by_label("Relativer Pfad")
    path.select_option("a.txt")
    edit=mod.get_by_text("Text korrigieren",exact=True)
    edit.click()
    mod.locator("textarea").fill("Entwurf")
    assert len(save("small.mod.json")["changes"])==1
    complete.check()
    full=save("full.mod.json")
    assert full["verifyAll"] and len(full["changes"])==2
    reload(["copy"])
    add.click()
    pw.expect(path.locator("option")).to_have_count(2)
    pw.expect(loader).to_be_enabled()
    loader.set_input_files(tmp_path/"small.mod.json")
    pw.expect(note).to_contain_text("keine Prüfsumme gespeichert")
    pw.expect(note).to_contain_text("keep.bin")
    pw.expect(mod).to_contain_text("0 geändert")
    loader.set_input_files(tmp_path/"full.mod.json")
    pw.expect(note).to_contain_text("2 mit geändertem Zeitstempel inhaltsgleich")
    pw.expect(complete).to_be_checked()
    edit.click()
    pw.expect(mod.locator("textarea")).to_have_value("Entwurf")
    moved=save("moved.mod.json")
    assert moved["changes"]==full["changes"] and moved["inventory"]!=full["inventory"]
    reload(["bad","copy"])
    loader.set_input_files(tmp_path/"full.mod.json")
    pw.expect(draft).to_contain_text("Nächster Ordner · Dialog")
    add.click()
    pw.expect(note).to_contain_text("passen nicht zusammen")
    pw.expect(note).to_contain_text("keep.bin")
    pw.expect(path).to_be_hidden()
    add.click()
    pw.expect(note).to_contain_text("Projekt geladen")
    pw.expect(path).to_have_value("a.txt")
    assert save("retry.mod.json")==moved
    reload(["bad","copy"])
    loader.set_input_files(tmp_path/"moved.mod.json")
    pw.expect(draft).to_contain_text("Nächster Ordner · Dialog")
    add.click()
    pw.expect(note).to_contain_text("keep.bin")
    pw.expect(draft).to_contain_text("Nächster Ordner · Dialog")
    pw.expect(add).to_be_enabled()
    add.click()
    pw.expect(note).to_contain_text("Projekt geladen")
    assert save("same-time.mod.json")==moved
    reload(["bad"])
    add.click()
    pw.expect(path.locator("option")).to_have_count(2)
    pw.expect(loader).to_be_enabled()
    loader.set_input_files(tmp_path/"moved.mod.json")
    pw.expect(note).to_contain_text("passen nicht zusammen")
    pw.expect(note).to_contain_text("keep.bin")
    pw.expect(mod).to_contain_text("0 geändert")

    # Identical metadata and folder names, differing only in an untouched file.
    reload(["copy","bad"])
    add.click()
    pw.expect(mod).to_contain_text("1 · Dialog")
    add.click()
    pw.expect(draft).to_contain_text("Gleichnamige Ordner erkannt")
    pw.expect(complete).to_be_disabled()
    pw.expect(complete).to_be_checked()
    path.select_option("a.txt")
    edit.click()
    mod.locator("textarea").fill("Erste Variante")
    pair=save("pair.mod.json")
    assert pair["verifyAll"] and len(pair["changes"])==4
    reload(["bad","copy","bad"])
    loader.set_input_files(tmp_path/"pair.mod.json")
    pw.expect(draft).to_contain_text("Dialog · 1 / 2")
    add.click()
    pw.expect(note).to_contain_text("keep.bin")
    pw.expect(draft).to_contain_text("Dialog · 1 / 2")
    add.click()
    pw.expect(draft).to_contain_text("Dialog · 2 / 2")
    add.click()
    pw.expect(note).to_contain_text("Projekt geladen")
    assert save("ordered.mod.json")==pair
    reload(["bad","copy"])
    add.click()
    pw.expect(mod).to_contain_text("1 · Dialog")
    add.click()
    pw.expect(mod).to_contain_text("2 · Dialog")
    pw.expect(loader).to_be_enabled()
    loader.set_input_files(tmp_path/"pair.mod.json")
    pw.expect(note).to_contain_text("keep.bin")
    pw.expect(mod).to_contain_text("0 geändert")
    legacy=dict(pair,changes=[r for r in pair["changes"] if r["path"]=="a.txt"])
    del legacy["verifyAll"]
    old=tmp_path/"legacy.mod.json"
    old.write_text(json.dumps(legacy),encoding="utf8")
    page.once("dialog",lambda dialog:dialog.dismiss())
    loader.set_input_files(old)
    pw.expect(note).to_contain_text("Reihenfolge der Ordner prüfen")
    pw.expect(mod).to_contain_text("0 geändert")
    reload(["copy","bad"])
    add.click()
    pw.expect(mod).to_contain_text("1 · Dialog")
    add.click()
    pw.expect(mod).to_contain_text("2 · Dialog")
    pw.expect(loader).to_be_enabled()
    page.once("dialog",lambda dialog:dialog.accept())
    loader.set_input_files(old)
    pw.expect(note).to_contain_text("Projekt geladen")
    assert save("upgraded.mod.json")==pair
    labels=mod.get_by_text("Ordner benennen",exact=True)
    labels.click()
    first=mod.get_by_label("Kurzname für 1 · Dialog")
    second=mod.get_by_label("Kurzname für 2 · Dialog")
    first.fill("  Basis  ")
    second.fill("Neufassung")
    pw.expect(mod.get_by_label("Varianten aus Ordner")).to_contain_text("2 · Dialog (Neufassung)")
    named=save("named.mod.json")
    assert named==dict(pair,folderLabels=["Basis","Neufassung"])
    reload(["copy","bad"])
    invalid=tmp_path/"invalid-labels.mod.json"
    invalid.write_text(json.dumps(dict(pair,folderLabels=["Basis"])),encoding="utf8")
    loader.set_input_files(invalid)
    pw.expect(note).to_contain_text("passen nicht zusammen")
    loader.set_input_files(tmp_path/"named.mod.json")
    pw.expect(draft).to_contain_text("Nächster Ordner · Dialog (Basis) · 1 / 2")
    add.click()
    pw.expect(draft).to_contain_text("Nächster Ordner · Dialog (Neufassung) · 2 / 2")
    add.click()
    pw.expect(note).to_contain_text("Projekt geladen")
    labels.click()
    pw.expect(first).to_have_value("Basis")
    pw.expect(second).to_have_value("Neufassung")
    assert save("renamed.mod.json")==named
    first.fill("")
    second.fill("")
    assert save("unnamed.mod.json")==pair
    reload(["copy","bad"])
    add.click()
    pw.expect(mod).to_contain_text("1 · Dialog")
    add.click()
    pw.expect(mod).to_contain_text("2 · Dialog")
    labels.click()
    first.fill("Lokal")
    page.once("dialog",lambda dialog:dialog.dismiss())
    loader.set_input_files(tmp_path/"named.mod.json")
    pw.expect(note).to_contain_text("Kurznamen beibehalten")
    pw.expect(first).to_have_value("Lokal")
    pw.expect(mod).to_contain_text("0 geändert")
    page.once("dialog",lambda dialog:dialog.accept())
    loader.set_input_files(tmp_path/"named.mod.json")
    pw.expect(note).to_contain_text("Projekt geladen")
    pw.expect(first).to_have_value("Basis")
    assert save("replaced.mod.json")==named


def test_export_preview_navigation(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_preview_navigation)


def verify_preview_navigation(page,pw,tmp_path,original):
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      const dir=await root.getDirectoryHandle("preview",{create:true});
      for(let i=0;i<45;i++)
        await dir.getFileHandle(String(i).padStart(2,"0")+".json",{create:true});
      window.showDirectoryPicker=async()=>dir;
    }""")
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    path=mod.get_by_label("Relativer Pfad")
    pw.expect(path.locator("option")).to_have_count(45)
    last=path.locator("option").last.inner_text()
    path.select_option(last)
    mod.get_by_text("Text korrigieren",exact=True).click()
    box=mod.locator("textarea")
    box.fill('{"a":1,}')
    path.select_option(index=0)
    preview=mod.locator(".mod-preview")
    preview.locator(":scope > summary").click()
    preview.get_by_text("1 · preview · 45",exact=True).click()
    links=preview.locator("details button")
    pw.expect(links).to_have_count(41)
    pw.expect(preview).not_to_contain_text(last)
    preview.get_by_text("Weitere Pfade",exact=True).press("Enter")
    pw.expect(links).to_have_count(45)
    pw.expect(links.nth(40)).to_be_focused()
    mode=preview.get_by_label("Nur Vorschau filtern")
    mode.select_option("errors")
    pw.expect(links).to_have_count(1)
    pw.expect(links.first).to_contain_text(last+" · JSON-Syntax prüfen")
    links.first.press("Enter")
    pw.expect(path).to_have_value(last)
    pw.expect(box).to_be_focused()
    pw.expect(box).to_have_attribute("aria-invalid","true")
    assert box.evaluate("el=>el.value.slice(el.selectionStart,el.selectionEnd)")=="}"
    box.fill('{"a":1}')
    pw.expect(preview).to_contain_text("Keine Treffer in dieser Ansicht.")
    pw.expect(preview).to_contain_text("45 Dateien im Export")
    mode.select_option("all")
    pw.expect(preview).to_contain_text("1 · preview · 45")
    pw.expect(path.locator("option")).to_have_count(45)


def test_mod_text_compare(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_text_compare)


def verify_text_compare(page,pw,tmp_path,original):
    import json
    sources=["\ufeffTitel\r\nTag\r\nEnde\r\n","Titel\nNacht\nSchluss\n","Mischung\r\nZeile\n"]
    page.evaluate("""async texts=>{
      const root=await navigator.storage.getDirectory(),folders=[];
      for(const name of ["A","B","C","out"]){
        const dir=await root.getDirectoryHandle(name,{create:true});
        if(name!=="out"){
          const file=await dir.getFileHandle("lines.txt",{create:true});
          const w=await file.createWritable();await w.write(texts[folders.length]);await w.close();
        }
        folders.push(dir);
      }
      window.showDirectoryPicker=async()=>folders.length>1?folders.shift():folders[0];
    }""",sources)
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    for i in range(3):
        add.click()
        pw.expect(mod).to_contain_text(str(i+1)+" · "+"ABC"[i])
    variant=mod.get_by_label("Variante für diese Datei")
    edit=mod.get_by_text("Text korrigieren",exact=True)
    box=mod.get_by_label("Arbeitskopie · UTF-8")
    variant.select_option("1")
    edit.click()
    box.fill("Titel\nDämmerung\nSchluss\n")
    variant.select_option("0")
    edit.click()
    mod.get_by_text("Textvarianten vergleichen",exact=True).click()
    compare=mod.get_by_label("Vergleich aus Ordner")
    other=mod.locator("textarea[readonly]")
    pw.expect(other).to_have_value("Titel\nDämmerung\nSchluss\n")
    pw.expect(box).to_have_value("Titel\nTag\nEnde\n")
    apply=mod.get_by_text("Markierten Text übernehmen",exact=True)
    mark=mod.get_by_text("Erste abweichende Zeile markieren",exact=True)
    undo=mod.get_by_text("Textübernahme rückgängig machen",exact=True)
    compare.select_option(label="3 · C · Original")
    pw.expect(mod).to_contain_text("Vergleich nicht lesbar")
    pw.expect(apply).to_be_disabled()
    compare.select_option(label="2 · B · Original")
    pw.expect(other).to_have_value(sources[1])
    mark.click()
    pw.expect(mod).to_contain_text("Erste Abweichung · Zeile 2")
    page.once("dialog",lambda d:d.accept())
    apply.click()
    pw.expect(box).to_have_value("Titel\nNacht\nEnde\n")
    undo.click()
    pw.expect(box).to_have_value("Titel\nTag\nEnde\n")
    compare.select_option(label="2 · B · Bearbeitet")
    pw.expect(other).to_have_value("Titel\nDämmerung\nSchluss\n")
    mark.click()
    prompts=[]
    page.once("dialog",lambda d:(prompts.append(d.message),d.dismiss()))
    apply.click()
    assert "2 · B · Bearbeitet → 1 · A" in prompts[0]
    pw.expect(box).to_have_value("Titel\nTag\nEnde\n")
    page.once("dialog",lambda d:d.accept())
    apply.click()
    pw.expect(variant).to_have_value("0")
    pw.expect(box).to_have_value("Titel\nDämmerung\nEnde\n")
    with page.expect_download() as downloaded:
        mod.get_by_text("Projektdatei speichern",exact=True).click()
    expected="\ufeffTitel\r\nDämmerung\r\nEnde\r\n"
    changes=json.loads(downloaded.value.path().read_bytes())["changes"]
    assert [row["text"] for row in changes]==[expected,"Titel\nDämmerung\nSchluss\n"]
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.set_viewport_size({"width":1440,"height":920})
    assert box.bounding_box()["x"]<other.bounding_box()["x"]
    exports={}
    def check_export(content):
        mod.get_by_text("Arbeitskopie separat exportieren",exact=True).click()
        note=mod.locator("[role=status]")
        pw.expect(note).to_contain_text("1/1")
        name=note.inner_text().split(" · ")[0]
        assert name not in exports
        exports[name]=content
        assert page.evaluate("""async names=>{
          const root=await navigator.storage.getDirectory(),out=await root.getDirectoryHandle("out");
          const read=async dir=>Array.from(new Uint8Array(await (await (await dir.getFileHandle("lines.txt")).getFile()).arrayBuffer()));
          return Promise.all([...names.map(async name=>read(await out.getDirectoryHandle(name))),
            read(await root.getDirectoryHandle("A")),read(await root.getDirectoryHandle("B"))]);
        }""",list(exports))==[list(v.encode()) for v in [*exports.values(),*sources[:2]]]
    check_export(expected)
    box.fill("Neue Änderung")
    pw.expect(undo).to_be_hidden()
    compare.select_option(label="2 · B · Original")
    pw.expect(other).to_have_value(sources[1])
    following=mod.get_by_text("Nächste Abweichung",exact=True)
    insert=mod.get_by_text("Fehlende Zeilen einfügen",exact=True)
    remove=mod.get_by_text("Zusätzliche Zeilen entfernen",exact=True)
    def selection(control):
        return control.evaluate("el=>el.value.slice(el.selectionStart,el.selectionEnd)")
    for reduced,missing in [("",sources[1]),("Nacht\nSchluss\n","Titel\n"),("Titel\nSchluss\n","Nacht\n"),
                            ("Titel\nNacht\n","Schluss\n"),
                            ("Titel\nNacht\nSchluss","\n"),("Titel\nNacht","\nSchluss\n")]:
        box.fill(reduced)
        mark.click()
        pw.expect(insert).to_be_visible()
        assert selection(box)=="" and selection(other)==missing
        page.once("dialog",lambda d:d.dismiss())
        insert.click()
        pw.expect(box).to_have_value(reduced)
        page.once("dialog",lambda d:d.accept())
        insert.click()
        pw.expect(box).to_have_value(sources[1])
        undo.click()
        pw.expect(box).to_have_value(reduced)
    expanded="Titel\nZusatz\nNacht\nEnde\n"
    box.fill(expanded)
    mark.click()
    assert selection(box)=="Zusatz\n" and selection(other)==""
    following.click()
    pw.expect(mod).to_contain_text("Abweichung · Zeile 4 · Vergleichszeile 3")
    assert selection(box)=="Ende" and selection(other)=="Schluss"
    following.click()
    pw.expect(mod).to_contain_text("Keine weitere Abweichung")
    assert not selection(box) and not selection(other)
    apply.click()
    pw.expect(mod).to_contain_text("In beiden Texten eine Stelle markieren.")
    pw.expect(box).to_have_value(expanded)
    mark.click()
    box.evaluate("el=>el.setSelectionRange(0,5)")
    remove.click()
    pw.expect(mod).to_contain_text("Auswahl geändert")
    pw.expect(box).to_have_value(expanded)
    mark.click()
    page.once("dialog",lambda d:d.accept())
    remove.click()
    pw.expect(box).to_have_value("Titel\nNacht\nEnde\n")
    undo.click()
    pw.expect(box).to_have_value(expanded)
    box.fill(sources[1]+"Anhang\n")
    mark.click()
    assert selection(box)=="Anhang\n" and not selection(other)
    page.once("dialog",lambda d:d.accept())
    remove.click()
    pw.expect(box).to_have_value(sources[1])
    box.fill("Titel\nSchluss\nNacht\n")
    mark.click()
    pw.expect(mod).to_contain_text("Zuordnung unklar")
    pw.expect(following).to_be_hidden()
    pw.expect(remove).to_be_hidden()
    pw.expect(insert).to_be_hidden()
    assert not selection(box) and not selection(other)
    apply.click()
    pw.expect(box).to_have_value("Titel\nSchluss\nNacht\n")
    box.fill(sources[1])
    mark.click()
    pw.expect(mod).to_contain_text("Texte sind gleich.")
    fill_line=mod.get_by_text("Leerzeile füllen",exact=True)
    clear_line=mod.get_by_text("Zeileninhalt leeren",exact=True)
    blank="Titel\n\nSchluss\n"
    box.fill(blank)
    mark.click()
    pw.expect(fill_line).to_be_visible()
    assert not selection(box) and selection(other)=="Nacht"
    page.once("dialog",lambda d:d.accept())
    fill_line.click()
    pw.expect(box).to_have_value(sources[1])
    undo.click()
    pw.expect(box).to_have_value(blank)
    box.fill("Titel\nFremd\nNacht\nNacht\nSchluss\n")
    mark.click()
    pw.expect(mod).to_contain_text("Zuordnung unklar")
    pw.expect(remove).to_be_hidden()
    pw.expect(fill_line).to_be_hidden()
    pw.expect(clear_line).to_be_hidden()
    box.fill(sources[1])
    variant.select_option("1")
    edit.click()
    box.fill(blank)
    variant.select_option("0")
    edit.click()
    mod.get_by_text("Textvarianten vergleichen",exact=True).click()
    pw.expect(other).to_have_value(blank)
    mark.click()
    pw.expect(clear_line).to_be_visible()
    assert selection(box)=="Nacht" and not selection(other)
    page.once("dialog",lambda d:d.dismiss())
    clear_line.click()
    pw.expect(box).to_have_value(sources[1])
    page.once("dialog",lambda d:d.accept())
    clear_line.click()
    pw.expect(box).to_have_value(blank)
    check_export("\ufeffTitel\r\n\r\nSchluss\r\n")
    # Identical path and content in two folders must not share undo state.
    variant.select_option("1")
    edit.click()
    mod.get_by_text("Textvarianten vergleichen",exact=True).click()
    pw.expect(undo).to_be_hidden()
    pw.expect(other).to_have_value(blank)
    box.fill("Titel\nMorgen\nSchluss\n")
    mark.click()
    page.once("dialog",lambda d:d.accept())
    clear_line.click()
    pw.expect(box).to_have_value(blank)
    variant.select_option("0")
    edit.click()
    mod.get_by_text("Textvarianten vergleichen",exact=True).click()
    pw.expect(undo).to_be_visible()
    undo.click()
    pw.expect(box).to_have_value(sources[1])
    assert selection(box)=="Nacht"
    pw.expect(other).to_have_value(blank)
    variant.select_option("1")
    edit.click()
    mod.get_by_text("Textvarianten vergleichen",exact=True).click()
    pw.expect(undo).to_be_visible()
    undo.click()
    pw.expect(box).to_have_value("Titel\nMorgen\nSchluss\n")
    assert selection(box)=="Morgen"
    pw.expect(other).to_have_value(sources[1])
    box.fill("\ufeffEingefügt")
    pw.expect(mod).to_contain_text("Einfügung verworfen")
    pw.expect(box).to_have_value("Titel\nMorgen\nSchluss\n")
    unicode_text="Titel\nMorgen \U00020000\nSchluss\n"
    box.fill(unicode_text)
    pw.expect(box).to_have_value(unicode_text)
    with page.expect_download() as downloaded:
        mod.get_by_text("Projektdatei speichern",exact=True).click()
    both=downloaded.value.path().read_bytes()
    changes=json.loads(both)["changes"]
    assert [row["text"] for row in changes]==["\ufeffTitel\r\nNacht\r\nSchluss\r\n",unicode_text]
    # A transfer can restore the original bytes. Loading another project must
    # still invalidate that transfer, even if its active file stays identical.
    variant.select_option("0")
    edit.click()
    revert=mod.get_by_text("Originaltext wiederherstellen",exact=True)
    page.once("dialog",lambda d:d.accept())
    revert.click()
    with page.expect_download() as downloaded:
        mod.get_by_text("Projektdatei speichern",exact=True).click()
    saved=downloaded.value.path().read_bytes()
    variant.select_option("1")
    edit.click()
    page.once("dialog",lambda d:d.accept())
    revert.click()
    variant.select_option("0")
    edit.click()
    mod.get_by_text("Textvarianten vergleichen",exact=True).click()
    pw.expect(other).to_have_value(sources[1])
    box.fill("Alt\nTag\nEnde\n")
    box.evaluate("el=>el.setSelectionRange(0,3)")
    other.evaluate("el=>el.setSelectionRange(0,5)")
    page.once("dialog",lambda d:d.accept())
    apply.click()
    pw.expect(box).to_have_value("Titel\nTag\nEnde\n")
    pw.expect(revert).to_be_disabled()
    pw.expect(undo).to_be_visible()
    mod.locator(".mod-draft summary").click()
    for index,bad in [(0,"Titel\r\nTag\r\n"),(0,"\ufeffTitel\nTag\n"),(1,"\ufeffTitel\n"),
                      (1,"Titel\r\nTag\n"),(1,"Titel\ud800\n"),(1,"Titel\0\n")]:
        invalid=json.loads(both)
        invalid["changes"][index]["text"]=bad
        mod.get_by_label("Projektdatei laden",exact=True).set_input_files(dict(
            name="changed.mod.json",mimeType="application/json",buffer=json.dumps(invalid).encode()))
        pw.expect(mod.locator("[role=status]")).to_contain_text("Textformat prüfen · lines.txt")
        pw.expect(undo).to_be_visible()
        pw.expect(box).to_have_value("Titel\nTag\nEnde\n")
        pw.expect(other).to_have_value(sources[1])
    mod.get_by_label("Projektdatei laden",exact=True).set_input_files(dict(
        name="other.mod.json",mimeType="application/json",buffer=saved))
    pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
    edit.click()
    mod.get_by_text("Textvarianten vergleichen",exact=True).click()
    pw.expect(box).to_have_value("Titel\nTag\nEnde\n")
    pw.expect(other).to_have_value(unicode_text)
    pw.expect(undo).to_be_hidden()


def test_mix_mod_variants(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_variant_mix)


def verify_variant_mix(page,pw,tmp_path,original):
    import json
    alternate=io.BytesIO()
    with wave.open(alternate,"wb") as stream:
        stream.setparams((1,2,16000,0,"NONE","NONE"))
        stream.writeframes(bytes([2,0])*32000)
    page.evaluate("""async ([wav,alternate])=>{
      const root=await navigator.storage.getDirectory(),dirs=[];
      for(const name of ["A","B","out"]){
        const dir=await root.getDirectoryHandle(name,{create:true});
        dirs.push(dir);
        if(name==="out")break;
        const sub=await dir.getDirectoryHandle("dialog",{create:true});
        for(const file of ["a.txt","b.bin","c.bin","line.wav","outside.bin","unique.bin"]){
          if(name==="B"&&file==="unique.bin")continue;
          const handle=await (file==="outside.bin"?dir:sub).getFileHandle(file,{create:true});
          const w=await handle.createWritable();
          await w.write(file==="line.wav"?new Uint8Array(name==="A"?wav:alternate):name+"-"+file);
          await w.close();
        }
      }
      window.showDirectoryPicker=async()=>dirs.shift();
    }""",[list(original),list(alternate.getvalue())])
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").press("Enter")
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    add.click()
    mod.get_by_text("Suchen und filtern",exact=True).click()
    mix=mod.locator(".mod-mix")
    pw.expect(mix).to_be_hidden()
    add.click()
    mix.locator(":scope > summary").click()
    folder=mix.get_by_label("Varianten aus Ordner")
    pw.expect(folder).to_have_value("1")
    search=mod.get_by_label("Pfad suchen")
    search.fill("dialog/")
    path=mod.get_by_label("Relativer Pfad")
    variant=mod.get_by_label("Variante für diese Datei")
    path.select_option("dialog/a.txt")
    edit=mod.get_by_text("Text korrigieren",exact=True)
    edit.click()
    mod.locator("textarea").fill("Entwurf in A")
    path.select_option("dialog/c.bin")
    mod.get_by_label("Diesen Pfad exportieren").uncheck()
    path.select_option("dialog/line.wav")
    cast=mod.locator(".mod-cast")
    cast.locator(":scope > summary").click()
    cast.locator(".role-voice summary").click()
    voice=dict(format="SAID-voice-1",role="Mira",words="Probe",audio=base64.b64encode(original).decode())
    cast.locator("input[type=file]").set_input_files(dict(name="Mira.voice.json",mimeType="application/json",
                                                            buffer=json.dumps(voice).encode()))
    mark=mod.get_by_label("Zum Stapel für Mira")
    mark.check()
    listen=mod.get_by_label("Hörvergleich")
    heard=mod.locator(".mod-heard")
    back=mod.get_by_text("Aktive Variante anhören",exact=True)
    def play_seconds():
        return mod.locator("audio").first.evaluate("""async audio=>{
          audio.muted=true;
          try{await audio.play();return audio.duration;}
          finally{audio.pause();}
        }""")
    def snapshot():
        with page.expect_download() as downloaded:
            mod.get_by_text("Projektdatei speichern",exact=True).click()
        return downloaded.value.path().read_bytes()
    queued=snapshot()
    assert play_seconds()==1
    listen.select_option(label="2 · B · Originaldatei")
    assert play_seconds()==2
    pw.expect(heard).to_contain_text("2 · B · line.wav · Bearbeitet wird 1 · A")
    pw.expect(mark).to_be_checked()
    pw.expect(variant).to_have_value("0")
    assert snapshot()==queued
    mod.get_by_text("Ordner benennen",exact=True).click()
    label=mod.get_by_label("Kurzname für 2 · B")
    label.fill("Studio")
    pw.expect(heard).to_contain_text("2 · B (Studio)")
    pw.expect(listen).to_have_value("1:original")
    label.fill("")
    back.click()
    pw.expect(listen).to_be_focused()
    pw.expect(listen).to_have_value("original")
    assert play_seconds()==1
    assert snapshot()==queued
    apply=mix.get_by_text("Variantenwechsel prüfen",exact=True)
    undo=mix.get_by_text("Variantenwechsel rückgängig machen",exact=True)
    review=mix.locator(".mod-mix-preview")
    review.locator("summary").click()
    pw.expect(review).to_contain_text("dialog/a.txt · 1 · A · Text korrigiert → 2 · B")
    pw.expect(review).to_contain_text("dialog/c.bin · Vom Export ausgeschlossen")
    pw.expect(review).to_contain_text("dialog/line.wav · Im offenen Stapel")
    pw.expect(review).to_contain_text("dialog/unique.bin · Im Zielordner nicht vorhanden")
    pw.expect(review).not_to_contain_text("outside.bin")
    protect=mix.get_by_label("Aktive Varianten mit eigenen Änderungen schützen")
    protect.check()
    pw.expect(review).to_contain_text("dialog/a.txt · Eigene Änderungen geschützt")
    questions=[]
    page.once("dialog",lambda d:(questions.append(d.message),d.accept()))
    apply.click()
    assert "1 sichtbare" in questions[0] and "1 mit geschützten Änderungen" in questions[0]
    pw.expect(undo).to_be_focused()
    pw.expect(mark).to_be_checked()
    path.select_option("dialog/b.bin")
    pw.expect(variant).to_have_value("1")
    review.get_by_text("dialog/a.txt · Eigene Änderungen geschützt",exact=False).click()
    pw.expect(path).to_be_focused()
    pw.expect(path).to_have_value("dialog/a.txt")
    pw.expect(search).to_have_value("dialog/")
    pw.expect(variant).to_have_value("0")
    edit.click()
    pw.expect(mod.locator("textarea")).to_have_value("Entwurf in A")
    undo.click()
    protect.uncheck()
    path.select_option("dialog/line.wav")
    mark.uncheck()
    variant.select_option("1")
    local=mod.locator(".role-voice").first
    local.locator("summary").click()
    local.locator("input[type=file]").set_input_files(dict(name="Mira.voice.json",mimeType="application/json",
                                                            buffer=json.dumps(voice).encode()))
    pw.expect(local).to_contain_text("Mira · Probe")
    variant.select_option("0")
    pw.expect(review).to_contain_text("dialog/line.wav · 1 · A → 2 · B · Rolle Mira")
    pw.expect(review).to_contain_text("1 mit Änderungen in der neuen Variante")
    variant.select_option("1")
    mod.get_by_text("Originalstimme verwenden",exact=True).click()
    variant.select_option("0")
    mark.check()
    messages=[]
    page.once("dialog",lambda d:(messages.append(d.message),d.dismiss()))
    apply.click()
    assert all(s in messages[0] for s in ["2 sichtbare","1 im Ordner","2 ausgeschlossen","1 mit Änderungen"])
    pw.expect(undo).to_be_hidden()
    page.once("dialog",lambda d:d.accept())
    apply.click()
    pw.expect(undo).to_be_focused()
    pw.expect(mark).to_be_checked()
    pw.expect(variant).to_have_value("0")
    mark.uncheck()
    path.select_option("dialog/b.bin")
    pw.expect(variant).to_have_value("1")
    variant.select_option("0")
    undo.click()
    pw.expect(mod.locator("[role=status]")).to_contain_text("Rücknahme gestoppt")
    path.select_option("dialog/a.txt")
    pw.expect(variant).to_have_value("1")
    edit.click()
    pw.expect(mod.locator("textarea")).to_have_value("B-a.txt")
    path.select_option("dialog/b.bin")
    variant.select_option("1")
    undo.click()
    pw.expect(variant).to_have_value("0")
    path.select_option("dialog/a.txt")
    edit.click()
    pw.expect(mod.locator("textarea")).to_have_value("Entwurf in A")
    page.once("dialog",lambda d:d.accept())
    apply.click()
    with page.expect_download() as downloaded:
        mod.get_by_text("Projektdatei speichern",exact=True).click()
    project=tmp_path/"mix.mod.json"
    downloaded.value.save_as(project)
    page.reload()
    page.locator(".start-types button[value=game]").click()
    mod.locator(":scope > summary").click()
    mod.locator(".mod-draft summary").click()
    mod.get_by_label("Projektdatei laden",exact=True).set_input_files(project)
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory(),names=["A","B","out"];
      window.showDirectoryPicker=()=>root.getDirectoryHandle(names.shift());
    }""")
    for name in ("A","B"):
        pw.expect(mod).to_contain_text("Nächster Ordner · "+name)
        add.click()
    pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
    pw.expect(path).to_have_value("dialog/a.txt")
    pw.expect(variant).to_have_value("1")
    preview=mod.locator(".mod-preview")
    preview.locator(":scope > summary").click()
    pw.expect(preview).to_contain_text("5 Dateien im Export")
    preview.get_by_text("1 · A · 2",exact=True).click()
    preview.get_by_text("2 · B · 3",exact=True).click()
    pw.expect(preview).to_contain_text("dialog/unique.bin")
    pw.expect(preview).to_contain_text("outside.bin")
    pw.expect(preview).not_to_contain_text("dialog/c.bin")
    variant.select_option("0")
    preview.get_by_text("1 · A · 3",exact=True).click()
    pw.expect(preview).to_contain_text("dialog/a.txt · Text korrigiert")
    edit.click()
    pw.expect(mod.locator("textarea")).to_have_value("Entwurf in A")
    variant.select_option("1")
    mod.get_by_text("Arbeitskopie separat exportieren",exact=True).click()
    note=mod.locator("[role=status]")
    pw.expect(note).to_contain_text("5/5")
    assert page.evaluate("""async name=>{
      const root=await navigator.storage.getDirectory();
      const out=await (await root.getDirectoryHandle("out")).getDirectoryHandle(name);
      const sub=await out.getDirectoryHandle("dialog");
      const read=async(dir,file)=>(await (await dir.getFileHandle(file)).getFile()).text();
      const names=[];for await(const key of sub.keys())names.push(key);
      const a=await (await root.getDirectoryHandle("A")).getDirectoryHandle("dialog");
      return [await read(sub,"a.txt"),await read(sub,"b.bin"),await read(sub,"unique.bin"),
        await read(out,"outside.bin"),names.includes("c.bin"),await read(a,"a.txt")];
    }""",note.inner_text().split(" · ")[0])==["B-a.txt","B-b.bin","A-unique.bin","A-outside.bin",False,"A-a.txt"]
    # A recorded alternate must remain accessible even after its transcript changes.
    mod.get_by_text("Suchen und filtern",exact=True).click()
    mix.locator(":scope > summary").click()
    folder.select_option("0")
    search.fill("line.wav")
    pw.expect(variant).to_have_value("1")
    mod.get_by_label("Originalwortlaut").fill("Test")
    target=mod.get_by_label("Neuer Satz")
    target.fill("Aufnahme in B")
    mod.get_by_text("Diesen Dialog neu vertonen",exact=True).click()
    pw.expect(mod.get_by_label("Hörvergleich")).to_be_visible()
    review.locator("summary").click()
    pw.expect(review).to_contain_text("2 · B · Dialogtext · Aufnahme · Originalstimme → 1 · A")
    target.fill("Überarbeiteter Text")
    pw.expect(review).to_contain_text("Veraltete Aufnahme · Originalstimme")
    protect.check()
    apply.click()
    pw.expect(note).to_contain_text("0 sichtbare Pfade wechseln")
    pw.expect(variant).to_have_value("1")
    protect.uncheck()
    page.once("dialog",lambda d:d.accept())
    apply.click()
    pw.expect(variant).to_have_value("0")
    pw.expect(target).to_have_value("")
    folder.select_option("1")
    pw.expect(review).to_contain_text("1 · A → 2 · B · Dialogtext · Veraltete Aufnahme")
    unedited=snapshot()
    listen.select_option(label="2 · B · Aktuelle Aufnahme")
    pw.expect(heard).to_contain_text("Aufnahme in B")
    pw.expect(heard).to_contain_text("Aufnahme veraltet · Bearbeitet wird 1 · A")
    assert play_seconds()==1
    listen.select_option(label="2 · B · Originaldatei")
    assert play_seconds()==2
    pw.expect(target).to_have_value("")
    assert snapshot()==unedited
    undo.click()
    pw.expect(target).to_have_value("Überarbeiteter Text")
    pw.expect(mod.get_by_label("Hörvergleich")).to_be_visible()
    render=mod.get_by_text("Diesen Dialog neu vertonen",exact=True)
    render.click()
    pw.expect(heard).to_contain_text("Überarbeiteter Text")
    variant.select_option("0")
    mod.get_by_label("Originalwortlaut").fill("Probe")
    target.fill("Aufnahme in A")
    render.click()
    pw.expect(heard).to_contain_text("Aufnahme in A")
    reset=mod.get_by_text("Aufnahme zurücksetzen",exact=True)
    pw.expect(reset).to_be_visible()
    both=snapshot()
    listen.select_option(label="2 · B · Vorige Aufnahme")
    pw.expect(heard).to_contain_text("Aufnahme in B")
    pw.expect(heard).to_contain_text("Bearbeitet wird 1 · A")
    pw.expect(mod.get_by_text("Vorige Aufnahme mit Text übernehmen",exact=True)).to_be_hidden()
    pw.expect(reset).to_be_hidden()
    pw.expect(target).to_have_value("Aufnahme in A")
    assert play_seconds()==1
    assert snapshot()==both
    back.click()
    pw.expect(heard).to_contain_text("Aufnahme in A")
    pw.expect(reset).to_be_visible()


def test_mod_queue_recovery(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_queue_recovery)


def verify_queue_recovery(page,pw,tmp_path,original):
    import json
    names=["one.wav","two.wav","three.wav"]
    audio=base64.b64encode(original).decode()
    alternate=io.BytesIO()
    with wave.open(alternate,"wb") as stream:
        stream.setparams((1,2,16000,0,"NONE","NONE"))
        stream.writeframes(bytes([2,0])*32000)
    samples={"Probe":audio,"Ersatz":base64.b64encode(alternate.getvalue()).decode()}
    requests=[]
    def render(route):
        body=route.request.post_data_json
        requests.append((body["text"],body["reference"]["words"]))
        # The fixture already contains PCM samples of value 1.
        rendered=base64.b64encode(original[:-2]+(100+len(requests)).to_bytes(2,"little")).decode()
        route.fulfill(json=dict(audio=rendered,samples=16000,rate=16000,window_ms=1000,
                                reached_limit=len(requests)==2))
    page.route("**/api/drama-preview",render)
    mod=page.locator(".mod-workspace")
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    path=mod.get_by_label("Relativer Pfad")
    target=mod.get_by_label("Neuer Satz")
    cast=mod.locator(".mod-cast")
    start=cast.get_by_text("Auswahl neu vertonen",exact=True)
    note=mod.locator("[role=status]")

    def open_folder(create,with_voice=True):
        mod.locator(":scope > summary").press("Enter")
        page.evaluate("""async ([names,bytes,create])=>{
          const root=await navigator.storage.getDirectory();
          const dir=await root.getDirectoryHandle("retry",{create});
          if(create)for(const name of names){
            const handle=await dir.getFileHandle(name,{create:true});
            const w=await handle.createWritable();await w.write(new Uint8Array(bytes));await w.close();
          }
          window.showDirectoryPicker=async()=>dir;
        }""",[names,list(original),create])
        add.click()
        if not with_voice:
            return
        cast.locator(":scope > summary").click()
        cast.locator(".role-voice summary").click()
        voice=dict(format="SAID-voice-1",role="Mira",words="Probe",audio=audio)
        cast.locator("input[type=file]").set_input_files(dict(name="Mira.voice.json",mimeType="application/json",
                                                              buffer=json.dumps(voice).encode()))
        pw.expect(cast).to_contain_text("Mira · 0 ausgewählt")

    def save(name):
        with page.expect_download() as downloaded:
            mod.get_by_text("Projektdatei speichern",exact=True).click()
        downloaded.value.save_as(tmp_path/name)
        return json.loads((tmp_path/name).read_bytes())

    open_folder(True)
    for name,text in zip(names,["Eins","Zwei","Drei"]):
        path.select_option(name)
        mod.get_by_label("Originalwortlaut").fill("Test")
        target.fill(text)
        mod.get_by_label("Zum Stapel für Mira").check()
    received=mod.get_by_text("Projektdatei erhalten",exact=True)
    warning=mod.get_by_text("Ungespeicherte Mod-Änderungen.",exact=False)
    save("before-batch.mod.json")
    received.click()
    pw.expect(warning).to_be_hidden()
    start.click()
    pw.expect(note).to_contain_text("two.wav · Satzende prüfen. · 1/3")
    pw.expect(warning).to_be_visible()
    pw.expect(path).to_have_value(names[1])
    pw.expect(target).to_be_focused()
    pw.expect(mod.locator(".mod-batch-issue")).to_contain_text("Beim nächsten Start")
    pw.expect(cast).to_contain_text("Mira · 2 ausgewählt")
    assert requests==[("Eins","Probe"),("Zwei","Probe")]
    target.fill("Zweiter")
    pw.expect(mod.locator(".mod-batch-issue")).to_have_count(0)
    state=save("interrupted.mod.json")
    received.click()
    pw.expect(warning).to_be_hidden()
    assert state["queue"]==names[1:] and state["focus"]==names[1]
    prior=[row for row in state["changes"] if "take" in row]
    assert len(prior)==1 and prior[0]["path"]==names[0]
    page.reload()
    page.locator(".start-types button[value=game]").click()
    open_folder(False,with_voice=False)
    mod.locator(".mod-draft summary").click()
    mod.get_by_label("Projektdatei laden",exact=True).set_input_files(tmp_path/"interrupted.mod.json")
    pw.expect(note).to_contain_text("Stapel pausiert")
    pw.expect(cast).to_contain_text("Mira · 2 ausgewählt")
    pw.expect(start).to_be_disabled()
    assert save("paused-no-voice.mod.json")==state
    assert (tmp_path/"paused-no-voice.mod.json").read_bytes()==(tmp_path/"interrupted.mod.json").read_bytes()
    pw.expect(target).to_have_value("Zweiter")
    picker=cast.locator("input[type=file]")
    picker.set_input_files(dict(name="bad.voice.json",mimeType="application/json",buffer=b"{}"))
    pw.expect(cast).to_contain_text("Ungültige Stimmdatei")
    pw.expect(cast).to_contain_text("Stapel pausiert")
    pw.expect(start).to_be_disabled()
    assert save("invalid-voice.mod.json")==state
    snapshot=(tmp_path/"interrupted.mod.json").read_bytes()
    assert (tmp_path/"invalid-voice.mod.json").read_bytes()==snapshot
    change=cast.get_by_text("Stapelstimme wechseln",exact=True)
    def candidate(words):
        data=dict(format="SAID-voice-1",role="Mira",words=words,audio=samples[words])
        picker.set_input_files(dict(name="Mira.voice.json",mimeType="application/json",
                                    buffer=json.dumps(data).encode()))
        pw.expect(cast).to_contain_text("Mira · "+words)
    candidate("Probe")
    pw.expect(start).to_be_enabled()
    pw.expect(change).to_be_hidden()
    candidate("Ersatz")
    pw.expect(change).to_be_visible()
    pw.expect(start).to_be_disabled()
    page.once("dialog",lambda d:d.dismiss())
    change.click()
    assert save("cancelled-voice.mod.json")==state
    assert (tmp_path/"cancelled-voice.mod.json").read_bytes()==snapshot
    page.once("dialog",lambda d:d.accept())
    change.click()
    pw.expect(start).to_be_enabled()
    switched=save("new-voice.mod.json")
    assert switched["voice"]!=state["voice"] and switched["voiceRole"]=="Mira"
    assert switched["queue"]==state["queue"] and switched["changes"]==state["changes"]
    cast.get_by_text("Stimme entfernen",exact=True).click()
    pw.expect(start).to_be_disabled()
    pw.expect(cast).to_contain_text("Mira · 2 ausgewählt")
    page.once("dialog",lambda d:d.dismiss())
    cast.get_by_text("Stapelauswahl leeren",exact=True).click()
    assert save("removed-voice.mod.json")==switched
    assert (tmp_path/"removed-voice.mod.json").read_bytes()==(tmp_path/"new-voice.mod.json").read_bytes()
    candidate("Ersatz")
    pw.expect(start).to_be_enabled()
    pw.expect(change).to_be_hidden()
    start.click()
    pw.expect(note).to_contain_text("Mira · 2/2 vertont")
    assert requests==[("Eins","Probe"),("Zwei","Probe"),("Zweiter","Ersatz"),("Drei","Ersatz")]
    result=save("finished.mod.json")
    assert not result["queue"] and prior[0] in result["changes"]
    assert {row["path"]:row["take"]["target"] for row in result["changes"]}==dict(zip(names,["Eins","Zweiter","Drei"]))
    page.reload()
    page.locator(".start-types button[value=game]").click()
    mod.locator(":scope > summary").click()
    mod.locator(".mod-draft summary").click()
    legacy=dict(state)
    del legacy["voiceRole"]
    del prior[0]["take"]["voiceKey"]
    mod.get_by_label("Projektdatei laden",exact=True).set_input_files(dict(
        name="legacy.mod.json",mimeType="application/json",buffer=json.dumps(legacy).encode()))
    pw.expect(mod).to_contain_text("Nächster Ordner · retry")
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      window.showDirectoryPicker=()=>root.getDirectoryHandle("retry");
    }""")
    add.click()
    mod.get_by_text("Projekt wiederherstellen",exact=True).click()
    pw.expect(note).to_contain_text("Stapel pausiert")
    pw.expect(cast).to_contain_text(legacy["voice"][:8])
    pw.expect(start).to_be_disabled()
    single=mod.get_by_text("Nur diesen Dialog mit Stapelstimme vertonen",exact=True)
    pw.expect(single).to_be_disabled()
    pw.expect(mod.get_by_text("Diesen Dialog neu vertonen",exact=True)).to_have_count(0)
    local=mod.locator(".role-voice").first
    local.locator("summary").click()
    local.locator("input[type=file]").set_input_files(dict(name="bad.voice.json",mimeType="application/json",buffer=b"{}"))
    pw.expect(local).to_contain_text("Ungültige Stimmdatei")
    pw.expect(single).to_be_disabled()
    assert save("legacy-paused.mod.json")==legacy
    candidate("Ersatz")
    pw.expect(start).to_be_disabled()
    pw.expect(single).to_be_disabled()
    candidate("Probe")
    pw.expect(start).to_be_enabled()
    pw.expect(single).to_be_enabled()
    pw.expect(mod).to_contain_text("Nächste Aufnahme mit Stapelstimme · Mira")
    path.select_option("one.wav")
    pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
    pw.expect(mod.locator(".mod-heard")).to_contain_text("Stimmkennung unbekannt")
    assert len(requests)==4
    path.select_option("three.wav")
    single.click()
    pw.expect(cast).to_contain_text("Mira · 1 ausgewählt")
    assert requests[4:]==[("Drei","Probe")]
    partial=save("single.mod.json")
    assert partial["queue"]==["two.wav"] and partial["voice"]==legacy["voice"]
    assert prior[0] in partial["changes"]
    assert next(row for row in partial["changes"] if row["path"]=="three.wav")["binding"]["key"]==legacy["voice"]
    path.select_option("two.wav")
    pw.expect(single).to_be_enabled()
    single.click()
    pw.expect(cast).to_contain_text("Mira · 0 ausgewählt")
    pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
    assert requests[4:]==[("Drei","Probe"),("Zweiter","Probe")]
    assert save("single-finished.mod.json")["voice"] is None
    candidate("Ersatz")
    mod.get_by_label("Zum Stapel für Mira").check()
    preview=mod.locator(".mod-preview")
    preview.locator(":scope > summary").click()
    preview.get_by_label("Nur Vorschau filtern").select_option("voices")
    pw.expect(preview).to_contain_text("two.wav · Export mit Mira · "+legacy["voice"][:8])
    pw.expect(preview).to_contain_text("Nächste Aufnahme mit Mira · "+switched["voice"][:8])
    single.click()
    pw.expect(cast).to_contain_text("Mira · 0 ausgewählt")
    pw.expect(preview).to_contain_text("Keine Treffer in dieser Ansicht.")
    export=mod.get_by_text("Arbeitskopie separat exportieren",exact=True)
    questions=[]
    page.once("dialog",lambda d:(questions.append(d.message),d.dismiss()))
    export.click()
    pw.expect(note).to_contain_text("Export abgebrochen")
    assert "1 ohne Stimmkennung" in questions[0] and "one.wav" in questions[0]
    assert "abweichender Stimme" not in questions[0]
    pw.expect(preview.get_by_label("Nur Vorschau filtern")).to_have_value("unknown")
    pw.expect(preview.locator("details button")).to_contain_text("one.wav · Export mit Mira · Stimmkennung unbekannt")
    pair=save("voices.mod.json")
    row=next(r for r in pair["changes"] if r["path"]=="two.wav")
    assert row["previous"]["voiceKey"]==legacy["voice"]
    assert row["take"]["voiceKey"]==switched["voice"]
    with page.expect_download() as download:
        mod.get_by_text("Kompaktes Projekt speichern",exact=True).click()
    page.reload()
    page.locator(".start-types button[value=game]").click()
    open_folder(False,with_voice=False)
    mod.locator(".mod-draft summary").click()
    loader=mod.get_by_label("Projektdatei laden",exact=True)
    row["previous"]["voiceKey"]="invalid"
    loader.set_input_files(dict(name="bad.mod.json",mimeType="application/json",buffer=json.dumps(pair).encode()))
    pw.expect(note).to_contain_text("passen nicht zusammen")
    archive=dict(name="pair.saidmod",mimeType="application/octet-stream",buffer=download.value.path().read_bytes())
    page.evaluate("""()=>{
      const read=Blob.prototype.arrayBuffer;
      Blob.prototype.arrayBuffer=async function(){
        if(this.type==="audio/wav"){
          Blob.prototype.arrayBuffer=read;
          await new Promise(resolve=>window.releaseTake=resolve);
        }
        return read.call(this);
      };
    }""")
    loader.focus()
    loader.set_input_files(archive)
    page.wait_for_function("()=>typeof releaseTake==='function'")
    pw.expect(mod.get_by_text("Arbeitskopie schließen",exact=True)).to_be_disabled()
    # Three distinct active recordings plus the previous take of two.wav.
    pw.expect(mod).to_contain_text("Aufnahme prüfen · 1 / 4")
    stop_with_keyboard(page,pw,mod.get_by_text("Quellprüfung stoppen",exact=True))
    page.evaluate("()=>releaseTake()")
    pw.expect(note).to_contain_text("Quellprüfung gestoppt")
    pw.expect(target).to_have_value("")
    loader.set_input_files(archive)
    pw.expect(note).to_contain_text("Projekt geladen")
    heard=mod.locator(".mod-heard")
    pw.expect(heard).to_contain_text(switched["voice"][:8])
    mod.get_by_label("Hörvergleich").select_option("previous")
    pw.expect(heard).to_contain_text(legacy["voice"][:8])
    mod.get_by_text("Vorige Aufnahme mit Text übernehmen",exact=True).click()
    restored=save("swapped.mod.json")
    row=next(r for r in restored["changes"] if r["path"]=="two.wav")
    assert row["take"]["voiceKey"]==legacy["voice"]
    assert row["binding"]["key"]==row["previous"]["voiceKey"]==switched["voice"]
    questions=[]
    page.once("dialog",lambda d:(questions.append(d.message),d.dismiss()))
    mod.get_by_text("Arbeitskopie separat exportieren",exact=True).click()
    pw.expect(note).to_contain_text("Export abgebrochen")
    assert "1 mit abweichender Stimme" in questions[0] and "two.wav" in questions[0]
    assert "1 ohne Stimmkennung" in questions[0] and "one.wav" in questions[0]
    assert legacy["voice"][:8] in questions[0] and switched["voice"][:8] in questions[0]
    preview=mod.locator(".mod-preview")
    pw.expect(preview.get_by_label("Nur Vorschau filtern")).to_have_value("voices")
    link=preview.locator("details button")
    pw.expect(link).to_have_count(1)
    pw.expect(link).to_contain_text("two.wav · Export mit Mira · "+legacy["voice"][:8])
    pw.expect(link).to_contain_text("Nächste Aufnahme mit Mira · "+switched["voice"][:8])
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      const dir=await root.getDirectoryHandle("voice-export",{create:true});
      window.showDirectoryPicker=async()=>dir;
    }""")
    page.once("dialog",lambda d:d.accept())
    export.click()
    pw.expect(note).to_contain_text("3/3")
    files=page.evaluate("""async ([folder,names])=>{
      const root=await navigator.storage.getDirectory();
      const out=await (await root.getDirectoryHandle("voice-export")).getDirectoryHandle(folder);
      const source=await root.getDirectoryHandle("retry");
      const read=async(dir,name)=>Array.from(new Uint8Array(await (await (await dir.getFileHandle(name)).getFile()).arrayBuffer()));
      return Promise.all(names.map(async name=>[await read(out,name),await read(source,name)]));
    }""",[note.inner_text().split(" · ")[0],names])
    takes={r["path"]:base64.b64decode(r["take"]["raw"]) for r in restored["changes"]}
    assert takes["two.wav"]!=base64.b64decode(row["previous"]["raw"])
    for name,(written,untouched) in zip(names,files,strict=True):
        assert takes[name]!=original,name
        assert bytes(written)==takes[name],name
        assert bytes(untouched)==original,name
    mod.get_by_label("Diesen Pfad exportieren").uncheck()
    pw.expect(preview).to_contain_text("Keine Treffer in dieser Ansicht.")
    mod.get_by_label("Diesen Pfad exportieren").check()
    pw.expect(link).to_have_count(1)
    cast.locator(":scope > summary").click()
    cast.locator(".role-voice summary").click()
    pending=cast.get_by_text("Offene Dialoge dieser Stimme hinzufügen",exact=True)
    pw.expect(pending).to_be_disabled()
    candidate("Probe")
    pending.click()
    pw.expect(note).to_contain_text("1 ohne Stimmkennung")
    pw.expect(start).to_be_disabled()
    candidate("Ersatz")
    mod.get_by_label("Diesen Pfad exportieren").uncheck()
    pending.click()
    pw.expect(note).to_contain_text("Keine weiteren offenen Treffer")
    mod.get_by_label("Diesen Pfad exportieren").check()
    page.once("dialog",lambda d:d.accept())
    pending.click()
    assert save("mismatch.mod.json")["queue"]==["two.wav"]
    page.once("dialog",lambda d:d.accept())
    cast.get_by_text("Stapelauswahl leeren",exact=True).click()
    mod.get_by_label("Hörvergleich").select_option("previous")
    mod.get_by_text("Vorige Aufnahme mit Text übernehmen",exact=True).click()
    pw.expect(preview).to_contain_text("Keine Treffer in dieser Ansicht.")
    pending.click()
    pw.expect(note).to_contain_text("Keine weiteren offenen Treffer")
    path.select_option("three.wav")
    target.fill("Korrigiert")
    candidate("Probe")
    page.once("dialog",lambda d:d.accept())
    pending.click()
    assert save("text-change.mod.json")["queue"]==["three.wav"]
    start.click()
    pw.expect(note).to_contain_text("1/1 vertont")
    assert requests[7:]==[("Korrigiert","Probe")]
    pending.click()
    pw.expect(note).to_contain_text("Keine weiteren offenen Treffer")
    page.once("dialog",lambda d:d.accept())
    mod.get_by_text("Aufnahme zurücksetzen",exact=True).click()
    page.once("dialog",lambda d:d.accept())
    pending.click()
    assert save("missing.mod.json")["queue"]==["three.wav"]
    page.reload()
    page.locator(".start-types button[value=game]").click()
    open_folder(False,with_voice=False)
    mod.locator(".mod-draft summary").click()
    loader.set_input_files(tmp_path/"missing.mod.json")
    pw.expect(note).to_contain_text("Stapel pausiert")
    library=mod.locator(".mod-voices")
    library.locator(":scope > summary").click()
    multiple=library.get_by_label("Mehrere Stimmdateien verbinden")
    multiple.set_input_files([dict(name=words+".voice.json",mimeType="application/json",
        buffer=json.dumps(dict(format="SAID-voice-1",role="Mira",words=words,audio=samples[words])).encode())
        for words in ("Ersatz","Probe")])
    pw.expect(note).to_contain_text("2 passende Stimmen")
    pw.expect(start).to_be_disabled()
    def role_row(key):
        row=library.locator("details").filter(has=page.locator("summary").filter(has_text=key[:8]))
        if row.get_attribute("open") is None:
            row.locator("summary").click()
        return row
    def role_action(key,action):
        role_row(key).get_by_text(action,exact=True).click()
    def reuse(key):
        role_action(key,"Als Stapelstimme verwenden")
    # Compare both samples without selecting a voice or changing the paused batch.
    def audition(key,words):
        row=role_row(key)
        pw.expect(row.get_by_text(words,exact=True)).to_be_visible()
        player=row.get_by_label("Stimmprobe · Mira · "+key[:8])
        pw.expect(player).to_be_visible()
        return player
    first=audition(legacy["voice"],"Probe")
    other=audition(switched["voice"],"Ersatz")
    assert first.evaluate("""async (a,b)=>{
      a.muted=b.muted=true;
      a.loop=b.loop=true;
      await a.play();await b.play();
      return [a.duration,b.duration,a.paused,b.paused];
    }""",other.element_handle())==[1,2,True,False]
    role_row(switched["voice"]).locator("summary").click()
    pw.expect(other).to_have_js_property("paused",True)
    pw.expect(other).to_have_js_property("src","")
    audition(switched["voice"],"Ersatz")
    pw.expect(other).not_to_have_js_property("src","")
    other.evaluate("async audio=>{audio.muted=true;await audio.play()}")
    mod.locator(":scope > summary").click()
    pw.expect(other).to_have_js_property("paused",True)
    mod.locator(":scope > summary").click()
    library.locator(":scope > summary").click()
    pw.expect(first).to_have_js_property("src","")
    pw.expect(other).to_have_js_property("src","")
    library.locator(":scope > summary").click()
    pw.expect(start).to_be_disabled()
    assert len(requests)==8
    assert save("audition.mod.json")==json.loads((tmp_path/"missing.mod.json").read_bytes())
    path.select_option("three.wav")
    role_action(switched["voice"],"Diesem Dialog zuweisen · three.wav")
    pw.expect(note).to_contain_text("zuerst aus dem Stapel entfernen")
    pw.expect(start).to_be_disabled()
    path.select_option("one.wav")
    before=save("before-cast.mod.json")
    questions=[]
    action="Diesem Dialog zuweisen · one.wav"
    page.once("dialog",lambda d:(questions.append(d.message),d.dismiss()))
    role_action(switched["voice"],action)
    assert "one.wav · 1 · retry" in questions[0]
    assert legacy["voice"][:8]+" → Mira · "+switched["voice"][:8] in questions[0]
    assert save("cancel-cast.mod.json")==before
    page.once("dialog",lambda d:d.accept())
    role_action(switched["voice"],action)
    pw.expect(note).to_contain_text("one.wav · Mira · "+switched["voice"][:8])
    pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira · "+switched["voice"][:8])
    undo_one=library.get_by_text("Letzte Rollenzuweisung rückgängig machen",exact=True)
    pw.expect(undo_one).to_be_focused()
    pw.expect(undo_one).to_be_in_viewport()
    assigned=save("assigned.mod.json")
    expected=json.loads(json.dumps(before))
    next(r for r in expected["changes"] if r["path"]=="one.wav")["binding"]["key"]=switched["voice"]
    assert assigned==expected and len(requests)==8
    undo_one.click()
    pw.expect(note).to_contain_text("Rollenzuweisung zurückgenommen")
    pw.expect(undo_one).to_be_hidden()
    assert save("undo-cast.mod.json")==before
    path.select_option("three.wav")
    reuse(switched["voice"])
    pw.expect(cast).to_contain_text("Mira · Ersatz")
    pw.expect(change).to_be_visible()
    pw.expect(start).to_be_disabled()
    assert save("pending-replacement.mod.json")==json.loads((tmp_path/"missing.mod.json").read_bytes())
    pw.expect(received).to_be_hidden()
    reuse(legacy["voice"])
    pw.expect(cast).to_contain_text("Mira · Probe")
    pw.expect(change).to_be_hidden()
    pw.expect(start).to_be_enabled()
    pw.expect(picker).to_have_value("")
    preview_audio=cast.locator(".role-voice audio")
    pw.expect(preview_audio).to_be_visible()
    assert preview_audio.evaluate("""async el=>{
      el.muted=true;
      try{
        await el.play();
        return [el.duration,el.error===null,!el.paused];
      }finally{el.pause();el.muted=false;}
    }""")==[1,True,True]
    preview_audio.evaluate("async audio=>{audio.muted=true;audio.loop=true;await audio.play()}")
    cast.locator(".role-voice summary").click()
    pw.expect(preview_audio).to_have_js_property("paused",True)
    cast.locator(".role-voice summary").click()
    assert len(requests)==8
    start.click()
    pw.expect(note).to_contain_text("1/1 vertont")
    assert requests[8:]==[("Korrigiert","Probe")]
    pw.expect(warning).to_be_visible()
    assert not save("connected-batch.mod.json")["queue"]
    candidate("Ersatz")
    page.once("dialog",lambda d:d.dismiss())
    reuse(legacy["voice"])
    pw.expect(cast).to_contain_text("Mira · Ersatz")
    page.once("dialog",lambda d:d.accept())
    reuse(legacy["voice"])
    pw.expect(cast).to_contain_text("Mira · Probe")
    pw.expect(picker).to_have_value("")
    assert len(requests)==9
    # Include the single-line sample whose panel is detached on navigation.
    path.select_option("one.wav")
    single_panel=mod.locator(".role-voice").first
    single_panel.locator("summary").click()
    single_panel.locator("input[type=file]").set_input_files(dict(
        name="Probe.voice.json",mimeType="application/json",
        buffer=json.dumps(dict(format="SAID-voice-1",role="Mira",words="Probe",audio=audio)).encode()))
    pw.expect(single_panel).to_contain_text("Mira · Probe")
    detached=single_panel.locator("audio").evaluate("a=>a.src")
    path.select_option("two.wav")
    audition(legacy["voice"],"Probe")
    audition(switched["voice"],"Ersatz")
    sources=mod.locator("audio[src]").evaluate_all("els=>els.map(a=>a.src)")
    assert len(sources)>=4 and detached not in sources
    page.evaluate("""()=>{
      const revoke=URL.revokeObjectURL.bind(URL);
      window.revoked=[];
      URL.revokeObjectURL=url=>{revoked.push(url);revoke(url);};
    }""")
    page.once("dialog",lambda d:d.accept())
    mod.get_by_text("Arbeitskopie schließen",exact=True).click()
    pw.expect(add).to_be_focused()
    assert set(sources+[detached])<=set(page.evaluate("()=>revoked"))
    assert not page.evaluate("async()=> (await import('/dom.js')).draftsPending()")
    pw.expect(mod.locator("audio[src]")).to_have_count(0)
    assert len(requests)==9


def test_mod_variant_voice_links(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_variant_voice_links)


def verify_variant_voice_links(page,pw,tmp_path,original):
    import hashlib,json
    page.evaluate("""async bytes=>{
      const root=await navigator.storage.getDirectory(),folders=[];
      for (const name of ["A","B","C","D"]){
        const dir=await root.getDirectoryHandle(name,{create:true});
        const handle=await dir.getFileHandle("same.wav",{create:true});
        const w=await handle.createWritable();await w.write(new Uint8Array(bytes));await w.close();
        folders.push(dir);
      }
      window.showDirectoryPicker=async()=>folders.shift();
    }""",list(original))
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    for name in ("A","B","C","D"):
        add.click()
        pw.expect(mod).to_contain_text(" · "+name)
    draft=mod.locator(".mod-draft")
    draft.locator("summary").click()
    draft.get_by_label("Beim Speichern alle Quelldateien prüfen").check()
    def save():
        with page.expect_download() as downloaded:
            mod.get_by_text("Projektdatei speichern",exact=True).click()
        return json.loads(downloaded.value.path().read_bytes())
    state=save()
    assert len(state["changes"])==4
    samples=[]
    pcm=base64.b64encode(original[44:]).decode()
    for change in state["changes"]:
        words=["Tag","Nacht","Abend","Tag"][change["index"]]
        key=hashlib.sha256(json.dumps(["Mira",words,pcm],separators=(",",":")).encode()).hexdigest()
        change["binding"]=dict(role="Mira",key=key)
        if change["index"]==3:
            continue
        samples.append(dict(name=words+".voice.json",mimeType="application/json",
            buffer=json.dumps(dict(format="SAID-voice-1",role="Mira",words=words,
                                   audio=base64.b64encode(original).decode())).encode()))
    draft.get_by_label("Projektdatei laden",exact=True).set_input_files(dict(
        name="roles.mod.json",mimeType="application/json",buffer=json.dumps(state).encode()))
    note=mod.locator("[role=status]")
    pw.expect(note).to_contain_text("Projekt geladen")
    library=mod.locator(".mod-voices")
    library.locator(":scope > summary").click()
    multiple=library.get_by_label("Mehrere Stimmdateien verbinden")
    multiple.set_input_files(samples)
    pw.expect(note).to_contain_text("1 passende Stimme · 1 Dialog verbunden · 2 Dateien doppelt oder ohne offene Zuordnung")
    pw.expect(multiple).to_be_disabled()
    heading=library.locator("details:not(.role-voice) > summary")
    heading.click()
    pw.expect(library.get_by_text("Diese Probe für offene Dialoge verwenden")).to_have_count(0)
    extra=library.get_by_label("Auch nicht gewählte Varianten verbinden (+3)",exact=True)
    player=library.locator("details:not(.role-voice) audio")
    pw.expect(player).to_be_visible()
    url=player.get_attribute("src")
    extra.check()
    pw.expect(player).to_be_visible()
    assert url and player.get_attribute("src")==url
    library.get_by_text("Diese Probe für offene Dialoge verwenden · 1 · 1 in anderen Varianten (4 · D)",exact=True).click()
    pw.expect(library.locator("p[aria-live=polite]")).to_contain_text("1 verbunden")
    pw.expect(multiple).to_be_disabled()
    extra=library.get_by_label("Auch nicht gewählte Varianten verbinden (+2)",exact=True)
    pw.expect(extra).not_to_be_checked()
    single=library.locator(".role-voice")
    single.locator(":scope > summary").click()
    attach=library.get_by_text("Passende Dialoge verbinden",exact=True)
    single.locator("input[type=file]").set_input_files(next(s for s in samples if s["name"]=="Nacht.voice.json"))
    pw.expect(single).to_contain_text("Mira · Nacht")
    pw.expect(attach).to_be_disabled()
    extra.check()
    association=library.locator("p[aria-live=polite]")
    key=next(c["binding"]["key"] for c in state["changes"] if c["index"]==1)
    pw.expect(association).to_contain_text("Mira · "+key[:8]+" · 1 passender offener Dialog")
    pw.expect(association).to_contain_text("1 in anderen Varianten (2 · B)")
    library.locator(":scope > summary").click()
    library.locator(":scope > summary").click()
    pw.expect(extra).not_to_be_checked()
    pw.expect(attach).to_be_disabled()
    extra.check()
    pw.expect(association).to_contain_text("1 in anderen Varianten (2 · B)")
    attach.click()
    pw.expect(association).to_be_focused()
    pw.expect(attach).to_be_disabled()
    pw.expect(multiple).to_be_disabled()
    extra=library.get_by_label("Auch nicht gewählte Varianten verbinden (+1)",exact=True)
    pw.expect(extra).not_to_be_checked()
    extra.check()
    pw.expect(multiple).to_be_enabled()
    multiple.set_input_files(samples+[dict(name="broken.json",mimeType="application/json",buffer=b"{}")])
    pw.expect(note).to_contain_text("Nichts verbunden")
    pw.expect(multiple).to_be_enabled()
    multiple.set_input_files(samples)
    pw.expect(note).to_contain_text("1 passende Stimme · 1 Dialog verbunden")
    pw.expect(extra).to_be_hidden()
    pw.expect(multiple).to_be_disabled()
    assert save()==state
    variant=mod.get_by_label("Variante für diese Datei")
    pw.expect(variant).to_have_value("0")
    single.locator(":scope > summary").click()
    for index,words in [("1","Nacht"),("2","Abend"),("3","Tag"),("0","Tag")]:
        variant.select_option(index)
        pw.expect(heading).to_contain_text("1/1 verbunden")
        heading.click()
        pw.expect(library.get_by_text(words,exact=True)).to_be_visible()
        if index in ("1","0"):
            export=library.get_by_text("Stimmdatei separat speichern",exact=True)
            pw.expect(export).to_be_visible()
            with page.expect_download() as downloaded:
                export.click()
            key=next(c["binding"]["key"] for c in state["changes"] if c["index"]==int(index))
            assert downloaded.value.suggested_filename=="SAID-Mira-"+key[:8]+".voice.json"
            payload=downloaded.value.path().read_bytes()
            voice=json.loads(payload)
            assert set(voice)=={"format","role","words","audio","sha256"}
            assert (voice["format"],voice["role"],voice["words"])==("SAID-voice-1","Mira",words)
            assert base64.b64decode(voice["audio"])==original
            assert voice["sha256"]==hashlib.sha256(json.dumps(
                ["Mira",words,voice["audio"]],separators=(",",":")).encode()).hexdigest()
            if index=="1":
                night=payload
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert save()==state
    page.reload()
    page.locator(".start-types button[value=game]").click()
    mod.locator(":scope > summary").click()
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory(),names=["A","B","C","D"];
      window.showDirectoryPicker=()=>root.getDirectoryHandle(names.shift());
    }""")
    draft.locator("summary").click()
    draft.get_by_label("Projektdatei laden",exact=True).set_input_files(dict(
        name="roles.mod.json",mimeType="application/json",buffer=json.dumps(state).encode()))
    for name in "ABCD":
        pw.expect(mod).to_contain_text("Nächster Ordner · "+name)
        add.click()
    pw.expect(note).to_contain_text("Projekt geladen")
    variant.select_option("1")
    library.locator(":scope > summary").click()
    pw.expect(heading).to_contain_text("0/1 verbunden")
    multiple.set_input_files(dict(name="saved.voice.json",mimeType="application/json",buffer=night))
    pw.expect(heading).to_contain_text("1/1 verbunden")
    heading.click()
    pw.expect(library.get_by_text("Nacht",exact=True)).to_be_visible()
    variant.select_option("0")
    pw.expect(heading).to_contain_text("0/1 verbunden")


def test_mod_role_filters(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_role_filters)


def verify_role_filters(page,pw,tmp_path,original):
    import hashlib
    import json
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    page.evaluate("""async bytes=>{
      const root=await navigator.storage.getDirectory();
      const dir=await root.getDirectoryHandle("voices",{create:true});
      for(let i=0;i<85;i++){
        const handle=await dir.getFileHandle(String(i).padStart(2,"0")+".wav",{create:true});
        const w=await handle.createWritable();await w.write(new Uint8Array(bytes));await w.close();
      }
      window.showDirectoryPicker=async()=>dir;
    }""",list(original))
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    path=mod.get_by_label("Relativer Pfad")
    pw.expect(path.locator("option")).to_have_count(85)
    draft=mod.locator(".mod-draft")
    draft.locator("summary").click()
    draft.get_by_label("Beim Speichern alle Quelldateien prüfen").check()
    def save():
        with page.expect_download() as downloaded:
            mod.get_by_text("Projektdatei speichern",exact=True).click()
        return json.loads(downloaded.value.path().read_bytes())
    state=save()
    pcm=base64.b64encode(original[44:]).decode()
    for i,change in enumerate(state["changes"]):
        role="Mira" if i<43 else "Rolle "+str(i)
        words="Probe" if i<42 else "Text "+str(i)
        key=hashlib.sha256(json.dumps([role,words,pcm],separators=(",",":")).encode()).hexdigest()
        change["binding"]=dict(role=role,key=key)
    draft.get_by_label("Projektdatei laden",exact=True).set_input_files(dict(
        name="roles.mod.json",mimeType="application/json",buffer=json.dumps(state).encode()))
    pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
    library=mod.locator(".mod-voices")
    library.locator(":scope > summary").click()
    query=library.get_by_label("Rolle oder Stimmkennung suchen")
    mode=library.get_by_label("Nur Rollenliste filtern")
    rows=library.locator("details:not(.role-voice) > summary")
    pw.expect(library).to_contain_text("44 / 44 Rollen")
    pw.expect(rows).to_have_count(40)
    library.get_by_text("Weitere Rollen",exact=True).press("Enter")
    pw.expect(rows).to_have_count(44)
    pw.expect(rows.nth(40)).to_be_focused()
    query.fill("  MiRa ")
    pw.expect(rows).to_have_count(2)
    first_key=state["changes"][0]["binding"]["key"]
    query.fill(first_key[:12].upper())
    pw.expect(rows).to_have_count(1)
    pw.expect(rows).to_contain_text("0/42 verbunden")
    rows.press("Enter")
    links=library.get_by_role("button",name="Probe fehlt")
    pw.expect(links).to_have_count(40)
    library.get_by_text("Weitere Dialoge",exact=True).press("Enter")
    pw.expect(links).to_have_count(42)
    pw.expect(links.nth(40)).to_be_focused()
    links.last.press("Enter")
    pw.expect(path).to_have_count(1)
    selected=path.input_value()
    assert selected in [row["path"] for row in state["changes"][:42]]
    query.fill("Mira")
    mode.select_option("missing")
    pw.expect(rows).to_have_count(2)
    def sample(words):
        return dict(name="Mira.voice.json",mimeType="application/json",
            buffer=json.dumps(dict(format="SAID-voice-1",role="Mira",words=words,
                                   audio=base64.b64encode(original).decode())).encode())
    single=mod.locator(".role-voice").first
    single.locator("summary").click()
    single.locator("input[type=file]").set_input_files(sample("Probe"))
    partial=rows.filter(has_text="1/42 verbunden")
    pw.expect(partial).to_have_count(1)
    partial.press("Enter")
    reuse=library.get_by_text("Diese Probe für offene Dialoge verwenden · 41",exact=True)
    reuse.click()
    pw.expect(library.locator("p[aria-live=polite]")).to_contain_text("Mira · "+first_key[:8]+" · 41 verbunden")
    pw.expect(rows).to_have_count(1)
    pw.expect(rows).to_contain_text("0/1 verbunden")
    mode.select_option("ready")
    pw.expect(rows).to_contain_text("42/42 verbunden")
    mode.select_option("conflict")
    pw.expect(library).to_contain_text("Keine passende Rolle")
    single.locator("input[type=file]").set_input_files(sample("Falsche Wahl"))
    pw.expect(rows).to_contain_text("1 Auswahl prüfen")
    rows.press("Enter")
    pw.expect(library.get_by_text("Diese Probe für offene Dialoge verwenden")).to_have_count(0)
    library.get_by_text("Stimmfilter zurücksetzen",exact=True).click()
    pw.expect(query).to_be_focused()
    pw.expect(mode).to_have_value("all")
    pw.expect(rows).to_have_count(40)
    pw.expect(path.locator("option")).to_have_count(85)
    assert save()==dict(state,focus=selected)
    query.fill(first_key[:12])
    rows.press("Enter")
    only=library.get_by_text("Nur Dialoge dieser Stimme anzeigen",exact=True)
    only.click()
    pw.expect(path).to_be_focused()
    pw.expect(path.locator("option")).to_have_count(42)
    pw.expect(path).to_have_value(selected)
    exact="Nur Dialoge von Mira · "+first_key[:8]+" · 42"
    pw.expect(mod.get_by_text(exact,exact=True)).to_be_visible()
    filters=mod.get_by_text("Suchen und filtern",exact=True)
    filters.click()
    pw.expect(mod.get_by_text(exact,exact=True)).to_be_visible()
    table=mod.locator(".mod-table")
    table.locator("summary").click()
    template=table.get_by_text("Sichtbare WAVs als Tabelle speichern",exact=True)
    with page.expect_download() as downloaded:
        template.click()
    lines=downloaded.value.path().read_text("utf-8-sig").splitlines()[1:]
    assert len(lines)==42
    assert {line.split("\t")[0] for line in lines}=={r["path"] for r in state["changes"][:42]}
    filters.click()
    search=mod.get_by_label("Pfad suchen")
    search.fill(selected)
    pw.expect(path.locator("option")).to_have_count(1)
    remove=mod.get_by_text("Stimme aus Dialogfilter entfernen",exact=True)
    remove.click()
    pw.expect(search).to_have_value(selected)
    pw.expect(path.locator("option")).to_have_count(1)
    query.fill(state["changes"][42]["binding"]["key"][:12])
    rows.press("Enter")
    only.click()
    pw.expect(path).to_have_value(state["changes"][42]["path"])
    pw.expect(search).to_have_value("")
    pw.expect(path.locator("option")).to_have_count(1)
    query.fill(first_key[:12])
    rows.press("Enter")
    only.click()
    path.select_option(selected)
    pw.expect(path.locator("option")).to_have_count(42)
    mod.get_by_text("Neue Stimme zuweisen",exact=True).click()
    filters.click()
    pw.expect(mod.get_by_text("Treffer veraltet.",exact=False)).to_be_visible()
    template.click()
    pw.expect(mod.locator("[role=status]")).to_contain_text("Treffer geändert")
    mod.get_by_text("Treffer aktualisieren",exact=True).click()
    pw.expect(path.locator("option")).to_have_count(41)
    pw.expect(mod.get_by_text("Nur Dialoge von Mira · "+first_key[:8]+" · 41",exact=True)).to_be_visible()
    assert selected not in path.locator("option").all_text_contents()
    mod.get_by_text("Alle anzeigen",exact=True).click()
    pw.expect(remove).to_be_hidden()
    pw.expect(path.locator("option")).to_have_count(85)
    result=save()
    assert not result["queue"] and not result.get("excluded")
    assert [r["path"] for r in result["changes"] if r not in state["changes"]]==[selected]
    query.fill(first_key[:12])
    rows.press("Enter")
    only.click()
    current=path.input_value()
    search.fill(current)
    words=mod.get_by_label("Dialog oder Rolle suchen")
    words.fill("Mira")
    mod.get_by_role("combobox",name="Dateiauswahl",exact=True).select_option("wav")
    remember=mod.get_by_label("Dialogfilter und Suchbegriffe in der Projektdatei speichern")
    assert "view" not in save()
    remember.check()
    saved=save()
    assert saved["view"]==dict(path=current,words="Mira",mode="wav",voice=dict(role="Mira",key=first_key))
    search.fill("kein-treffer")
    pw.expect(path).to_be_hidden()
    with page.expect_download() as downloaded:
        mod.get_by_text("Kompaktes Projekt speichern",exact=True).click()
    compact=downloaded.value.path().read_bytes()
    def reopen():
        page.reload()
        page.locator(".start-types button[value=game]").click()
        mod.locator(":scope > summary").click()
        draft.locator("summary").click()
        page.evaluate("""async()=>{
          const root=await navigator.storage.getDirectory();
          window.showDirectoryPicker=()=>root.getDirectoryHandle("voices");
        }""")
    loader=draft.get_by_label("Projektdatei laden",exact=True)
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    note=mod.locator("[role=status]")
    reopen()
    bad=dict(saved,view=dict(saved["view"],voice=dict(role="Mira",key="bad")))
    loader.set_input_files(dict(name="bad.mod.json",mimeType="application/json",buffer=json.dumps(bad).encode()))
    pw.expect(note).to_contain_text("passen nicht zusammen")
    add.click()
    pw.expect(path.locator("option")).to_have_count(85)
    pw.expect(loader).to_be_enabled()
    loader.set_input_files(dict(name="saved.mod.json",mimeType="application/json",buffer=json.dumps(saved).encode()))
    pw.expect(note).to_contain_text("Gespeicherte Filter aktiv · 1 / 85")
    pw.expect(remember).to_be_checked()
    pw.expect(path).to_be_focused()
    pw.expect(path).to_have_value(current)
    pw.expect(words).to_have_value("Mira")
    assert save()==saved
    reopen()
    loader.set_input_files(dict(name="empty.saidmod",mimeType="application/octet-stream",buffer=compact))
    pw.expect(draft).to_contain_text("Nächster Ordner · voices")
    add.click()
    pw.expect(note).to_contain_text("Gespeicherte Filter aktiv · Keine Treffer")
    pw.expect(path).to_be_hidden()
    pw.expect(search).to_be_focused()
    pw.expect(search).to_have_value("kein-treffer")
    search.fill("")
    pw.expect(path.locator("option")).to_have_count(41)
    remember.uncheck()
    assert "view" not in save()


def test_mod_queue_pages(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_queue_pages)


def verify_queue_pages(page,pw,tmp_path,original):
    import json
    requests=[]
    page.on("request",lambda req:requests.append(req.url) if "/api/drama-preview" in req.url else None)
    page.evaluate("""async bytes=>{
      const root=await navigator.storage.getDirectory();
      const dir=await root.getDirectoryHandle("pages",{create:true});
      for(let i=0;i<13;i++){
        const handle=await dir.getFileHandle(String(i).padStart(2,"0")+".wav",{create:true});
        const writer=await handle.createWritable();await writer.write(new Uint8Array(bytes));await writer.close();
      }
      window.showDirectoryPicker=async()=>dir;
    }""",list(original))
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").press("Enter")
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    sheet=mod.locator(".mod-table")
    sheet.locator("summary").click()
    with page.expect_download() as downloaded:
        sheet.get_by_text("Sichtbare WAVs als Tabelle speichern",exact=True).click()
    data=downloaded.value.path().read_text("utf-8-sig").replace("\t\t\t","\tHello\tHallo\t")
    names=[line.split("\t")[0] for line in data.splitlines()[1:]]
    assert len(names)==13
    page.once("dialog",lambda d:d.accept())
    sheet.locator("input").set_input_files(dict(name="pages.tsv",mimeType="text/plain",buffer=data.encode()))
    note=mod.locator("[role=status]")
    pw.expect(note).to_contain_text("13 Dialogtexte übernommen")
    cast=mod.locator(".mod-cast")
    cast.locator(":scope > summary").click()
    cast.locator(".role-voice summary").click()
    voice=dict(format="SAID-voice-1",role="Mira",words="Probe",audio=base64.b64encode(original).decode())
    cast.locator("input[type=file]").set_input_files(dict(name="Mira.voice.json",mimeType="application/json",
                                                            buffer=json.dumps(voice).encode()))
    page.once("dialog",lambda d:d.accept())
    cast.get_by_text("Unbesetzte Treffer hinzufügen",exact=True).click()
    rows=cast.locator(".mod-queue > div")
    pw.expect(rows).to_have_count(12)
    pw.expect(cast).to_contain_text("1–12 / 13")
    next_page=cast.get_by_text("Nächste Stapelseite",exact=True)
    next_page.press("Enter")
    pw.expect(rows).to_have_count(1)
    pw.expect(rows.locator("button").first).to_be_focused()
    pw.expect(rows).to_contain_text(names[-1])
    page.keyboard.press("Enter")
    path=mod.get_by_label("Relativer Pfad")
    pw.expect(path).to_have_value(names[-1])
    target=mod.get_by_label("Neuer Satz")
    target.fill("[Fehler]")
    cast.get_by_text("Vorige Stapelseite",exact=True).click()
    path.select_option(names[0])
    cast.get_by_text("Auswahl neu vertonen",exact=True).click()
    pw.expect(note).to_contain_text("Steuerzeichen")
    pw.expect(target).to_be_focused()
    pw.expect(path).to_have_value(names[-1])
    pw.expect(cast).to_contain_text("13–13 / 13")
    target.fill("Korrigiert")
    def pause_last():
        page.evaluate("""()=>{
          const read=File.prototype.arrayBuffer;
          File.prototype.arrayBuffer=async function(){
            if(this.name==="12.wav"){
              File.prototype.arrayBuffer=read;
              await new Promise(resolve=>window.releaseLast=resolve);
            }
            return read.call(this);
          };
        }""")

    def cancel_last():
        page.wait_for_function("()=>typeof releaseLast==='function'")
        stop=mod.get_by_text("Quellprüfung stoppen",exact=True)
        pw.expect(stop.locator("..")).to_contain_text("13 / 13 · 12.wav")
        stop_with_keyboard(page,pw,stop)
        page.evaluate("()=>releaseLast()")
        pw.expect(note).to_contain_text("Quellprüfung gestoppt")
        pw.expect(stop).to_be_hidden()

    pause_last()
    downloads=[]
    page.on("download",lambda file:downloads.append(file))
    mod.get_by_text("Projektdatei speichern",exact=True).click()
    cancel_last()
    assert not downloads
    pw.expect(target).to_have_value("Korrigiert")
    pw.expect(cast).to_contain_text("13 ausgewählt")
    with page.expect_download() as saved:
        mod.get_by_text("Projektdatei speichern",exact=True).click()
    state=json.loads(saved.value.path().read_bytes())
    assert state["queue"]==names and not requests
    assert next(row for row in state["changes"] if row["path"]==names[-1])["target"]=="Korrigiert"
    cast.get_by_role("button",name="Entfernen · "+names[-1]).click()
    pw.expect(next_page).to_be_hidden()
    pw.expect(rows).to_have_count(12)
    pw.expect(cast).to_contain_text("12 ausgewählt")
    page.reload()
    page.locator(".start-types button[value=game]").click()
    mod.locator(":scope > summary").click()
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      window.showDirectoryPicker=()=>root.getDirectoryHandle("pages");
    }""")
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    mod.locator(".mod-draft summary").click()
    loader=mod.get_by_label("Projektdatei laden",exact=True)
    project=dict(name="pages.mod.json",mimeType="application/json",buffer=saved.value.path().read_bytes())
    pause_last()
    loader.focus()
    loader.set_input_files(project)
    cancel_last()
    path.select_option("00.wav")
    pw.expect(target).to_have_value("")
    pw.expect(cast).to_contain_text("0 ausgewählt")
    loader.set_input_files(project)
    pw.expect(note).to_contain_text("Projekt geladen")
    pw.expect(cast).to_contain_text("13 ausgewählt")
    pw.expect(target).to_have_value("Korrigiert")
    assert not requests


def test_visible_mod_queue(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_visible_queue)


def verify_visible_queue(page,pw,tmp_path,original):
    import json
    page.evaluate("""async bytes=>{
      const root=await navigator.storage.getDirectory();
      const dir=await root.getDirectoryHandle("queue",{create:true});
      for(const folder of ["first","second","protected","excluded","blank","hidden"]){
        const sub=await dir.getDirectoryHandle(folder,{create:true});
        const handle=await sub.getFileHandle("01.wav",{create:true});
        const writer=await handle.createWritable();await writer.write(new Uint8Array(bytes));await writer.close();
      }
      window.showDirectoryPicker=async()=>dir;
    }""",list(original))
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").press("Enter")
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    path=mod.get_by_label("Relativer Pfad")
    source=mod.get_by_label("Originalwortlaut")
    target=mod.get_by_label("Neuer Satz")
    cast=mod.locator(".mod-cast")
    cast.locator(":scope > summary").click()
    cast.locator(".role-voice summary").click()
    add=cast.get_by_text("Unbesetzte Treffer hinzufügen",exact=True)
    pw.expect(add).to_be_disabled()
    def choose(panel,name):
        data=dict(format="SAID-voice-1",role=name,words="Stimme "+name,audio=base64.b64encode(original).decode())
        panel.locator("input[type=file]").set_input_files(dict(name=name+".voice.json",mimeType="application/json",
                                                               buffer=json.dumps(data).encode()))
        pw.expect(panel).to_contain_text("Stimme "+name)
    choose(cast,"Mira")
    for folder in ("first","second","protected","excluded","blank","hidden"):
        path.select_option(folder+"/01.wav")
        source.fill("Hello "+folder)
        if folder!="blank":
            target.fill("Hallo "+folder)
        if folder=="first":
            mod.get_by_label("Zum Stapel für Mira").check()
        if folder=="excluded":
            mod.get_by_label("Diesen Pfad exportieren").uncheck()
        if folder=="protected":
            single=mod.locator(".role-voice").first
            single.locator("summary").click()
            choose(single,"Nora")
    mod.get_by_text("Suchen und filtern",exact=True).click()
    path.select_option("hidden/01.wav")
    source.fill("Greetings")
    query=mod.get_by_label("Dialog oder Rolle suchen")
    query.fill("Hello")
    pw.expect(path.locator("option")).to_have_count(5)
    path.select_option("second/01.wav")
    source.fill("Hi")
    add.click()
    note=mod.locator("[role=status]")
    pw.expect(note).to_contain_text("Treffer geändert")
    pw.expect(cast).to_contain_text("1 ausgewählt")
    source.fill("Hello second")
    questions=[]
    page.once("dialog",lambda d:(questions.append(d.message),d.dismiss()))
    add.click()
    assert all(v in questions[0] for v in ("1 Dialoge","1 mit Stimme","1 mit fehlendem","Bisherige Auswahl behalten"))
    pw.expect(cast).to_contain_text("1 ausgewählt")
    page.once("dialog",lambda d:d.accept())
    add.click()
    pw.expect(cast).to_contain_text("2 ausgewählt")
    add.click()
    pw.expect(note).to_contain_text("Keine weiteren unbesetzten Treffer")
    def save():
        with page.expect_download() as downloaded:
            mod.get_by_text("Projektdatei speichern",exact=True).click()
        return json.loads(downloaded.value.path().read_bytes())
    before=save()
    assert before["queue"]==["first/01.wav","second/01.wav"]
    assert all("take" not in row for row in before["changes"])
    cast.get_by_text("Auswahl neu vertonen",exact=True).click()
    pw.expect(note).to_contain_text("Mira · 2/2 vertont")
    after=save()
    assert not after["queue"] and after["excluded"]==["excluded/01.wav"]
    for row in after["changes"]:
        if row["path"] in before["queue"]:
            assert row["binding"]["role"]==row["take"]["name"]=="Mira"
        else:
            assert row in before["changes"]
    assert {row["path"] for row in after["changes"] if "take" in row}==set(before["queue"])
    query.fill("Nora")
    pw.expect(path).to_have_value("protected/01.wav")
    query.fill("")
    cast.get_by_text("Rolle vorab zuweisen",exact=True).click()
    plan=cast.get_by_text("Unbesetzte Treffer zuweisen",exact=True)
    undo=cast.get_by_text("Letzte Rollenzuweisung rückgängig machen",exact=True)
    changes=[]
    page.on("request",lambda req:changes.append(req.url) if "/api/drama-preview" in req.url else None)
    page.once("dialog",lambda d:d.dismiss())
    plan.click()
    pw.expect(undo).to_be_hidden()
    page.once("dialog",lambda d:d.accept())
    plan.click()
    pw.expect(note).to_contain_text("Mira · 2 Dialoge zugewiesen")
    assigned=save()
    assert not assigned["queue"]
    planned=[r for r in assigned["changes"] if r not in after["changes"]]
    assert {r["path"] for r in planned}=={"hidden/01.wav","blank/01.wav"}
    assert all(r["binding"]["key"]==before["voice"] and "take" not in r for r in planned)
    path.select_option("blank/01.wav")
    pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
    target.fill("Später ergänzt")
    mark=mod.get_by_label("Zum Stapel für Mira")
    mark.check()
    undo.click()
    pw.expect(note).to_contain_text("Rücknahme gestoppt")
    assert all(r in save()["changes"] for r in planned if r["path"]=="hidden/01.wav")
    mark.uncheck()
    undo.click()
    pw.expect(undo).to_be_hidden()
    pw.expect(target).to_have_value("Später ergänzt")
    pw.expect(mod).to_contain_text("Nächste Aufnahme mit Originalstimme")
    assert all("binding" not in r for r in save()["changes"] if r["path"] in ("hidden/01.wav","blank/01.wav"))
    page.reload()
    page.locator(".start-types button[value=game]").click()
    mod.locator(":scope > summary").click()
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      window.showDirectoryPicker=()=>root.getDirectoryHandle("queue");
    }""")
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    mod.locator(".mod-draft summary").click()
    mod.get_by_label("Projektdatei laden",exact=True).set_input_files(dict(
        name="cast.mod.json",mimeType="application/json",buffer=json.dumps(assigned).encode()))
    pw.expect(note).to_contain_text("Projekt geladen")
    path.select_option("blank/01.wav")
    pw.expect(mod).to_contain_text("Passende Stimme laden")
    cast.locator(":scope > summary").click()
    cast.locator(".role-voice summary").click()
    choose(cast,"Nora")
    mod.get_by_text("Suchen und filtern",exact=True).click()
    query.fill("Hello")
    path.select_option("blank/01.wav")
    hold=mod.get_by_label("Zum Stapel für Nora")
    hold.check()
    library=mod.locator(".mod-voices")
    library.locator(":scope > summary").click()
    library.locator("summary").filter(has_text="Mira · 0/4 verbunden").click()
    replace=library.get_by_text("Sichtbare Dialoge mit Stapelstimme umbesetzen",exact=True)
    messages=[]
    page.once("dialog",lambda d:(messages.append(d.message),d.dismiss()))
    replace.click()
    assert all(v in messages[0] for v in ("Mira","Nora","2 sichtbaren","2 ausgefiltert"))
    unchanged=save()
    assert unchanged["changes"]==assigned["changes"]
    page.once("dialog",lambda d:d.accept())
    replace.click()
    pw.expect(undo).to_be_focused()
    recast=save()
    assert recast["queue"]==["blank/01.wav"]
    changed=[row for row in recast["changes"] if row not in assigned["changes"]]
    assert {row["path"] for row in changed}=={"first/01.wav","second/01.wav"}
    for row in changed:
        old=next(r for r in assigned["changes"] if r["path"]==row["path"])
        assert row["binding"]["role"]=="Nora" and dict(row,binding=old["binding"])==old
    undo.click()
    assert save()==unchanged
    hold.uncheck()
    query.fill("")
    choose(cast,"Mira")
    page.once("dialog",lambda d:d.accept())
    cast.get_by_text("Offene Dialoge dieser Stimme hinzufügen",exact=True).click()
    assert save()["queue"]==["hidden/01.wav"]
    assert not changes


def test_mod_dialogue_sheet(tmp_path,monkeypatch):
    exercise_mod_browser(tmp_path,monkeypatch,verify_dialogue_sheet)


def stop_with_keyboard(page,pw,stop):
    pw.expect(stop).to_be_in_viewport(ratio=0.95)
    pw.expect(stop).to_be_focused()
    page.keyboard.press("Enter")
    pw.expect(stop).to_be_disabled()


def verify_dialogue_sheet(page,pw,tmp_path,original):
    import csv
    page.evaluate("""async bytes=>{
      const root=await navigator.storage.getDirectory(),dirs=[];
      for(const name of ["A","B"]){
        const dir=await root.getDirectoryHandle(name,{create:true});
        dirs.push(dir);
        for(const sub of ["east","west"]){
          const folder=await dir.getDirectoryHandle(sub,{create:true});
          const file=await folder.getFileHandle("same.wav",{create:true});
          const stream=await file.createWritable();
          await stream.write(new Uint8Array(bytes));
          if(sub==="west")await stream.truncate(1048576+31);
          await stream.close();
        }
      }
      window.showDirectoryPicker=async()=>dirs.shift();
    }""",list(original))
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").press("Enter")
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    add.click()
    add.click()
    path=mod.get_by_label("Relativer Pfad")
    source=mod.get_by_label("Originalwortlaut")
    target=mod.get_by_label("Neuer Satz")
    variant=mod.get_by_label("Variante für diese Datei")
    sheet=mod.locator(".mod-table")
    sheet.locator("summary").click()
    status=mod.locator("[role=status]")

    def download():
        with page.expect_download() as result:
            sheet.get_by_text("Sichtbare WAVs als Tabelle speichern",exact=True).click()
        with result.value.path().open(encoding="utf-8-sig",newline="") as stream:
            return list(csv.reader(stream,delimiter="\t"))

    def submit(rows):
        data=io.StringIO()
        csv.writer(data,delimiter="\t").writerows(rows)
        picker=sheet.locator("input")
        picker.focus()
        picker.set_input_files(dict(name="mod.tsv",mimeType="text/plain",buffer=data.getvalue().encode()))

    def upload(rows,message):
        submit(rows)
        pw.expect(status).to_contain_text(message)

    def pause_read(size,move_away=False):
        page.evaluate("""([size,moveAway])=>{
          const read=Blob.prototype.arrayBuffer;
          window.resumeSheet=null;
          Blob.prototype.arrayBuffer=async function(){
            if(this.size===size){
              Blob.prototype.arrayBuffer=read;
              if(moveAway)document.querySelector(".mod-workspace > summary").focus();
              await new Promise(resolve=>window.resumeSheet=resolve);
            }
            return read.call(this);
          };
        }""",[size,move_away])

    def cancel_check(path):
        page.wait_for_function("()=>typeof resumeSheet==='function'")
        stop=mod.get_by_text("Tabelle stoppen",exact=True)
        pw.expect(stop.locator("..")).to_contain_text("2 / 2 · "+path)
        stop_with_keyboard(page,pw,stop)
        page.evaluate("()=>resumeSheet()")
        pw.expect(status).to_contain_text("Tabellenprüfung gestoppt")
        pw.expect(stop).to_be_hidden()
        pw.expect(status).to_be_focused()
        pw.expect(status).to_be_in_viewport()

    header,a,b=download()
    assert header==["Datei","Original","Ziel","Variante","Stand"]
    assert {a[0],b[0]}=={"east/same.wav","west/same.wav"}
    downloads=[]
    page.on("download",lambda file:downloads.append(file))
    pause_read(31 if b[0].startswith("west/") else len(original))
    sheet.get_by_text("Sichtbare WAVs als Tabelle speichern",exact=True).click()
    cancel_check(b[0])
    assert not downloads
    # Move keyboard focus away before the delayed stop control appears.
    pause_read(31,move_away=True)
    sheet.get_by_text("Sichtbare WAVs als Tabelle speichern",exact=True).click()
    page.wait_for_function("()=>typeof resumeSheet==='function'")
    summary=mod.locator(":scope > summary")
    page.evaluate("()=>new Promise(resolve=>setTimeout(resolve,500))")
    pw.expect(summary).to_be_focused()
    page.evaluate("()=>resumeSheet()")
    pw.expect(status).to_contain_text("2 Dialoge in der Tabelle")
    pw.expect(summary).to_be_focused()
    path.select_option(a[0])
    a[1:3]=['Say "Hello"','=Hallo "Welt"']
    b[1:3]=["Bye","Tschüss"]
    upload([header,a,a],"Zeile 3")
    upload([header,a,[b[0],"Bye","",*b[3:]]],"Zeile 3")
    pw.expect(source).to_have_value("")
    path.select_option(b[0])
    variant.select_option("1")
    upload([header,a,b],"Stand geändert")
    path.select_option(a[0])
    pw.expect(target).to_have_value("")
    path.select_option(b[0])
    variant.select_option("0")
    page.once("dialog",lambda d:d.dismiss())
    upload([header,a,b],"Import abgebrochen")
    pw.expect(sheet.locator("input")).to_be_enabled()
    pw.expect(target).to_have_value("")
    page.once("dialog",lambda d:d.accept())
    upload([header,a,b],"2 Dialogtexte übernommen")
    pw.expect(path).to_have_value(a[0])
    pw.expect(target).to_have_value(a[2])
    path.select_option(b[0])
    pw.expect(target).to_have_value(b[2])
    fresh=download()
    assert fresh[1][2]=="'"+a[2]
    page.evaluate("""async()=>{
      const out=await (await navigator.storage.getDirectory()).getDirectoryHandle("preview-output",{create:true});
      window.picks=0;
      window.showDirectoryPicker=async()=>{picks++;return out};
    }""")
    export=mod.get_by_text("Arbeitskopie separat exportieren",exact=True)
    questions=[]
    page.once("dialog",lambda d:(questions.append(d.message),d.dismiss()))
    export.click()
    pw.expect(status).to_contain_text("Export abgebrochen")
    assert "2 Dialoge ohne neue Aufnahme" in questions[0] and page.evaluate("picks")==0
    preview=mod.locator(".mod-preview")
    pw.expect(preview).to_contain_text("2 Dialoge ohne neue Aufnahme")
    pw.expect(preview.get_by_label("Nur Vorschau filtern")).to_have_value("drafts")
    preview.get_by_text(a[0]+" · Nur Original-WAV · Text im Projekt",exact=True).click()
    pw.expect(path).to_have_value(a[0])
    path.select_option(b[0])
    page.once("dialog",lambda d:d.accept())
    export.click()
    pw.expect(status).to_contain_text("2/2")
    assert page.evaluate("picks")==1
    assert page.evaluate("""async name=>{
      const root=await navigator.storage.getDirectory();
      const dir=await (await root.getDirectoryHandle("preview-output")).getDirectoryHandle(name);
      const file=await (await (await dir.getDirectoryHandle("east")).getFileHandle("same.wav")).getFile();
      return [...new Uint8Array(await file.arrayBuffer())];
    }""",status.inner_text().split(" · ")[0])==list(original)
    preview.locator(":scope > summary").click()
    upload(fresh,"Keine Textänderungen")
    large,small=sorted(fresh[1:],key=lambda row:row[0],reverse=True)
    for first,last,size in [(large,small,len(original)),(small,large,31)]:
        pause_read(size)
        submit([header,[first[0],first[1],"Korrektur",*first[3:]],last])
        cancel_check(last[0])
        assert download()==fresh
    target.fill("Manuelle Änderung")
    fresh[1][2]="Ersetzt"
    upload(fresh,"Zeile 3")
    pw.expect(target).to_have_value("Manuelle Änderung")
    mod.get_by_text("Suchen und filtern",exact=True).click()
    words=mod.get_by_label("Dialog oder Rolle suchen")
    words.fill("  a\u0308NDERUNG ")
    pw.expect(path.locator("option")).to_have_count(1)
    pw.expect(path).to_have_value(b[0])
    target.fill("Korrektur")
    pw.expect(target).to_be_focused()
    sheet.get_by_text("Sichtbare WAVs als Tabelle speichern",exact=True).click()
    pw.expect(status).to_contain_text("Treffer geändert")
    mod.get_by_text("Treffer aktualisieren",exact=True).click()
    pw.expect(path).to_be_hidden()
    words.fill("bye")
    pw.expect(path).to_have_value(b[0])
    pw.expect(target).to_have_value("Korrektur")
    target.fill("Manuelle Änderung")
    variant.select_option("1")
    mod.get_by_text("Treffer aktualisieren",exact=True).click()
    pw.expect(path).to_be_hidden()
    mod.get_by_text("Alle anzeigen",exact=True).click()
    pw.expect(words).to_have_value("")
    path.select_option(b[0])
    variant.select_option("0")
    words.fill("Hallo")
    pw.expect(path).to_have_value(a[0])
    mod.get_by_label("Pfad suchen").fill(b[0])
    pw.expect(path).to_be_hidden()
    words.fill("")
    mod.get_by_label("Pfad suchen").fill(a[0])
    assert download()==fresh[:1]+[[a[0],a[1],"'"+a[2],*fresh[1][3:]]]
    mod.get_by_label("Pfad suchen").fill(b[0])
    messages=[]
    def reject(dialog):
        messages.append(dialog.message)
        dialog.dismiss()
    page.once("dialog",reject)
    upload(fresh[:2],"Import abgebrochen")
    assert "1 davon außerhalb des Suchfilters" in messages[0]
    pw.expect(path).to_have_value(b[0])
    undo=sheet.get_by_text("Letzten Tabellenimport rückgängig machen",exact=True)
    undo.click()
    pw.expect(status).to_contain_text("Rücknahme gestoppt")
    pw.expect(target).to_have_value("Manuelle Änderung")
    target.fill(b[2])
    variant.select_option("1")
    undo.click()
    pw.expect(status).to_contain_text("Rücknahme gestoppt")
    variant.select_option("0")
    mod.get_by_label("Pfad suchen").fill("")
    path.select_option(a[0])
    pw.expect(target).to_have_value(a[2])
    undo.click()
    pw.expect(undo).to_be_hidden()
    pw.expect(target).to_have_value("")
    path.select_option(b[0])
    pw.expect(source).to_have_value("")
    pw.expect(target).to_have_value("")

    # Keep both the visible role and the exact voice tied to each revision.
    import json
    panel=mod.locator(".role-voice").first
    panel.locator("summary").click()
    def assign(words):
        data=dict(format="SAID-voice-1",role="Mira",words=words,audio=base64.b64encode(original).decode())
        panel.locator("input[type=file]").set_input_files(dict(name="Mira.voice.json",mimeType="application/json",
                                                               buffer=json.dumps(data).encode()))
        pw.expect(panel).to_contain_text(words)
    assign("Erste Stimme")
    upload([header,a,b],"Stand geändert")
    mod.get_by_text("Ordner benennen",exact=True).click()
    label=mod.get_by_label("Kurzname für 1 · A")
    label.fill("Basis")
    hints,x,y=download()
    assert hints==header+["Ordnername","Rolle"]
    assert x[5:]==["A (Basis)",""] and y[5:]==["A (Basis)","Mira"]
    assert x[4].startswith("v2-") and y[4].startswith("v2-")
    x[1:3]=a[1:3]
    y[1:3]=b[1:3]
    upload([hints,x,y[:-1]+["Nora"]],"Stand geändert")
    label.fill("Anderer Ordner")
    upload([hints,x,y],"Stand geändert")
    label.fill("Basis")
    assign("Zweite Stimme")
    mod.get_by_text("Neue Stimme zuweisen",exact=True).click()
    upload([hints,x,y],"Stand geändert")
    current=download()
    assert current[1][1:3]==current[2][1:3]==["",""]
    assert current[1][4]==x[4] and current[2][4]!=y[4] and current[2][5:]==y[5:]
    y[4]=current[2][4]
    page.once("dialog",lambda d:d.accept())
    upload([hints,x,y],"2 Dialogtexte übernommen")
    pw.expect(target).to_have_value(a[2])
    path.select_option(b[0])
    assign("Erste Stimme")
    mod.get_by_text("Neue Stimme zuweisen",exact=True).click()
    undo.click()
    pw.expect(status).to_contain_text("Rücknahme gestoppt")
    pw.expect(target).to_have_value(b[2])
    assign("Zweite Stimme")
    mod.get_by_text("Neue Stimme zuweisen",exact=True).click()
    undo.click()
    pw.expect(undo).to_be_hidden()
    pw.expect(target).to_have_value("")


def exercise_mod_browser(tmp_path,monkeypatch,scenario=None):
    if not any((Path(os.environ[k])/"Microsoft/Edge/Application/msedge.exe").is_file()
               for k in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA") if k in os.environ):
        pytest.skip("Edge unavailable")
    pw = pytest.importorskip("playwright.sync_api")
    from said.ui.server import make_server
    from said.ui.project_create import BrowserProjects
    monkeypatch.setenv("SAID_DATA_DIR",str(tmp_path))
    out = io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,16000,0,"NONE","NONE"))
        stream.writeframes(b"\x01\x00"*16000)
    wav = base64.b64encode(out.getvalue()).decode()
    alternate=io.BytesIO()
    with wave.open(alternate,"wb") as stream:
        stream.setparams((2,2,22050,0,"NONE","NONE"))
        stream.writeframes(b"\x01\x00\x02\x00"*11025)
    stereo=base64.b64encode(alternate.getvalue()).decode()
    calls = []
    pending = []

    def reply(route):
        calls.append(route.request.post_data_json)
        if len(calls)==4:
            pending.append(route)
            return
        if len(calls)>=7:
            route.fulfill(json=dict(audio=stereo,samples=22050 if len(calls)==7 else 11025,
                                    rate=44100 if len(calls)==8 else 22050,window_ms=1000))
            return
        route.fulfill(json=dict(audio=wav,samples=16000,rate=16000,window_ms=1000))

    def session(route):
        response = route.fetch()
        route.fulfill(response=response,json={**response.json(),"model_setup":True})

    with make_server({},0) as server,pw.sync_playwright() as driver:
        server.browser_projects=BrowserProjects(tmp_path,server.workspaces,server.games)
        browser=driver.chromium.launch(channel="msedge",headless=True,args=["--disable-gpu","--mute-audio"])
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            page=browser.new_page(locale="de-DE",viewport={"width":390,"height":844})
            page.set_default_timeout(30000)
            page.route("**/api/session",session)
            page.route("**/api/drama-preview",reply)
            page.goto(server.url+"/?boot="+server.boot+"#/projects")
            page.locator(".start-types button[value=game]").click()
            if scenario:
                scenario(page,pw,tmp_path,out.getvalue())
                return
            page.evaluate(r"""async wav=>{
              const root=await navigator.storage.getDirectory();
              const dirs=[];
              for(const name of ["A","B","out"])dirs.push(await root.getDirectoryHandle(name,{create:true}));
              async function put(dir,name,data){
                const w=await (await dir.getFileHandle(name,{create:true})).createWritable();
                await w.write(data);await w.close();
              }
              const sub=await dirs[0].getDirectoryHandle("lines",{create:true});
              await put(sub,"line.txt","\ufeffAlt\r\nZwei\r\n");
              await put(dirs[0],"keep.bin",new Uint8Array([0,255,1]));
              await put(dirs[0],"choice.bin","A");
              await put(dirs[1],"choice.bin","B");
              await put(sub,"a.wav",Uint8Array.from(atob(wav),c=>c.charCodeAt(0)));
              const picks=[...dirs.slice(0,2),dirs[0],dirs[2],dirs[2]];
              window.moreVariants=async()=>{
                const extra=await root.getDirectoryHandle("Extra",{create:true});
                const sub=await extra.getDirectoryHandle("other",{create:true});
                for(const dir of [sub,await extra.getDirectoryHandle("lines",{create:true})])
                  await put(dir,"a.wav",Uint8Array.from(atob(wav),c=>c.charCodeAt(0)));
                picks.push(extra,dirs[2]);
              };
              window.showDirectoryPicker=async()=>picks.shift();
            }""",wav)
            mod=page.locator(".mod-workspace")
            mod.locator(":scope > summary").press("Enter")
            pw.expect(page.locator(".browser-start button[type=submit]").first).to_be_hidden()
            add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
            add.click()
            path=mod.get_by_label("Relativer Pfad")
            path.select_option("lines/line.txt")
            mod.get_by_text("Text korrigieren",exact=True).click()
            pw.expect(mod.locator("textarea")).to_be_focused()
            mod.locator("textarea").fill("Neu\nZwei\n")
            add.click()
            path.select_option("choice.bin")
            variant=mod.get_by_label("Variante für diese Datei")
            pw.expect(variant).to_have_value("0")
            variant.select_option("1")
            path.select_option("lines/a.wav")
            mod.get_by_label("Originalwortlaut").fill("Hello")
            mod.get_by_label("Neuer Satz").fill("Hallo")
            mod.get_by_text("Diesen Dialog neu vertonen",exact=True).click()
            pw.expect(mod).to_contain_text("Neue Aufnahme")
            save=mod.get_by_text("Arbeitskopie separat exportieren",exact=True)
            save.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("Außerhalb")
            save.press("Enter")
            pw.expect(mod.locator("[role=status]")).to_contain_text("4/4")
            assert page.evaluate("""async()=>{
              const root=await navigator.storage.getDirectory(),out=await root.getDirectoryHandle("out");
              const folder=(await out.values().next()).value;
              async function read(dir,name){
                return [...new Uint8Array(await (await (await dir.getFileHandle(name)).getFile()).arrayBuffer())];
              }
              return [await read(folder,"keep.bin"),await read(folder,"choice.bin"),
                await read(await folder.getDirectoryHandle("lines"),"line.txt"),
                await read(await (await root.getDirectoryHandle("A")).getDirectoryHandle("lines"),"line.txt")];
            }""")==[[0,255,1],[66],list("Neu\r\nZwei\r\n".encode("utf-8-sig")),list("Alt\r\nZwei\r\n".encode("utf-8-sig"))]
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            mod.locator(":scope > summary").click()
            batch=page.locator(".game-voice-batch")
            batch.locator(":scope > summary").click()
            batch.locator("input").first.set_input_files([dict(name=n,mimeType="audio/wav",buffer=out.getvalue())
                                                         for n in ("A.wav","B.wav")])
            batch.locator("input[type=file]").last.set_input_files(dict(name="x.tsv",mimeType="text/plain",
                buffer=b"Datei\tOriginal\tZiel\nA.wav\tHello\tHallo\nB.wav\tYes\tJa"))
            role=batch.locator(".role-voice")
            role.locator("summary").click()
            import json
            voice_file=role.locator("input[type=file]")
            voice_file.set_input_files(dict(name="Test.wav",mimeType="audio/wav",buffer=out.getvalue()))
            role.locator("input[type=text]").fill("Probe")
            role.get_by_role("button",name="Wortlaut bestätigen").click()
            pw.expect(batch).to_contain_text("Test nur für")
            role.get_by_text("Rollenstimme speichern",exact=True).click()
            name=role.get_by_label("Rollenname")
            name.fill("[Test]")
            save_voice=role.get_by_text("Stimmdatei speichern",exact=True)
            save_voice.click()
            pw.expect(name).to_be_focused()
            pw.expect(role).to_contain_text("Klammern")
            name.fill("Mara")
            with page.expect_download() as downloaded:
                save_voice.click()
            voice_path=tmp_path/"Mara.voice.json"
            downloaded.value.save_as(voice_path)
            voice_file.set_input_files(voice_path)
            pw.expect(batch).to_contain_text("Mara nur für")
            role.locator(":scope > summary").click()
            pw.expect(role.locator(":scope > summary")).to_contain_text("Mara")
            role.locator(":scope > summary").click()
            batch.get_by_role("checkbox",name="A.wav").check()
            corrupt=json.loads(voice_path.read_text("utf8"))
            corrupt["words"]="Geändert"
            voice_file.set_input_files(dict(name="Mara.voice.json",mimeType="application/json",
                buffer=json.dumps(corrupt).encode()))
            pw.expect(role).to_contain_text("Wortlaut verändert")
            pw.expect(batch.get_by_role("checkbox",name="A.wav")).to_have_count(0)
            batch.get_by_text("Prüfen und Ausgabeordner wählen",exact=True).click()
            pw.expect(batch.locator("[role=status]")).to_contain_text("Stimmdatei prüfen")
            assert len(calls)==1
            voice_file.set_input_files(voice_path)
            pw.expect(batch).to_contain_text("Mara nur für")
            batch.get_by_role("checkbox",name="A.wav").check()
            voice_file.set_input_files(dict(name="test.voice.json",mimeType="application/json",
                buffer=json.dumps(dict(format="SAID-voice-1",role="Narrator",words="Probe",audio=wav)).encode()))
            pw.expect(batch).to_contain_text("Narrator nur für")
            pw.expect(batch.get_by_role("checkbox",name="A.wav")).not_to_be_checked()
            start=batch.get_by_text("Prüfen und Ausgabeordner wählen",exact=True)
            start.click()
            pw.expect(batch.locator("[role=status]")).to_contain_text("Wähle die Dateien")
            batch.get_by_role("checkbox",name="B.wav").check()
            start.click()
            pw.expect(batch.locator("[role=status]")).to_contain_text("2 / 2 gespeichert in SAID-")
            assert len(calls)==3
            assert calls[1]["reference"]["scene"] and calls[1]["reference"]["words"]=="Hello"
            assert calls[2]["reference"]["words"]=="Probe"
            assert calls[2]["reference"]["scene"] is False
            batch.locator(":scope > summary").click()
            mod.locator(":scope > summary").press("Enter")
            page.evaluate("()=>window.moreVariants()")
            add.click()
            path.select_option("lines/a.wav")
            mod.get_by_label("Neuer Satz").fill("Neuer Text")
            preview=mod.locator(".mod-preview")
            preview.locator(":scope > summary").click()
            pw.expect(preview).to_contain_text("1 vor Export korrigieren")
            preview_mode=preview.get_by_label("Nur Vorschau filtern")
            preview_mode.select_option("errors")
            pw.expect(preview.locator("details button")).to_have_count(1)
            pw.expect(preview).to_contain_text("lines/a.wav · Aufnahme veraltet")
            preview_mode.select_option("drafts")
            pw.expect(preview).to_contain_text("Keine Treffer in dieser Ansicht.")
            preview.locator(":scope > summary").click()
            save.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("nicht mehr zum Text")
            cast=mod.locator(".mod-cast")
            cast.locator(":scope > summary").click()
            cast.locator(".role-voice summary").click()
            cast.locator("input[type=file]").set_input_files(dict(name="role.voice.json",mimeType="application/json",
                buffer=json.dumps(dict(format="SAID-voice-1",role="Mira",words="Teststimme",audio=wav)).encode()))
            mark=mod.get_by_role("checkbox",name="Zum Stapel für Mira")
            mark.check()
            variant.select_option("2")
            pw.expect(mark).not_to_be_checked()
            pw.expect(cast).to_contain_text("0 ausgewählt")
            variant.select_option("0")
            mark.press("Space")
            path.select_option("other/a.wav")
            mark.check()
            run=cast.get_by_text("Auswahl neu vertonen",exact=True)
            run.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("Beide Texte")
            assert len(calls)==3
            mod.get_by_label("Originalwortlaut").fill("Ready")
            mod.get_by_label("Neuer Satz").fill("Bereit")
            pw.expect(cast).to_contain_text("lines/a.wav")
            pw.expect(cast).to_contain_text("other/a.wav")
            run.press("Enter")
            stop_with_keyboard(page,pw,mod.get_by_text("Nach diesem Dialog stoppen",exact=True))
            assert len(pending)==1
            pending.pop().fulfill(json=dict(audio=wav,samples=16000,rate=16000,window_ms=1000))
            pw.expect(mod.locator("[role=status]")).to_contain_text("1/2 vertont")
            pw.expect(cast).to_contain_text("1 ausgewählt")
            assert len(calls)==4
            draft=mod.locator(".mod-draft")
            loader=draft.get_by_label("Projektdatei laden",exact=True)
            def checkpoint(filename):
                if draft.get_attribute("open") is None:
                    draft.locator("summary").click()
                with page.expect_download() as downloaded:
                    mod.get_by_text("Projektdatei speichern",exact=True).click()
                dest=tmp_path/filename
                downloaded.value.save_as(dest)
                return dest

            def reopen():
                page.reload()
                page.locator(".start-types button[value=game]").click()
                mod.locator(":scope > summary").click()
                page.evaluate("""async()=>{
                  const root=await navigator.storage.getDirectory(),names=['A','B','Extra','out'];
                  window.showDirectoryPicker=()=>root.getDirectoryHandle(names.shift());
                }""")
                for i in range(3):
                    add.click()
                    pw.expect(mod).to_contain_text(["1 · A","2 · B","3 · Extra"][i])
                draft.locator("summary").click()

            paused=checkpoint("paused.mod.json")
            snapshot=paused.read_bytes()
            paused_data=json.loads(snapshot)
            assert paused_data["queue"]==["other/a.wav"]
            assert paused_data["voiceRole"]=="Mira"
            reopen()
            loader.set_input_files(paused)
            pw.expect(mod.locator("[role=status]")).to_contain_text("dieselbe Rollenstimme")
            pw.expect(cast).to_contain_text("Mira · 1 ausgewählt")
            pw.expect(run).to_be_disabled()
            assert checkpoint("paused-no-voice.mod.json").read_bytes()==snapshot
            reopen()
            cast.locator(":scope > summary").click()
            cast.locator(".role-voice summary").click()
            def load_mira(audio):
                cast.locator("input[type=file]").set_input_files(dict(name="role.voice.json",mimeType="application/json",
                    buffer=json.dumps(dict(format="SAID-voice-1",role="Mira",words="Teststimme",audio=audio)).encode()))
                pw.expect(cast).to_contain_text("Mira · 0 ausgewählt")
            load_mira(base64.b64encode(out.getvalue().replace(b"\x01\x00"*16000,b"\x11\x00"*16000)).decode())
            loader.set_input_files(paused)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Andere Rollenstimme")
            pw.expect(mod).to_contain_text("0 geändert")
            recover=draft.get_by_role("checkbox",name="Ohne offenen Stapel öffnen")
            recover.check()
            page.once("dialog",lambda dialog:dialog.accept())
            loader.set_input_files(paused)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Ohne offenen Stapel")
            pw.expect(recover).not_to_be_checked()
            pw.expect(run).to_be_disabled()
            recovered=json.loads(checkpoint("without-queue.mod.json").read_text("utf8"))
            assert recovered["changes"]==paused_data["changes"]
            assert recovered["queue"]==[] and recovered["voice"] is None
            assert paused.read_bytes()==snapshot and len(calls)==4
            reopen()
            cast.locator(":scope > summary").click()
            cast.locator(".role-voice summary").click()
            load_mira(wav)
            loader.set_input_files(paused)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
            pw.expect(cast).to_contain_text("1 ausgewählt")
            pw.expect(cast).to_contain_text("other/a.wav")
            pw.expect(cast).not_to_contain_text("lines/a.wav")
            run.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("1/1 vertont")
            assert [x["text"] for x in calls[3:]]==["Neuer Text","Bereit"]
            assert all(x["reference"]["words"]=="Teststimme" for x in calls[3:])
            pw.expect(cast).to_contain_text("0 ausgewählt")
            mod.get_by_text("Suchen und filtern",exact=True).click()
            mode=mod.get_by_role("combobox",name="Dateiauswahl",exact=True)
            words=mod.get_by_label("Dialog oder Rolle suchen")
            words.fill("miRA")
            pw.expect(path.locator("option")).to_have_count(2)
            words.fill("bereit")
            pw.expect(path).to_have_value("other/a.wav")
            words.fill("")
            mode.select_option("review")
            pw.expect(path.locator("option")).to_have_count(2)
            query=mod.get_by_label("Pfad suchen")
            query.fill("unbekannt")
            pw.expect(mod).to_contain_text("Keine Treffer")
            query.fill("OTHER/")
            query.press("Enter")
            pw.expect(mod).to_have_attribute("open","")
            pw.expect(path).to_have_value("other/a.wav")
            pw.expect(mod.get_by_label("Neuer Satz")).to_have_value("Bereit")
            mode.select_option("variants")
            pw.expect(path).to_be_hidden()
            query.fill("lines/a")
            pw.expect(path).to_have_value("lines/a.wav")
            pw.expect(mod.get_by_label("Neuer Satz")).to_have_value("Neuer Text")
            save.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("5/5")
            project=checkpoint("session.mod.json")
            with page.expect_download() as downloaded:
                draft.get_by_text("Kompaktes Projekt speichern",exact=True).click()
            package=tmp_path/"session.saidmod"
            downloaded.value.save_as(package)
            packed=package.read_bytes()
            header_end=68+int.from_bytes(packed[:4],"little")
            header=json.loads(packed[68:header_end])
            assert header["assets"]==[len(out.getvalue())]
            assert packed[header_end:]==out.getvalue()
            assert len(packed)<project.stat().st_size
            saved=json.loads(project.read_text("utf8"))
            assert len(saved["changes"])==4
            import hashlib
            take=next(c["take"] for c in saved["changes"] if "take" in c)
            assert take["sha256"]==hashlib.sha256(out.getvalue()).hexdigest()
            loader.set_input_files(project)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Offene Änderungen")
            mod.locator(":scope > summary").press("Enter")
            pw.expect(page.locator(".browser-start button[type=submit]").first).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            reopen()
            for bad,expected in [(out.getvalue()[:-2],"Ungültige WAV-Aufnahme"),
                                 (out.getvalue()[:-1]+b"\x01","Aufnahme verändert")]:
                take["raw"]=base64.b64encode(bad).decode()
                loader.set_input_files(dict(name="broken.json",mimeType="application/json",buffer=json.dumps(saved).encode()))
                pw.expect(mod.locator("[role=status]")).to_contain_text(expected)
                pw.expect(mod).to_contain_text("0 geändert")
            take["raw"]=wav
            saved["changes"][-1]["hash"]="0"*64
            loader.set_input_files(dict(name="bad.json",mimeType="application/json",buffer=json.dumps(saved).encode()))
            pw.expect(mod.locator("[role=status]")).to_contain_text("passen nicht zusammen")
            pw.expect(mod).to_contain_text("0 geändert")
            for damaged in (packed[:-1],packed+b"x",packed[:68]+b"!"+packed[69:],packed[:-1]+b"\x01"):
                loader.set_input_files(dict(name="bad.saidmod",mimeType="application/octet-stream",buffer=damaged))
                pw.expect(mod.locator("[role=status]")).to_contain_text("passen nicht zusammen")
                pw.expect(mod).to_contain_text("0 geändert")
            loader.set_input_files(package)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
            pw.expect(mod).to_contain_text("4 geändert")
            pw.expect(mod.get_by_label("Neuer Satz")).to_have_value("Neuer Text")
            pw.expect(mod).to_contain_text("Passende Stimme laden")
            single=mod.locator(".role-voice").first
            render=mod.get_by_text("Diesen Dialog neu vertonen",exact=True)
            render.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("Passende Stimme laden")
            single.locator("summary").click()
            def choose_single(words):
                single.locator("input[type=file]").set_input_files(dict(name="Mira.voice.json",mimeType="application/json",
                    buffer=json.dumps(dict(format="SAID-voice-1",role="Mira",words=words,audio=wav)).encode()))
                pw.expect(single).to_contain_text("Mira · "+words)
            choose_single("Andere Aufnahme")
            pw.expect(mod.get_by_text("Neue Stimme zuweisen",exact=True)).to_be_visible()
            render.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("Passende Stimme laden")
            assert len(calls)==5
            choose_single("Teststimme")
            pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
            single.get_by_text("Stimme entfernen",exact=True).click()
            pw.expect(mod).to_contain_text("Passende Stimme laden")
            path.select_option("choice.bin")
            pw.expect(variant).to_have_value("1")
            path.select_option("lines/line.txt")
            mod.get_by_text("Text korrigieren",exact=True).click()
            pw.expect(mod.locator("textarea")).to_have_value("Neu\nZwei\n")
            save.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("5/5")
            assert len(calls)==5
            folder=mod.locator("[role=status]").inner_text().split(" · ")[0]
            assert page.evaluate("""async ([folder,wav])=>{
              const dir=await (await (await navigator.storage.getDirectory()).getDirectoryHandle('out')).getDirectoryHandle(folder);
              for(const name of ['lines','other']){
                const file=await (await (await dir.getDirectoryHandle(name)).getFileHandle("a.wav")).getFile();
                const bytes=new Uint8Array(await file.arrayBuffer()),expected=atob(wav);
                if(bytes.length!==expected.length||!bytes.every((v,i)=>v===expected.charCodeAt(i)))return false;
              }
              return true;
            }""",[folder,wav])
            page.reload()
            page.locator(".start-types button[value=game]").click()
            mod.locator(":scope > summary").click()
            draft.locator("summary").click()
            page.evaluate("""async()=>{
              const root=await navigator.storage.getDirectory(),names=['B','A','B','Extra'];
              window.showDirectoryPicker=()=>root.getDirectoryHandle(names.shift());
            }""")
            loader.set_input_files(project)
            pw.expect(draft).to_contain_text("Nächster Ordner · A")
            add.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("Erwarteter Ordner · A")
            for name in ["A","B","Extra"]:
                pw.expect(draft).to_contain_text("Nächster Ordner · "+name)
                add.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
            pw.expect(mod).to_contain_text("4 geändert")
            assert len(calls)==5
            page.reload()
            page.locator(".start-types button[value=game]").click()
            mod.locator(":scope > summary").click()
            draft.locator("summary").click()
            page.evaluate("""async()=>{
              const root=await navigator.storage.getDirectory(),names=['A','B','Extra','A','B','Extra'];
              window.showDirectoryPicker=()=>root.getDirectoryHandle(names.shift());
            }""")
            for attempt in range(2):
                loader.set_input_files(paused)
                for name in ["A","B","Extra"]:
                    pw.expect(draft).to_contain_text("Nächster Ordner · "+name)
                    add.click()
                picker=draft.locator(".role-voice input[type=file]")
                pw.expect(picker).to_be_visible()
                pw.expect(draft).to_contain_text("Mira · "+paused_data["voice"][:8])
                if attempt==0:
                    recover.check()
                    page.once("dialog",lambda dialog:dialog.dismiss())
                    draft.get_by_text("Projekt wiederherstellen",exact=True).click()
                    pw.expect(mod.locator("[role=status]")).to_contain_text("Öffnen abgebrochen")
                    pw.expect(recover).not_to_be_checked()
                    pw.expect(path).to_be_hidden()
                assert picker.evaluate("node=>node.files.length")==0
                picker.set_input_files(dict(name="role.voice.json",mimeType="application/json",
                    buffer=json.dumps(dict(format="SAID-voice-1",role="Mira",words="Teststimme",audio=wav)).encode()))
                pw.expect(draft).to_contain_text("Mira · Teststimme")
                if attempt==0:
                    draft.get_by_text("Ladevorgang abbrechen",exact=True).click()
                    pw.expect(loader).to_be_enabled()
                    pw.expect(path).to_be_hidden()
                    pw.expect(add).to_be_visible()
            draft.get_by_text("Projekt wiederherstellen",exact=True).click()
            pw.expect(cast).to_contain_text("1 ausgewählt")
            pw.expect(cast).to_contain_text("other/a.wav")
            run.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("1/1 vertont")
            assert len(calls)==6 and calls[-1]["text"]=="Bereit"
            path.select_option("other/a.wav")
            render=mod.get_by_text("Diesen Dialog neu vertonen",exact=True)
            pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
            mod.get_by_text("Originalstimme verwenden",exact=True).click()
            pw.expect(mod).to_contain_text("Nächste Aufnahme mit Originalstimme")
            for attempt in range(2):
                mod.get_by_label("Neuer Satz").fill("Alternative "+str(attempt))
                render.click()
                pw.expect(mod.locator("[role=status]")).to_contain_text("Ungültige WAV-Aufnahme")
                pw.expect(mod).to_contain_text("Text geändert.")
                assert len(calls)==7+attempt
            render.click()
            pw.expect(mod).to_contain_text("Neue Aufnahme · Originalstimme · Alternative 1")
            stereo_project=checkpoint("stereo.mod.json")
            page.add_init_script("""{
              const make=URL.createObjectURL.bind(URL),release=URL.revokeObjectURL.bind(URL);
              window.previewFiles=new Map();
              URL.createObjectURL=file=>{const key=make(file);previewFiles.set(key,file);return key};
              URL.revokeObjectURL=key=>{previewFiles.delete(key);release(key)};
            }""")
            result=json.loads(stereo_project.read_text("utf8"))
            rendered=next(c["take"] for c in result["changes"] if c["path"]=="other/a.wav")
            assert base64.b64decode(rendered["raw"])==alternate.getvalue()
            reopen()
            loader.set_input_files(stereo_project)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
            listen=mod.get_by_role("combobox",name="Hörvergleich")
            player=mod.locator("audio:visible").first
            def preview_bytes():
                return bytes(player.evaluate("""async a=>{
                  const file=previewFiles.get(a.src);
                  if(!file)throw Error('missing audio');
                  await new Promise((resolve,reject)=>{
                    a.onloadedmetadata=resolve;a.onerror=()=>reject(Error('audio decode'));a.load();
                  });
                  if(Math.abs(a.duration-(file.size===32044?1:0.5))>0.001)throw Error('duration');
                  return Array.from(new Uint8Array(await file.arrayBuffer()));
                }"""))
            pw.expect(listen).to_have_value("current")
            assert preview_bytes()==alternate.getvalue()
            listen.select_option("original")
            assert preview_bytes()==out.getvalue()
            listen.select_option("previous")
            assert preview_bytes()==out.getvalue()
            pw.expect(mod.get_by_label("Neuer Satz")).to_have_value("Alternative 1")
            old=mod.get_by_text("Vorige Aufnahme mit Text übernehmen",exact=True)
            mod.get_by_label("Neuer Satz").fill("Nicht verlieren")
            pw.expect(old).to_be_disabled()
            mod.get_by_label("Neuer Satz").fill("Alternative 1")
            old.press("Enter")
            pw.expect(listen).to_be_focused()
            pw.expect(mod.get_by_label("Neuer Satz")).to_have_value("Bereit")
            assert preview_bytes()==out.getvalue()
            listen.select_option("previous")
            old.click()
            pw.expect(mod.get_by_label("Neuer Satz")).to_have_value("Alternative 1")
            page.once("dialog",lambda dialog:dialog.accept())
            mod.get_by_text("Aufnahme zurücksetzen",exact=True).click()
            pw.expect(listen).to_have_value("original")
            listen.select_option("previous")
            mod.get_by_label("Neuer Satz").fill("Nach dem Zurücksetzen")
            page.once("dialog",lambda dialog:dialog.dismiss())
            old.click()
            pw.expect(mod.get_by_label("Neuer Satz")).to_have_value("Nach dem Zurücksetzen")
            page.once("dialog",lambda dialog:dialog.accept())
            old.click()
            pw.expect(mod.get_by_label("Neuer Satz")).to_have_value("Alternative 1")
            assert preview_bytes()==alternate.getvalue()
            assert len(calls)==9
            single.locator("summary").click()
            choose_single("Erste Wahl")
            pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
            choose_single("Zweite Wahl")
            mod.get_by_text("Neue Stimme zuweisen",exact=True).click()
            pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
            before=len(calls)
            saved_choice=checkpoint("assigned.mod.json")
            reopen()
            loader.set_input_files(saved_choice)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
            pw.expect(mod).to_contain_text("Passende Stimme laden")
            single.locator("summary").click()
            choose_single("Erste Wahl")
            render.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("Passende Stimme laden")
            assert len(calls)==before
            choose_single("Zweite Wahl")
            render.click()
            pw.expect(mod).to_contain_text("Neue Aufnahme · Mira · Alternative 1")
            assert len(calls)==before+1 and calls[-1]["reference"]["words"]=="Zweite Wahl"
            reopen()
            path.select_option("lines/a.wav")
            single.locator("summary").click()
            choose_single("Nur zugewiesen")
            unrendered=checkpoint("unrendered.mod.json")
            reopen()
            loader.set_input_files(unrendered)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
            pw.expect(mod).to_contain_text("Passende Stimme laden")
            pw.expect(mod).to_contain_text("Datei unverändert")
            assert len(calls)==before+1
            reopen()
            loader.set_input_files(project)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
            library=mod.locator(".mod-voices")
            library.locator(":scope > summary").press("Enter")
            pw.expect(library).to_contain_text("0/2 verbunden")
            def select_role(label):
                summary=library.locator("summary").filter(has_text=label)
                row=summary.locator("..")
                if not row.evaluate("node=>node.open"):
                    summary.click()
                row.get_by_text("Rolle für Stapel auswählen",exact=True).click()

            def replacement():
                for panel in [cast,cast.locator(".role-voice")]:
                    if not panel.evaluate("node=>node.open"):
                        panel.locator(":scope > summary").click()
                cast.locator("input[type=file]").set_input_files(dict(name="Nora.voice.json",mimeType="application/json",
                    buffer=json.dumps(dict(format="SAID-voice-1",role="Nora",words="Ersatz",audio=wav)).encode()))
                pw.expect(cast).to_contain_text("Nora · 0 ausgewählt")

            select_role("0/2 verbunden")
            pw.expect(cast).to_contain_text("Zuerst die neue Stapelstimme")
            replacement()
            page.once("dialog",lambda d:d.accept())
            select_role("0/2 verbunden")
            pw.expect(cast).to_contain_text("Nora · 2 ausgewählt")
            pw.expect(cast).to_contain_text("lines/a.wav")
            pw.expect(cast).to_contain_text("other/a.wav")
            cast.get_by_text("Stimme entfernen",exact=True).click()
            pw.expect(run).to_be_disabled()
            page.once("dialog",lambda d:d.accept())
            cast.get_by_text("Stapelauswahl leeren",exact=True).click()
            sample=library.locator(".role-voice")
            sample.locator(":scope > summary").click()
            attach=library.get_by_text("Passende Dialoge verbinden",exact=True)
            def preview_role(words):
                sample.locator("input[type=file]").set_input_files(dict(name="Mira.voice.json",mimeType="application/json",
                    buffer=json.dumps(dict(format="SAID-voice-1",role="Mira",words=words,audio=wav)).encode()))
                pw.expect(sample).to_contain_text("Mira · "+words)
            preview_role("Falsche Probe")
            pw.expect(attach).to_be_disabled()
            preview_role("Teststimme")
            pw.expect(library).to_contain_text("2 passende offene Dialoge")
            attach.press("Enter")
            pw.expect(library.locator("p[aria-live=polite]")).to_be_focused()
            pw.expect(library).to_contain_text("2/2 verbunden")
            pw.expect(attach).to_be_disabled()
            for name in ["lines/a.wav","other/a.wav"]:
                path.select_option(name)
                pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
            single.locator("summary").click()
            choose_single("Andere Aufnahme")
            pw.expect(library).to_contain_text("1 Auswahl prüfen")
            pw.expect(attach).to_be_disabled()
            mod.get_by_text("Neue Stimme zuweisen",exact=True).click()
            pw.expect(library.locator("summary").filter(has_text="1/1 verbunden")).to_have_count(2)
            two=checkpoint("two-miras.mod.json")
            reopen()
            loader.set_input_files(two)
            voice_status=mod.locator("[role=status]")
            pw.expect(voice_status).to_contain_text("Projekt geladen")
            library.locator(":scope > summary").click()
            multiple=library.get_by_label("Mehrere Stimmdateien verbinden")
            missing=library.locator("summary").filter(has_text="0/1 verbunden")
            pw.expect(missing).to_have_count(2)
            def voice_file(name,words,**extra):
                data=dict(format="SAID-voice-1",role="Mira",words=words,audio=wav,**extra)
                return dict(name=name+".voice.json",mimeType="application/json",buffer=json.dumps(data).encode())
            mira_a=voice_file("A","Teststimme")
            mira_b=voice_file("B","Andere Aufnahme")
            multiple.set_input_files([mira_a,voice_file("bad","Andere Aufnahme",sha256="0"*64)])
            pw.expect(voice_status).to_contain_text("bad.voice.json")
            pw.expect(voice_status).to_contain_text("Nichts verbunden")
            pw.expect(missing).to_have_count(2)
            page.evaluate("""()=>{
              const read=File.prototype.text;
              File.prototype.text=async function(){
                if(this.name==="B.voice.json"){
                  File.prototype.text=read;
                  await new Promise(resolve=>window.releaseVoice=resolve);
                }
                return read.call(this);
              };
            }""")
            multiple.focus()
            multiple.set_input_files([mira_a,mira_b])
            page.wait_for_function("()=>typeof releaseVoice==='function'")
            stop_with_keyboard(page,pw,mod.get_by_text("Stimmprüfung stoppen",exact=True))
            page.evaluate("()=>releaseVoice()")
            pw.expect(voice_status).to_contain_text("Stimmprüfung gestoppt")
            pw.expect(missing).to_have_count(2)
            multiple.set_input_files([mira_b,voice_file("unused","Andere Probe"),mira_a,voice_file("dup","Teststimme")])
            pw.expect(voice_status).to_contain_text("2 passende Stimmen · 2 Dialoge verbunden")
            pw.expect(voice_status).to_contain_text("2 Dateien doppelt oder ohne offene Zuordnung")
            pw.expect(multiple).to_be_disabled()
            pw.expect(library.locator("summary").filter(has_text="1/1 verbunden")).to_have_count(2)
            for entry in ("lines/a.wav","other/a.wav"):
                path.select_option(entry)
                pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
            assert checkpoint("connected.mod.json").read_bytes()==two.read_bytes()
            reopen()
            loader.set_input_files(two)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
            library.locator(":scope > summary").click()
            sample.locator(":scope > summary").click()
            preview_role("Teststimme")
            pw.expect(library).to_contain_text("1 passender offener Dialog")
            attach.click()
            pw.expect(library).to_contain_text("1/1 verbunden")
            pw.expect(library).to_contain_text("0/1 verbunden")
            replacement()
            page.once("dialog",lambda d:d.accept())
            select_role("0/1 verbunden")
            pw.expect(cast).to_contain_text("Nora · 1 ausgewählt")
            pw.expect(cast).to_contain_text("other/a.wav")
            pw.expect(cast).not_to_contain_text("lines/a.wav")
            messages=[]
            page.once("dialog",lambda d:(messages.append(d.message),d.dismiss()))
            select_role("1/1 verbunden")
            assert "Bisherige Auswahl ersetzen" in messages[0]
            pw.expect(cast).to_contain_text("other/a.wav")
            path.select_option("lines/a.wav")
            include=mod.get_by_role("checkbox",name="Diesen Pfad exportieren")
            include.uncheck()
            select_role("1/1 verbunden")
            pw.expect(library).to_contain_text("Keine passenden Dialoge")
            pw.expect(cast).to_contain_text("other/a.wav")
            include.check()
            cast.get_by_text("Stimme entfernen",exact=True).click()
            page.once("dialog",lambda d:d.accept())
            cast.get_by_text("Stapelauswahl leeren",exact=True).click()
            library.locator("summary").filter(has_text="0/1 verbunden").press("Enter")
            library.get_by_role("button",name="other/a.wav · Probe fehlt").click()
            pw.expect(path).to_be_focused()
            pw.expect(path).to_have_value("other/a.wav")
            path.select_option("other/a.wav")
            pw.expect(mod).to_contain_text("Passende Stimme laden")
            path.select_option("lines/a.wav")
            pw.expect(mod).to_contain_text("Nächste Aufnahme mit Mira")
            assert len(calls)==before+1
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            replacement()
            page.once("dialog",lambda d:d.accept())
            select_role("1/1 verbunden")
            pw.expect(cast).to_contain_text("lines/a.wav")
            single.locator("summary").click()
            choose_single("Individuelle Stimme")
            pw.expect(mod.locator("[role=status]")).to_contain_text("Dialog aus dem Stapel entfernt")
            pw.expect(run).to_be_disabled()
            select_role("1 Auswahl prüfen")
            pw.expect(library).to_contain_text("Keine passenden Dialoge")
            page.once("dialog",lambda d:d.accept())
            select_role("other/a.wav")
            run.click()
            pw.expect(mod.locator("[role=status]")).to_contain_text("Nora · 1/1 vertont")
            assert len(calls)==before+2 and calls[-1]["text"]=="Bereit"
            assert calls[-1]["reference"]["words"]=="Ersatz"
            recast=json.loads(checkpoint("recast.mod.json").read_text("utf8"))
            prior=json.loads(two.read_text("utf8"))
            changed=[row for row in recast["changes"] if row not in prior["changes"]]
            assert len(changed)==1 and changed[0]["path"]=="other/a.wav"
            assert changed[0]["binding"]["role"]=="Nora" and changed[0]["previous"]["name"]=="Mira"
            reopen()
            loader.set_input_files(two)
            pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen")
            # Controlled storage failures in the browser's isolated test directory.
            calls_before_export=len(calls)
            page.evaluate("""async()=>{
              const root=await navigator.storage.getDirectory();
              const out=await root.getDirectoryHandle('failures',{create:true});
              window.showDirectoryPicker=async({mode})=>{
                if(mode==='read')return (await out.values().next()).value;
                return out;
              };
              const open=FileSystemFileHandle.prototype.createWritable;
              let attempt=0;
              FileSystemFileHandle.prototype.createWritable=async function(...args){
                if(this.name==="keep.bin"){
                  attempt++;
                  if(attempt===1)throw new DOMException("full","QuotaExceededError");
                  if(attempt===2){
                    const w=await open.apply(this,args);
                    return {write:()=>w.write(new Uint8Array([0,254,1])),close:()=>w.close(),abort:()=>w.abort()};
                  }
                }
                return open.apply(this,args);
              };
            }""")
            note=mod.locator("[role=status]")
            failed=[]
            for expected in ["Zu wenig Speicherplatz","Datei weicht nach dem Schreiben ab"]:
                page.once("dialog",lambda d:d.accept())
                save.click()
                pw.expect(note).to_contain_text(expected)
                pw.expect(note).to_contain_text("Nicht installieren")
                pw.expect(note).to_contain_text("keep.bin")
                failed.append(note.inner_text().split(" · ")[1])
            add.click()
            pw.expect(note).to_contain_text("Unvollständiger SAID-Export")
            page.once("dialog",lambda d:d.accept())
            save.click()
            pw.expect(note).to_contain_text("5/5")
            completed=note.inner_text().split(" · ")[0]
            assert len(set(failed+[completed]))==3
            assert page.evaluate("""async ([failed,completed])=>{
              const out=await (await navigator.storage.getDirectory()).getDirectoryHandle('failures');
              for(const name of failed){
                const dir=await out.getDirectoryHandle(name);
                const warning=await (await dir.getFileHandle('SAID-INCOMPLETE.txt')).getFile();
                if(!(await warning.text()).includes(name))return false;
              }
              const ready=await out.getDirectoryHandle(completed);
              for await(const entry of ready.values())if(entry.name==='SAID-INCOMPLETE.txt')return false;
              const f=await (await ready.getFileHandle("keep.bin")).getFile();
              return [...new Uint8Array(await f.arrayBuffer())].join(',')==='0,255,1';
            }""",[failed,completed])
            assert len(calls)==calls_before_export
            verify_export_progress(page,pw)
            verify_import_recovery(page,pw)
            verify_json_edits(page,pw,tmp_path)
        finally:
            browser.close()
            server.shutdown()
            worker.join(8)


def verify_export_progress(page,pw):
    page.reload()
    page.locator(".start-types button[value=game]").click()
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      const source=await root.getDirectoryHandle("bulk",{create:true});
      const out=await root.getDirectoryHandle("bulk-output",{create:true});
      const file=await source.getFileHandle("large.bin",{create:true});
      const bytes=new Uint8Array(2*1024*1024+31);
      bytes[0]=42;bytes[1024*1024]=43;bytes[bytes.length-1]=44;
      const writer=await file.createWritable();await writer.write(bytes);await writer.close();
      window.showDirectoryPicker=async({mode})=>mode==="read"?source:out;
      const open=FileSystemFileHandle.prototype.createWritable;
      let pause=true;
      FileSystemFileHandle.prototype.createWritable=async function(...args){
        const w=await open.apply(this,args);
        if(this.name!=="large.bin"||!pause)return w;
        pause=false;let part=0;
        return {async write(data){
          if(++part===2)await new Promise(resolve=>window.releaseWrite=resolve);
          await w.write(data);
        },close:()=>w.close(),abort:()=>w.abort()};
      };
    }""")
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    save=mod.get_by_text("Arbeitskopie separat exportieren",exact=True)
    save.click()
    page.wait_for_function("()=>typeof releaseWrite==='function'")
    bar=mod.get_by_role("progressbar",name="Dateifortschritt")
    pw.expect(bar).to_be_visible()
    assert bar.evaluate("node=>[node.value,node.max]")==[1048576,2097183]
    stop=mod.get_by_text("Export stoppen",exact=True)
    stop_with_keyboard(page,pw,stop)
    page.evaluate("()=>releaseWrite()")
    status=mod.locator("[role=status]")
    pw.expect(status).to_contain_text("Export gestoppt")
    pw.expect(status).to_contain_text("Nicht installieren")
    pw.expect(save).to_be_enabled()
    partial=status.inner_text().split(" · ")[1]
    save.click()
    pw.expect(status).to_contain_text("1/1")
    ready=status.inner_text().split(" · ")[0]
    assert page.evaluate("""async ([partial,ready])=>{
      const root=await navigator.storage.getDirectory();
      const out=await root.getDirectoryHandle("bulk-output");
      const stopped=await out.getDirectoryHandle(partial);
      await stopped.getFileHandle("SAID-INCOMPLETE.txt");
      const final=await out.getDirectoryHandle(ready);
      const bytes=new Uint8Array(await (await (await final.getFileHandle("large.bin")).getFile()).arrayBuffer());
      return bytes.length===2097183&&bytes[0]===42&&bytes[1048576]===43&&bytes[2097182]===44;
    }""",[partial,ready])


def verify_import_recovery(page,pw):
    page.reload()
    page.locator(".start-types button[value=game]").click()
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      const first=await root.getDirectoryHandle("Base",{create:true});
      const next=await root.getDirectoryHandle("Additional",{create:true});
      const sub=await next.getDirectoryHandle("sub",{create:true});
      for(const [dir,name] of [[first,"text.txt"],[next,"text.txt"],[sub,"extra.txt"]]){
        const w=await (await dir.getFileHandle(name,{create:true})).createWritable();
        await w.write(name);await w.close();
      }
      let attempt=0,files=0;
      window.showDirectoryPicker=async()=>{files=0;return attempt++===0?first:next};
      const get=FileSystemFileHandle.prototype.getFile;
      FileSystemFileHandle.prototype.getFile=async function(){
        if(++files===2){
          if(attempt===2)await new Promise(resolve=>window.releaseImport=resolve);
          if(attempt===3)throw new DOMException('gone','NotFoundError');
          if(attempt===4)throw new DOMException('denied','NotAllowedError');
        }
        return get.call(this);
      };
    }""")
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    add.click()
    mod.get_by_text("Text korrigieren",exact=True).click()
    text=mod.locator("textarea")
    text.fill("Mein Entwurf")
    path=mod.get_by_label("Relativer Pfad")
    variant=mod.get_by_label("Variante für diese Datei")
    note=mod.locator("[role=status]")
    for reason in ["Import gestoppt","Nicht mehr vorhanden","Zugriff verweigert"]:
        add.click()
        if reason=="Import gestoppt":
            page.wait_for_function("()=>typeof releaseImport==='function'")
            pw.expect(mod).to_contain_text("Einlesen · Additional")
            stop_with_keyboard(page,pw,mod.get_by_text("Import stoppen",exact=True))
            page.evaluate("()=>releaseImport()")
        pw.expect(note).to_contain_text(reason)
        pw.expect(note).to_contain_text("Arbeitskopie unverändert")
        pw.expect(path.locator("option")).to_have_count(1)
        pw.expect(variant.locator("option")).to_have_count(1)
        pw.expect(text).to_have_value("Mein Entwurf")
        pw.expect(add).to_be_enabled()
    add.click()
    pw.expect(path.locator("option")).to_have_count(2)
    pw.expect(variant.locator("option")).to_have_count(2)
    mod.get_by_text("Text korrigieren",exact=True).click()
    pw.expect(text).to_have_value("Mein Entwurf")
    pw.expect(variant).to_have_value("0")
    mod.get_by_text("Suchen und filtern",exact=True).click()
    mod.get_by_text("Exportauswahl anpassen",exact=True).click()
    query=mod.get_by_label("Pfad suchen")
    query.fill("sub/")
    mod.get_by_text("Nur Treffer exportieren",exact=True).click()
    undo=mod.get_by_text("Letzte Exportauswahl rückgängig",exact=True)
    pw.expect(undo).to_be_focused()
    pw.expect(mod.locator(".mod-selection")).to_contain_text("1 / 2")
    query.fill("text.txt")
    include=mod.get_by_role("checkbox",name="Diesen Pfad exportieren")
    pw.expect(include).not_to_be_checked()
    undo.press("Enter")
    pw.expect(include).to_be_checked()
    pw.expect(mod.locator(".mod-selection")).to_contain_text("2 / 2")
    mod.get_by_text("Treffer ausschließen",exact=True).click()
    pw.expect(include).not_to_be_checked()
    variant.select_option("1")
    pw.expect(include).not_to_be_checked()
    mod.get_by_text("Treffer einschließen",exact=True).click()
    pw.expect(include).to_be_checked()
    variant.select_option("0")
    mod.get_by_text("Text korrigieren",exact=True).click()
    pw.expect(text).to_have_value("Mein Entwurf")


def verify_json_edits(page,pw,tmp_path):
    page.reload()
    page.locator(".start-types button[value=game]").click()
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    page.evaluate(r"""async()=>{
      const root=await navigator.storage.getDirectory();
      const source=await root.getDirectoryHandle("strings",{create:true});
      const out=await root.getDirectoryHandle("strings-result",{create:true});
      for(const [name,text] of [["words.json",'\ufeff{\r\n  "line": "Alt"\r\n}\r\n'],["unmodified.json","// custom syntax"]]){
        const writer=await (await source.getFileHandle(name,{create:true})).createWritable();
        await writer.write(text);await writer.close();
      }
      window.exportCalls=0;
      window.showDirectoryPicker=async({mode})=>{
        if(mode==="read")return source;
        window.exportCalls++;return out;
      };
    }""")
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    path=mod.get_by_label("Relativer Pfad")
    path.select_option("words.json")
    mod.get_by_text("Text korrigieren",exact=True).click()
    box=mod.locator("textarea")
    problem='{\n  "line": }\n'
    box.fill(problem)
    pw.expect(box).to_have_attribute("aria-invalid","true")
    with page.expect_download() as downloaded:
        mod.get_by_text("Projektdatei speichern",exact=True).click()
    project=tmp_path/"invalid-draft.json"
    downloaded.value.save_as(project)
    import json
    change=json.loads(project.read_text("utf8"))["changes"][0]
    assert change["text"]=="\ufeff"+problem.replace("\n","\r\n")
    path.select_option("unmodified.json")
    save=mod.get_by_text("Arbeitskopie separat exportieren",exact=True)
    save.click()
    note=mod.locator("[role=status]")
    pw.expect(note).to_contain_text("Zeile 2")
    pw.expect(path).to_have_value("words.json")
    pw.expect(box).to_be_focused()
    pw.expect(box).to_have_value(problem)
    assert box.evaluate("e=>e.selectionStart")==problem.index("}")
    assert page.evaluate("window.exportCalls")==0
    for broken,offset in [('{"x":["},:",\n {"y": }]}',-3),
                          ('{"x": [1,2,\n,3]}',-4),
                          ('{"x": [1,2',0)]:
        box.fill(broken)
        save.click()
        pw.expect(box).to_be_focused()
        pw.expect(box).to_have_value(broken)
        assert box.evaluate("e=>e.selectionStart")==len(broken)+offset
    assert page.evaluate("window.exportCalls")==0
    box.fill(problem)
    revert=mod.get_by_text("Originaltext wiederherstellen",exact=True)
    page.once("dialog",lambda d:d.dismiss())
    revert.click()
    pw.expect(box).to_have_value(problem)
    page.once("dialog",lambda d:d.accept())
    revert.click()
    pw.expect(box).to_have_value('{\n  "line": "Alt"\n}\n')
    pw.expect(revert).to_be_disabled()
    corrected='{\n  "line": "Grüße"\n}\n'
    box.fill(corrected)
    pw.expect(box).to_have_attribute("aria-invalid","false")
    save.click()
    pw.expect(note).to_contain_text("2/2")
    assert page.evaluate("window.exportCalls")==1
    files=page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      const out=await root.getDirectoryHandle("strings-result");
      const dir=(await out.values().next()).value;
      const bytes=async name=>[...new Uint8Array(await (await (await dir.getFileHandle(name)).getFile()).arrayBuffer())];
      return [await bytes('words.json'),await bytes('unmodified.json')];
    }""")
    assert bytes(files[0])==corrected.replace("\n","\r\n").encode("utf-8-sig")
    assert bytes(files[1])==b"// custom syntax"
    # Export choices are per path, independent of filters or unfinished drafts.
    include=mod.get_by_role("checkbox",name="Diesen Pfad exportieren")
    box.fill(problem)
    include.uncheck()
    path.select_option("unmodified.json")
    pw.expect(include).to_be_checked()
    include.uncheck()
    save.click()
    pw.expect(note).to_contain_text("Mindestens einen Pfad")
    assert page.evaluate("window.exportCalls")==1
    include.check()
    with page.expect_download() as downloaded:
        mod.get_by_text("Projektdatei speichern",exact=True).click()
    choice=tmp_path/"selection.mod.json"
    downloaded.value.save_as(choice)
    data=json.loads(choice.read_text("utf8"))
    assert data["schema"]=="SAID-mod-2" and data["excluded"]==["words.json"]
    page.reload()
    page.locator(".start-types button[value=game]").click()
    mod.locator(":scope > summary").click()
    page.evaluate("""async()=>{
      const root=await navigator.storage.getDirectory();
      window.showDirectoryPicker=({mode})=>root.getDirectoryHandle(mode==="read"?"strings":"strings-result");
    }""")
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    mod.locator(".mod-draft summary").click()
    loader=mod.get_by_label("Projektdatei laden",exact=True)
    data["excluded"].append("unknown.json")
    loader.set_input_files(dict(name="bad.mod.json",mimeType="application/json",buffer=json.dumps(data).encode()))
    pw.expect(note).to_contain_text("passen nicht zusammen")
    pw.expect(mod.locator(".mod-selection")).to_contain_text("2 / 2")
    loader.set_input_files(choice)
    pw.expect(note).to_contain_text("Projekt geladen")
    pw.expect(mod.locator(".mod-selection")).to_contain_text("1 / 2")
    mod.get_by_text("Suchen und filtern",exact=True).click()
    mode=mod.get_by_role("combobox",name="Dateiauswahl",exact=True)
    mode.select_option("excluded")
    pw.expect(path).to_have_value("words.json")
    pw.expect(include).not_to_be_checked()
    save.click()
    pw.expect(note).to_contain_text("1/1")
    assert page.evaluate("""async name=>{
      const root=await navigator.storage.getDirectory();
      const folder=await (await root.getDirectoryHandle("strings-result")).getDirectoryHandle(name);
      const names=[];for await(const key of folder.keys())names.push(key);
      return names;
    }""",note.inner_text().split(" · ")[0])==["unmodified.json"]
    include.press("Space")
    pw.expect(mode).to_be_focused()
    save.click()
    pw.expect(note).to_contain_text("Zeile 2")
    pw.expect(box).to_have_value(problem)


def verify_large_source(page,pw,tmp_path,original):
    import hashlib
    import json
    mod=page.locator(".mod-workspace")
    add=mod.get_by_text("Mod-Ordner hinzufügen",exact=True)
    variant=mod.get_by_label("Variante für diese Datei")
    status=mod.locator("[role=status]")
    def open_inputs(create):
        mod.locator(":scope > summary").click()
        page.evaluate("""async create=>{
          const root=await navigator.storage.getDirectory(),dirs=[];
          const length=64*1024*1024+31;
          for(const name of ["Small","Big"]){
            const dir=await root.getDirectoryHandle(name,{create});dirs.push(dir);
            if(create){
              const handle=await dir.getFileHandle("voices.bin",{create:true});
              const w=await handle.createWritable();
              if(name==="Big")await w.seek(length-1);
              await w.write(new Uint8Array([99]));await w.close();
            }
          }
          window.showDirectoryPicker=async()=>dirs.shift();
          const slice=Blob.prototype.slice,read=Blob.prototype.arrayBuffer;
          window.action="";window.readSizes=[];
          Blob.prototype.arrayBuffer=async function(){
            if(this.size>1048576)throw Error("whole source read");
            if(this.size===1048576||this.size===31)readSizes.push(this.size);
            return read.call(this);
          };
          Blob.prototype.slice=function(start,end,...rest){
            const data=slice.call(this,start,end,...rest);
            if(this.size!==length)return data;
            if(action==="pause"&&start===1048576){
              data.arrayBuffer=async()=>{await new Promise(r=>window.resumeRead=r);return read.call(data)};
            }
            if(action==="alter"&&start===length-31)return new Blob([new Uint8Array(31)]);
            return data;
          };
        }""",create)
        add.click()
        pw.expect(mod).to_contain_text("1 · Small")
        add.click()
        pw.expect(variant.locator("option")).to_have_count(2)
    open_inputs(True)
    variant.select_option("1")
    page.evaluate("()=>window.action='pause'")
    save=mod.get_by_text("Projektdatei speichern",exact=True)
    save.click()
    page.wait_for_function("()=>typeof resumeRead==='function'")
    stop_with_keyboard(page,pw,mod.get_by_text("Quellprüfung stoppen",exact=True))
    page.evaluate("()=>resumeRead()")
    pw.expect(status).to_contain_text("Quellprüfung gestoppt")
    pw.expect(variant).to_have_value("1")
    page.evaluate("()=>{window.action='';window.readSizes=[]}")
    with page.expect_download(timeout=90000) as downloaded:
        save.click()
    project=tmp_path/"big-source.mod.json"
    downloaded.value.save_as(project)
    assert project.stat().st_size<4096
    assert page.evaluate("window.readSizes")==[1048576]*64+[31]
    blocks=[hashlib.sha256(bytes(1048576)).hexdigest()]*64
    blocks.append(hashlib.sha256(bytes(30)+b"c").hexdigest())
    serialized=json.dumps([64*1048576+31,blocks],separators=(",",":")).encode()
    assert json.loads(project.read_text("utf8"))["changes"][0]["hash"]=="sha256-blocks-1m-v1:"+hashlib.sha256(serialized).hexdigest()
    page.reload()
    page.locator(".start-types button[value=game]").click()
    open_inputs(False)
    mod.locator(".mod-draft summary").click()
    loader=mod.get_by_label("Projektdatei laden",exact=True)
    page.evaluate("()=>window.action='alter'")
    loader.set_input_files(project)
    pw.expect(status).to_contain_text("passen nicht zusammen",timeout=90000)
    pw.expect(variant).to_have_value("0")
    page.evaluate("()=>window.action=''")
    loader.set_input_files(project)
    pw.expect(status).to_contain_text("Projekt geladen",timeout=90000)
    pw.expect(variant).to_have_value("1")


def verify_large_project(page,pw,tmp_path,original):
    import hashlib
    import json
    mod=page.locator(".mod-workspace")
    mod.locator(":scope > summary").click()
    rows=page.evaluate("""async wav=>{
      const root=await navigator.storage.getDirectory();
      const dir=await root.getDirectoryHandle("Large",{create:true}),rows=[];
      const bytes=Uint8Array.from(atob(wav),c=>c.charCodeAt(0));
      for(let i=0;i<12;i++){
        const path=String(i).padStart(2,"0")+".wav";
        const handle=await dir.getFileHandle(path,{create:true});
        const writer=await handle.createWritable();await writer.write(bytes);await writer.close();
        const file=await handle.getFile();rows.push([path,[[0,file.size,file.lastModified]]]);
      }
      window.showDirectoryPicker=async()=>dir;
      return rows;
    }""",base64.b64encode(original).decode())
    mod.get_by_text("Mod-Ordner hinzufügen",exact=True).click()
    pw.expect(mod).to_contain_text("12 Dateien")
    state=dict(schema="SAID-mod-1",inventory=json.dumps([["Large"],rows],separators=(",",":")),
               changes=[],focus="00.wav",queue=[],voice=None)
    def make_wav(index):
        data=io.BytesIO()
        with wave.open(data,"wb") as stream:
            stream.setparams((2,2,48000,0,"NONE","NONE"))
            stream.writeframes(bytes([index+1,0,1,0])*1440000)
        return data.getvalue()
    assets=[]
    for i,(path,_) in enumerate(rows):
        raw=make_wav(i)
        assets.append(len(raw))
        take=dict(name="Test",source="Test",target=path,late=True,raw=i,sha256=hashlib.sha256(raw).hexdigest())
        state["changes"].append(dict(path=path,index=0,current=True,hash=hashlib.sha256(original).hexdigest(),
                                     source="Test",target=path,take=take))
    data=dict(format="SAID-mod-archive-1",state=state,assets=assets)
    header=json.dumps(data,ensure_ascii=False,separators=(",",":")).encode()
    package=tmp_path/"large.saidmod"
    with package.open("wb") as f:
        f.write(len(header).to_bytes(4,"little")+hashlib.sha256(header).hexdigest().encode()+header)
        for i in range(len(rows)):
            f.write(make_wav(i))
    assert package.stat().st_size>64*1024*1024
    mod.locator(".mod-draft summary").click()
    mod.get_by_label("Projektdatei laden",exact=True).set_input_files(package)
    pw.expect(mod.locator("[role=status]")).to_contain_text("Projekt geladen",timeout=90000)
    pw.expect(mod).to_contain_text("12 neue Aufnahmen")
    with page.expect_download(timeout=90000) as downloaded:
        mod.get_by_text("Projektdatei speichern",exact=True).click()
    assert downloaded.value.suggested_filename.endswith(".saidmod")
    saved=tmp_path/"roundtrip.saidmod"
    downloaded.value.save_as(saved)
    with saved.open("rb") as f:
        length=int.from_bytes(f.read(4),"little")
        digest=f.read(64)
        result=f.read(length)
        assert hashlib.sha256(result).hexdigest().encode()==digest
        assert json.loads(result)==data
        for i,length in enumerate(assets):
            assert f.read(length)==make_wav(i)
        assert not f.read(1)

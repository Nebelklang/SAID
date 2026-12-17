"""Compare two local, extracted game editions and prepare a separate voice overlay."""
from collections import defaultdict
import hashlib
from pathlib import Path, PurePosixPath
import secrets
import shutil
import tempfile

from ..core.jobs import write_receipt
from ..game import evidence, languages, port_audio
from .disc_session import choose, read_disc_entry, voice_inventory, voice_wav, _disc_entry_path
from .workspaces import local_path


_LOCALE_TOKENS = defaultdict(set)
for code, names in languages.NAMES.items():
    for name in (code, *names):
        if len(name)>1:
            _LOCALE_TOKENS[name.casefold()].add(code)


def _speech_parts(name):
    parts=PurePosixPath(name).parts
    marks=[i for i, part in enumerate(parts[:-1])
           if set(evidence._tokens(part)) & evidence.SPEECH]
    return parts[marks[-1]+1:] if marks else ()


def _locale(name):
    tail=_speech_parts(name)
    if len(tail)>1:
        codes=_LOCALE_TOKENS.get(tail[0].casefold(), ())
        if len(codes)==1:
            return next(iter(codes))
    return ""


def _voice_key(name):
    """Match within a speech directory, retaining speaker and scene segments."""
    tail = _speech_parts(name)
    if _locale(name):
        tail=tail[1:]
    # A bare filename is not adequate evidence across layouts.
    return "/".join(part.casefold() for part in tail) if len(tail)>1 else None


class EditionRestore:
    def __init__(self, destination, donor):
        if not donor.folder or donor.path == destination.path:
            raise ValueError("edition_unavailable")
        self.destination, self.donor = destination, donor
        self.targets,self.target_texts,self.target_audio,self.target_archives_unread=voice_inventory(destination)
        self.donors,self.donor_texts,self.donor_audio,self.donor_archives_unread=voice_inventory(donor)
        # A remaster can ship an older edition in a nested retro-mode folder.
        # Avoid offering those donor files as destination slots.
        for key in list(self.targets):
            if (destination.path / self.target_audio[key][0]).is_relative_to(donor.path):
                del self.targets[key]
        self.all_targets = list(self.targets)
        self.all_donors = list(self.donors)
        self.target_languages=sorted({_locale(self.target_audio[i][0]) for i in self.all_targets})
        self.donor_languages=sorted({_locale(self.donor_audio[i][0]) for i in self.all_donors})
        self.target_language=self.target_languages[0] if len(self.target_languages)==1 else None
        self.donor_language=self.donor_languages[0] if len(self.donor_languages)==1 else None
        self.target_animation_languages=sorted({lang for row in self.targets.values() for lang in row.get("animation_languages",())})
        self.donor_animation_languages=sorted({lang for row in self.donors.values() for lang in row.get("animation_languages",())})
        self.target_animation_language=self.target_animation_languages[0] if len(self.target_animation_languages)==1 else None
        self.donor_animation_language=self.donor_animation_languages[0] if len(self.donor_animation_languages)==1 else None
        self.last_output=None
        self.last_archive_changes={}
        self.select(self.target_language,self.donor_language)

    def select(self,target_language,donor_language):
        for chosen, options in ((target_language,self.target_languages),(donor_language,self.donor_languages)):
            if chosen is not None and (not isinstance(chosen,str) or chosen not in options):
                raise ValueError("edition_mapping")
        self.target_language,self.donor_language=target_language,donor_language
        self.ids=[i for i in self.all_targets if _locale(self.target_audio[i][0])==target_language]
        self.active_donors=[i for i in self.all_donors if _locale(self.donor_audio[i][0])==donor_language]
        self.active_targets=set(self.ids)
        self.active_donor_ids=set(self.active_donors)
        self.matches={}
        self.manual={}
        self.last_archive_changes={}
        self.token=secrets.token_hex(16)
        self._match()

    def _match(self):
        for key_function, basis in ((str.casefold, "path"), (_voice_key, "voice_path")):
            donor_index, target_index = defaultdict(list), defaultdict(list)
            for i in self.active_donors:
                key = key_function(self.donor_audio[i][0])
                if key:
                    donor_index[key].append(i)
            for i in self.ids:
                key = key_function(self.target_audio[i][0])
                if key:
                    target_index[key].append(i)
            for key, ids in target_index.items():
                matches = donor_index.get(key, [])
                if len(ids)==len(matches)==1:
                    self.matches.setdefault(ids[0], (matches[0], basis))
                elif matches:
                    for i in ids:
                        self.matches.setdefault(i, (None, "ambiguous"))

        target_ids,donor_ids=defaultdict(list),defaultdict(list)
        for i in self.ids:
            if "resource_id" in self.targets[i]:
                target_ids[self.targets[i]["resource_id"]].append(i)
        for i in self.active_donors:
            if "resource_id" in self.donors[i]:
                donor_ids[self.donors[i]["resource_id"]].append(i)
        for resource,ids in target_ids.items():
            older=donor_ids.get(resource,[])
            if len(ids)==len(older)==1:
                a,b=self.targets[ids[0]],self.donors[older[0]]
                common=set(a.get("references",{}))&set(b.get("references",{}))
                if common and all(a["references"][lang]==b["references"][lang] for lang in common):
                    self.matches.setdefault(ids[0],(older[0],"resource_id"))
        for target,(donor,basis) in list(self.matches.items()):
            if donor is None:
                continue
            left_refs=self.targets[target].get("references",{})
            right_refs=self.donors[donor].get("references",{})
            if (self.targets[target].get("reference_conflicts") or self.donors[donor].get("reference_conflicts")
                    or any(left_refs[lang]!=right_refs[lang] for lang in left_refs.keys()&right_refs.keys())):
                self.matches[target]=(None,"changed_text")
                continue
            left=self.target_audio[target][0].rsplit(".",1)[0].casefold()
            right=self.donor_audio[donor][0].rsplit(".",1)[0].casefold()
            # Compare available same-language references, never English by default.
            for suffix in [".txt", *("."+code+".txt" for code in languages.NAMES)]:
                if left+suffix not in self.target_texts or right+suffix not in self.donor_texts:
                    continue
                a=read_disc_entry(self.destination,self.target_texts[left+suffix],4096)
                b=read_disc_entry(self.donor,self.donor_texts[right+suffix],4096)
                try:
                    changed=a.decode("utf-8-sig").strip()!=b.decode("utf-8-sig").strip()
                except UnicodeError:
                    changed=True
                if changed:
                    self.matches[target]=(None,"changed_text")
                    break

    def _choice(self, target):
        return self.manual.get(target, self.matches.get(target, (None,"missing")))

    def describe(self, offset=0):
        if type(offset) is not int or not 0 <= offset <= len(self.ids):
            raise ValueError("edition_mapping")
        rows = []
        matched = sum(self._choice(i)[0] is not None for i in self.ids)
        for i in self.ids[offset:offset+50]:
            donor, basis = self._choice(i)
            row = {"id":i, "target":self.target_audio[i][0], "basis":basis,
                   "donor":self.donor_audio[donor][0] if donor is not None else "",
                   "donor_id":donor,
                   "target_reference":self.targets[i].get("references",{}),
                   "donor_reference":self.donors[donor].get("references",{}) if donor is not None else {}}
            rows.append(row)
        return dict(token=self.token,total=len(self.ids),donors=len(self.active_donors),
                    archives_unread=self.target_archives_unread+self.donor_archives_unread,
                    matched=matched,rows=rows,offset=offset,
                    target_languages=self.target_languages,donor_languages=self.donor_languages,
                    target_language=self.target_language,donor_language=self.donor_language,
                    target_animation_languages=self.target_animation_languages,donor_animation_languages=self.donor_animation_languages,
                    target_animation_language=self.target_animation_language,donor_animation_language=self.donor_animation_language)

    def find(self, query):
        if not isinstance(query,str) or len(query)>120:
            raise ValueError("edition_mapping")
        terms = query.casefold().split()
        rows = []
        for i in self.active_donors:
            name=self.donor_audio[i][0]
            if all(word in name.casefold() for word in terms):
                rows.append(dict(id=i,name=name))
                if len(rows)>=50:
                    break
        return {"rows":rows}

    def listen(self, target):
        import base64
        if type(target) is not int or target not in self.active_targets:
            raise ValueError("edition_mapping")
        selected,_=self._choice(target)
        if selected is None:
            raise ValueError("edition_mapping")
        entry=self.donor_audio[selected]
        raw=read_disc_entry(self.donor,entry,4000000)
        wav=voice_wav(raw,entry[0])
        result={"wav":base64.b64encode(wav).decode("ascii")}
        if Path(entry[0]).suffix.casefold()==".vox":
            from ..game.telltale_lipsync import voice_curve
            try:
                result["lip_curve"]=voice_curve(wav)
            except ValueError:
                pass
        return result

    def assign(self, target, donor):
        if (type(target) is not int or target not in self.active_targets or
                type(donor) is not int or donor not in self.active_donor_ids):
            raise ValueError("edition_mapping")
        self.manual[target] = (donor,"manual")
        self.last_archive_changes={}
        self.token = secrets.token_hex(16)

    def select_animations(self,target_language,donor_language):
        for chosen, options in ((target_language,self.target_animation_languages),
                                (donor_language,self.donor_animation_languages)):
            if chosen is not None and (not isinstance(chosen,str) or chosen not in options):
                raise ValueError("edition_mapping")
        self.target_animation_language,self.donor_animation_language=target_language,donor_language
        self.last_archive_changes={}
        self.token=secrets.token_hex(16)

    def _animation_candidate(self,stage,target,donor,row):
        resource=self.targets[target].get("resource_id")
        if resource is None or resource!=self.donors[donor].get("resource_id"):
            return
        from ..game.telltale_lipsync import inspect_animation
        entries=getattr(self.donor,"_voice_animations",{}).get(resource,{})
        source=entries.get(self.donor_animation_language)
        entries=getattr(self.destination,"_voice_animations",{}).get(resource,{})
        destination=entries.get(self.target_animation_language)
        if not source or not destination:
            return
        voice_id=f"{resource:08d}"
        try:
            original=read_disc_entry(self.donor,source,16<<20)
            template=read_disc_entry(self.destination,destination,16<<20)
            a=inspect_animation(original,voice_id=voice_id)
            b=inspect_animation(template,voice_id=voice_id)
        except (ValueError,RuntimeError,ImportError):
            return
        if (not a["retime_supported"] or not b["retime_supported"]
                or (a["format"],a["version"],a["layout_sha256"])!=(b["format"],b["version"],b["layout_sha256"])):
            return
        # Padding the audio with silence does not change the original performance.
        # Its animation follows that performance; the target chore is unverified.
        name="Review/Animations/"+destination[0]
        path=local_path(stage,name)
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open("xb") as stream:
            stream.write(original)
        row.update(native_animation=name,native_animation_sha256=hashlib.sha256(original).hexdigest(),
                   native_animation_source=source[0],native_animation_target=destination[0],
                   native_animation_target_sha256=hashlib.sha256(template).hexdigest(),
                   native_animation_status="archive_and_scene_review_required")
        return destination

    @staticmethod
    def _archive_change(changes,entry,name,digest):
        archive,member=entry[3]
        slots=changes.setdefault(archive,{})
        if member["name"] in slots and slots[member["name"]][1]!=digest:
            raise ValueError("edition_mapping")
        slots[member["name"]]=(name,digest)

    def build_archives(self):
        from ..game import telltale_audio
        from ..review.files import read_stable_bytes
        if not self.last_output or not self.last_archive_changes:
            raise ValueError("edition_mapping")
        root=local_path(self.last_output,"Archives")
        if root.exists():
            raise ValueError("edition_changed")
        self.destination.verify()
        needed=sum(archive[2] for archive in self.last_archive_changes)
        if shutil.disk_usage(self.last_output).free < needed:
            raise ValueError("insufficient_space")
        receipts=[]
        with tempfile.TemporaryDirectory(dir=self.last_output,prefix=".archive-") as work:
            stage=Path(work)/"Archives"
            stage.mkdir()
            for archive,changes in self.last_archive_changes.items():
                replacements={}
                total=0
                for member,(name,digest) in changes.items():
                    data=read_stable_bytes(local_path(self.last_output,name),limit=16<<20)
                    total+=len(data)
                    if total>64<<20 or hashlib.sha256(data).hexdigest()!=digest:
                        raise ValueError("edition_changed")
                    replacements[member]=data
                target=local_path(stage,archive[0])
                target.parent.mkdir(parents=True,exist_ok=True)
                source=_disc_entry_path(self.destination,archive)
                result=telltale_audio.replace_members(source,replacements,target)
                _disc_entry_path(self.destination,archive)
                receipts.append(dict(archive=archive[0],file="Archives/"+archive[0],**result))
            self.destination.verify()
            write_receipt(stage/"archives.json",{"schema":"said.edition-archives.v1","archives":receipts,"review_required":True})
            stage.rename(root)
        return {"archives":len(receipts),"members":sum(row["replaced"] for row in receipts),
                "bytes":sum(row["bytes"] for row in receipts)}

    def export(self, output, targets):
        if targets=="all":
            targets=[i for i in self.ids if self._choice(i)[0] is not None]
        if (not isinstance(targets,list) or not targets or
                any(type(i) is not int or i not in self.active_targets or self._choice(i)[0] is None for i in targets)
                or len(set(targets))!=len(targets)):
            raise ValueError("edition_mapping")
        self.destination.verify()
        self.donor.verify()
        root=Path(local_path(output.parent,output.name))
        if root.is_relative_to(self.destination.path) or root.is_relative_to(self.donor.path):
            raise ValueError("edition_unavailable")
        root.mkdir(parents=True,exist_ok=True)
        needed=sum(self.target_audio[i][2]+self.donor_audio[self._choice(i)[0]][2] for i in targets)
        if shutil.disk_usage(root).free < needed:
            raise ValueError("insufficient_space")
        folder="edition-"+secrets.token_hex(10)
        receipt=[]
        archive_changes={}
        # Prepare an isolated snapshot. Never overwrite the source or destination.
        with tempfile.TemporaryDirectory(dir=root,prefix=".edition-") as work:
            stage=Path(work)/folder
            stage.mkdir()
            for i in targets:
                selected,basis=self._choice(i)
                target_name=self.target_audio[i][0]
                donor_name=self.donor_audio[selected][0]
                target=read_disc_entry(self.destination,self.target_audio[i],4000000)
                donor=read_disc_entry(self.donor,self.donor_audio[selected],4000000)
                native_source=Path(donor_name).suffix.casefold()==".vox"
                native_target=Path(target_name).suffix.casefold()==".vox"
                archive_target=len(self.target_audio[i])==4
                row=dict(target=target_name,donor=donor_name,basis=basis,
                         source_sha256=hashlib.sha256(donor).hexdigest(),
                         target_sha256=hashlib.sha256(target).hexdigest())
                try:
                    donor_wav=voice_wav(donor,donor_name)
                except (ValueError,RuntimeError,ImportError):
                    row.update(status="review",reason="decoder")
                    receipt.append(row)
                    continue
                source_info=port_audio.describe(donor_wav)
                if source_info.get("issue") or source_info["format"] not in ("wav","float32"):
                    row.update(status="review",reason="unsupported")
                    receipt.append(row)
                    continue
                try:
                    target_wav=voice_wav(target,target_name)
                    target_info=port_audio.describe(target_wav)
                    result,report=port_audio.convert(donor_wav,source_info,target_wav,target_info,False)
                    if native_target:
                        from ..game import telltale_audio
                        source_native=telltale_audio.probe(donor) if native_source else None
                        target_native=telltale_audio.probe(target)
                        fields=("format","codec","channels","rate","frames","profile")
                        if (source_native and target_native and
                                all(source_native[key]==target_native[key] for key in fields)):
                            # Reuse the original compressed recording when both
                            # native slots have the same proven codec and grid.
                            result=donor
                            row["native_encoding"]="copied"
                        else:
                            result=telltale_audio.encode(target,result)
                            row["native_encoding"]="reencoded"
                except (ValueError,RuntimeError,ImportError) as exc:
                    problem=str(exc)
                    if problem=="unchanged":
                        row.update(status="identical")
                        receipt.append(row)
                        continue
                    section="Review"
                    result=donor_wav
                    row.update(status="review",reason=problem if problem in
                               ("duration","stereo","rates","converter","phase","silent","input_only","wav","encode","verify","archive_write_required")
                               else "unsupported")
                else:
                    section="Review/ArchiveMembers" if archive_target else "Overlay"
                    row.update(status="review" if archive_target else "prepared",**report)
                    if archive_target:
                        row["reason"]="archive_write_required"
                name=section+"/"+target_name
                if section=="Review" and native_target:
                    name+=".wav"
                path=local_path(stage,name)
                path.parent.mkdir(parents=True,exist_ok=True)
                if shutil.disk_usage(stage).free < len(result):
                    raise ValueError("insufficient_space")
                with path.open("xb") as stream:
                    stream.write(result)
                row.update(file=name,sha256=hashlib.sha256(result).hexdigest())
                if section=="Review/ArchiveMembers":
                    self._archive_change(archive_changes,self.target_audio[i],name,row["sha256"])
                if native_source or native_target:
                    from ..game.telltale_lipsync import voice_curve
                    final_wav=voice_wav(result,target_name) if section!="Review" and native_target else result
                    try:
                        curve=voice_curve(final_wav)
                    except ValueError:
                        row["lip_sync"]="curve_unavailable"
                    else:
                        curve_name="Lip-sync/"+target_name+".json"
                        curve_path=local_path(stage,curve_name)
                        curve_path.parent.mkdir(parents=True,exist_ok=True)
                        write_receipt(curve_path,curve)
                        row.update(lip_sync="native_review_required",lip_curve=curve_name,
                                   lip_curve_sha256=hashlib.sha256(curve_path.read_bytes()).hexdigest())
                if native_source and native_target and section!="Review":
                    entry=self._animation_candidate(stage,i,selected,row)
                    if entry:
                        self._archive_change(archive_changes,entry,row["native_animation"],row["native_animation_sha256"])
                receipt.append(row)
            self.destination.verify()
            self.donor.verify()
            pending=[{"target":self.target_audio[i][0],"reason":self._choice(i)[1]}
                     for i in self.ids if self._choice(i)[0] is None]
            write_receipt(stage/"edition.json",{"schema":"said.edition-overlay.v1","rows":receipt,
                                               "target_language":self.target_language,
                                               "donor_language":self.donor_language,
                                               "target_animation_language":self.target_animation_language,
                                               "donor_animation_language":self.donor_animation_language,"pending":pending})
            stage.rename(root/folder)
        self.last_output=root/folder
        self.last_archive_changes=archive_changes
        counts={status:sum(row["status"]==status for row in receipt)
                for status in ("prepared","review","identical")}
        return dict(folder=folder,pending=len(pending),
                    lip_curves=sum("lip_curve" in row for row in receipt),
                    native_animations=sum("native_animation" in row for row in receipt),
                    archive_candidates=len(archive_changes),
                    archive_bytes=sum(archive[2] for archive in archive_changes),**counts)


def handle_edition(session, disc, data):
    action=data["edition"]
    if action=="pick" and set(data)=={"revision","edition"}:
        path=choose("folder")
        if not path:
            return {"cancelled":True}
        session.edition=EditionRestore(disc,session.open(Path(path)))
        return session.edition.describe()
    edition=session.edition
    if edition is None or edition.destination is not disc or data.get("token")!=edition.token:
        raise ValueError("edition_changed")
    fields=set(data)-{"revision","edition","token"}
    if action=="languages" and fields=={"target_language","donor_language"}:
        edition.select(data["target_language"],data["donor_language"])
        return edition.describe()
    if action=="animations" and fields=={"target_language","donor_language","offset"}:
        if type(data["offset"]) is not int or not 0<=data["offset"]<=len(edition.ids):
            raise ValueError("edition_mapping")
        edition.select_animations(data["target_language"],data["donor_language"])
        return edition.describe(data["offset"])
    if action=="rows" and fields=={"offset"}:
        return edition.describe(data["offset"])
    if action=="find" and fields=={"query"}:
        return edition.find(data["query"])
    if action=="listen" and fields=={"target"}:
        return edition.listen(data["target"])
    if action=="match" and fields=={"target","donor","offset"}:
        if type(data["offset"]) is not int or not 0<=data["offset"]<=len(edition.ids):
            raise ValueError("edition_mapping")
        edition.assign(data["target"],data["donor"])
        return edition.describe(data["offset"])
    if action=="export" and fields=={"targets","confirmed"} and data["confirmed"] is True:
        return edition.export(session.output/"Edition-restorations",data["targets"])
    if action=="build_archives" and fields=={"confirmed"} and data["confirmed"] is True:
        return edition.build_archives()
    if action=="open" and not fields and edition.last_output is not None:
        import os
        path=local_path(edition.last_output.parent,edition.last_output.name)
        if os.name!="nt" or not path.is_dir():
            raise ValueError("edition_unavailable")
        os.startfile(path)
        return {"opened":True}
    raise ValueError("edition_mapping")

import {button, el, field, formatBytes, languageName, downloadBlob} from "./dom.js";

import {speechDevice} from "./dom.js";
export async function voiceReference(file,transcript,scene,anchor){
    const invalid=()=>new Error("invalid_reference");
    if(!file||!transcript||file.size>4000000)throw invalid();
    const ctx=new OfflineAudioContext(1,1,16000);
    const audio=await ctx.decodeAudioData(await file.arrayBuffer()).catch(()=>{throw invalid();});
    if(audio.duration<1||audio.duration>(scene?15:5))throw invalid();
    const samples=new Float32Array(audio.length);
    for(let i=0;i<audio.numberOfChannels;i++){
      const channel=audio.getChannelData(i);
      for(let j=0;j<samples.length;j++)samples[j]+=channel[j]/audio.numberOfChannels;
    }
    const pcm=new DataView(new ArrayBuffer(samples.length*2));
    samples.forEach((v,i)=>pcm.setInt16(i*2,Math.round(Math.max(-1,Math.min(1,v))*32767),true));
    let bytes="";
    for(const n of new Uint8Array(pcm.buffer))bytes+=String.fromCharCode(n);
    return {reference:{pcm:btoa(bytes),words:transcript,scene,...(anchor?{anchor}:{})}};
}

function mouthPreview(audio,l){
  const meter=el("progress",{max:1,value:0,className:"mouth-meter"});
  const panel=el("label",{className:"stack",hidden:true},l("Mundöffnung · Vorschau (Animation noch prüfen)","Mouth opening · preview (animation needs review)"),meter);
  let curve=null,cursor=0;
  function refresh(){
    if(!curve)return;
    const frame=Math.floor(audio.currentTime*curve.sample_rate);
    if(cursor>=curve.windows.length||frame<curve.windows[cursor].start)cursor=0;
    while(cursor+1<curve.windows.length&&frame>=curve.windows[cursor].end)cursor++;
    const window=curve.windows[cursor];
    meter.value=window&&frame<window.end?window.open:0;
  }
  let frame=0;
  function tick(){
    refresh();
    if(audio.isConnected&&!audio.paused&&curve)frame=requestAnimationFrame(tick);
  }
  audio.addEventListener("play",()=>{cancelAnimationFrame(frame);tick();});
  audio.addEventListener("pause",()=>cancelAnimationFrame(frame));
  audio.addEventListener("timeupdate",refresh);
  audio.addEventListener("ended",()=>{cancelAnimationFrame(frame);meter.value=0;});
  return {panel,show(value){curve=value?.windows?.length?value:null;cursor=0;meter.value=0;panel.hidden=!curve;
    cancelAnimationFrame(frame);if(curve&&!audio.paused)tick();}};
}

function editionRestore(request,revision,l){
  let token=null,offset=0,rows=[],busy=false;
  const status=el("small",{role:"status"});
  const list=el("select",{"aria-label":l("Dialog in der Zielfassung","Dialogue in destination")});
  const targetLanguage=el("select",{"aria-label":l("Sprachordner der Zielfassung","Destination language folder")});
  const donorLanguage=el("select",{"aria-label":l("Sprache der alten Aufnahmen","Language of older recordings")});
  const languageRow=el("div",{className:"row",hidden:true},targetLanguage,donorLanguage);
  const targetAnimation=el("select",{"aria-label":l("Animationssprache der Zielfassung","Destination animation language")});
  const donorAnimation=el("select",{"aria-label":l("Sprache der Originalanimation","Original animation language")});
  const animationRow=el("div",{className:"stack",hidden:true},el("small",{},l("Originalanimation zuordnen (optional)","Match original animation (optional)")),
    el("div",{className:"row"},field(l("Zielfassung","Destination"),targetAnimation),field(l("Alte Fassung","Earlier edition"),donorAnimation)));
  const referenceStatus=el("small",{className:"muted",hidden:true});
  const languagePick=l("Sprache wählen","Choose language");
  const languageLabel=code=>code?languageName(code):l("Nicht angegeben","Unspecified");
  function languageOptions(select,options,chosen){
    select.hidden=options.length<2;
    select.replaceChildren(el("option",{value:"null",disabled:true},languagePick),
      ...options.map(code=>el("option",{value:JSON.stringify(code)},languageLabel(code))));
    select.value=JSON.stringify(chosen);
  }
  function animationOptions(select,options,chosen){
    select.replaceChildren(el("option",{value:"null"},l("Offen","Pending")),
      ...options.map(code=>el("option",{value:JSON.stringify(code)},languageLabel(code))));
    select.value=JSON.stringify(chosen);
    select.disabled=!options.length;
  }
  const match=el("p",{className:"muted"});
  const audio=el("audio",{controls:true,preload:"none",hidden:true});
  const mouth=mouthPreview(audio,l);
  const search=el("input",{type:"search",maxLength:120,placeholder:l("Alte Aufnahme suchen","Find older recording")});
  const alternatives=el("select",{"aria-label":l("Vorhandene Aufnahme","Existing recording")});
  const panel=el("details",{className:"edition-restore"});
  const body=el("fieldset",{className:"stack",hidden:true});
  const api=(edition,extra={})=>request("/api/disc",{revision,edition,...(edition==="pick"?{}:{token}),...extra});
  function selected(){return rows.find(r=>String(r.id)===list.value);}
  function choose(){
    if(audio.src){audio.pause();URL.revokeObjectURL(audio.src);audio.removeAttribute("src");}
    audio.hidden=true;
    mouth.show(null);
    const row=selected();
    const reasons={missing:l("Keine Zuordnung gefunden","No match found"),
      ambiguous:l("Mehrere mögliche Aufnahmen","Multiple possible recordings"),
      changed_text:l("Originaltext hat sich geändert","Reference wording changed"),
      manual:l("Manuell zugeordnet","Manually assigned"),
      path:l("Gleicher Dateipfad","Same file path"),voice_path:l("Gleicher Sprachpfad","Same speech path"),
      resource_id:l("Gleiche Dialog-ID und Textreferenz","Same dialogue ID and text reference")};
    match.textContent=row?[reasons[row.basis],row.donor].filter(Boolean).join(" · "):l("Keine Sprach-WAVs gefunden","No speech WAVs found");
    const targetRef=row?.target_reference?.[JSON.parse(targetAnimation.value||"null")];
    const donorRef=row?.donor_reference?.[JSON.parse(donorAnimation.value||"null")];
    referenceStatus.textContent=[targetRef,donorRef].filter(Boolean).join(" / ");
    referenceStatus.hidden=!referenceStatus.textContent;
    listen.disabled=!row?.donor;
    listenTarget.disabled=!row;
    single.disabled=!row?.donor;
    assign.disabled=!row||!alternatives.options.length;
  }
  function show(data){
    token=data.token;offset=data.offset;rows=data.rows;
    body.hidden=false;
    languageOptions(targetLanguage,data.target_languages,data.target_language);
    languageOptions(donorLanguage,data.donor_languages,data.donor_language);
    languageRow.hidden=targetLanguage.hidden&&donorLanguage.hidden;
    animationOptions(targetAnimation,data.target_animation_languages,data.target_animation_language);
    animationOptions(donorAnimation,data.donor_animation_languages,data.donor_animation_language);
    animationRow.hidden=!data.target_animation_languages.length&&!data.donor_animation_languages.length;
    list.replaceChildren(...rows.map(r=>el("option",{value:String(r.id)},r.target)));
    prev.disabled=!offset;next.disabled=offset+rows.length>=data.total;
    all.disabled=!data.matched;
    status.textContent=(data.target_language===null&&data.target_languages.length||data.donor_language===null&&data.donor_languages.length)
      ?l("Wähle die Sprachordner für den Vergleich.","Choose the language folders to compare.")
      :data.matched+" / "+data.total+l(" Zuordnungen · "," matches · ")+data.donors+l(" alte Aufnahmen"," older recordings");
    if(data.archives_unread)status.textContent+=l(" · Archive noch nicht lesbar: "," · Unreadable archives: ")+data.archives_unread;
    choose();
  }
  async function run(task){
    if(busy)return;
    busy=true;picker.disabled=body.disabled=true;
    try{await task();}
    catch(error){
      status.textContent=l("Zuordnung konnte nicht vorbereitet werden. Prüfe die Ordner, Dateien und den freien Speicher.","Could not prepare mapping. Check the folders, files and free space.");
    }finally{busy=false;picker.disabled=body.disabled=false;}
  }
  const picker=button(l("Ältere Spielfassung auswählen","Choose earlier edition"),()=>run(async()=>{
    const result=await api("pick");
    if(!result.cancelled){alternatives.replaceChildren();search.value="";open.hidden=buildArchives.hidden=true;show(result);}
  }));
  const prev=button("‹",()=>run(async()=>show(await api("rows",{offset:offset-50}))),{title:l("Zurück","Previous")});
  const next=button("›",()=>run(async()=>show(await api("rows",{offset:offset+50}))),{title:l("Weiter","Next")});
  async function play(data){
    if(audio.src)URL.revokeObjectURL(audio.src);
    audio.src=URL.createObjectURL(new Blob([Uint8Array.from(atob(data.wav),c=>c.charCodeAt(0))],{type:"audio/wav"}));
    audio.hidden=false;
    mouth.show(data.lip_curve);
    await audio.play().catch(()=>{});
  }
  const listenTarget=button(l("Zielfassung hören","Play destination"),()=>run(async()=>{
    await play(await request("/api/disc",{revision,voice:selected().id}));
  }));
  const listen=button(l("Alte Stimme hören","Play older recording"),()=>run(async()=>{
    const data=await api("listen",{target:selected().id});
    await play(data);
  }));
  const find=button(l("Suchen","Search"),()=>run(async()=>{
    const data=await api("find",{query:search.value});
    alternatives.replaceChildren(...data.rows.map(r=>el("option",{value:String(r.id)},r.name)));
    assign.disabled=!selected()||!data.rows.length;
  }));
  const assign=button(l("Aufnahme zuordnen","Assign recording"),()=>run(async()=>{
    const id=selected().id;
    const data=await api("match",{target:id,donor:Number(alternatives.value),offset});
    show(data);list.value=String(id);choose();buildArchives.hidden=true;
  }));
  const exportFiles=targets=>run(async()=>{
    if(!confirm(l("Stimmenzuordnungen geprüft? SAID speichert neue Dateien in einem separaten Ordner. Längere oder ungeeignete Takes werden zur Prüfung abgelegt.","Reviewed the matches? SAID saves new files in a separate folder. Longer or incompatible takes go to review.")))return;
    status.textContent=l("Bereite Aufnahmen vor …","Preparing recordings …");
    const result=await api("export",{targets,confirmed:true});
    status.textContent=result.prepared+l(" vorbereitet · "," prepared · ")+result.review+l(" prüfen · "," review · ")+result.identical+l(" bereits identisch · "," already identical · ")+result.pending+l(" offen"," pending");
    if(result.lip_curves)status.textContent+=l(" · Mundbewegung zur Prüfung: "," · Mouth curves to review: ")+result.lip_curves;
    if(result.native_animations)status.textContent+=l(" · Originalanimationen: "," · Original animations: ")+result.native_animations;
    archiveBytes=result.archive_bytes;
    open.hidden=false;
    buildArchives.hidden=!result.archive_candidates;
  });
  let archiveBytes=0;
  const buildArchives=button(l("Archivkopien erstellen","Build archive copies"),()=>run(async()=>{
    if(!confirm(l("Neue vollständige Archivkopien erstellen? Benötigter Platz ungefähr ","Build new complete archive copies? Approximate space needed ")+formatBytes(archiveBytes)))return;
    status.textContent=l("Archive werden erstellt …","Building archives …");
    const result=await api("build_archives",{confirmed:true});
    status.textContent=result.archives+l(" Archivkopien · "," archive copies · ")+result.members+l(" Einträge ersetzt · im Spiel prüfen"," members replaced · review in game");
    buildArchives.hidden=true;
  }),{hidden:true});
  const single=button(l("Diesen Dialog übernehmen","Restore this line"),()=>exportFiles([selected().id]));
  const all=button(l("Alle zugeordneten Stimmen übernehmen","Restore all matched voices"),()=>exportFiles("all"));
  const open=button(l("Ergebnisordner öffnen","Open result folder"),()=>run(()=>api("open")),{hidden:true});
  list.onchange=choose;
  async function selectLanguages(){
    await run(async()=>{
      alternatives.replaceChildren();search.value="";open.hidden=buildArchives.hidden=true;
      show(await api("languages",{target_language:JSON.parse(targetLanguage.value),donor_language:JSON.parse(donorLanguage.value)}));
    });
  }
  targetLanguage.onchange=donorLanguage.onchange=selectLanguages;
  targetAnimation.onchange=donorAnimation.onchange=()=>run(async()=>{
    const active=selected()?.id;
    show(await api("animations",{target_language:JSON.parse(targetAnimation.value),donor_language:JSON.parse(donorAnimation.value),offset}));
    buildArchives.hidden=true;
    if(active!==undefined)list.value=String(active);
    choose();
  });
  body.append(languageRow,animationRow,el("div",{className:"row"},prev,list,next),match,referenceStatus,el("div",{className:"row"},listenTarget,listen),audio,mouth.panel,
    el("details",{},el("summary",{},l("Aufnahme anders zuordnen","Change recording assignment")),
      el("div",{className:"row"},search,find),alternatives,assign),
    single,all,buildArchives,open);
  panel.append(el("summary",{},l("Vorhandene Vertonung übernehmen","Restore existing dubbing")),
    el("small",{},l("Vergleiche vorhandene Sprachaufnahmen aus zwei Fassungen. Prüfe die Zuordnungen vor der Übernahme.","Compare existing speech recordings from two editions. Review the matches before restoring.")),picker,status,body);
  return panel;
}


export function gameDialogues(request,revision,l,modelSetup=true){
  const root=el("section",{className:"game-dialogues stack"});
  const hint=el("small",{role:"status"},l("Suche Dialoge …","Finding dialogue …"));
  root.append(editionRestore(request,revision,l));
  root.prepend(hint);
  const api=data=>request("/api/disc",{revision,...data});
  const edits=new Map(),issues=new Map();
  const reviewNext=button(l("Nächste offene Zeile","Next pending line"),async()=>{
    const ids=[...issues.keys()];
    if(!ids.length)return;
    const id=ids[(ids.indexOf(active.id)+1)%ids.length];
    const issue=issues.get(id);
    if(!await load(issue.offset,id))return;
    list.focus();
  },{hidden:true});
  let active,sequence=0,offset=0,total=0;
  const list=el("select",{"aria-label":l("Dialog","Dialogue")});
  const src=el("input",{maxLength:400,placeholder:l("Originaltext fehlt","Missing original")});
  const dst=el("input",{maxLength:400,placeholder:l("Übersetzung fehlt","Missing translation")});
  const player=el("audio",{controls:true,preload:"none",hidden:true});
  const mouth=mouthPreview(player,l);
  const referenceLanguage=el("select",{"aria-label":l("Sprache der Spieltextreferenz","Game text reference language")});
  const referenceText=el("p",{className:"muted"});
  const useReference=button(l("Als Dialogtext übernehmen","Use as dialogue text"),()=>{
    const value=active?.references?.[referenceLanguage.value];
    if(!value)return;
    src.value=value;
    if([...locale.options].some(option=>option.value===referenceLanguage.value))locale.value=referenceLanguage.value;
    src.oninput();
  },{hidden:!modelSetup});
  const referencePanel=el("details",{hidden:true},el("summary",{},l("Textreferenzen aus dem Spiel","Game text references")),
    referenceLanguage,referenceText,useReference);
  function showReference(){
    const value=active?.references?.[referenceLanguage.value];
    referenceText.textContent=value||l("Keine eindeutige Textreferenz gefunden","No unambiguous text reference");
    useReference.disabled=!value;
  }
  referenceLanguage.onchange=showReference;
  const result=el("audio",{controls:true,hidden:true});
  const note=el("small",{role:"status"});
  const wav=encoded=>new Blob([Uint8Array.from(atob(encoded),c=>c.charCodeAt(0))],{type:"audio/wav"});
  let saved=null;
  function listen(node,blob){
    if(node.src)URL.revokeObjectURL(node.src);
    node.src=URL.createObjectURL(blob);node.hidden=false;
    const url=node.src;
    node.onloadeddata=node.onerror=()=>URL.revokeObjectURL(url);
  }
  const preview=button(l("Original hören","Play original"),async()=>{
    const row=active,id=++sequence;
    sync();
    try{
      const data=await api({voice:row.id});
      if(id!==sequence||!root.isConnected)return;
      result.pause();listen(player,wav(data.wav));
      player.hidden=false;mouth.show(data.lip_curve);await player.play();
    }catch{if(id===sequence)note.textContent=l("Aufnahme nicht lesbar. Spiel erneut auswählen.","Cannot read recording. Select the game again.");}
  });
  const render=button(l("Vertonen","Render"),async()=>{
    const id=++sequence,row=active;
    render.disabled=true;
    note.textContent=l("Stimme wird erzeugt …","Rendering voice …");
    try{
      const data=await api({voice:row.id});
      if(id!==sequence||!root.isConnected)return;
      const voice=await voiceReference(new Blob([Uint8Array.from(atob(data.wav),c=>c.charCodeAt(0))]),src.value.trim(),true,null);
      if(id!==sequence||!root.isConnected)return;
      voice.reference.target_locale="de";
      voice.reference.source_locale=locale.value;
      const take=await request("/api/drama-preview",{...voice,text:dst.value.trim(),backend:backend.value});
      if(id!==sequence||!root.isConnected)return;
      player.pause();saved=wav(take.audio);listen(result,saved);
      note.textContent=take.reached_limit||take.samples*1000>take.rate*take.window_ms?
        l("Satzende und Länge prüfen","Check ending and duration"):l("Probe anhören","Listen to the result");
      if(take.cpu_fallback)note.textContent+=" "+fallbackNote;
      render.textContent=l("Neu vertonen","Render again");
      save.hidden=false;
    }catch(e){
      const error=e.body?.error||e.message;
      if(id===sequence)note.textContent=error==="invalid_reference"?
        l("Die Probe braucht 1 bis 15 Sekunden Sprache.","Use 1 to 15 seconds of speech."):
        messages[error]||l("Modell und Aufnahme prüfen.","Check model and recording.");
    }
    finally{if(id===sequence)sync();}
  });
  const save=button(l("WAV speichern","Save WAV"),()=>downloadBlob("SAID-"+active.name.replace(/\.[^.]+$/,".wav"),saved),{hidden:true});
  const sync=()=>{render.disabled=!active||!src.value.trim()||!dst.value.trim();};
  function reset(){
    sequence++;player.pause();result.pause();player.hidden=result.hidden=save.hidden=true;
    for(const node of [player,result]){if(node.src)URL.revokeObjectURL(node.src);node.removeAttribute("src");}
    saved=null;note.textContent="";mouth.show(null);
    render.textContent=l("Vertonen","Render");sync();
    all.disabled=edits.size===total&&![...edits.values()].some(r=>r.source?.trim()&&r.target?.trim());
  }
  function choose(){
    active=edits.get(Number(list.value));
    src.value=active.source||"";dst.value=active.target||"";reset();
    const references=Object.keys(active.references||{});
    const previousReference=referenceLanguage.value;
    referenceLanguage.replaceChildren(...references.map(code=>el("option",{value:code},languageName(code))));
    if(references.includes(previousReference))referenceLanguage.value=previousReference;
    else if(references.includes(document.documentElement.lang))referenceLanguage.value=document.documentElement.lang;
    referencePanel.hidden=!references.length;
    showReference();
    if(issues.has(active.id))note.textContent=issues.get(active.id).message;
  }
  const locale=el("select",{"aria-label":l("Originalsprache","Source language")},
    ...Object.entries({en:"English",de:"Deutsch",fr:"Français",it:"Italiano",ja:"日本語",ko:"한국어",zh:"中文",es:"Español",pt:"Português",nl:"Nederlands",pl:"Polski"}).map(([value,label])=>el("option",{value},label)));
  let pending=Promise.resolve(),failed=false;
  async function persist(row,prepare=""){
    const saved=await api({line:row.id,version:row.version||0,source:row.source||"",target:row.target||"",prepare});
    if(prepare)Object.assign(row,saved);
    row.version=saved.version;
    edits.set(row.id,row);
  }
  src.oninput=dst.oninput=()=>{
    const row=active;
    row.source=src.value;row.target=dst.value;reset();
    note.textContent=l("Speichere …","Saving …");
    pending=pending.then(async()=>{
      if(failed)return;
      await persist(row);
      if(row.source&&row.target)issues.delete(row.id);
      reviewNext.hidden=!issues.size;
      if(active===row)note.textContent=l("Gespeichert","Saved");
    }).catch(()=>{
      failed=true;controls.disabled=true;
      note.textContent=l("Konflikt. Text kopieren und Spiel erneut öffnen.","Conflict. Copy your text and reopen the game.");
    });
  };
  list.onchange=choose;
  const prev=button("‹",()=>load(Math.max(0,offset-50)),{title:l("Zurück","Previous")});
  const next=button("›",()=>load(offset+50),{title:l("Weiter","Next")});
  let following=false;
  const messages={
    voice_length:l("Für die Erkennung 0,08 bis 120 Sekunden auswählen.","Select 0.08 to 120 seconds for transcription."),
    speech_setup:l("Spracherkennung und FFmpeg unter Modelle einrichten prüfen.","Check speech recognition and FFmpeg in model setup."),
    voice_review:l("Wortzeiten oder Erkennung unsicher. Original anhören.","Uncertain words or timestamps. Listen to the original."),
    no_speech:l("Keine klare Sprache erkannt.","No clear speech detected."),
    voice_language:l("Originalsprache prüfen und erneut versuchen.","Check the source language and retry."),
    translation:l("Übersetzung fehlt. Modell prüfen oder Text ergänzen.","Enter a translation or check the model."),
    invalid_reference:l("Stimmprobe benötigt 1 bis 15 Sekunden.","Use a 1 to 15 second voice sample."),
    timing:l("Zeitfenster prüfen.","Check timing."),
    ending:l("Satzende prüfen.","Check ending."),
    line_conflict:l("Text geändert. Spiel erneut öffnen.","Text changed. Reopen the game."),
    storage_error:l("Speicherort und freien Platz prüfen.","Check storage and free space."),
    disc_changed:l("Spielordner geändert. Öffne das Spiel erneut.","Game folder changed. Reopen the game."),
    disc_busy:l("Spiel wird gerade gelesen. Versuche es gleich erneut.","Game is busy. Try again shortly."),
    stale:l("Text oder Aufnahme geändert. Prüfe die Zeile vor dem Neustart.","Text or audio changed. Review the line before restarting."),
    vulkan_unavailable:l("Vulkan nicht verfügbar. CPU auswählen.","Vulkan unavailable. Select CPU."),
    model_not_ready:l("Sprachmodell einrichten.","Set up the voice model.")
  };
  const backend=speechDevice(l);
  for(const field of [locale,backend])field.addEventListener("change",reset);
  backend.prepend(el("option",{value:"auto",selected:true},l("Auto · zuletzt erfolgreich, sonst CPU","Auto · last successful device, otherwise CPU")));
  const fallbackNote=l("Vulkan nicht verfügbar. Automatisch auf CPU gewechselt.","Vulkan unavailable. Automatically switched to CPU.");
  const ask=dialogue_batch=>api({dialogue_batch,locale:locale.value,backend:backend.value});
  async function follow(op){
    if(following)return;
    following=true;
    controls.disabled=true;
    try{
      await pending;
      if(failed)return;
      let job=await ask(op);
      if(job.state==="idle")return;
      if(op==="status"){
        for(const [field,value] of [[locale,job.locale],[backend,job.backend]]){
          if([...field.options].some(option=>option.value===value))field.value=value;
        }
      }
      cancel.disabled=false;cancel.hidden=false;reviewNext.hidden=true;
      while(job.state==="running"){
        note.textContent=job.done+" / "+job.total+l(" bearbeitet. Läuft im Hintergrund."," processed. Running in background.");
        await new Promise(resolve=>setTimeout(resolve,900));
        job=await ask("status");
      }
      if(job.state==="idle")return;
      issues.clear();
      for(const [id,offset,reason] of job.issues||[])issues.set(id,{offset,message:messages[reason]||l("Zeile prüfen.","Review line.")});
      edits.clear();
      await load(offset);
      note.textContent=(job.state==="failed"?(messages[job.error]||l("Auftrag gestoppt. Diagnose prüfen.","Stopped. Check diagnostics.")):
        job.state==="stopped"?l("Gestoppt.","Stopped."):job.operation==="render"?l("Aufnahmen unter disc-imports/Takes.","Recordings in disc-imports/Takes."):"")+
        " "+job.done+" / "+job.total+l(" bearbeitet. Prüfen: "," processed. Review: ")+job.review;
      if(issues.size<job.review)note.textContent+=l(" · Direkt anwählbar: "," · Direct links: ")+issues.size+" / "+job.review;
      if(job.historical)note.textContent=l("Letzter Lauf · ","Last run · ")+note.textContent;
      if(job.last_device)note.textContent+=" · "+job.last_device.toUpperCase();
      if(job.cpu_fallback)note.textContent+=" "+fallbackNote;
    }catch(e){note.textContent=messages[e.body?.error]||l("Status nicht verfügbar. Spiel erneut öffnen.","Status unavailable. Reopen the game.");}
    finally{following=false;controls.disabled=failed;cancel.hidden=true;reviewNext.hidden=!issues.size;}
  }
  const prepare=button(l("Dialoge erkennen und übersetzen","Transcribe and translate"),()=>follow("prepare"));
  const all=button(l("Alle fertigen Texte vertonen","Render all ready lines"),()=>follow("render"));
  const cancel=button(l("Nach dieser Zeile stoppen","Stop after line"),async()=>{
    cancel.disabled=true;
    try{await ask("stop");}
    catch{cancel.disabled=false;note.textContent=l("Stopp erneut versuchen.","Retry stopping.");}
  },{hidden:true});
  const controls=el("fieldset",{className:"stack"},
    ...(modelSetup?[el("div",{className:"row"},locale,backend,prepare)]:[]),
    el("div",{className:"row"},prev,list,next),preview,player,mouth.panel,referencePanel,
    ...(modelSetup?[field(l("Original","Original"),src),field(l("Deutsch","German"),dst),
      el("div",{className:"row"},render,save),result,all]:[]));
  async function load(start,selected=null){
    const id=++sequence;
    try{
      const data=await api({voices:start});
      if(id!==sequence)return;
      total=data.total;offset=start;
      if(!total){
        hint.textContent=data.archives_unread?l("Archive noch nicht lesbar. Prüfe Dateiformat und Adapter.","Archives not readable yet. Check their format and adapter."):l("Keine Sprachaufnahmen erkannt.","No speech recordings identified.");
        return;
      }
      hint.textContent=(total===1?l("1 möglicher Dialog","1 possible line"):total+l(" mögliche Dialoge"," possible lines"))+
        (modelSetup?l(" · Änderungen werden lokal gespeichert"," · edits saved locally"):"");
      for(const row of data.rows)if(!edits.has(row.id))edits.set(row.id,row);
      list.replaceChildren(...data.rows.map(r=>el("option",{value:String(r.id)},[r.speaker,r.name].filter(Boolean).join(" · "))));
      prev.disabled=!start;next.disabled=start+data.rows.length>=total;
      root.append(controls,cancel,note,reviewNext,more);
      if(selected!==null&&data.rows.some(row=>row.id===selected))list.value=String(selected);
      choose();
      if(selected!==null&&active.id!==selected){
        note.textContent=l("Prüfstelle nicht gefunden. Spiel erneut öffnen.","Review line missing. Reopen the game.");
        return false;
      }
      return true;
    }catch{hint.textContent=l("Spiel erneut auswählen","Select the game again");}
  }
  const more=button(l("Weitere Projektoptionen","More project options"),()=>{
    const expanded=root.classList.toggle("expanded");
    more.setAttribute("aria-expanded",String(expanded));
    more.textContent=expanded?l("Nur Dialoge anzeigen","Show dialogue only"):l("Weitere Projektoptionen","More project options");
  },{"aria-expanded":"false",className:"voice-more"});
  load(0).then(()=>{if(modelSetup&&total)follow("status");});
  return root;
}

import {button,el,field,downloadBlob,formatBytes,flagDraft,speechDevice} from "./dom.js";
import {roleVoice,readRoleFile,saveConnectedVoice,setVoicePreview,takeBytes,voiceFormat,voiceFileLimit} from "./role-voice.js";
import {fingerprint as digest,packContainer,readContainer} from "./take-draft.js";
import {voiceReference} from "./game-dialogues.js";

export async function renderWav(request,l,file,source,target,cast,backend="cpu"){
  const {reference:scene}=await voiceReference(file,source.trim(),true,null);
  // An unrelated role sample supplies the voice only. Keep the original duration for review.
  const windowMs=atob(scene.pcm).length/32;
  const result=await request("/api/drama-preview",{reference:cast?.reference??scene,text:target.trim(),backend});
  if(!result.audio||!result.samples||result.reached_limit)throw Error(l("Satzende prüfen.","Check line ending."));
  return {raw:await takeBytes(result.audio,l,result),
    late:result.samples*1000>result.rate*windowMs};
}

const chunk=1024*1024;
export const dialogueHeader="Datei\tOriginal\tZiel";
function validLine(value){
  return value?.trim()&&value.length<=400&&!/[<>\[\]\x00-\x1f]/.test(value);
}
export function validDialogue(source,target){
  return validLine(source)&&validLine(target);
}
export function downloadDialogueSheet(name,header,rows){
  const blob=new Blob(["\ufeff"+header+"\n"+rows.join("\n")],{type:"text/tab-separated-values"});
  if(blob.size>8*chunk)return false;
  downloadBlob(name,blob);return true;
}
export async function writeFile(folder,path,data,progress){
  const parts=path.split("/"),name=parts.pop();
  for(const part of parts)folder=await folder.getDirectoryHandle(part,{create:true});
  const handle=await folder.getFileHandle(name,{create:true});
  const stream=await handle.createWritable();
  try{
    if(progress&&data instanceof Blob&&data.size>chunk){
      for(let offset=0;offset<data.size;offset+=chunk){
        progress(offset,data.size);
        await stream.write(data.slice(offset,offset+chunk));
      }
      progress(data.size,data.size);
    }else await stream.write(data);
    await stream.close();
  }catch(e){await stream.abort().catch(()=>{});throw e;}
  return handle;
}

const incomplete="SAID-INCOMPLETE.txt";

async function sameData(source,handle,progress){
  const written=await handle.getFile();
  const expected=source instanceof Blob?source:new Blob([source]);
  if(expected.size!==written.size)return false;
  for(let i=0;i<expected.size;i+=chunk){
    progress?.(i,expected.size);
    const bytes=await expected.slice(i,i+chunk).arrayBuffer();
    const copy=await written.slice(i,i+chunk).arrayBuffer();
    if(await digest(bytes)!==await digest(copy))return false;
  }
  return true;
}

export function modWorkspace(request,l){
  const workspace=el("details",{className:"mod-workspace stack"});
  workspace.addEventListener("play",event=>{
    for(const audio of workspace.querySelectorAll("audio"))if(audio!==event.target&&!audio.paused)audio.pause();
  },true);
  workspace.addEventListener("toggle",({target})=>{
    if(target.localName==="details"&&!target.open)
      for(const audio of target.querySelectorAll("audio"))if(!audio.paused)audio.pause();
  },true);
  mountModEditor(workspace,request,l);
  return workspace;
}

function mountModEditor(workspace,request,l){
  const roots=[],entries=new Map(),list=el("select",{}),variants=el("select",{}),edit=el("div",{className:"stack"});
  const status=el("p",{role:"status",tabIndex:-1}),info=el("small",{}),controls=el("fieldset",{className:"stack"});
  const unsafe=l("Mehrdeutiger oder ungültiger Pfad","Ambiguous or invalid path");
  const search=el("input",{type:"search",placeholder:l("Ordner oder Dateiname","Folder or file name")});
  const dialogueSearch=el("input",{type:"search",placeholder:l("Original, neuer Satz oder Rolle","Transcript, new line or role")});
  const refreshMatches=button(l("Treffer aktualisieren","Refresh matches"),()=>{browse();(detail.hidden?dialogueSearch:list).focus();},{hidden:true});
  const filter=el("select",{},
    el("option",{value:"all"},l("Alle Dateien","All files")),
    el("option",{value:"wav"},l("Sprachdateien (WAV)","Voice files (WAV)")),
    el("option",{value:"variants"},l("Mehrere Varianten","Multiple variants")),
    el("option",{value:"excluded"},l("Vom Export ausgeschlossen","Excluded from export")),
    el("option",{value:"changed"},l("Bearbeitet oder ausgetauscht","Edited or replaced")),
    el("option",{value:"review"},l("Aufnahmen prüfen","Review takes")));
  const count=el("small",{}),review=el("small",{});
  let lineVoice=null;
  const activeVoice=el("small",{"aria-live":"polite"});
  const voiceScope=el("div",{className:"stack",hidden:true},activeVoice,
    button(l("Stimme aus Dialogfilter entfernen","Remove voice from line filter"),()=>{
      lineVoice=null;browse();(detail.hidden?filters.querySelector("summary"):list).focus();
    }));
  const excluded=new Set();
  let priorSelection;
  function rememberSelection(){
    priorSelection=new Set(excluded);
    undoSelection.disabled=false;
  }
  function refreshSelection(){
    if(filter.value==="excluded")browse();
    else{
      include.checked=!excluded.has(list.value);
      overview();
    }
    status.textContent=selection.textContent;
  }
  const undoSelection=button(l("Letzte Exportauswahl rückgängig","Undo last export selection"),()=>{
    excluded.clear();
    for(const path of priorSelection)excluded.add(path);
    priorSelection=null;undoSelection.disabled=true;refreshSelection();filter.focus();
  },{disabled:true});
  function selectMatches(mode){
    if(!matchesCurrent())return;
    const visible=new Set(Array.from(list.options,option=>option.value));
    if(!visible.size)return;
    rememberSelection();
    if(mode==="only"){
      excluded.clear();
      for(const path of entries.keys())if(!visible.has(path))excluded.add(path);
    }else{
      for(const path of visible)if(mode==="include")excluded.delete(path);else excluded.add(path);
    }
    refreshSelection();undoSelection.focus();
  }
  const bulk=el("fieldset",{className:"stack"},el("legend",{},l("Exportauswahl","Export selection")),
    button(l("Nur Treffer exportieren","Include matches only"),()=>selectMatches("only")),
    button(l("Treffer ausschließen","Exclude matches"),()=>selectMatches("exclude")),
    button(l("Treffer einschließen","Include matches"),()=>selectMatches("include")));
  const include=el("input",{type:"checkbox",checked:true,onchange:()=>{
    const path=list.value;
    rememberSelection();
    if(include.checked)excluded.delete(path);
    else excluded.add(path);
    overview();
    status.textContent=path+" · "+(include.checked?l("Im Export","Included in export"):
      l("Nur im Projekt. Alle Varianten dieses Pfads bleiben außerhalb des Exports.","Project only. All variants of this path are excluded from export."));
    if(filter.value==="excluded"&&include.checked){
      browse();
      (detail.hidden?filter:list).focus();
    }
  }});
  const selection=el("small",{className:"mod-selection","aria-live":"polite"});
  const detail=el("div",{className:"stack"},field(l("Relativer Pfad","Relative path"),list),
    field(l("Variante für diese Datei","Variant for this file"),variants),
    el("label",{className:"inline"},include,l("Diesen Pfad exportieren","Include this path in export")),edit);
  const mixSource=el("select",{onchange:showMix});
  const keepEdits=el("input",{type:"checkbox",onchange:showMix});
  const mixBody=el("div",{className:"stack"});
  const mixDetails=el("details",{className:"stack mod-mix-preview",ontoggle:showMix},
    el("summary",{},l("Wechsel je Pfad ansehen","Review changes by path")),mixBody);
  let mixTimer;
  let lastMix=[];
  function clearMix(){
    lastMix=[];undoMix.hidden=true;
  }
  const undoMix=button(l("Variantenwechsel rückgängig machen","Undo variant switch"),()=>{
    for(const {path,row,next} of lastMix){
      if(row.current!==next||queue.has(path)){
        status.textContent=l("Rücknahme gestoppt. Variante oder Stapel prüfen","Undo stopped. Check variant or batch")+" · "+path;
        status.focus();return;
      }
    }
    for(const {row,before} of lastMix)row.current=before;
    clearMix();browse();mixSource.focus();
    status.textContent=l("Vorherige Varianten wieder aktiv.","Previous variants restored.");
  },{hidden:true});
  function mixPlan(){
    const changes=[],skipped=[],index=Number(mixSource.value);
    let missing=0,held=0,edited=0,protectedEdits=0,incoming=0;
    for(const {value:path} of list.options){
      const row=entries.get(path),next=row.options.find(v=>v.index===index);
      if(row.current===next)continue;
      let reason;
      if(!next){missing++;reason=l("Im Zielordner nicht vorhanden","Missing from target folder");}
      else if(excluded.has(path)||queue.has(path)){
        held++;
        reason=excluded.has(path)?l("Vom Export ausgeschlossen","Excluded from export"):l("Im offenen Stapel","In pending batch");
      }else if(keepEdits.checked&&hasEdit(row.current)){
        protectedEdits++;reason=l("Eigene Änderungen geschützt","Edits protected");
      }
      if(reason){skipped.push({path,before:row.current,reason});continue;}
      if(hasEdit(row.current))edited++;
      if(hasEdit(next))incoming++;
      changes.push({path,row,before:row.current,next});
    }
    const message=[mixSource.selectedOptions[0].textContent,
      changes.length+l(" sichtbare Pfade wechseln"," visible paths to switch"),
      missing?missing+l(" im Ordner nicht vorhanden"," missing from folder"):"",
      held?held+l(" ausgeschlossen oder im Stapel"," excluded or queued"):"",
      protectedEdits?protectedEdits+l(" mit geschützten Änderungen"," with protected edits"):"",
      incoming?incoming+l(" mit Änderungen in der neuen Variante"," with edits in the new variant"):"",
      edited?edited+l(" mit Änderungen. Diese bleiben bei der bisherigen Variante."," with edits. Edits stay with their original variant."):""];
    return {changes,skipped,message:message.filter(Boolean)};
  }
  function mixLabel(item){
    const parts=[folderTitle(item.index)];
    if(item.text!==undefined)parts.push(l("Text korrigiert","Edited text"));
    if(item.source||item.target)parts.push(l("Dialogtext","Dialogue text"));
    if(item.binding)parts.push(l("Rolle ","Role ")+voiceLabel(item.binding));
    if(item.take)parts.push((stale(item)?l("Veraltete Aufnahme","Outdated take"):l("Aufnahme","Take"))+" · "+takeLabel(item.take));
    if(item.previous)parts.push(l("Vorige Aufnahme","Previous take"));
    return parts.join(" · ");
  }
  function showMix(){
    clearTimeout(mixTimer);
    if(!mixDetails.open||!mix.open||mix.hidden)return;
    if(dynamicSearch()&&!sameResults()){
      mixBody.textContent=l("Treffer geändert. Erst aktualisieren.","Matches changed. Refresh first.");return;
    }
    const {changes,skipped,message}=mixPlan();
    mixBody.replaceChildren(el("small",{},message.join(" · ")));
    appendPages(mixBody,changes.concat(skipped),({path,before,next,reason})=>{
      const description=reason?reason+" · "+mixLabel(before):mixLabel(before)+" → "+mixLabel(next);
      return button(path+" · "+description,()=>{
        if(!matchesCurrent())return;
        const index=Array.from(list.options).findIndex(option=>option.value===path);
        if(index<0){showMix();return;}
        list.selectedIndex=index;show();list.focus();
      });
    },l("Weitere Pfade","More paths"));
  }
  const applyMix=button(l("Variantenwechsel prüfen","Review variant switch"),()=>{
    if(!matchesCurrent())return;
    const {changes,message}=mixPlan();
    if(!changes.length){
      status.textContent=message.join(" · ");status.focus();return;
    }
    if(!confirm(message.join("\n")+"\n"+l("Varianten wechseln?","Switch variants?")))return;
    lastMix=changes;
    for(const {row,next} of changes)row.current=next;
    undoMix.hidden=false;browse();undoMix.focus();
    status.textContent=changes.length+l(" Varianten gewechselt."," variants switched.");
  });
  const mix=el("details",{className:"stack mod-mix",hidden:true,ontoggle:showMix},
    el("summary",{},l("Varianten für Treffer wechseln","Switch variants for matches")),
    el("small",{},l("Nur sichtbare Exportpfade. Fehlende Dateien und offene Stapel bleiben unverändert.",
      "Visible export paths only. Missing files and queued lines stay unchanged.")),
    field(l("Varianten aus Ordner","Variants from folder"),mixSource),
    field(l("Aktive Varianten mit eigenen Änderungen schützen","Protect active variants with edits"),keepEdits),
    mixDetails,applyMix,undoMix);
  const rememberView=el("input",{type:"checkbox"});
  const filters=el("details",{className:"stack"},el("summary",{},l("Suchen und filtern","Search and filter")),
    field(l("Pfad suchen","Search path"),search),field(l("Dialog oder Rolle suchen","Search line or role"),dialogueSearch),
    field(l("Dateiauswahl","Filter files"),filter),count,refreshMatches,
    field(l("Dialogfilter und Suchbegriffe in der Projektdatei speichern","Save line filters and search terms in the project file"),rememberView),
    button(l("Alle anzeigen","Show all"),()=>jump(list.value,true)),mix,
    el("details",{className:"stack"},el("summary",{},l("Exportauswahl anpassen","Adjust export selection")),bulk,undoSelection));
  function changed(row){
    return row.current!==row.options[0]||row.current.text!==undefined||!!row.current.take;
  }
  function overview(){
    updateLibrary();
    previewChanges();
    selection.textContent=l("Export","Export")+" · "+(entries.size-excluded.size)+" / "+entries.size+
      (excluded.size?" · "+excluded.size+l(" nur im Projekt"," project only"):"");
    let replaced=0,takes=0,ambiguous=0;
    for(const row of entries.values()){
      if(changed(row))replaced++;
      if(row.current.take)takes++;
      if(row.options.length>1)ambiguous++;
    }
    review.textContent=[entries.size+l(" Dateien"," files"),ambiguous+l(" mit Varianten"," with variants"),
      replaced+l(" geändert"," changed"),takes+l(" neue Aufnahmen"," new takes")].join(" · ");
  }
  function normalized(value){
    return value.normalize().toLowerCase().trim();
  }
  function matchingPaths(){
    const term=normalized(search.value),words=normalized(dialogueSearch.value);
    const paths=[];
    for(const [path,row] of entries){
      if(lineVoice&&!matches(row.current.binding,lineVoice))continue;
      if(!normalized(path).includes(term))continue;
      if(words&&![row.current.source,row.current.target,row.current.binding?.role].some(v=>v&&normalized(v).includes(words)))continue;
      if(filter.value==="wav"&&!/\.wav$/i.test(path))continue;
      if(filter.value==="variants"&&row.options.length<2)continue;
      if(filter.value==="excluded"&&!excluded.has(path))continue;
      if(filter.value==="changed"&&!changed(row))continue;
      if(filter.value==="review"&&!row.current.take)continue;
      paths.push(path);
    }
    return paths;
  }
  function dynamicSearch(){
    return !!lineVoice||!!normalized(dialogueSearch.value)||["changed","review"].includes(filter.value);
  }
  function sameResults(){
    const paths=matchingPaths();
    return paths.length===list.options.length&&paths.every((path,i)=>list.options[i].value===path);
  }
  function matchesCurrent(){
    if(!dynamicSearch()||sameResults())return true;
    filters.open=true;
    status.textContent=l("Treffer geändert. Erst aktualisieren und die Auswahl prüfen.",
      "Matches changed. Refresh and review the selection first.");
    status.focus();return false;
  }
  function browse(preferred=list.value){
    const matches=matchingPaths();
    voiceScope.hidden=!lineVoice;
    refreshMatches.hidden=!dynamicSearch();
    list.replaceChildren(...matches.map(path=>el("option",{value:path,selected:path===preferred},path)));
    count.textContent=matches.length+" / "+entries.size;
    detail.hidden=!matches.length;
    bulk.disabled=!matches.length;
    applyMix.disabled=!matches.length;
    if(!matches.length){
      count.textContent=l("Keine Treffer","No matches");generation++;
      release();edit.replaceChildren();refresh();overview();return;
    }
    show();
  }
  function resetSearch(){
    search.value=dialogueSearch.value="";filter.value="all";lineVoice=null;
  }
  function showVoiceLines(binding){
    resetSearch();
    lineVoice=binding;
    filters.open=true;
    browse();
    (detail.hidden?dialogueSearch:list).focus();
  }
  function jump(path,reset=false){
    if(reset||!lineVoice||!matchingPaths().includes(path))resetSearch();
    browse(path);list.focus();
  }
  search.oninput=dialogueSearch.oninput=filter.onchange=()=>browse();
  let generation=0,busy=false,previewUrl,stopping=false,openIssue=false;
  // Some browser syntax errors only quote a fragment. Locate the first
  // unexpected token, leaving acceptance entirely to JSON.parse.
  function jsonOffset(body){
    const token=/[ \t\n]*("(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[\da-fA-F]{4}))*"|true|false|null|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[Ee][+-]?\d+)?|[\[\]{}:,])/y;
    const stack=[];
    let expect="value",at=0;
    while(at<body.length){
      token.lastIndex=at;
      const match=token.exec(body);
      if(!match)return at+(/^[ \t\n]*/.exec(body.slice(at))[0].length);
      const t=match[1],offset=token.lastIndex-t.length;
      at=token.lastIndex;
      if(expect==="end")return offset;
      if((expect==="first"||expect==="after")&&t===stack.at(-1)){
        stack.pop();expect=stack.length?"after":"end";continue;
      }
      if(expect==="after"){
        if(t!==",")return offset;
        expect=stack.at(-1)==="}"?"key":"value";continue;
      }
      if(expect==="key"||(expect==="first"&&stack.at(-1)==="}")){
        if(t[0]!=='"')return offset;
        expect="colon";continue;
      }
      if(expect==="colon"){
        if(t!==":")return offset;
        expect="value";continue;
      }
      if(t==="{"||t==="["){
        stack.push(t==="{"?"}":"]");expect="first";continue;
      }
      if(["}","]",":",","].includes(t))return offset;
      expect=stack.length?"after":"end";
    }
    return at;
  }
  function jsonIssue(path,text){
    if(text===undefined||!/\.json$/i.test(path))return null;
    const body=text.replace(/^\ufeff/,"").replace(/\r\n?/g,"\n");
    try{
      const message=privateFileMessage(JSON.parse(body));
      return message?{message,offset:null}:null;
    }
    catch(error){
      const position=/position (\d+)/i.exec(error.message);
      const offset=position?Number(position[1]):jsonOffset(body);
      let message=l("JSON-Syntax prüfen","Check JSON syntax");
      if(offset!==null){
        const lines=body.slice(0,offset).split("\n");
        message+=l(" · Zeile "," · Line ")+lines.length+l(", Spalte ",", column ")+(lines.at(-1).length+1);
      }
      return {message,offset};
    }
  }
  const queue=new Map();
  const selected=el("div",{className:"stack mod-queue"});
  const pageSize=12;
  let queuePage=0,focusLine=null;
  const previousPage=button(l("Vorige Stapelseite","Previous batch page"),()=>movePage(-1));
  const nextPage=button(l("Nächste Stapelseite","Next batch page"),()=>movePage(1));
  const range=el("small",{"aria-live":"polite"});
  const pages=el("div",{className:"stack",hidden:true},range,previousPage,nextPage);
  function movePage(direction){
    queuePage+=direction;
    refresh();
    selected.querySelector("button")?.focus();
  }
  const counter=el("small",{tabIndex:-1}),currentJob=el("p",{"aria-live":"polite",hidden:true});
  const stop=button(l("Nach diesem Dialog stoppen","Stop after this line"),()=>{
    stopping=true;stop.disabled=true;
  },{hidden:true});
  let queueVoice=null,resumeLinks=false;
  const shared=roleVoice(l,()=>{
    refresh();
    if(resumeLinks&&!batch.disabled){
      connectMissing(shared.value,true);
      resumeLinks=false;
    }
  });
  const voiceNotice=el("small",{"aria-live":"polite",tabIndex:-1,hidden:true});
  function voiceLabel(voice){
    return (voice.role||l("Stimme","Voice"))+" · "+voice.key.slice(0,8);
  }
  function bindQueue(voice){
    queueVoice={role:voice.role,key:voice.key};
  }
  const replaceVoice=button(l("Stapelstimme wechseln","Change batch voice"),()=>{
    const voice=shared.value;
    if(!queueVoice||!voice||matches(queueVoice,voice))return;
    if(!confirm(voiceLabel(queueVoice)+" → "+voiceLabel(voice)+"\n"+queue.size+
      l(" offene Dialoge mit der neuen Stimme vorbereiten? Fertige Aufnahmen bleiben erhalten.",
        " pending lines to prepare with this new voice? Completed takes are kept.")))return;
    resumeLinks=false;bindQueue(voice);refresh();counter.focus();
  },{hidden:true});
  const clearQueue=button(l("Stapelauswahl leeren","Clear batch selection"),()=>{
    if(!queue.size||!confirm(queue.size+l(" Dialoge aus der Auswahl entfernen? Texte und Aufnahmen bleiben erhalten.",
      " lines to remove from the selection? Texts and takes are kept.")))return;
    queue.clear();refresh();counter.focus();
  },{hidden:true});
  function matches(binding,cast){
    return !!binding&&!!cast&&binding.key===cast.key&&binding.role===cast.role;
  }
  const roles=el("div",{className:"stack"});
  const association=el("p",{"aria-live":"polite",tabIndex:-1});
  const sample=roleVoice(l,updateLibrary);
  function connectMissing(cast,allVariants=false){
    return linkVoices(new Map([[cast.key,cast]]),allVariants);
  }
  function linkVoices(voices,allVariants=false){
    let count=0;
    for(const row of entries.values())for(const item of allVariants?row.options:[row.current]){
      const cast=voices.get(item.binding?.key);
      if(!matches(item.binding,cast)||connection(item)!=="missing")continue;
      item.linked=cast;count++;
      item.describeVoice?.();
    }
    if(count&&allVariants)includeOtherVoices.checked=false;
    updateLibrary();
    return count;
  }
  function attachVoice(cast){
    if(!cast)return;
    const count=connectMissing(cast,includeOtherVoices.checked);
    association.textContent=voiceLabel(cast)+" · "+count+l(" verbunden"," connected");
    association.focus();
  }
  const attach=button(l("Passende Dialoge verbinden","Connect matching lines"),()=>attachVoice(sample.value),{disabled:true});
  const samples=el("input",{type:"file",multiple:true,accept:".voice.json,.json"});
  const includeOtherVoices=el("input",{type:"checkbox"});
  const otherCount=el("span",{});
  const otherScope=field(otherCount,includeOtherVoices);
  samples.onchange=()=>{
    const files=Array.from(samples.files);samples.value="";
    if(files.length)run(()=>connectFiles(files));
  };
  async function connectFiles(files){
    const allVariants=includeOtherVoices.checked,wanted=new Set(),voices=new Map();
    for(const row of entries.values())for(const item of allVariants?row.options:[row.current]){
      if(item.binding&&connection(item)==="missing")wanted.add(voiceId(item.binding));
    }
    if(!wanted.size)throw Error(l("Keine offenen Stimmverbindungen.","No missing voice connections."));
    beginTransfer(l("Stimmprüfung stoppen","Stop checking voices"));
    progress.hidden=false;progress.max=files.length;progress.value=0;
    function check(){
      if(stopping||!controls.isConnected)throw Error(l("Stimmprüfung gestoppt. Nichts verbunden.","Voice check stopped. Nothing connected."));
    }
    try{
      for(const [index,file] of files.entries()){
        check();
        fileInfo.textContent=l("Stimme prüfen","Checking voice")+" · "+(index+1)+" / "+files.length+" · "+file.name;
        try{
          const {cast}=await readRoleFile(file,l);
          if(wanted.has(voiceId(cast)))voices.set(cast.key,cast);
        }catch(error){
          check();
          throw Error(file.name+" · "+error.message+l(" Nichts verbunden."," Nothing connected."));
        }
        progress.value=index+1;
      }
      check();
      const count=linkVoices(voices,allVariants);
      const skipped=files.length-voices.size;
      status.textContent=voices.size+(voices.size===1?l(" passende Stimme"," matching voice"):l(" passende Stimmen"," matching voices"))+
        " · "+count+(count===1?l(" Dialog verbunden"," line connected"):l(" Dialoge verbunden"," lines connected"))+
        (skipped?" · "+skipped+(skipped===1?l(" Datei doppelt oder ohne offene Zuordnung"," duplicate or unmatched file"):
          l(" Dateien doppelt oder ohne offene Zuordnung"," duplicate or unmatched files")):"");
    }finally{transfer.hidden=true;}
  }
  const roleSearch=el("input",{type:"search",oninput:filterRoles});
  const roleFilter=el("select",{onchange:filterRoles},
    el("option",{value:"all"},l("Alle Rollen","All roles")),
    el("option",{value:"missing"},l("Probe fehlt","Sample needed")),
    el("option",{value:"conflict"},l("Auswahl prüfen","Check selection")),
    el("option",{value:"ready"},l("Mit verbundener Probe","With connected sample")));
  const roleCount=el("small",{"aria-live":"polite"});
  const clearRoles=button(l("Stimmfilter zurücksetzen","Reset voice filters"),()=>{
    roleSearch.value="";roleFilter.value="all";filterRoles();roleSearch.focus();
  });
  const library=el("details",{className:"stack mod-voices",ontoggle:updateLibrary},
    el("summary",{},l("Projektstimmen","Project voices")),
    el("small",{},l("Die Liste zeigt die gewählten Varianten. Proben verbinden nur Dialoge mit identischer gespeicherter Stimme. Die Aufnahmen bleiben erhalten.",
      "The list shows selected variants. Only lines saved with the exact same voice are connected. Existing takes are kept.")),
    field(l("Rolle oder Stimmkennung suchen","Search role or voice ID"),roleSearch),
    field(l("Nur Rollenliste filtern","Filter role list only"),roleFilter),clearRoles,roleCount,
    otherScope,roles,sample.panel,association,attach,
    field(l("Mehrere Stimmdateien verbinden (.voice.json)","Connect multiple voice files (.voice.json)"),samples),
    el("small",{},l("Verbindet nur fehlende Proben dieser Sitzung. Eine abweichende Auswahl und der Stapel bleiben unverändert.",
      "Connects missing samples for this session only. Conflicting selections and the batch stay unchanged.")));
  function connection(item){
    try{
      const selected=item.voice?.value;
      if(selected&&!matches(item.binding,selected))return "conflict";
      return matches(item.binding,selected||item.linked)?"ready":"missing";
    }catch{return "conflict";}
  }
  function selectRole(binding,variant,assignOnly=false){
    if(assignOnly&&!matchesCurrent())return;
    let voice;
    try{voice=shared.value;}catch{}
    if(queueVoice&&!matches(queueVoice,voice)){
      group.open=true;voiceNotice.focus();return;
    }
    if(!voice){
      group.open=shared.panel.open=true;
      counter.textContent=l("Zuerst die neue Stapelstimme laden. Dann unter Projektstimmen die Rolle auswählen.",
        "Load the new batch voice first. Then select the role under Project voices.");
      counter.focus();return;
    }
    if(assignOnly&&matches(binding,voice)){
      association.textContent=l("Diese Stimme ist bereits zugewiesen.","This voice is already assigned.");
      association.focus();return;
    }
    const jobs=[],visible=new Set(Array.from(list.options,o=>o.value));
    let skipped=0,hidden=0;
    for(const [path,{current:item}] of entries){
      if(!matches(binding,item.binding))continue;
      if(excluded.has(path)||connection(item)==="conflict"){skipped++;continue;}
      if(assignOnly&&(!visible.has(path)||queue.has(path)||item.voice?.value)){skipped++;continue;}
      if(!visible.has(path))hidden++;
      jobs.push([path,item]);
    }
    if(!jobs.length){
      association.textContent=assignOnly?l("Keine freien Treffer. Filter, Exportauswahl, Stapel und Einzelstimmen prüfen.",
        "No eligible matches. Check filters, export selection, batch and individual voices."):
        l("Keine passenden Dialoge. Exportauswahl und Stimmzuordnung prüfen.",
          "No matching lines. Check export selection and voice assignments.");
      association.focus();return;
    }
    if(assignOnly){assignMatches(voice,jobs,binding,skipped);return;}
    selectBatch(voice,jobs,binding.role+variant+" → ",[
      hidden?hidden+l(" außerhalb des Suchfilters."," outside the search filter."):"",
      skipped?skipped+l(" ausgeschlossen oder mit unklarer Stimmwahl übersprungen."," excluded or conflicting lines skipped."):""
    ],true);
  }
  function selectBatch(voice,jobs,origin,notes,replace){
    const message=[origin+voice.role+" · "+voice.key.slice(0,8),
      jobs.length+l(" Dialoge in den Stapel übernehmen?"," lines to select for the batch?"),
      ...notes,
      queue.size?(replace?l("Bisherige Auswahl ersetzen","Replace current selection"):
        l("Bisherige Auswahl behalten","Keep current selection"))+" · "+queue.size:"",
      l("Es wird noch nichts vertont.","No audio will be rendered yet.")];
    if(!confirm(message.filter(Boolean).join("\n")))return;
    if(replace){queue.clear();queuePage=0;}
    for(const [path,item] of jobs)queue.set(path,item);
    group.open=true;refresh();counter.focus();
  }
  let planned=[];
  function clearPlan(){
    planned=[];undoPlan.hidden=true;
    planning.append(undoPlan);
  }
  function refreshPlan(message){
    for(const {item} of planned)item.describeVoice?.();
    overview();
    status.textContent=message;
    status.focus();
  }
  const undoPlan=button(l("Letzte Rollenzuweisung rückgängig machen","Undo last role assignment"),()=>{
    for(const {path,item,binding,take} of planned){
      if(entries.get(path)?.current!==item||item.binding!==binding||queue.has(path)||item.take!==take||
        connection(item)!=="ready"||item.voice?.value){
        status.textContent=l("Rücknahme gestoppt. Variante, Stapel oder Stimme geändert","Undo stopped. Variant, batch or voice changed")+" · "+path;
        status.focus();return;
      }
    }
    for(const {item,oldBinding,oldLink} of planned){
      item.binding=oldBinding;item.linked=oldLink;
    }
    refreshPlan(l("Rollenzuweisung zurückgenommen. Texte bleiben erhalten.","Role assignment undone. Texts retained."));
    clearPlan();
  },{hidden:true});
  function assignMatches(voice,jobs,previous,skipped=0,single=false){
    const change=(previous?voiceLabel(previous)+" → ":"")+voiceLabel(voice);
    const omitted=skipped?"\n"+skipped+l(" ausgefiltert oder geschützt."," filtered out or protected."):"";
    const prompt=single?jobs[0][0]+" · "+folderTitle(jobs[0][1].index)+"\n"+change+"\n"+
      l("Nur diesem Dialog zuweisen? Text und Aufnahmen bleiben erhalten.",
        "Assign to this line only? Text and takes are kept."):
      change+"\n"+jobs.length+l(" sichtbaren Dialogen diese Stimme zuweisen? Texte und Aufnahmen bleiben erhalten.",
        " visible lines to assign to this voice? Texts and takes are kept.")+omitted;
    if(!confirm(prompt))return;
    planned=jobs.map(([path,item])=>{
      const oldBinding=item.binding,oldLink=item.linked;
      item.binding={role:voice.role,key:voice.key};
      item.linked=voice;
      return {path,item,binding:item.binding,oldBinding,oldLink,take:item.take};
    });
    undoPlan.hidden=false;
    if(single){
      roles.after(undoPlan);
      refreshPlan(jobs[0][0]+" · "+voiceLabel(voice)+l(" zugewiesen. Projektdatei speichern."," assigned. Save your project file."));
      undoPlan.focus();
      return;
    }
    planning.append(undoPlan);
    refreshPlan(voice.role+" · "+jobs.length+l(" Dialoge zugewiesen. Projektdatei speichern.",
      " lines assigned. Save your project file."));
    if(previous){group.open=planning.open=true;undoPlan.focus();}
  }
  function addMatches(mode){
    if(!matchesCurrent())return;
    const assigned=mode==="pending";
    const voice=shared.value,jobs=[];
    let protectedCount=0,incomplete=0,unknown=0;
    for(const {value:path} of list.options){
      if(!/\.wav$/i.test(path)||queue.has(path)||excluded.has(path))continue;
      const {current:item}=entries.get(path);
      if(assigned){
        if(!matches(item.binding,voice)||connection(item)==="conflict")continue;
        if(item.take&&item.take.voiceKey===undefined){unknown++;continue;}
        if(item.take&&!stale(item)&&!differentVoice(item))continue;
      }else if(item.binding||item.take||item.previous||connection(item)==="conflict"){
        protectedCount++;continue;
      }
      if(mode!=="plan"&&!validDialogue(item.source,item.target)){incomplete++;continue;}
      jobs.push([path,item]);
    }
    const notes=[
      unknown?unknown+l(" ohne Stimmkennung bitte einzeln prüfen."," without a voice ID need manual review."):"",
      protectedCount?protectedCount+l(" mit Stimme oder Aufnahme übersprungen."," with a voice or take skipped."):"",
      incomplete?incomplete+l(" mit fehlendem oder ungültigem Text übersprungen."," with missing or invalid text skipped."):""
    ];
    if(!jobs.length){
      const empty=assigned?l("Keine weiteren offenen Treffer für diese Stimme.","No more pending matches for this voice."):
        l("Keine weiteren unbesetzten Treffer für den Export.","No more unassigned matches included in export.");
      status.textContent=[empty,...notes].filter(Boolean).join(" ");
      status.focus();return;
    }
    if(mode==="plan")assignMatches(voice,jobs);
    else selectBatch(voice,jobs,"",notes,false);
  }
  const queueVisible=button(l("Unbesetzte Treffer hinzufügen","Add unassigned matches"),()=>addMatches("unassigned"));
  const queuePending=button(l("Offene Dialoge dieser Stimme hinzufügen","Add pending lines for this voice"),()=>addMatches("pending"));
  const plan=button(l("Unbesetzte Treffer zuweisen","Assign unassigned matches"),()=>addMatches("plan"));
  const planning=el("details",{className:"stack"},el("summary",{},l("Rolle vorab zuweisen","Assign a role before rendering")),
    el("small",{},l("Nur sichtbare Export-WAVs ohne Stimme, Aufnahme oder Stapel. Texte lassen sich später ergänzen.",
      "Only visible WAVs included in export without a voice, recording or batch selection. Texts can be added later.")),plan,undoPlan);
  function connectedVoice(binding){
    for(const {current:item} of entries.values()){
      if(!matches(binding,item.binding)||connection(item)!=="ready")continue;
      return item.voice?.value||item.linked;
    }
    updateLibrary();
    status.textContent=l("Stimme zuerst verbinden.","Connect the voice first.");
    status.focus();
  }
  function assignProjectVoice(binding,path,item){
    const voice=connectedVoice(binding);
    if(!voice)return;
    if(list.value!==path||entries.get(path)?.current!==item){
      updateLibrary();
      status.textContent=l("Dialog oder Variante geändert. Erneut wählen.","Line or variant changed. Select again.");
    }else if(queue.has(path)){
      status.textContent=l("Dialog zuerst aus dem Stapel entfernen.","Remove this line from the batch first.");
    }else if(connection(item)==="conflict"||item.voice?.value){
      status.textContent=l("Einzelne Stimmdatei zuerst prüfen oder entfernen.","Check or remove the individual voice file first.");
    }else if(matches(item.binding,voice)&&connection(item)==="ready"){
      status.textContent=l("Diese Stimme ist bereits zugewiesen.","This voice is already assigned.");
    }else{
      assignMatches(voice,[[path,item]],item.binding,0,true);
      return;
    }
    status.focus();
  }
  function useProjectVoice(binding){
    const voice=connectedVoice(binding);
    if(voice){
      if(shared.useConnected(voice)===false)return;
      group.open=shared.panel.open=true;
      const locked=queue.size&&!matches(queueVoice,voice);
      status.textContent=voiceLabel(voice)+(locked?
        l(" · Stapel pausiert. Wechsel bestätigen."," · Batch paused. Confirm the switch."):
        l(" · Als Stapelstimme geladen."," · Loaded as batch voice."));
      (locked?voiceNotice:counter).focus();
    }
  }
  function appendPages(parent,items,render,moreText){
    let offset=0;
    const more=button(moreText,appendPage);
    function appendPage(){
      const advance=offset>0,page=items.slice(offset,offset+40).map(render);
      more.remove();
      parent.append(...page);
      offset+=page.length;
      if(offset<items.length)parent.append(more);
      if(advance){
        const first=page[0];
        (first?.querySelector("summary")||first)?.focus();
      }
    }
    appendPage();
  }
  let roleGroups=[];
  function releaseRolePlayers(){
    for(const audio of roles.querySelectorAll("audio[src]"))setVoicePreview(audio);
    for(const group of roleGroups)delete group.refreshTarget;
  }
  function filterRoles(){
    releaseRolePlayers();
    roles.replaceChildren();
    const term=normalized(roleSearch.value),mode=roleFilter.value;
    const results=roleGroups.filter(group=>(mode==="all"||group[mode]>0)&&
      (!term||normalized(group.binding.role).includes(term)||group.binding.key.includes(term)));
    clearRoles.disabled=!roleSearch.value&&mode==="all";
    roleCount.textContent=results.length+" / "+roleGroups.length+l(" Rollen"," roles");
    if(!roleGroups.length)roles.textContent=l("Noch keine Rollen zugewiesen.","No roles assigned yet.");
    else if(!results.length)roles.textContent=l("Keine passende Rolle. Stimmfilter prüfen.","No matching role. Check voice filters.");
    else appendPages(roles,results,roleRow,l("Weitere Rollen","More roles"));
  }
  function voiceId(binding){return binding.key+":"+binding.role;}
  function otherTargets(extra){
    if(!extra)return "";
    return " · "+extra.count+l(" in anderen Varianten"," in other variants")+" ("+
      [...extra.folders].slice(0,3).map(index=>folderTitle(index)).join(", ")+
      (extra.folders.size>3?", +"+(extra.folders.size-3):"")+")";
  }
  function updateLibrary(){
    if(lineVoice){
      activeVoice.textContent=l("Nur Dialoge von ","Only lines for ")+voiceLabel(lineVoice)+" · "+
        (sameResults()?list.options.length:l("Treffer veraltet. Unter „Suchen und filtern“ aktualisieren.",
          "Results outdated. Refresh under Search and filter."));
    }
    if(!library.open){
      includeOtherVoices.checked=false;includeOtherVoices.onchange=null;
      releaseRolePlayers();return;
    }
    const groups=new Map(),names=new Map();
    const extras=new Map();
    let cast,additional=0;
    try{cast=sample.value;}catch{}
    for(const [path,{current:item,options}] of entries){
      for(const other of options){
        if(other===item||!other.binding||connection(other)!=="missing")continue;
        additional++;
        const id=voiceId(other.binding);
        if(!extras.has(id))extras.set(id,{count:0,folders:new Set()});
        const extra=extras.get(id);
        extra.count++;extra.folders.add(other.index);
      }
      if(!item.binding)continue;
      const id=voiceId(item.binding);
      if(!groups.has(id)){
        groups.set(id,{binding:item.binding,paths:[],ready:0,missing:0,conflict:0});
        names.set(item.binding.role,(names.get(item.binding.role)||0)+1);
      }
      const group=groups.get(id),state=connection(item);
      group.paths.push({path,state});group[state]++;
    }
    roleGroups=Array.from(groups.values());
    let activeMatches=0;
    for(const group of roleGroups){
      group.extra=extras.get(voiceId(group.binding));
      group.ambiguous=names.get(group.binding.role)>1;
      if(matches(group.binding,cast))activeMatches+=group.missing;
    }
    filterRoles();
    otherScope.hidden=!additional;
    if(!additional)includeOtherVoices.checked=false;
    otherCount.textContent=l("Auch nicht gewählte Varianten verbinden","Also connect unselected variants")+" (+"+additional+")";
    function refreshScope(){
      const otherMatches=includeOtherVoices.checked&&cast&&extras.get(voiceId(cast));
      const possible=activeMatches+(otherMatches?.count||0);
      samples.disabled=!includeOtherVoices.checked&&!roleGroups.some(group=>group.missing);
      association.textContent=cast?voiceLabel(cast)+" · "+possible+
        (possible===1?l(" passender offener Dialog"," matching unconnected line"):l(" passende offene Dialoge"," matching unconnected lines"))+
        otherTargets(otherMatches):"";
      attach.disabled=!possible;
      for(const group of roleGroups)group.refreshTarget?.();
    }
    includeOtherVoices.onchange=refreshScope;
    refreshScope();
  }
  function roleRow(group){
    const {binding,paths,ready,missing,extra,conflict,ambiguous}=group;
    const labels={ready:l("Verbunden","Connected"),missing:l("Probe fehlt","Sample needed"),conflict:l("Auswahl prüfen","Check selection")};
      const variant=ambiguous?" · "+paths[0].path+" · "+binding.key.slice(0,8):"";
      const heading=binding.role+variant+" · "+ready+"/"+paths.length+l(" verbunden"," connected")+
        (conflict?" · "+conflict+" "+labels.conflict:"");
      const row=el("details",{},el("summary",{},heading));
      let player;
      row.ontoggle=()=>{
        if(!row.isConnected||!library.open)return;
        if(!row.open){
          if(player)setVoicePreview(player);
          return;
        }
        const voice=ready?connectedVoice(binding):null;
        if(ready&&!voice)return;
        if(player)setVoicePreview(player,voice);
        if(row.childElementCount!==1)return;
        row.append(button(l("Nur Dialoge dieser Stimme anzeigen","Show only this voice’s lines"),()=>showVoiceLines(binding)));
        if(ready){
          player=el("audio",{controls:true,preload:"none","aria-label":l("Stimmprobe · ","Voice sample · ")+voiceLabel(voice)});
          setVoicePreview(player,voice);
          row.append(el("small",{},voice.reference.words),player,saveConnectedVoice(l,voice));
          if(missing||extra){
            const reuse=button("",()=>attachVoice(connectedVoice(binding)));
            group.refreshTarget=()=>{
              const others=includeOtherVoices.checked&&extra;
              const count=missing+(others?.count||0);
              reuse.hidden=!count;
              reuse.textContent=count?l("Diese Probe für offene Dialoge verwenden · ","Use this sample for unconnected lines · ")+
                count+otherTargets(others):"";
            };
            group.refreshTarget();row.append(reuse);
          }
          const path=list.value,item=entries.get(path)?.current;
          if(item&&/\.wav$/i.test(path))row.append(button(
            l("Diesem Dialog zuweisen · ","Assign to this line · ")+path,()=>assignProjectVoice(binding,path,item)));
          row.append(button(l("Als Stapelstimme verwenden","Use as batch voice"),()=>useProjectVoice(binding)));
        }
        row.append(button(l("Rolle für Stapel auswählen","Select role for batch"),()=>selectRole(binding,variant)),
          button(l("Sichtbare Dialoge mit Stapelstimme umbesetzen","Reassign visible lines to batch voice"),()=>selectRole(binding,variant,true)));
        appendPages(row,paths,({path,state})=>button(path+" · "+labels[state],()=>jump(path)),l("Weitere Dialoge","More lines"));
      };
      return row;
  }
  function batchIssue(path,index,message,source=false){
    queuePage=Math.floor(index/pageSize);
    jump(path);
    focusLine=edit.querySelector(source?".mod-source":".mod-target");
    const hint=el("small",{className:"mod-batch-issue",id:"issue-"+crypto.randomUUID()},message);
    focusLine.parentElement.after(hint);
    focusLine.setAttribute("aria-describedby",hint.id);
    const input=focusLine;
    input.addEventListener("input",()=>{
      input.removeAttribute("aria-describedby");hint.remove();
    },{once:true});
    return Error(path+" · "+message);
  }
  const batch=button(l("Auswahl neu vertonen","Render selection"),()=>run(async()=>{
    const cast=shared.value;
    if(!matches(queueVoice,cast)||!queue.size)throw Error(l("Stimme und Dialoge auswählen.","Choose a voice and lines."));
    const jobs=[...queue];
    for(const [index,[path,item]] of jobs.entries()){
      if(entries.get(path)?.current!==item)throw Error(l("Variante erneut wählen","Reselect variant")+" · "+path);
      if(!validDialogue(item.source,item.target)){
        const message=!item.source?.trim()||!item.target?.trim()?l("Beide Texte ausfüllen","Fill both texts"):
          l("Text ohne Steuerzeichen oder Klammern < > [ ] eingeben","Enter text without control characters or < > [ ]");
        throw batchIssue(path,index,message,!validLine(item.source));
      }
    }
    stopping=false;stop.disabled=stop.hidden=currentJob.hidden=false;
    offerStop(stop);
    let done=0;
    try{
      for(const [path,item] of jobs){
        if(stopping||!controls.isConnected)break;
        currentJob.textContent=cast.role+" · "+(done+1)+"/"+jobs.length+" · "+path;
        try{await record(item,cast);}
        catch(e){
          const progress=done+"/"+jobs.length+l(" vertont. Beim nächsten Start geht es hier weiter.",
            " rendered. The next batch starts here.");
          throw batchIssue(path,0,e.message+" · "+progress);
        }
        queue.delete(path);done++;
        if(list.value===path)show();
        else{refresh();overview();}
      }
      status.textContent=cast.role+" · "+done+"/"+jobs.length+l(" vertont. Vor Export anhören."," rendered. Listen before exporting.");
    }finally{stop.hidden=currentJob.hidden=true;}
  }));
  const group=el("details",{className:"mod-cast stack"},el("summary",{},l("Mehrere Dialoge neu besetzen","Recast multiple lines")),
    el("small",{},l("Zuerst eine Rollenstimme laden. Dann die gewünschten Dialoge markieren. Ein Stimmwechsel erfordert eine Bestätigung.",
      "Load a role voice first, then select lines. Changing the voice requires confirmation.")),shared.panel,
    voiceNotice,replaceVoice,planning,
    el("small",{},l("Nur sichtbare Export-WAVs mit beiden Texten. Unbesetzte Treffer haben keine Stimme oder Aufnahme.",
      "Only visible WAVs included in export with both texts. Unassigned matches have no voice or takes.")),
    queueVisible,
    el("small",{},l("Offen sind Dialoge der geladenen Stimme ohne Aufnahme oder mit abweichendem Text oder anderer Stimme. Aufnahmen ohne Kennung einzeln prüfen.",
      "For this voice, select missing takes and those with changed text or voice. Review takes without an ID individually.")),
    queuePending,counter,clearQueue,pages,selected,batch);
  const mark=el("input",{type:"checkbox",onchange:()=>{
    const path=list.value;
    if(mark.checked)queue.set(path,entries.get(path).current);
    else queue.delete(path);
    refresh();
  }});
  const markLabel=el("span",{});
  function refresh(){
    previewChanges();
    let voice;
    try{voice=shared.value;}catch{voice=null;}
    if(!queue.size){queueVoice=null;resumeLinks=false;}
    else if(voice&&(!queueVoice||(!queueVoice.role&&queueVoice.key===voice.key)))bindQueue(voice);
    const locked=queue.size&&!matches(queueVoice,voice);
    clearQueue.hidden=!queue.size;
    replaceVoice.hidden=!locked||!voice;
    voiceNotice.hidden=!locked;
    voiceNotice.textContent=locked?l("Stapel pausiert. Bisherige Stimme laden","Batch paused. Load the original voice")+" · "+
      voiceLabel(queueVoice)+(voice?" · "+l("oder Wechsel bestätigen","or confirm the switch")+" · "+voiceLabel(voice):""):"";
    if(locked)voice=null;
    plan.disabled=queuePending.disabled=queueVisible.disabled=mark.disabled=!voice;mark.checked=queue.has(list.value);
    markLabel.textContent=voice?l("Zum Stapel für ","Add to batch for ")+voice.role:l("Zuerst unten eine Rollenstimme laden","Load a batch voice below first");
    selected.replaceChildren();
    queuePage=Math.min(queuePage,Math.max(0,Math.ceil(queue.size/pageSize)-1));
    const start=queuePage*pageSize,end=Math.min(start+pageSize,queue.size);
    pages.hidden=queue.size<=pageSize;
    previousPage.disabled=!start;nextPage.disabled=end===queue.size;
    range.textContent=pages.hidden?"":(start+1)+"–"+end+" / "+queue.size;
    let position=0;
    for(const [path,item] of queue){
      if(position>=end)break;
      if(position++<start)continue;
      const link=button(path+" · "+(item.target||l("Text fehlt","Missing text")),()=>{
        jump(path);
      });
      selected.append(el("div",{className:"stack"},link,
        button(l("Entfernen","Remove"),()=>{queue.delete(path);refresh();counter.focus();},
          {"aria-label":l("Entfernen · ","Remove · ")+path})));
    }
    const assigned=queueVoice||voice;
    counter.textContent=(assigned?.role?assigned.role+" · ":"")+queue.size+l(" ausgewählt"," selected");
    batch.disabled=!voice||!queue.size;
    entries.get(list.value)?.current.describeVoice?.();
  }
  const renderDevice=speechDevice(l);
  async function record(item,cast,single=false){
    const {raw,late}=await renderWav(request,l,item.file,item.source,item.target,cast,renderDevice.value);
    if(cast){
      item.binding={role:cast.role,key:cast.key};
      if(item.voice&&!single){
        item.voice.clear();delete item.voice;delete item.describeVoice;
      }
      item.linked=cast;
    }
    if(item.take)item.previous=item.take;
    item.take={raw,late,name:cast?.role||l("Originalstimme","Original voice"),voiceKey:cast?.key??null,
      source:item.source,target:item.target};
  }
  function takeLabel(take,withText=false){
    // The next voice assignment can change independently of either recording.
    const name=take.voiceKey===null?l("Originalstimme","Original voice"):take.name;
    const id=take.voiceKey===undefined?l("Stimmkennung unbekannt","Voice ID unknown"):take.voiceKey?.slice(0,8);
    return [name,withText?take.target:"",id].filter(Boolean).join(" · ");
  }
  function stale(item){
    return item.take&&(item.source!==item.take.source||item.target!==item.take.target);
  }
  let stopTimer,following=false;
  function offerStop(control){
    // Avoid moving the page for brief operations or taking focus back from another panel.
    clearTimeout(stopTimer);
    stopTimer=setTimeout(()=>{
      if(control.disabled||!control.getClientRects().length||
         (document.activeElement!==document.body&&document.activeElement!==control))return;
      control.focus({preventScroll:true});
      control.scrollIntoView({block:"center",behavior:"instant"});
      following=true;
    },350);
  }
  async function run(action){
    if(busy)return;
    busy=controls.disabled=true;status.textContent="";
    try{await action();}
    catch(e){status.textContent=e.name==="AbortError"?l("Abgebrochen","Cancelled"):e.message;}
    finally{
      clearTimeout(stopTimer);
      busy=controls.disabled=false;
      scheduleGuard();
      if(following&&status.textContent&&document.activeElement===document.body)status.focus();
      following=false;
      if(focusLine){focusLine.focus();focusLine=null;}
      if(openIssue){openIssue=false;edit.querySelector(".edit-mod-text")?.click();}
    }
  }
  function privateFileMessage(data){
    if(data?.format===voiceFormat)return l(
      "SAID-Stimmdatei im Mod-Ordner. Stimmproben separat unter „Projektstimmen“ laden.",
      "SAID voice file inside the mod folder. Load samples separately under Project voices.");
    if(data?.schema===schema||data?.schema===selectionSchema||data?.format===archiveFormat)return l(
      "SAID-Projektdatei im Mod-Ordner. Die Sicherung separat über „Projektdatei laden“ öffnen.",
      "SAID project file inside the mod folder. Open the backup separately with Load project file.");
    return "";
  }
  async function checkPrivateFile(file){
    // SAID writes the discriminator first, even for large files renamed to plain .json.
    const headerSize=192,header=await file.slice(0,headerSize).text();
    if(/\.saidmod$/i.test(file.name)&&header.includes('{"format":"'+archiveFormat+'"'))
      return privateFileMessage({format:archiveFormat});
    const tag=/^\s*\{\s*"(schema|format)"\s*:\s*"([^"]+)"/.exec(header);
    if(tag){
      const message=privateFileMessage({[tag[1]]:tag[2]});
      if(message)return message;
    }
    // Also recognize reordered voice JSON without decoding its audio.
    if(file.size<=voiceFileLimit&&/\.json$/i.test(file.name)&&/^\s*(?:\{|$)/.test(header)){
      const text=file.size<=headerSize?header:await file.text();
      if(text.includes("SAID-")||/\.voice\.json$/i.test(file.name)){
        try{return privateFileMessage(JSON.parse(text));}catch{/* Unrecognized input stays byte-preserved. */}
      }
    }
    return "";
  }
  async function add(){
    const root=await window.showDirectoryPicker({mode:"read"});
    if(pending&&pending.names[roots.length]!==root.name)
      throw Error(l("Erwarteter Ordner","Expected folder")+" · "+pending.names[roots.length]);
    for(const old of roots)if(await old.isSameEntry(root))throw Error(l("Schon geöffnet","Already open"));
    const incoming=new Map(),names=new Map();
    let active="",nextReport=0;
    function checkImport(path){
      if(stopping||!controls.isConnected)throw Error(l("Import gestoppt. Arbeitskopie unverändert.","Import stopped. Working copy unchanged."));
      active=path;
      const now=performance.now();
      if(now>=nextReport){
        fileInfo.textContent=l("Einlesen","Reading")+" · "+root.name+" · "+incoming.size+l(" Dateien"," files")+" · "+path;
        nextReport=now+150;
      }
    }
    function reserve(path,kind){
      const key=path.normalize().toLowerCase(),tag=kind+":"+path;
      if(names.has(key)&&names.get(key)!==tag)throw Error(unsafe+" · "+path);
      names.set(key,tag);
    }
    for(const path of entries.keys()){
      const parts=path.split("/");
      parts.forEach((v,i)=>reserve(parts.slice(0,i+1).join("/"),i===parts.length-1?"file":"directory"));
    }
    async function walk(dir,prefix){
      checkImport(prefix);
      for await(const h of dir.values()){
        const path=prefix+h.name;
        checkImport(path);
        if(h.name.toLowerCase()===incomplete.toLowerCase())
          throw Error(l("Unvollständiger SAID-Export. Vollständigen Ordner wählen.","Incomplete SAID export. Choose a completed folder.")+" · "+path);
        if(!h.name||/[\\/:*?"<>|\x00-\x1f]|[. ]$/.test(h.name)||/^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(h.name))throw Error(unsafe+" · "+path);
        reserve(path,h.kind);
        if(h.kind==="directory")await walk(h,path+"/");
        else incoming.set(path,{file:await h.getFile(),index:roots.length});
      }
    }
    beginTransfer(l("Import stoppen","Stop import"));
    progress.hidden=false;progress.removeAttribute("value");
    try{
      await walk(root,"");
      for(const [path,item] of incoming){
        if(!/\.(?:json|saidmod)$/i.test(path))continue;
        checkImport(path);
        const message=await checkPrivateFile(item.file);
        if(message)throw Error(message+" · "+path);
      }
      checkImport(active);
    }catch(error){
      if(error instanceof DOMException){
        const cause=error.name==="NotAllowedError"?l("Zugriff verweigert","Access denied"):
          error.name==="NotFoundError"?l("Nicht mehr vorhanden","No longer available"):l("Nicht lesbar","Unable to read");
        throw Error([cause,root.name+"/"+active,l("Arbeitskopie unverändert.","Working copy unchanged.")].join(" · "));
      }
      throw error;
    }finally{transfer.hidden=true;}
    if(!incoming.size)throw Error(l("Keine Dateien","No files"));
    if(pending){
      const expected=pending.files[roots.length];
      for(const path of expected.keys())if(!incoming.has(path))
        throw Error(wrong+" · "+l("Datei fehlt","Missing file")+" · "+path);
      const checks=[];
      for(const [path,item] of incoming){
        checkMetadata(path,item,expected);
        if(expected.get(path).hash)checks.push([path,item]);
      }
      if(checks.length)await projectCheck(async()=>{
        for(const [i,[path,item]] of checks.entries()){
          const hash=expected.get(path).hash;
          if(hash!==await projectSource(item,path,i,checks.length,hash))throw Error(wrong+" · "+path);
          pending.verified.add(item);
        }
      });
    }
    roots.push(root);
    updateSourcePolicy();
    mix.hidden=roots.length<2;
    mixSource.append(el("option",{value:String(roots.length-1),selected:true},roots.length+" · "+root.name));
    for(const [path,item] of incoming){
      if(!entries.has(path)){
        entries.set(path,{options:[],current:item});
      }
      entries.get(path).options.push(item);
    }
    addFolderLabel(roots.length-1);
    refreshLabels();
    if(pending){
      guide();
      if(roots.length===pending.names.length&&!pending.state.queue.length)await applyPending();
    }else{editor.hidden=archive.hidden=backup.hidden=false;save.disabled=false;overview();browse();}
  }
  const textPath=/\.(txt|tsv|csv|srt|vtt|ini|json)$/i;
  const invalidText=/[\0\ud800-\udfff]/u;
  function invalidBody(body,bom){
    return invalidText.test(body)||(!bom&&body.startsWith("\ufeff"));
  }
  function encodeModText(body,bom,newline){
    return bom+body.replace(/\n/g,newline);
  }
  async function readModText(file){
    if(file.size>4000000)throw Error();
    const original=new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());
    const newline=original.match(/\r\n?|\n/)?.[0]||"\n";
    if(invalidText.test(original)||encodeModText(original.replace(/\r\n?/g,"\n"),"",newline)!==original)throw Error();
    return {original,bom:original.startsWith("\ufeff")?"\ufeff":"",newline};
  }
  // Keep the search local. A repeated subtitle or a blank line cannot identify a gap.
  function textDifference(a,b,[i,j,left,right]=[0,0,1,1]){
    function line(text,at){
      const end=text.indexOf("\n",at);
      return text.slice(at,end<0?text.length:end);
    }
    while(i<=a.length&&j<=b.length){
      const x=line(a,i),y=line(b,j);
      if(x!==y)break;
      i+=x.length+1;j+=y.length+1;left++;right++;
    }
    if(i>a.length&&j>b.length)return null;
    const result={left,right};
    if(i>=a.length||j>=b.length){
      // Include the preceding separator only when one side ended without it.
      const separator=i>a.length||j>b.length?1:0;
      result.a=[i-separator,a.length];result.b=[j-separator,b.length];
      result.gap=separator?(i>a.length?"insert":"remove"):(i===a.length?"insert":"remove");
      result.next=[a.length+1,b.length+1,left,right];
      return result;
    }
    function windowAt(text,at){
      const unique=new Map(),rows=[];
      while(at<=text.length&&rows.length<64){
        const value=line(text,at);
        if(value.trim())unique.set(value,unique.has(value)?-1:rows.length);
        rows.push({at,value});at+=value.length+1;
      }
      return {unique,rows,end:at>text.length};
    }
    const x=windowAt(a,i),y=windowAt(b,j);
    let m=x.rows.length,n=y.rows.length;
    for(const [text,u] of x.unique){
      const v=y.unique.get(text);
      if(u>=0&&v>=0&&u+v<m+n){m=u;n=v;}
    }
    const crossing=x.rows.slice(0,m).some(row=>y.unique.has(row.value))||
      y.rows.slice(0,n).some(row=>x.unique.has(row.value));
    if(!crossing&&(m===0||n===0)){
      const ai=x.rows[m].at,bj=y.rows[n].at;
      result.a=[i,ai];result.b=[j,bj];result.gap=m===0?"insert":"remove";
      result.next=[ai,bj,left+m,right+n];
    }else{
      result.a=[i,i+x.rows[0].value.length];result.b=[j,j+y.rows[0].value.length];
      result.uncertain=crossing||m!==n||m===x.rows.length&&!(x.end&&y.end);
      if(!result.uncertain&&m===1){
        if(!x.rows[0].value)result.gap="fill";
        else if(!y.rows[0].value)result.gap="clear";
      }
      result.next=[result.a[1]+1,result.b[1]+1,left+1,right+1];
    }
    return result;
  }
  // Session only. Paths and even edited text can be identical across variants.
  let textTransfers=new WeakMap();
  function compareText(path,row,item,box,columns,stamp){
    const choices=[];
    for(const variant of row.options){
      if(variant===item||variant.file.size>4000000)continue;
      if(variant.text!==undefined)choices.push({variant,edited:true});
      choices.push({variant,edited:false});
    }
    if(!choices.length)return;
    const select=el("select",{}),hint=el("small",{"aria-live":"polite"});
    const reference=el("textarea",{rows:8,readOnly:true,spellcheck:false});
    const title=el("span",{}),other=field(title,reference);
    const panel=el("details",{className:"stack"},el("summary",{},l("Textvarianten vergleichen","Compare text variants")),
      field(l("Vergleich aus Ordner","Compare from folder"),select),hint);
    let serial=0;
    refreshComparison=()=>{
      const index=Math.max(0,select.selectedIndex);
      select.replaceChildren(...choices.map(({variant,edited},i)=>el("option",{value:String(i),selected:i===index},
        folderTitle(variant.index)+(edited?l(" · Bearbeitet"," · Edited"):l(" · Original"," · Original")))));
      title.textContent=l("Nur lesen · ","Read only · ")+select.selectedOptions[0].textContent;
    };
    let difference;
    const mark=button(l("Erste abweichende Zeile markieren","Select first differing line"),()=>findDifference());
    const next=button(l("Nächste Abweichung","Next difference"),()=>findDifference(difference?.next),{hidden:true});
    const gap=button("",()=>transfer(true),{hidden:true});
    function resetComparison(){
      difference=null;next.hidden=gap.hidden=true;
    }
    function findDifference(from){
      resetComparison();
      difference=textDifference(box.value,reference.value,from);
      if(!difference){
        for(const field of [box,reference])field.setSelectionRange(field.selectionEnd,field.selectionEnd);
        hint.textContent=from?l("Keine weitere Abweichung.","No further difference."):l("Texte sind gleich.","Texts match.");
        mark.focus();return;
      }
      const {a,b,left,right,gap:kind,uncertain}=difference;
      box.focus();box.setSelectionRange(a[0],uncertain?a[0]:a[1]);
      reference.focus();reference.setSelectionRange(b[0],uncertain?b[0]:b[1]);
      next.hidden=Boolean(uncertain);
      if(kind){
        gap.hidden=false;
        gap.textContent={
          insert:l("Fehlende Zeilen einfügen","Insert missing lines"),
          remove:l("Zusätzliche Zeilen entfernen","Remove extra lines"),
          fill:l("Leerzeile füllen","Fill blank line"),
          clear:l("Zeileninhalt leeren","Clear line contents")
        }[kind];
      }
      hint.textContent=(from?l("Abweichung · Zeile ","Difference · line "):l("Erste Abweichung · Zeile ","First difference · line "))+left+
        l(" · Vergleichszeile "," · Compared line ")+right+
        (kind==="fill"?l(" · Leerzeile in Arbeitskopie"," · Blank line in working copy"):
          kind==="clear"?l(" · Leerzeile im Vergleich"," · Blank line in comparison"):
          kind==="insert"?l(" · Nur im Vergleich"," · Only in comparison"):kind==="remove"?l(" · Nur in Arbeitskopie"," · Only in working copy"):
          uncertain?l(" · Zuordnung unklar. Text selbst markieren."," · Uncertain match. Select the text manually."):"");
    }
    const forget=()=>{textTransfers.delete(item);undo.hidden=true;};
    const undo=button(l("Textübernahme rückgängig machen","Undo text transfer"),()=>{
      if(stamp!==generation)return;
      const previous=textTransfers.get(item);
      if(!previous||item.text!==previous.after){forget();return;}
      box.setRangeText(previous.removed,previous.start,previous.stop,"select");
      forget();resetComparison();box.oninput();box.focus();
      hint.textContent=l("Textübernahme zurückgenommen.","Transfer undone.");
    },{hidden:!textTransfers.has(item)});
    const apply=button(l("Markierten Text übernehmen","Replace selected text"),()=>transfer(false));
    function transfer(useGap){
      if(stamp!==generation)return;
      const start=box.selectionStart,end=box.selectionEnd;
      const picked=reference.value.slice(reference.selectionStart,reference.selectionEnd);
      const unchanged=difference&&start===difference.a[0]&&end===difference.a[1]&&
        reference.selectionStart===difference.b[0]&&reference.selectionEnd===difference.b[1];
      if(useGap&&(!unchanged||!difference.gap)){
        resetComparison();hint.textContent=l("Auswahl geändert. Abweichung erneut markieren.","Selection changed. Locate the difference again.");return;
      }
      if(!useGap&&(!picked||start===end)){
        hint.textContent=l("In beiden Texten eine Stelle markieren.","Select a passage in both texts.");return;
      }
      if(picked===box.value.slice(start,end)){hint.textContent=l("Markierungen sind gleich.","Selections match.");return;}
      if(!confirm([path,select.selectedOptions[0].textContent+" → "+folderTitle(item.index),
        useGap?gap.textContent+"? · "+l("Zeile ","Line ")+difference.left:
          l("Nur den markierten Text der Arbeitskopie ersetzen?","Replace only the selected working-copy text?")].join("\n")))return;
      const removed=box.value.slice(start,end);
      box.setRangeText(picked,start,end,"select");
      resetComparison();box.focus();
      if(box.oninput()===false)return;
      textTransfers.set(item,{removed,start,stop:start+picked.length,after:item.text});
      undo.hidden=false;
      hint.textContent=l("Markierung übernommen.","Selection transferred.");
    }
    async function load(){
      const id=++serial;
      resetComparison();
      other.remove();mark.disabled=apply.disabled=true;hint.textContent="";
      if(!panel.open)return;
      refreshComparison();
      const {variant,edited}=choices[select.selectedIndex];
      try{
        const value=edited?variant.text:(await readModText(variant.file)).original;
        if(id!==serial||stamp!==generation||!panel.open)return;
        reference.value=value.replace(/^\ufeff/,"");
        reference.setSelectionRange(0,0);
        columns.append(other);mark.disabled=apply.disabled=false;
        hint.textContent=l("In beiden Texten eine Stelle markieren.","Select a passage in both texts.");
      }catch{
        if(id===serial&&stamp===generation)hint.textContent=l("Vergleich nicht lesbar. UTF-8 und Zeilenenden prüfen.",
          "Comparison unavailable. Check UTF-8 and line endings.");
      }
    }
    box.addEventListener("input",()=>{forget();resetComparison();hint.textContent="";});
    select.onchange=panel.ontoggle=load;
    panel.append(mark,next,gap,apply,undo);
    edit.append(panel);
  }
  let refreshComparison;
  function release(){
    refreshComparison=null;
    for(const audio of edit.querySelectorAll("audio"))audio.pause();
    if(previewUrl){URL.revokeObjectURL(previewUrl);previewUrl=null;}
  }
  function show(){
    refresh();overview();release();
    const stamp=++generation,path=list.value,row=entries.get(path),item=row.current;
    include.checked=!excluded.has(path);
    variants.replaceChildren(...row.options.map(v=>el("option",{value:String(v.index),selected:v===item},
      folderTitle(v.index))));
    edit.replaceChildren();
    if(textPath.test(path)&&item.file.size<=4000000){
      const open=button(l("Text korrigieren","Edit text"),async()=>{
        open.disabled=true;
        try{
          const {original,bom,newline}=await readModText(item.file);
          if(stamp!==generation)return;
          const box=el("textarea",{rows:8,value:(item.text??original).replace(/^\ufeff/,"")});
          const problem=el("small",{"aria-live":"polite"});
          let timer;
          function validate(select=false){
            clearTimeout(timer);
            if(stamp!==generation)return;
            const issue=jsonIssue(path,item.text);
            problem.textContent=issue?.message||"";
            box.setAttribute("aria-invalid",String(!!issue));
            if(select&&issue&&issue.offset!==null)
              box.setSelectionRange(issue.offset,Math.min(issue.offset+1,box.value.length));
          }
          const revert=button(l("Originaltext wiederherstellen","Restore original text"),()=>{
            if(!confirm(l("Bearbeiteten Text dieser Datei verwerfen?","Discard the edited text of this file?")))return;
            box.value=original.slice(bom.length);box.dispatchEvent(new Event("input"));validate();box.focus();
          });
          revert.disabled=item.text===undefined;
          box.oninput=()=>{
            const wasEdited=item.text!==undefined;
            if(invalidBody(box.value,bom)){
              clearTimeout(timer);
              box.value=(item.text??original).slice(bom.length);
              problem.textContent=l("Einfügung verworfen. Ungültiges Zeichen oder zusätzliche UTF-8-Kennung am Textanfang.",
                "Insertion discarded. Invalid character or extra UTF-8 BOM at the start.");
              return false;
            }
            const text=encodeModText(box.value,bom,newline);
            item.text=text===original?undefined:text;
            revert.disabled=item.text===undefined;
            clearTimeout(timer);timer=setTimeout(validate,250);
            previewChanges();
            if(wasEdited!==(item.text!==undefined))overview();
          };
          const columns=el("div",{className:"mod-text-columns"},field(l("Arbeitskopie · UTF-8","Working copy · UTF-8"),box));
          edit.replaceChildren(columns,problem,revert);
          compareText(path,row,item,box,columns,stamp);
          box.focus();validate(true);
        }catch{if(stamp===generation)status.textContent=l("Lesbare UTF-8-Datei mit einheitlichen Zeilenenden wählen.","Choose readable UTF-8 with consistent line breaks.");}
      });
      open.classList.add("edit-mod-text");edit.append(open);
    }
    if(/\.wav$/i.test(path)){
      const src=el("input",{className:"mod-source",type:"text",maxLength:400,value:item.source||"",oninput:()=>{item.source=src.value;}});
      const dst=el("input",{className:"mod-target",type:"text",maxLength:400,value:item.target||"",oninput:()=>{item.target=dst.value;}});
      function unqueueVoice(){
        if(queue.get(path)!==item)return;
        queue.delete(path);refresh();
        status.textContent=l("Stimmwahl geändert. Dialog aus dem Stapel entfernt.","Voice selection changed. Line removed from batch.")+" · "+path;
      }
      const voice=item.voice??=roleVoice(l,reason=>{
        if(reason==="clear")delete item.linked;
        let selected;
        try{selected=item.voice.value;}catch{}
        if(!busy&&(selected||reason==="clear"))unqueueVoice();
        if(selected&&!item.binding)item.binding={role:selected.role,key:selected.key};
        if(matches(item.binding,selected))item.linked=selected;
        item.describeVoice?.();updateLibrary();previewChanges();
      });
      const identity=el("small",{"aria-live":"polite"});
      const original=button(l("Originalstimme verwenden","Use original voice"),()=>{
        delete item.binding;delete item.linked;voice.clear();item.describeVoice();
      });
      const replace=button(l("Neue Stimme zuweisen","Assign new voice"),()=>{
        const selected=voice.value;
        if(!selected)return;
        unqueueVoice();
        item.binding={role:selected.role,key:selected.key};item.linked=selected;
        item.describeVoice();updateLibrary();previewChanges();
      });
      function selectedVoice(){
        if(queue.get(path)===item){
          const cast=shared.value;
          if(!matches(queueVoice,cast))throw Error(l("Stapel pausiert. Rollenstimme prüfen.","Batch paused. Check the batch voice."));
          return cast;
        }
        const selected=voice.value;
        if(item.binding){
          const cast=selected||item.linked;
          if(!matches(item.binding,cast))
            throw Error(l("Passende Stimme laden oder ausdrücklich neu zuweisen","Load the matching voice or explicitly reassign")+" · "+item.binding.role);
          return cast;
        }
        return selected;
      }
      item.describeVoice=()=>{
        original.hidden=!item.binding;replace.hidden=true;
        const queued=queue.get(path)===item;
        render.disabled=queued&&batch.disabled;
        render.textContent=queued?l("Nur diesen Dialog mit Stapelstimme vertonen","Render only this line with the batch voice"):
          l("Diesen Dialog neu vertonen","Render this line");
        if(queued){
          identity.textContent=(render.disabled?l("Stapel pausiert · ","Batch paused · "):
            l("Nächste Aufnahme mit Stapelstimme · ","Next take with batch voice · "))+voiceLabel(queueVoice);
          return;
        }
        try{
          replace.hidden=!voice.value||matches(item.binding,voice.value);
          const cast=selectedVoice();
          identity.textContent=cast?l("Nächste Aufnahme mit ","Next take with ")+voiceLabel(cast):l("Nächste Aufnahme mit Originalstimme","Next take with original voice");
        }catch(e){identity.textContent=e.message;}
      };
      const audio=el("audio",{controls:true,preload:"none"});
      const current=el("small",{});
      const listen=el("select",{"aria-label":l("Hörvergleich","Compare takes")});
      const heard=el("small",{className:"mod-heard","aria-live":"polite"});
      const usePrevious=button(l("Vorige Aufnahme mit Text übernehmen","Restore previous take and text"),()=>{
        if(!item.previous||stale(item))return;
        if(!item.take&&(item.source!==item.previous.source||item.target!==item.previous.target)&&
           !confirm(l("Den noch nicht vertonten Text durch den Wortlaut der vorigen Aufnahme ersetzen?",
             "Replace the unrendered draft with the previous take's text?")))return;
        [item.take,item.previous]=[item.previous,item.take];
        src.value=item.source=item.take.source;
        dst.value=item.target=item.take.target;
        update();refresh();listen.focus();
        status.textContent=l("Aufnahme und Text übernommen. Die Stimme für die nächste Aufnahme bleibt gewählt.",
          "Take and text restored. The voice for the next recording stays selected.");
      });
      const returnActive=button(l("Aktive Variante anhören","Listen to active variant"),()=>{
        listen.value=item.take?"current":"original";audition();listen.focus();
      },{hidden:true});
      const compare=el("div",{className:"stack"},field(l("Nur anhören","Listen only"),listen),heard,returnActive,usePrevious);
      const choices=new Map();
      function describeAudition(){
        const {variant,take,slot}=choices.get(listen.value);
        const other=variant!==item;
        const parts=[];
        if(row.options.length>1)parts.push(folderTitle(variant.index));
        parts.push(take?takeLabel(take,true):variant.file.name);
        if(slot==="current"&&stale(variant))parts.push(l("Aufnahme veraltet","Outdated take"));
        if(other)parts.push(l("Bearbeitet wird ","Editing ")+folderTitle(item.index));
        heard.textContent=parts.join(" · ");
        returnActive.hidden=!other;
        reset.hidden=other||!item.take;
        usePrevious.hidden=other||slot!=="previous";
      }
      refreshComparison=()=>{
        for(const {option,variant,label} of choices.values())
          option.textContent=row.options.length>1?folderTitle(variant.index)+" · "+label:label;
        describeAudition();
      };
      function audition(){
        const {variant,take}=choices.get(listen.value);
        audio.pause();
        if(previewUrl)URL.revokeObjectURL(previewUrl);
        previewUrl=URL.createObjectURL(take?new Blob([take.raw],{type:"audio/wav"}):variant.file);
        audio.src=previewUrl;
        describeAudition();
      }
      listen.onchange=audition;
      const reset=button(l("Aufnahme zurücksetzen","Reset take"),()=>{
        if(item.previous&&!confirm(l("Zur Originaldatei zurückkehren? Die aktuelle Aufnahme bleibt als vorige Fassung erhalten und ersetzt den älteren Vergleich.",
          "Return to the original file? The current take will replace the previous comparison.")))return;
        if(item.take)item.previous=item.take;
        delete item.take;update();listen.focus();
      });
      function describe(){
        usePrevious.disabled=!!stale(item);
        current.textContent=stale(item)?l("Text geändert. Aufnahme erneuern oder zurücksetzen.","Text changed. Render again or reset the take."):
          item.take?l("Neue Aufnahme","New take")+" · "+takeLabel(item.take,true)+
            (item.take.late?l(" · Länge prüfen"," · Review timing"):""):l("Datei unverändert","File unchanged");
      }
      for(const box of [src,dst])box.addEventListener("input",()=>{describe();describeAudition();previewChanges();if(mark.checked)refresh();});
      function update(){
        describe();overview();
        choices.clear();
        for(const variant of [item,...row.options.filter(v=>v!==item)]){
          const add=(slot,label,take)=>{
            const value=variant===item?slot:variant.index+":"+slot;
            choices.set(value,{variant,take,slot,label,option:el("option",{value})});
          };
          if(variant.take)add("current",l("Aktuelle Aufnahme","Current take"),variant.take);
          add("original",l("Originaldatei","Original file"),null);
          if(variant.previous)add("previous",l("Vorige Aufnahme","Previous take"),variant.previous);
        }
        listen.replaceChildren(...Array.from(choices.values(),choice=>choice.option));
        refreshComparison();
        compare.hidden=choices.size<2;
        audition();
      }
      update();
      const render=button("",()=>run(async()=>{
        if(!validDialogue(src.value,dst.value))throw Error(l("Original und Ziel prüfen.","Check transcript and target."));
        const queued=queue.get(path)===item;
        const cast=selectedVoice();
        await record(item,cast,!queued);
        if(queued){queue.delete(path);show();}
        else{refresh();update();}
        if(item.take.late)status.textContent=l("Tempo und Länge prüfen","Review timing");
      }));
      item.describeVoice();
      edit.append(current,compare,audio,field(l("Originalwortlaut","Transcript"),src),field(l("Neuer Satz","New line"),dst),voice.panel,identity,replace,original,render,
        reset,
        el("label",{className:"inline"},mark,markLabel));
    }
  }
  list.onchange=show;
  variants.onchange=()=>{
    const row=entries.get(list.value);
    if(queue.delete(list.value))status.textContent=l("Andere Variante gewählt. Dialog aus dem Stapel entfernt.","Variant changed. Line removed from batch.");
    row.current=row.options.find(v=>String(v.index)===variants.value);show();
  };
  const progress=el("progress",{"aria-label":l("Dateifortschritt","File progress")});
  const fileInfo=el("small",{});
  const cancel=button("",()=>{
    stopping=true;cancel.disabled=true;
    fileInfo.textContent=l("Wird gestoppt …","Stopping …");
  });
  const transfer=el("div",{className:"stack",hidden:true},progress,fileInfo,cancel);
  function beginTransfer(label){
    stopping=false;transfer.hidden=cancel.disabled=false;
    cancel.textContent=label;fileInfo.textContent="";
    offerStop(cancel);
  }
  function differentVoice(item,binding=item.binding){
    const recorded=item.take?item.take.voiceKey:null;
    return recorded!==undefined&&recorded!==(binding?.key??null);
  }
  function exportVoiceInfo({current,next}){
    if(!next)return "";
    return l("Export mit ","Export with ")+
      (current.take?takeLabel(current.take):l("Original-WAV","original WAV"))+
      l(" · Nächste Aufnahme mit "," · Next take with ")+next;
  }
  function exportRows(){
    const rows=[];
    for(const [path,{current:item}] of entries){
      if(excluded.has(path))continue;
      const issue=jsonIssue(path,item.text);
      const outdated=stale(item);
      const draft=!item.take&&!!(item.source?.trim()||item.target?.trim());
      const binding=queue.get(path)===item?queueVoice:item.binding;
      const unknown=!!item.take&&item.take.voiceKey===undefined;
      const mismatch=differentVoice(item,binding);
      const next=unknown||mismatch?(binding?voiceLabel(binding):l("Originalstimme","Original voice")):"";
      rows.push({path,current:item,issue,outdated,draft,next,unknown,mismatch});
    }
    return rows;
  }
  const previewBody=el("div",{className:"stack"});
  const previewFilter=el("select",{onchange:showPreview},
    el("option",{value:"all"},l("Alle Exportdateien","All export files")),
    el("option",{value:"errors"},l("Vor Export korrigieren","Fix before export")),
    el("option",{value:"voices"},l("Abweichende Stimmen","Different voices")),
    el("option",{value:"unknown"},l("Aufnahmen ohne Stimmkennung","Takes without a voice ID")),
    el("option",{value:"drafts"},l("Dialoge ohne neue Aufnahme","Lines without new takes")));
  const preview=el("details",{className:"stack mod-preview",ontoggle:previewChanges},
    el("summary",{},l("Exportvorschau","Export preview")),
    field(l("Nur Vorschau filtern","Filter preview only"),previewFilter),previewBody);
  let previewTimer;
  function previewChanges(){
    scheduleGuard();
    clearTimeout(mixTimer);
    if(mix.open&&mixDetails.open)mixTimer=setTimeout(showMix,100);
    clearTimeout(previewTimer);
    if(preview.open)previewTimer=setTimeout(showPreview,100);
  }
  function showPreview(){
    clearTimeout(previewTimer);
    if(!preview.open)return;
    const rows=exportRows(),groups=roots.map(()=>[]);
    const mode=previewFilter.value;
    let drafts=0,errors=0,voices=0,unknown=0,shown=0;
    for(const row of rows){
      if(row.issue||row.outdated)errors++;
      if(row.draft)drafts++;
      if(row.mismatch)voices++;
      if(row.unknown)unknown++;
      if(mode==="voices"&&!row.mismatch||mode==="unknown"&&!row.unknown)continue;
      if(mode==="errors"&&!row.issue&&!row.outdated||mode==="drafts"&&!row.draft)continue;
      groups[row.current.index].push(row);shown++;
    }
    previewBody.replaceChildren(el("small",{},[
      rows.length+l(" Dateien im Export"," files included"),
      queue.size?queue.size+l(" im offenen Stapel"," still queued"):"",
      errors?errors+l(" vor Export korrigieren"," to fix before export"):"",
      voices?voices+l(" mit abweichender Stimme"," with a different voice"):"",
      unknown?unknown+l(" ohne Stimmkennung"," without a voice ID"):"",
      drafts?drafts+l(" Dialoge ohne neue Aufnahme"," lines without a new take"):""
    ].filter(Boolean).join(" · ")));
    if(!shown)previewBody.append(el("small",{},l("Keine Treffer in dieser Ansicht.","No matches in this view.")));
    groups.forEach((items,i)=>{
      if(!items.length)return;
      const group=el("details",{className:"stack"},el("summary",{},folderTitle(i)+" · "+items.length));
      group.ontoggle=()=>{
        if(!group.open||group.childElementCount!==1)return;
        appendPages(group,items,({path,current,issue,outdated,draft,next})=>{
          const label=issue?issue.message:outdated?l("Aufnahme veraltet","Outdated take"):
            draft?l("Nur Original-WAV · Text im Projekt","Original WAV only · text in project"):
            current.take?l("Neue Aufnahme","New take")+" · "+takeLabel(current.take):
            current.text!==undefined?l("Text korrigiert","Edited text"):l("Unverändert","Unchanged");
          const voiceInfo=exportVoiceInfo({current,next});
          const link=button([path,next&&!outdated?"":label,voiceInfo].filter(Boolean).join(" · "),()=>{
            jump(path);
            if(issue)edit.querySelector(".edit-mod-text")?.click();
          });
          return link;
        },l("Weitere Pfade","More paths"));
      };
      previewBody.append(group);
      if(mode!=="all")group.open=true;
    });
  }
  const save=button(l("Arbeitskopie separat exportieren","Export separate copy"),()=>run(async()=>{
    if(queue.size)throw Error(l("Stapel zuerst vertonen oder Auswahl entfernen.","Render or clear the selection first."));
    const outgoing=exportRows();
    if(!outgoing.length)throw Error(l("Mindestens einen Pfad für den Export auswählen.","Include at least one path for export."));
    for(const {path,issue,outdated} of outgoing){
      if(issue){
        jump(path);openIssue=true;
        throw Error(issue.message+" · "+path);
      }
      if(outdated){
        jump(path);
        throw Error(l("Aufnahme passt nicht mehr zum Text","Take no longer matches text")+" · "+path);
      }
    }
    const drafts=outgoing.filter(row=>row.draft);
    const voices=outgoing.filter(row=>row.mismatch);
    const unknown=outgoing.filter(row=>row.unknown);
    const warnings=[];
    if(drafts.length)warnings.push(drafts.length+l(" Dialoge ohne neue Aufnahme. Texte bleiben nur im Projekt.",
      " lines without new takes. Texts stay in the project only.")+"\n"+drafts[0].path);
    if(voices.length)warnings.push(voices.length+l(" mit abweichender Stimme. Die neue Zuordnung gilt erst bei erneuter Vertonung.",
      " with a different voice. New assignments only apply after rendering again.")+"\n"+voices[0].path+" · "+exportVoiceInfo(voices[0]));
    if(unknown.length)warnings.push(unknown.length+l(" ohne Stimmkennung. Aufnahme vor dem Export anhören.",
      " without a voice ID. Listen to the take before exporting.")+"\n"+unknown[0].path+" · "+exportVoiceInfo(unknown[0]));
    if(warnings.length&&!confirm([...warnings,l("Vorhandene WAVs exportieren?","Export existing WAVs?")].join("\n\n"))){
      previewFilter.value=voices.length?"voices":unknown.length?"unknown":"drafts";preview.open=true;showPreview();
      status.textContent=voices.length||unknown.length?
        l("Export abgebrochen. Aufnahmen in der Exportvorschau prüfen.","Export cancelled. Check the takes in the export preview."):
        l("Export abgebrochen. Projektdatei speichern, um die Texte zu behalten.","Export cancelled. Save the project file to keep the texts.");
      status.focus();return;
    }
    await writeSeparate(await chooseOutput(),outgoing);
  }),{disabled:true});
  async function chooseOutput(){
    const parent=await window.showDirectoryPicker({mode:"readwrite"});
    for(const root of roots)if(await root.resolve(parent)!==null)throw Error(l("Außerhalb aller Quellordner speichern.","Save outside all source folders."));
    return parent;
  }
  async function writeSeparate(parent,outgoing,backup=false){
    const name=(backup?"SAID-Project-":"SAID-")+crypto.randomUUID();
    const folder=await parent.getDirectoryHandle(name,{create:true});
    for await(const entry of folder.values())throw Error(l("Zielordner ist nicht leer.","Destination folder is not empty."));
    let count=0,active=incomplete;
    const warning=(backup?l("Unvollständige Projektsicherung. Nicht verwenden.","Incomplete project backup. Do not use."):
      l("Unvollständiger Export. Diesen Ordner nicht installieren.","Incomplete export. Do not install this folder."))+"\n"+name+"\n";
    try{
      const marker=await writeFile(folder,incomplete,warning);
      beginTransfer(backup?l("Sicherung stoppen","Stop backup"):l("Export stoppen","Stop export"));
      function report(phase,bytes=0,total=0){
        if(stopping||!controls.isConnected)throw Error(backup?l("Sicherung gestoppt.","Backup stopped."):l("Export gestoppt.","Export stopped."));
        progress.hidden=!total;
        progress.max=total||1;progress.value=bytes;
        fileInfo.textContent=phase+(total?" · "+formatBytes(bytes)+" / "+formatBytes(total):"");
      }
      for(const {path,current,blob} of outgoing){
        active=path;
        status.textContent=l("Schreiben und prüfen","Writing and verifying")+" · "+(count+1)+" / "+outgoing.length+" · "+path;
        const data=blob??current.take?.raw??current.text??current.file;
        const writing=l("Schreiben","Writing"),checking=l("Prüfen","Verifying");
        report(writing);
        const output=await writeFile(folder,path,data,(n,size)=>report(writing,n,size));
        report(checking);
        const written=backup?await folder.getFileHandle(path):output;
        if((backup&&!await output.isSameEntry(written))||!await sameData(data,written,(n,size)=>report(checking,n,size)))
          throw Error(l("Datei weicht nach dem Schreiben ab.","Written file differs."));
        report(checking);
        count++;
      }
      active=incomplete;
      if(!await marker.isSameEntry(await folder.getFileHandle(incomplete))||!await sameData(warning,marker))
        throw Error(l("Warnhinweis wurde geändert.","Warning file changed."));
      report(l("Abschließen","Finishing"));cancel.disabled=true;
      await folder.removeEntry(incomplete);
    }catch(e){
      const reason={
        QuotaExceededError:l("Zu wenig Speicherplatz.","Insufficient space."),
        NotAllowedError:l("Schreibzugriff fehlt.","Write access denied."),
        NotReadableError:l("Datei nicht lesbar oder inzwischen geändert.","File unreadable or changed."),
        NotFoundError:l("Datei oder Ordner nicht mehr vorhanden.","File or folder no longer available.")
      }[e.name]||e.message;
      if(backup)throw Error([l("Sicherung unvollständig. Nicht verwenden.","Incomplete backup. Do not use."),name,active,reason].join(" · "));
      throw Error([l("Unvollständig. Nicht installieren.","Incomplete. Do not install."),name,active,count+" / "+outgoing.length,reason,
        l("Erneut exportieren, um einen neuen Ordner zu verwenden.","Export again to a new folder.")].join(" · "));
    }finally{transfer.hidden=true;}
    status.textContent=backup?l("Projekt gespeichert und geprüft","Project saved and verified")+" · "+name+"/"+outgoing[0].path:
      name+" · "+count+"/"+outgoing.length;
  }
  // A portable draft contains edits only. Reattach the exact inputs before applying it.
  const schema="SAID-mod-1",limit=64*1024*1024;
  const selectionSchema="SAID-mod-2";
  function validBinding(binding){
    return binding&&typeof binding.key==="string"&&/^[a-f0-9]{64}$/.test(binding.key)&&
      typeof binding.role==="string"&&binding.role.trim()&&binding.role.length<=64;
  }
  function validView(view){
    return view&&[view.path,view.words].every(value=>typeof value==="string"&&value.length<=32768&&!/[\r\n\0]/.test(value))&&
      Array.from(filter.options).some(option=>option.value===view.mode)&&
      (view.voice===undefined||validBinding(view.voice));
  }
  function restoreView(state){
    resetSearch();
    const view=state.view;
    rememberView.checked=!!view;
    if(view){
      filters.open=true;
      search.value=view.path;dialogueSearch.value=view.words;filter.value=view.mode;
      if(view.voice)lineVoice={role:view.voice.role,key:view.voice.key};
    }
    browse(entries.has(state.focus)?state.focus:entries.keys().next().value);
    focusLine=detail.hidden?search:list;
  }
  function validSchema(state){
    return state?.schema===schema&&state.excluded===undefined||
      state?.schema===selectionSchema&&Array.isArray(state.excluded)&&state.excluded.length>0&&
      new Set(state.excluded).size===state.excluded.length;
  }
  const draftFile=el("input",{type:"file",accept:".json,.saidmod"});
  const wrong=l("Projekt oder Quelldateien passen nicht zusammen.","Project or source files do not match.");
  const large=l("Projektdaten ohne Audio über 64 MiB. Arbeitskopie separat exportieren.","Project data excluding audio exceeds 64 MiB. Export a separate copy.");
  function checkProject(){
    if(stopping||!controls.isConnected)throw Error(l("Quellprüfung gestoppt. Arbeitskopie unverändert.","Source check stopped. Working copy unchanged."));
  }
  async function projectCheck(action){
    beginTransfer(l("Quellprüfung stoppen","Stop source check"));
    progress.hidden=false;progress.removeAttribute("value");
    try{return await action();}
    finally{transfer.hidden=true;}
  }
  function projectSource(item,path,index,total,legacyHash){
    return sourceId(item.file,path,legacyHash,fraction=>{
      checkProject();
      progress.max=total;progress.value=index+fraction;
      fileInfo.textContent=l("Projekt prüfen","Checking project")+" · "+(index+1)+" / "+total+" · "+path;
    });
  }
  async function sourceId(file,path,legacyHash,report){
    // Keep older whole-file fingerprints readable. New large inputs use
    // a versioned digest of ordered 1 MiB blocks, including the final tail.
    report(0);
    if(file.size<=chunk||file.size<=limit&&/^[a-f0-9]{64}$/.test(legacyHash||"")){
      const value=await digest(await file.arrayBuffer());
      report(1);
      return value;
    }
    const parts=[];
    for(let offset=0;offset<file.size;offset+=chunk){
      const block=await file.slice(offset,offset+chunk).arrayBuffer();
      if(block.byteLength!==Math.min(chunk,file.size-offset))throw Error(wrong+" · "+path);
      parts.push(await digest(block));
      report((offset+block.byteLength)/file.size);
    }
    const value=await digest(new TextEncoder().encode(JSON.stringify([file.size,parts])));
    report(1);
    return "sha256-blocks-1m-v1:"+value;
  }
  function checkMetadata(path,item,expected){
    const row=expected?.get(path);
    if(!row)throw Error(wrong+" · "+l("Zusätzliche Datei","Extra file")+" · "+path);
    if(row[1]!==item.file.size)throw Error(wrong+" · "+l("Dateigröße geändert","File size changed")+" · "+path);
    if(row[2]===item.file.lastModified)return false;
    if(!row.hash)throw Error(wrong+" · "+l("Zeitstempel geändert, keine Prüfsumme gespeichert. Originalordner wählen.",
      "Timestamp changed without a saved checksum. Choose the original folder.")+" · "+path);
    return true;
  }
  function inventory(paths=[...entries.keys()].sort(),files){
    return JSON.stringify([roots.map(root=>root.name),paths.map(path=>
      [path,entries.get(path).options.map(v=>[v.index,v.file.size,files?files[v.index].get(path)[2]:v.file.lastModified])])]);
  }
  function hasEdit(item){
    return item.text!==undefined||item.source||item.target||item.take||item.previous||item.binding;
  }
  // Take objects are replaced on render. Store tokens so a checkpoint cannot retain discarded audio.
  const takeTokens=new WeakMap();
  function takeToken(take){
    if(!take)return null;
    if(!takeTokens.has(take))takeTokens.set(take,{});
    return takeTokens.get(take);
  }
  function editState(restoring=false){
    if(!roots.length||pending&&!restoring)return [];
    const state=[];
    const labels=folderLabels();
    if(roots.length>1||labels.some(Boolean))state.push("folders",JSON.stringify(labels));
    if(excluded.size)state.push("excluded",JSON.stringify([...excluded]));
    if(queue.size)state.push("queue",queueVoice?.key,queueVoice?.role,JSON.stringify([...queue.keys()]));
    if(rememberView.checked)state.push("view",search.value,dialogueSearch.value,filter.value,lineVoice?.role,lineVoice?.key);
    for(const [path,row] of entries){
      if(row.current!==row.options[0])state.push("variant",path,row.current.index);
      for(const item of row.options)if(hasEdit(item))state.push("edit",path,item.index,item.text,item.source||"",item.target||"",
        item.binding?.role,item.binding?.key,takeToken(item.take),takeToken(item.previous));
    }
    return state;
  }
  function equalState(a,b){
    return a.length===b.length&&a.every((value,i)=>value===b[i]);
  }
  let baseline=[],offered=null,guardTimer;
  const unsaved=el("small",{"aria-live":"polite"});
  const acknowledge=button(l("Projektdatei erhalten","Project file received"),()=>{
    if(!offered||!equalState(editState(),offered)){updateGuard();return;}
    baseline=offered;offered=null;updateGuard();
    status.textContent=l("Download bestätigt.","Download confirmed.");
    status.focus();
  },{hidden:true});
  const guard=el("div",{className:"stack",hidden:true},unsaved,acknowledge);
  function protect(event){
    if(equalState(editState(),baseline))return;
    event.preventDefault();event.returnValue="";
  }
  function updateGuard(){
    clearTimeout(guardTimer);
    const now=editState(),dirty=!equalState(now,baseline);
    if(offered&&!equalState(now,offered))offered=null;
    const wasDirty=!guard.hidden;
    if(wasDirty!==dirty)flagDraft(guard,dirty);
    guard.hidden=!dirty;acknowledge.hidden=!offered;
    unsaved.textContent=offered?l("Download prüfen und erst nach Erhalt bestätigen.","Check the download and confirm only after receiving the file."):
      l("Ungespeicherte Mod-Änderungen. Vor dem Schließen die Projektdatei speichern.",
        "Unsaved mod edits. Save the project file before closing.");
  }
  function scheduleGuard(){
    if(controls.parentElement!==workspace)return;
    clearTimeout(guardTimer);
    guardTimer=setTimeout(updateGuard,120);
  }
  function encode(raw){
    let binary="";
    for(let i=0;i<raw.length;i+=32768)binary+=String.fromCharCode(...raw.subarray(i,i+32768));
    return btoa(binary);
  }
  const archiveFormat="SAID-mod-archive-1";
  async function readArchive(file){
    const {data,offset}=await readContainer(file,limit);
    checkProject();
    if(data?.format!==archiveFormat||!Array.isArray(data.assets)||!Array.isArray(data.state?.changes))throw Error(wrong);
    const refs=new Map();
    for(const c of data.state.changes)for(const slot of ["take","previous"]){
      const t=c[slot];
      if(t===undefined)continue;
      if(!Number.isSafeInteger(t.raw)||t.raw<0||t.raw>=data.assets.length||!t.sha256)throw Error(wrong);
      if(!refs.has(t.raw))refs.set(t.raw,[]);
      refs.get(t.raw).push(t);
    }
    if(refs.size!==data.assets.length)throw Error(wrong);
    let start=offset;
    for(const [index,length] of data.assets.entries()){
      checkProject();
      progress.max=data.assets.length;progress.value=index;
      fileInfo.textContent=l("Aufnahme prüfen","Checking take")+" · "+(index+1)+" / "+data.assets.length;
      if(!Number.isSafeInteger(length)||length<=0||length>limit||start+length>file.size)throw Error(wrong);
      const blob=file.slice(start,start+length,"audio/wav");
      const bytes=await blob.arrayBuffer();
      checkProject();
      const raw=await takeBytes(new Uint8Array(bytes),l);
      const hash=await digest(raw);
      checkProject();
      progress.value=index+1;
      for(const t of refs.get(index)){
        if(t.sha256!==hash)throw Error(wrong);
        t.raw=blob;
      }
      start+=length;
    }
    if(start!==file.size)throw Error(wrong);
    return data.state;
  }
  async function prepareDraft(compact){
    const paths=[...entries.keys()].sort();
    const state={schema,inventory:inventory(paths),focus:list.value,queue:[...queue.keys()],
      voice:queue.size?queueVoice.key:null,changes:[]};
    if(queue.size)state.voiceRole=queueVoice.role;
    if(rememberView.checked){
      state.view={path:search.value,words:dialogueSearch.value,mode:filter.value};
      if(lineVoice)state.view.voice={role:lineVoice.role,key:lineVoice.key};
      if(!validView(state.view))throw Error(l("Suchbegriffe kürzen oder ohne Dialogfilter speichern.",
        "Shorten search terms or save without line filters."));
    }
    const labels=folderLabels();
    if(labels.some(Boolean))state.folderLabels=labels;
    if(verifyAll.checked||duplicateFolders().size)state.verifyAll=true;
    // Older readers must reject selective exports instead of silently including everything.
    if(excluded.size){state.schema=selectionSchema;state.excluded=[...excluded];}
    const payload=[],assets=[],ids=new Map(),jobs=[];
    let size=state.inventory.length,audioSize=0;
    for(const path of paths){
      const row=entries.get(path);
      for(const item of row.options){
        if(!state.verifyAll&&!hasEdit(item)&&!(row.current===item&&(changed(row)||queue.has(path))))continue;
        jobs.push({path,row,item});
        for(const take of [item.take,item.previous])if(take)audioSize+=take.raw.byteLength??take.raw.size;
      }
    }
    compact=compact||audioSize>8*1024*1024;
    for(const {path,row,item} of jobs){
        const change={path,index:item.index,current:item===row.current,
          hash:await projectSource(item,path,state.changes.length,jobs.length),text:item.text,source:item.source,target:item.target};
        if(item.binding)change.binding=item.binding;
        for(const slot of ["take","previous"]){
          const take=item[slot];
          if(!take)continue;
          const bytes=take.raw instanceof Blob?new Uint8Array(await take.raw.arrayBuffer()):take.raw;
          const sha256=await digest(bytes);
          checkProject();
          if(compact&&!ids.has(sha256)){
            ids.set(sha256,assets.length);assets.push(bytes.length);payload.push(take.raw);
          }
          // Keep the serialized fields stable for both new and restored takes.
          change[slot]={raw:compact?ids.get(sha256):encode(bytes),late:take.late,
            name:take.name,voiceKey:take.voiceKey,source:take.source,target:take.target,sha256};
        }
        size+=JSON.stringify(change).length;
        if(size>limit)throw Error(large);
        state.changes.push(change);
    }
    fileInfo.textContent=l("Projektdatei vorbereiten","Preparing project file");
    const json=new Blob([JSON.stringify(state)],{type:"application/json"});
    if(json.size>limit)throw Error(large);
    const blob=compact?await packContainer({format:archiveFormat,state,assets},payload,limit):json;
    checkProject();
    return {blob,extension:compact?".saidmod":".mod.json"};
  }
  async function saveDraft(compact=false,verified=false){
    const parent=verified?await chooseOutput():null;
    const saved=editState();
    const {blob,extension}=await projectCheck(()=>prepareDraft(compact));
    if(parent){
      await writeSeparate(parent,[{path:"SAID"+extension,blob}],true);
      baseline=saved;offered=null;updateGuard();
      return;
    }
    downloadBlob("SAID-"+crypto.randomUUID()+extension,blob);
    offered=equalState(saved,baseline)?null:saved;updateGuard();
    status.textContent=l("Projektdatei zum Speichern übergeben.","Project download requested.");
  }
  async function applyDraft({state,files,verified}){
    function check(ok){if(!ok)throw Error(wrong);}
    if(queue.size||excluded.size||[...entries.values()].some(row=>changed(row)||row.options.some(hasEdit)))
      throw Error(l("Offene Änderungen zuerst sichern. Projekt in einer leeren Arbeitskopie öffnen.","Save edits first. Open the project in a fresh working copy."));
    let moved=0;
    for(const [path,row] of entries)for(const item of row.options){
      if(checkMetadata(path,item,files[item.index]))moved++;
      if(state.verifyAll)check(files[item.index].get(path).hash);
    }
    check(validSchema(state)&&(state.excluded||[]).every(path=>entries.has(path))&&state.inventory===inventory(undefined,files)&&Array.isArray(state.changes)&&
      Array.isArray(state.queue)&&new Set(state.queue).size===state.queue.length);
    const skip=state.queue.length&&skipQueue.checked;
    skipQueue.checked=false;
    const reconnect=state.queue.length&&!skip;
    if(state.queue.length){
      check(typeof state.voice==="string"&&/^[a-f0-9]{64}$/.test(state.voice));
      check(state.voiceRole===undefined||typeof state.voiceRole==="string"&&state.voiceRole.trim()&&state.voiceRole.length<=64);
    }
    const cast=reconnect?shared.value:null;
    if(cast&&(state.voice!==cast.key||state.voiceRole!==undefined&&state.voiceRole!==cast.role))
      throw Error(l("Andere Rollenstimme. Die ursprüngliche Stimme laden.","Different voice. Load the original voice."));
    const staged=new Map(),choices=new Map();
    const line=v=>v===undefined||typeof v==="string"&&v.length<=400&&!/[\r\n\0]/.test(v);
    for(const c of state.changes){
      const row=entries.get(c?.path),item=row?.options.find(v=>v.index===c.index);
      check(item&&!staged.has(item)&&typeof c.current==="boolean"&&typeof c.hash==="string");
      if(!verified.has(item)&&c.hash!==await projectSource(item,c.path,staged.size,state.changes.length,c.hash))throw Error(wrong+" · "+c.path);
      if(c.current){check(!choices.has(c.path));choices.set(c.path,item);}
      const values={};
      if(c.binding!==undefined){
        const binding=c.binding;
        check(/\.wav$/i.test(c.path)&&validBinding(binding));
        values.binding={role:binding.role,key:binding.key};
      }
      if(c.text!==undefined){
        check(textPath.test(c.path)&&typeof c.text==="string");
        try{
          const {original,bom,newline}=await readModText(item.file);
          const body=c.text.replace(/^\ufeff/,"").replace(/\r\n?/g,"\n");
          if(invalidBody(body,bom)||encodeModText(body,bom,newline)!==c.text)throw Error();
          if(c.text!==original)values.text=c.text;
        }catch{
          throw Error(l("Textformat prüfen · ","Check text format · ")+c.path+" · "+folderTitle(item.index)+
            l(" · UTF-8-Kennung und Zeilenenden des Originals beibehalten."," · Keep the original UTF-8 BOM setting and line endings."));
        }
      }
      if(c.source!==undefined||c.target!==undefined||c.take!==undefined||c.previous!==undefined){
        check(/\.wav$/i.test(c.path)&&line(c.source)&&line(c.target));
        values.source=c.source;values.target=c.target;
        for(const slot of ["take","previous"]){
          const t=c[slot];
          if(t===undefined)continue;
          check(t&&(typeof t.raw==="string"||t.raw instanceof Blob)&&typeof t.name==="string"&&t.name.trim()&&t.name.length<=100&&
            (t.voiceKey===undefined||t.voiceKey===null||typeof t.voiceKey==="string"&&/^[a-f0-9]{64}$/.test(t.voiceKey))&&
            typeof t.late==="boolean"&&line(t.source)&&line(t.target)&&t.source?.trim()&&t.target?.trim());
          const raw=t.raw instanceof Blob?t.raw:await takeBytes(t.raw,l);
          if(!(raw instanceof Blob)&&t.sha256!==undefined&&t.sha256!==await digest(raw))
            throw Error(l("Aufnahme verändert","Take changed")+" · "+c.path);
          values[slot]={raw,name:t.name,voiceKey:t.voiceKey,source:t.source,target:t.target,late:t.late};
        }
      }
      staged.set(item,values);
    }
    checkProject();
    for(const path of state.queue)check(choices.has(path)&&/\.wav$/i.test(path));
    if(skip&&!confirm(state.queue.length+l(" offene Dialoge aus der Stapelauswahl weglassen? Texte, Zuordnungen und Aufnahmen bleiben erhalten. Die Projektdatei bleibt unverändert.",
      " pending lines will be omitted from the batch. Keep texts, assignments and takes and open without the batch? The project file stays unchanged."))){
      status.textContent=l("Öffnen abgebrochen.","Opening cancelled.");
      return false;
    }
    if(folderLabels().some((label,i)=>label&&label!==state.folderLabels?.[i])&&
       !confirm(l("Die Projektdatei ersetzt deine aktuellen Ordner-Kurznamen. Fortfahren?",
         "Opening the project replaces your current folder labels. Continue?"))){
      status.textContent=l("Öffnen abgebrochen. Kurznamen beibehalten.","Opening cancelled. Folder labels kept.");
      return false;
    }
    const duplicates=duplicateFolders();
    if(files.some((map,i)=>duplicates.has(normalized(roots[i].name))&&Array.from(map.values()).some(row=>!row.hash))&&
      !confirm(l("Für gleichnamige Ordner fehlen Prüfsummen. Prüfe die Reihenfolge. Projekt trotzdem übernehmen?",
        "Checksums are missing for folders with identical names. Check their order. Apply this project anyway?")+"\n"+
        roots.map((root,i)=>folderTitle(i,root.name,state.folderLabels?.[i]||"")).join("\n"))){
      status.textContent=l("Öffnen abgebrochen. Reihenfolge der Ordner prüfen.","Opening cancelled. Check the folder order.");
      return false;
    }
    // No edits are applied until the last source, take and pending assignment passes.
    textTransfers=new WeakMap();
    includeOtherVoices.checked=false;
    if(skip)shared.clear();
    verifyAll.checked=!!state.verifyAll;
    updateSourcePolicy();
    labelInputs.forEach((input,i)=>input.value=state.folderLabels?.[i]||"");
    refreshLabels();
    for(const [item,values] of staged)Object.assign(item,values);
    priorSelection=null;undoSelection.disabled=true;
    clearMix();clearPlan();
    clearSheetHistory();
    for(const path of state.excluded||[])excluded.add(path);
    for(const [path,item] of choices)entries.get(path).current=item;
    if(reconnect){
      bindQueue(cast||{role:state.voiceRole,key:state.voice});
      for(const path of state.queue)queue.set(path,choices.get(path));
      if(cast)connectMissing(cast,true);
      else resumeLinks=group.open=shared.panel.open=true;
    }
    restoreView(state);
    baseline=editState(true);offered=null;
    status.textContent=l("Projekt geladen","Project restored")+" · "+state.changes.length+
      (state.view?l(" · Gespeicherte Filter aktiv · "," · Saved filters active · ")+count.textContent:"")+
      (moved?" · "+moved+l(" mit geändertem Zeitstempel inhaltsgleich"," timestamp changes verified by content"):"")+
      (skip?l(" · Ohne offenen Stapel"," · Pending batch omitted"):
        reconnect&&!cast?l(" · Stapel pausiert. Zum Fortsetzen dieselbe Rollenstimme laden.",
          " · Batch paused. Load the original voice to resume."):"");
    return true;
  }
  let pending=null;
  const prompt=el("small",{}),folderNames=el("ol",{}),addRoot=button(l("Mod-Ordner hinzufügen","Add mod folder"),()=>run(add));
  const resume=button(l("Projekt wiederherstellen","Restore project"),()=>run(applyPending));
  const skipQueue=el("input",{type:"checkbox"});
  const recovery=field(l("Ohne offenen Stapel öffnen (Auswahl verwerfen)","Open without pending batch (discard selection)"),skipQueue);
  const discard=button(l("Ladevorgang abbrechen","Cancel loading"),()=>{
    pending=null;roots.length=0;entries.clear();queue.clear();
    labelInputs.length=0;labelList.replaceChildren();
    verifyAll.checked=false;updateSourcePolicy();
    mixSource.replaceChildren();mix.hidden=true;clearMix();clearPlan();
    skipQueue.checked=false;
    clearSheetHistory();
    group.insertBefore(shared.panel,voiceNotice);shared.clear();
    guide();status.textContent=l("Laden abgebrochen.","Loading cancelled.");
  });
  const steps=el("div",{className:"stack",hidden:true},prompt,folderNames,resume,discard);
  function guide(){
    steps.hidden=!pending;draftFile.disabled=!!pending;
    const ready=pending&&roots.length===pending.names.length;
    addRoot.hidden=!!ready;resume.hidden=!ready;
    if(!pending)return;
    const displayName=(name,i)=>nameWithLabel(name,pending.state.folderLabels?.[i]);
    folderNames.replaceChildren(...pending.names.map((name,i)=>el("li",{},displayName(name,i)+(i<roots.length?l(" · geladen"," · loaded"):""))));
    prompt.textContent=ready?(pending.state.queue.length?l("Bisherige Rollenstimme laden oder mit pausiertem Stapel öffnen.","Load the original voice or open with the batch paused."):l("Quellen geladen.","Sources loaded.")):
      l("Nächster Ordner · ","Next folder · ")+displayName(pending.names[roots.length],roots.length)+
        (pending.names.length>1?" · "+(roots.length+1)+" / "+pending.names.length:"");
    if(ready&&pending.state.queue.length){
      const {voiceRole,voice}=pending.state;
      if(typeof voiceRole==="string"&&voiceRole.length<=64&&typeof voice==="string")
        prompt.textContent+=" · "+voiceRole+" · "+voice.slice(0,8);
      steps.insertBefore(shared.panel,resume);shared.panel.open=true;
    }
  }
  async function applyPending(){
    if(!await projectCheck(()=>applyDraft(pending)))return;
    pending=null;
    group.insertBefore(shared.panel,voiceNotice);guide();
    editor.hidden=archive.hidden=backup.hidden=false;save.disabled=false;
    if(queue.size)group.open=true;
  }
  async function loadProject(file){
    const compact=/\.saidmod$/i.test(file.name);
    if(!compact&&file.size>limit)throw Error(large);
    let state,names,rows;
    fileInfo.textContent=l("Projektdatei lesen","Reading project file");
    try{
      state=compact?await readArchive(file):JSON.parse(await file.text());
      checkProject();
      [names,rows]=JSON.parse(state.inventory);
      if(state.view!==undefined&&!validView(state.view))throw Error();
      if(!validSchema(state)||!Array.isArray(state.queue)||!Array.isArray(state.changes)||
         !Array.isArray(names)||!names.length||!names.every(n=>typeof n==="string"&&n.length>0&&n.length<=255)||
         !Array.isArray(rows)||!rows.length)throw Error();
      const labels=state.folderLabels;
      if(labels!==undefined&&(!Array.isArray(labels)||labels.length!==names.length||
        labels.some(value=>typeof value!=="string"||value.length>60||value!==cleanLabel(value))))throw Error();
    }catch{checkProject();throw Error(wrong);}
    const files=names.map(()=>new Map());
    try{
      for(const [path,options] of rows){
        if(typeof path!=="string"||!Array.isArray(options))throw Error();
        for(const row of options){
          if(!Array.isArray(row)||row.length!==3||!row.every(Number.isSafeInteger)||files[row[0]].has(path))throw Error();
          files[row[0]].set(path,row);
        }
      }
      if(files.some(m=>!m.size))throw Error();
      if(state.verifyAll!==undefined&&state.verifyAll!==true)throw Error();
      for(const change of state.changes){
        const row=files[change.index].get(change.path);
        if(!row||row.hash||typeof change.hash!=="string"||!change.hash)throw Error();
        row.hash=change.hash;
      }
      if(state.verifyAll&&files.reduce((count,map)=>count+map.size,0)!==state.changes.length)throw Error();
    }catch{throw Error(wrong);}
    const project={state,names,files,verified:new WeakSet()};
    if(roots.length)return applyDraft(project);
    pending=project;guide();
  }
  draftFile.onchange=()=>{
    const file=draftFile.files[0];draftFile.value="";
    if(file)run(()=>projectCheck(()=>loadProject(file)));
  };
  const saveProject=button(l("Projektdatei speichern","Save project file"),()=>run(()=>saveDraft()));
  const archive=button(l("Kompaktes Projekt speichern","Save compact project"),()=>run(()=>saveDraft(true)),{hidden:true});
  const backup=button(l("Projekt in neuem Ordner sichern und prüfen","Back up and verify project in a new folder"),()=>run(()=>saveDraft(false,true)),{hidden:true});
  const verifyAll=el("input",{type:"checkbox"});
  const requiredCheck=el("small",{hidden:true},l("Gleichnamige Ordner erkannt. Alle Dateien werden geprüft, damit die Varianten zugeordnet bleiben.",
    "Identical folder names detected. All files will be checked to keep variants in order."));
  function duplicateFolders(){
    const seen=new Set(),duplicates=new Set();
    for(const root of roots){
      const name=normalized(root.name);
      if(seen.has(name))duplicates.add(name);
      seen.add(name);
    }
    return duplicates;
  }
  function updateSourcePolicy(){
    const required=duplicateFolders().size>0;
    requiredCheck.hidden=!required;
    verifyAll.disabled=required;
    if(required)verifyAll.checked=true;
  }
  const draft=el("details",{className:"mod-draft stack"},el("summary",{},l("Projekt speichern oder fortsetzen","Save or resume project")),
    field(l("Beim Speichern alle Quelldateien prüfen (für Ordnerumzug)","Check all source files when saving (for folder moves)"),verifyAll),
    requiredCheck,
    el("small",{},l("Liest alle Varianten und speichert Prüfsummen. Kopien mit geänderten Zeitstempeln brauchen denselben Inhalt und dieselben Ordnernamen.",
      "Reads all variants and saves checksums. Copies with changed timestamps need identical content and folder names.")),
    el("small",{},l("Enthält Änderungen und neue Aufnahmen. Dieselben Ordner in gleicher Reihenfolge öffnen. Ohne Stimme bleibt der Stapel pausiert.",
      "Includes edits and new takes. Reopen the same folders in order. Without a voice the batch stays paused.")),
    recovery,field(l("Projektdatei laden","Load project file"),draftFile),steps,
    el("small",{},l("Bei mehr als 8 MiB Audio nutzt SAID automatisch .saidmod. Gleiche Aufnahmen werden einmal gespeichert.",
      "Above 8 MiB of audio SAID automatically uses .saidmod. Identical takes are stored once.")),archive,backup);
  const columns=dialogueHeader+"\tVariante\tStand";
  const castColumns=columns+"\tOrdnername\tRolle";
  function sheetContext(item){
    return [cleanLabel(labelInputs[item.index].value),item.binding?.role||"",item.binding?.key||""];
  }
  function sheetHints(item){
    const [label,role]=sheetContext(item);
    return [nameWithLabel(roots[item.index].name,label),role.replace(/[\r\n\t]/g," ")];
  }
  let lastImport=[];
  function clearSheetHistory(){
    lastImport=[];
    undoSheet.hidden=true;
  }
  const undoSheet=button(l("Letzten Tabellenimport rückgängig machen","Undo last sheet import"),()=>run(async()=>{
    if(!lastImport.length)return;
    for(const {path,item,source,target,context} of lastImport){
      if(entries.get(path)?.current!==item||item.source!==source||item.target!==target||
        context!==JSON.stringify(sheetContext(item)))
        throw Error(l("Rücknahme gestoppt. Text, Variante oder Besetzung geändert","Undo stopped. Text, variant or cast changed")+" · "+path);
    }
    const first=lastImport[0].path;
    for(const {item,before} of lastImport)Object.assign(item,before);
    clearSheetHistory();
    jump(first);
    status.textContent=l("Tabellenimport rückgängig gemacht.","Sheet import undone.");
  }),{hidden:true});
  function cell(value){
    if(/[\r\n\t]/.test(value))throw Error(l("Nur einzeilige Texte verwenden.","Use single-line text."));
    if(/^\s*[=+@'-]/.test(value))value="'"+value;
    return value.includes('"')?'"'+value.replaceAll('"','""')+'"':value;
  }
  function readCell(value){
    if(value.startsWith('"')&&value.endsWith('"'))value=value.slice(1,-1).replaceAll('""','"');
    return /^'\s*[=+@'-]/.test(value)?value.slice(1):value;
  }
  function runSheet(action){
    return run(async()=>{
      beginTransfer(l("Tabelle stoppen","Stop spreadsheet processing"));
      progress.hidden=false;progress.removeAttribute("value");
      try{await action();}
      finally{transfer.hidden=true;}
    });
  }
  function checkSheet(){
    if(stopping||!controls.isConnected)throw Error(l("Tabellenprüfung gestoppt. Texte unverändert.","Sheet check stopped. Texts unchanged."));
  }
  async function revision(path,item,index,total){
    function report(fraction){
      checkSheet();
      progress.max=total;progress.value=index+fraction;
      fileInfo.textContent=l("Tabelle prüfen","Checking sheet")+" · "+(index+1)+" / "+total+" · "+path;
    }
    report(0);
    const data=[path,item.index,roots[item.index].name,await sourceId(item.file,path,null,report),item.source||"",item.target||""];
    const context=sheetContext(item),extended=context.some(Boolean);
    if(extended)data.push(...context);
    const stamp=await digest(new TextEncoder().encode(JSON.stringify(data)));
    report(1);
    return (extended?"v2-":"v1-")+stamp;
  }
  const sheetLimit=l("Maximal 8 MiB. Pfade filtern oder Tabelle aufteilen.","Maximum 8 MiB. Filter paths or split the sheet.");
  async function saveSheet(){
    const rows=[];
    const paths=Array.from(list.options,o=>o.value).filter(path=>/\.wav$/i.test(path));
    const withHints=paths.some(path=>sheetContext(entries.get(path).current).some(Boolean));
    for(const path of paths){
      const item=entries.get(path).current;
      const values=[path,item.source||"",item.target||"",String(item.index+1),await revision(path,item,rows.length,paths.length)];
      if(withHints)values.push(...sheetHints(item));
      rows.push(values.map(cell).join("\t"));
    }
    if(!rows.length)throw Error(l("Keine sichtbaren WAV-Dateien.","No visible WAV files."));
    if(!downloadDialogueSheet("SAID-Mod.tsv",withHints?castColumns:columns,rows))throw Error(sheetLimit);
    status.textContent=rows.length+l(" Dialoge in der Tabelle."," lines in the sheet.");
  }
  const template=button(l("Sichtbare WAVs als Tabelle speichern","Save visible WAVs as a sheet"),()=>{
    if(matchesCurrent())runSheet(saveSheet);
  });
  async function importSheet(file){
    if(file.size>8*chunk)throw Error(sheetLimit);
    let lines;
    try{lines=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer()).split(/\r?\n/);}
    catch{throw Error(l("Tabelle als UTF-8 speichern.","Save the sheet as UTF-8."));}
    checkSheet();
    while(lines.length&&!lines.at(-1).trim())lines.pop();
    const header=lines.shift(),withHints=header===castColumns;
    if(!withHints&&header!==columns)throw Error(l("Kopfzeile der Mod-Vorlage beibehalten.","Keep the mod template header."));
    const updates=[],seen=new Set();
    for(const [index,line] of lines.entries()){
      if(!line.trim())continue;
      const [path,source,target,variant,base,...extra]=line.split("\t").map(readCell);
      const item=entries.get(path)?.current;
      const location=l("Zeile ","Row ")+(index+2)+" · "+path;
      if(!item||!/\.wav$/i.test(path)||!base||extra.length!==(withHints?2:0)||seen.has(path))
        throw Error(l("Pfad oder Spalten prüfen","Check path or columns")+" · "+location);
      seen.add(path);
      if(!source.trim()&&!target.trim())continue;
      if(!validDialogue(source,target))throw Error(l("Original und Ziel prüfen","Check transcript and target")+" · "+location);
      if(variant!==String(item.index+1)||(withHints&&sheetHints(item).some((value,i)=>value!==extra[i]))||
        base!==await revision(path,item,index,lines.length))
        throw Error(l("Variante, Besetzung oder Stand geändert. Neue Vorlage speichern.","Variant, cast or revision changed. Save a fresh template.")+" · "+location);
      if(item.source!==source||item.target!==target)updates.push({path,item,source,target,context:JSON.stringify(sheetContext(item))});
    }
    if(!updates.length){status.textContent=l("Keine Textänderungen.","No text changes.");return;}
    const visible=new Set(Array.from(list.options,o=>o.value));
    const hidden=updates.filter(u=>!visible.has(u.path)).length;
    const scope=hidden?"\n"+hidden+l(" davon außerhalb des Suchfilters."," outside the current filter."):"";
    if(!confirm(updates.length+l(" Dialogtexte übernehmen? Bestehende Aufnahmen bleiben erhalten.",
      " lines to update. Keep existing takes and apply these texts?")+scope)){
      status.textContent=l("Import abgebrochen. Texte unverändert.","Import cancelled. Texts unchanged.");
      return;
    }
    lastImport=updates;
    for(const update of updates){
      const {item,source,target}=update;
      update.before={source:item.source,target:item.target};
      Object.assign(item,{source,target});
    }
    undoSheet.hidden=false;
    jump(updates[0].path);
    status.textContent=updates.length+l(" Dialogtexte übernommen."," lines updated.");
  }
  const sheet=el("input",{type:"file",accept:".tsv,.txt",onchange:()=>{
    const file=sheet.files[0];sheet.value="";
    if(file)runSheet(()=>importSheet(file));
  }});
  const table=el("details",{className:"stack mod-table"},el("summary",{},l("Dialogtexte als Tabelle bearbeiten","Edit lines in a spreadsheet")),
    el("small",{},l("Nur Original und Ziel ändern. Unbenötigte Zeilen entfernen oder beide Texte leer lassen. Als UTF-8 mit Tabulatoren speichern.",
      "Edit only Original and Ziel. Remove unused rows or leave both texts blank. Save as tab-separated UTF-8.")),
    template,field(l("Mod-Tabelle laden","Load mod sheet"),sheet),undoSheet);
  const labelInputs=[],labelList=el("div",{className:"stack"});
  const labelsPanel=el("details",{className:"stack"},el("summary",{},l("Ordner benennen","Label folders")),
    el("small",{},l("Kurzbezeichnungen gelten nur im Projekt. Die Ordner bleiben unverändert.",
      "Short labels are saved in the project only. Folders stay unchanged.")),labelList);
  function cleanLabel(value){
    return value.replace(/[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]/g,"").trim();
  }
  function folderLabels(){return labelInputs.map(input=>cleanLabel(input.value));}
  function nameWithLabel(name,label){return label?name+" ("+label+")":name;}
  function folderTitle(i,name=roots[i].name,label=cleanLabel(labelInputs[i].value)){
    return (i+1)+" · "+nameWithLabel(name,label);
  }
  function refreshLabels(){
    info.textContent=roots.map((_,i)=>folderTitle(i)).join(" / ");
    refreshComparison?.();
    for(const select of [mixSource,variants])for(const option of select.options)
      if(labelInputs[option.value])option.textContent=folderTitle(Number(option.value));
    previewChanges();
  }
  function addFolderLabel(i){
    const input=el("input",{type:"text",maxLength:60});
    labelInputs.push(input);
    input.oninput=refreshLabels;
    input.onchange=()=>{input.value=cleanLabel(input.value);};
    labelList.append(field(l("Kurzname für ","Label for ")+folderTitle(i),input));
  }
  const closeCopy=button(l("Arbeitskopie schließen","Close working copy"),()=>{
    if(busy)return;
    const dirty=!equalState(editState(),baseline);
    const warning=dirty?l("Ungespeicherte Änderungen verwerfen?","Discard unsaved changes?"):
      l("Arbeitskopie schließen?","Close this working copy?");
    if(!confirm([warning,info.textContent,
      l("Geladene Stimmproben werden getrennt. Quelldateien, Projektdateien und Exporte bleiben erhalten.",
        "Loaded voice samples will be disconnected. Source files, project files and exports are kept.")].join("\n")))return;
    generation++;
    window.removeEventListener("beforeunload",protect);
    clearTimeout(guardTimer);clearTimeout(previewTimer);clearTimeout(mixTimer);clearTimeout(stopTimer);
    flagDraft(guard,false);
    release();releaseRolePlayers();
    shared.dispose();sample.dispose();
    for(const row of entries.values())for(const item of row.options)item.voice?.dispose();
    const next=mountModEditor(workspace,request,l);
    next.focus();
  });
  const editor=el("div",{className:"stack",hidden:true},info,labelsPanel,review,saveProject,guard,closeCopy,filters,field(l("Gerät","Device"),renderDevice),voiceScope,detail,table,group,library,
    el("small",{},l("Suchfilter ändern die Exportauswahl nicht.","Search filters do not change export selection.")),selection,preview,save);
  refresh();
  controls.append(draft,addRoot,editor);
  workspace.replaceChildren(el("summary",{},l("Mod-Arbeitskopie und Varianten","Mod working copy and variants")),
    el("small",{},l("Nur freigegebene, entpackte Mods. Neue Pfade kommen hinzu. Bei gleichem Pfad bleibt die bisherige Auswahl. Änderungen vor dem Schließen exportieren.",
      "Authorized, unpacked mods only. New paths are added. Existing selections stay in place. Export edits before closing.")),controls,currentJob,stop,transfer,status);
  window.addEventListener("beforeunload",protect);
  for(const name of ["click","input","change"])controls.addEventListener(name,scheduleGuard);
  return addRoot;
}

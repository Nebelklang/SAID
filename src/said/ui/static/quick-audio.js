import {el,button,flagDraft,speechDevice} from "./dom.js";

async function collect(entry,prefix,files){
  const path=prefix+entry.name;
  if(entry.isFile){
    files.push({path,file:await new Promise((ok,no)=>entry.file(ok,no))});
    return;
  }
  const reader=entry.createReader();
  for(;;){
    const page=await new Promise((ok,no)=>reader.readEntries(ok,no));
    if(!page.length)return;
    for(const child of page)await collect(child,path+"/",files);
  }
}

export function quickAudio(request,l,setupView){
  const api=data=>request("/api/quick-audio",data);
  const note=el("output",{role:"status"});
  const problems={
    translation_consent:l("Übersetzung bestätigen oder Deutsch selbst eintragen","Confirm translation or enter German manually"),
    speech_setup:l("Spracherkennung einrichten","Set up transcription"),
    translation:l("Übersetzungsmodell prüfen","Check translation model"),
    model_not_ready:l("Drama 3 einrichten","Set up Drama 3"),
    voice_language:l("Originalsprache auswählen","Choose source language"),
    voice_length:l("Länge prüfen (1–15 s)","Check length (1–15 s)"),
    pronunciation_review:l("Aussprache prüfen","Check pronunciation"),
    ending:l("Satzende prüfen","Check ending"),timing:l("Timing prüfen","Check timing"),
    audio_error:l("Audio und FFmpeg prüfen","Check audio and FFmpeg")
  };
  const assistance=el("div",{className:"stack",hidden:true});
  const setup=el("div",{hidden:true});
  let noncommercial=false;
  const needs={speech_setup:"asr",model_not_ready:"drama3",translation:"translation",translation_consent:"consent"};
  function configure(issue){
    if(!setup.childElementCount)setup.append(setupView());
    setup.hidden=!setup.hidden;
    if(setup.hidden)return;
    const key=needs[issue];
    setup.scrollIntoView({block:"start"});
    if(!key)return;
    function reveal(){
      const target=setup.querySelector('[data-quick-model="'+key+'"]');
      if(!target||setup.hidden)return false;
      for(let node=target;node&&node!==setup;node=node.parentElement){
        if(node.tagName==="DETAILS")node.open=true;
      }
      target.scrollIntoView({block:"start"});
      target.querySelector("summary,input")?.focus({preventScroll:true});
      return true;
    }
    if(!reveal()){
      const observer=new MutationObserver(()=>{if(reveal()||setup.hidden)observer.disconnect();});
      observer.observe(setup,{childList:true,subtree:true});
      setTimeout(()=>observer.disconnect(),30000);
    }
  }
  function help(row){
    const consent=row.issue==="translation_consent";
    const which={speech_setup:"Faster Whisper",model_not_ready:"Drama 3",translation:"NLLB · CC BY-NC 4.0"}[row.issue];
    if(!consent&&!which)return false;
    assistance.hidden=false;
    const resume=button(consent?l("Nichtkommerziell übersetzen und fortsetzen","Translate for noncommercial use and resume"):
      l("Stapel fortsetzen","Resume batch"),()=>{
        if(dirty||busy)return;
        if(consent)noncommercial=true;
        setup.hidden=true;
        start.click();
      });
    assistance.replaceChildren(el("strong",{},row.path+" · "+problems[row.issue]),
      el("small",{},consent?l("NLLB · CC BY-NC 4.0 · Nur für nichtkommerzielle Nutzung in diesem Stapel. Alternativ die Zeile öffnen und Deutsch eintragen.",
      "NLLB · CC BY-NC 4.0 · Noncommercial use only for this batch. Alternatively open the line and enter German text."):
      which+l(" · Vorhandenes Modell auswählen oder herunterladen und den geprüften Pfad speichern.",
      " · Choose an existing model or download it and save the verified path.")),
      el("div",{className:"row"},!consent&&button(l("Modell einrichten","Set up model"),()=>configure(row.issue)),resume));
    return true;
  }
  const rows=el("div",{className:"stack"});
  const choice=items=>el("select",{},items.map(([value,name])=>el("option",{value},name)));
  const folderRoles=el("input",{type:"checkbox"});
  const device=speechDevice(l);
  const language=choice([["auto",l("Automatisch","Auto")],...["de","en","fr","es","it","ja","ko","zh","pt","nl","pl"].map(x=>[x,x])]);
  const field=(title,input)=>el("label",{className:"stack"},title,input);
  const projects=choice([["",l("Neuer Stapel","New batch")]]);
  let files=[],doc,busy=false,dirty=false,stop=false;
  const picker=directory=>el("input",{type:"file",multiple:true,hidden:true,webkitdirectory:directory,
    onchange:e=>run(async()=>{
      add(Array.from(e.target.files,file=>({file,path:file.webkitRelativePath||file.name})));
      e.target.value="";
    })});
  const input=picker(false),folder=picker(true);
  const start=button(l("Stapel starten","Start batch"),()=>run(async()=>{
    stop=false;cancel.hidden=false;assistance.hidden=true;
    if(files.length){
      if(!doc){
        doc=await api({action:"create",count:files.length,folder_roles:folderRoles.checked});
        projects.add(new Option(doc.id,doc.id,true,true));
      }
      for(const [index,row] of doc.rows.entries()){
        if(stop)return;
        const digest=await crypto.subtle.digest("SHA-256",await files[index].file.arrayBuffer());
        if(Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,"0")).join("")!==row.source_hash)
          throw Error(l("Original geändert: ","Source changed: ")+row.path);
      }
      for(const {file,path} of files.slice(doc.rows.length)){
        if(stop)return;
        note.textContent=path;
        const audio=await new Promise((ok,no)=>{
          const reader=new FileReader();
          reader.onerror=no;
          reader.onload=()=>ok(reader.result.split(",")[1]);
          reader.readAsDataURL(file);
        });
        doc=await api({action:"add",id:doc.id,revision:doc.revision,path,audio});
      }
      files=[];flagDraft(panel,false);
    }
    for(const [index,row] of doc.rows.entries()){
      if(stop)break;
      if(row.take)continue;
      note.textContent=(index+1)+" / "+doc.count+" · "+row.path;
      await process(index,{});
      const processed=doc.rows[index];
      if(!processed.take&&needs[processed.issue])break;
    }
    show();
  }));
  function add(next){
    if(dirty)return;
    const all=[...files,...next];
    const bad=all.filter(x=>!/\.(wav|flac|mp3|ogg|m4a|opus)$/i.test(x.path)||!x.file.size||x.file.size>5*1024*1024);
    if(bad.length||new Set(all.map(x=>x.path.toLowerCase())).size!==all.length||all.length>500)
      throw Error(l("Auswahl abgelehnt. Doppelte Pfade, Größe oder Format prüfen. ","Selection rejected. Check duplicate paths, size or format. ")+bad.map(x=>x.path).join(", "));
    files=all.sort((a,b)=>a.path.localeCompare(b.path,undefined,{numeric:true}));
    if(doc&&doc.rows.length<doc.count){
      if(files.length!==doc.count||doc.rows.some((row,i)=>row.path!==files[i].path)){
        files=[];
        throw Error(l("Für die Wiederaufnahme dieselbe Auswahl verwenden.","Select the same files to resume."));
      }
    }else{projects.value="";doc=null;noncommercial=false;}
    assistance.hidden=setup.hidden=true;
    folderRoles.disabled=!!doc;
    rows.replaceChildren();
    flagDraft(panel,!!files.length);
    note.textContent=files.length+" · "+files.map(x=>x.path).join(", ");
  }
  async function process(index,edit){
    doc=await api({action:"process",id:doc.id,index,revision:doc.revision,backend:device.value,locale:language.value,noncommercial,...edit});
  }
  function show(){
    for(const player of rows.querySelectorAll("audio[src]"))URL.revokeObjectURL(player.src);
    rows.replaceChildren();
    assistance.hidden=true;
    folderRoles.disabled=!!doc;
    if(!doc){note.textContent="";return;}
    folderRoles.checked=!!doc.folder_roles;
    if(doc.rows.length&&projects.selectedIndex>0)
      projects.options[projects.selectedIndex].text=doc.rows[0].path+" · "+doc.rows.filter(x=>x.take).length+"/"+doc.count+" · "+doc.id.slice(0,6);
    note.textContent=doc.rows.length+" / "+doc.count+" · "+doc.rows.filter(x=>x.take).length+l(" Aufnahmen · "," takes · ")+doc.output;
    if(doc.rows.length<doc.count){
      note.textContent+=l(" · Dieselben Dateien erneut auswählen."," · Choose the same files again.");
      return;
    }
    const blocked=doc.rows.find(row=>!row.take&&needs[row.issue]);
    if(blocked)help(blocked);
    doc.rows.forEach((row,index)=>{
      const item=el("details",{},el("summary",{},row.path+" · "+(row.language||"?")+" → DE · "+(problems[row.issue]||row.issue||row.delivery||"…")));
      item.ontoggle=()=>{
        if(!item.open||item.childElementCount>1)return;
        const source=el("textarea",{value:row.source||"",maxLength:400});
        const target=el("textarea",{value:row.target||"",maxLength:400});
        const role=el("input",{value:row.role||"",maxLength:80,placeholder:l("Unbekannt","Unknown")});
        const voice=choice(doc.rows.map((v,i)=>[String(i),v.role?v.role+" · "+v.path:v.path]));
        voice.value=String(row.voice??index);
        const effect=choice([["none",l("Ohne","None")],["phone",l("Telefon","Phone")],["radio",l("Funk","Radio")]]);
        effect.value=row.effect||"none";
        const direction=choice([["auto",l("Vom Original","From original")],["neutral","Neutral"],["whisper",l("Flüstern","Whisper")],
          ["emphasis",l("Betont","Emphasized")],["joy",l("Freudig","Joyful")],["sad",l("Traurig","Sad")],
          ["fear",l("Ängstlich","Scared")],["anger",l("Wütend","Angry")]]);
        direction.value=row.direction||"auto";
        const play=(name,kind)=>button(name,()=>run(async()=>{
          const {audio}=await api({action:"listen",id:doc.id,index,kind,revision:doc.revision});
          const player=item.querySelector("audio");
          if(player.src)URL.revokeObjectURL(player.src);
          player.src=URL.createObjectURL(new Blob([Uint8Array.from(atob(audio),c=>c.charCodeAt(0))],{type:"audio/wav"}));
          await player.play();
        }));
        const save=button(l("Diese Zeile neu rendern","Render this line"),()=>run(async()=>{
          await process(index,{source:source.value,target:target.value,role:role.value,voice:Number(voice.value),effect:effect.value,direction:direction.value});
          dirty=false;flagDraft(panel,false);show();
          rows.children[index].open=true;rows.children[index].firstChild.focus();
        }));
        for(const node of [source,target,role,voice,effect,direction])node.oninput=()=>{
          dirty=true;flagDraft(panel,true);start.disabled=projects.disabled=true;
          for(const other of rows.children)if(other!==item)other.inert=true;
        };
        for(const other of [doc.rows[index-1],doc.rows[index+1]]){
          if(other?.source)item.append(el("small",{},other.path+" · "+other.source+" → "+(other.target||"…")));
        }
        if(row.take_file)item.append(el("small",{},row.take_file));
        if(row.heard)item.append(el("small",{},l("Erkannt: ","Recognized: ")+row.heard));
        item.append(el("div",{className:"row"},play("A · Original","source"),row.take&&play("B · DE","take"),
          row.previous_file&&play(l("Vorige Fassung","Previous take"),"previous"),el("audio",{controls:true})),
          field("Original",source),field(l("Deutsch","German"),target),
          el("div",{className:"row"},field(l("Rolle","Role"),role),field(l("Stimme","Voice"),voice),field(l("Effekt","Effect"),effect),field(l("Regie","Direction"),direction),save));
      };
      rows.append(item);
    });
  }
  async function run(task){
    if(busy)return;
    busy=true;panel.disabled=true;
    try{await task();}
    catch(error){note.textContent=error.message||l("Vorgang fehlgeschlagen","Operation failed");}
    finally{cancel.hidden=true;panel.disabled=false;busy=false;projects.disabled=dirty||!!files.length;start.disabled=dirty||(!files.length&&(!doc||doc.rows.length!==doc.count));}
  }
  projects.onchange=()=>run(async()=>{
    doc=projects.value?await api({action:"open",id:projects.value}):null;
    noncommercial=false;setup.hidden=true;
    language.value=doc?.locale||"auto";
    if(doc?.backend)device.value=doc.backend;
    show();
  });
  const panel=el("fieldset",{className:"stack quick-audio"},el("legend",{},l("Audio synchronisieren","Dub audio")),
    el("strong",{},l("Dateien oder Ordner hier ablegen · Original automatisch → Deutsch","Drop files or folders here · Auto → German")),
    el("div",{className:"row"},input,folder,button(l("Dateien","Files"),()=>input.click()),button(l("Ordner","Folder"),()=>folder.click()),start,button(l("Modelle einrichten","Set up models"),()=>configure()),
      button(l("Auswahl leeren","Clear selection"),()=>{if(!dirty){files=[];flagDraft(panel,false);projects.value="";projects.onchange();}})),
    el("small",{},"WAV · FLAC · MP3 · OGG · M4A · OPUS · 1–15 s · ≤ 5 MiB · ≤ 500"),
    el("details",{},el("summary",{},l("Details und gespeicherte Stapel","Details and saved batches")),
      el("div",{className:"row"},field("Original",language),field(l("Gerät","Device"),device),el("label",{},folderRoles,l(" Unterordner als Rollennamen"," Use subfolders as role names")),projects)),note,assistance,rows);
  panel.ondragover=e=>e.preventDefault();
  panel.ondrop=e=>{
    e.preventDefault();
    if(dirty||busy)return;
    const entries=Array.from(e.dataTransfer.items,i=>i.webkitGetAsEntry?.());
    const fallback=Array.from(e.dataTransfer.files);
    run(async()=>{
      const next=[];
      if(entries.length&&entries.every(Boolean))for(const entry of entries)await collect(entry,"",next);
      else for(const file of fallback)next.push({file,path:file.name});
      add(next);
    });
  };
  run(async()=>{
    const result=await api({action:"list"});
    for(const id of result.ids)projects.add(new Option(result.labels?.[id]||id,id));
    if(result.ids.length)note.textContent=result.ids.length+l(" gespeicherte Stapel unter Details"," saved batches in Details");
  });
  const cancel=button(l("Nach dieser Zeile stoppen","Stop after line"),()=>{stop=true;cancel.hidden=true;},{hidden:true});
  return el("div",{className:"stack"},panel,cancel,setup);
}

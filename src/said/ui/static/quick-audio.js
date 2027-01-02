import {el,button,flagDraft,speechDevice,languageName,downloadBlob,downloadJSON} from "./dom.js";

const audioPath=/\.(wav|flac|mp3|ogg|m4a|opus)$/i;
const maxBytes=5*1024*1024;
async function audioHash(bytes){
  const digest=await crypto.subtle.digest("SHA-256",bytes);
  return Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,"0")).join("");
}

class FolderReadError extends Error {}
async function collect(entry,prefix,files){
  const path=prefix+entry.name;
  if(entry.isFile){
    // Unsupported assets need only a path. Opening them may fail on locked game files.
    const item={path};
    if(audioPath.test(path)){
      try{item.file=await new Promise((ok,no)=>entry.file(ok,no));}
      catch{item.unreadable=true;}
    }
    files.push(item);
    return;
  }
  let reader;
  for(;;){
    let page;
    try{
      reader??=entry.createReader();
      page=await new Promise((ok,no)=>reader.readEntries(ok,no));
    }catch{throw new FolderReadError(path);}
    if(!page.length)return;
    for(const child of page)await collect(child,path+"/",files);
  }
}

export function quickAudio(request,t,setupView,inspectGame){
  const q=(key,values={})=>t("quick."+key).replace(/\{(count|role|total)\}/g,(_,name)=>values[name]);
  const label=key=>()=>q(key);
  const api=data=>request("/api/quick-audio",data);
  const note=el("output",{role:"status"});
  const exportPath=el("code",{dir:"auto"});
  const exportBatch=button(label("exportBatch"),()=>run(publish));
  const partialAction=el("span",{});
  const result=el("div",{className:"row",hidden:true},exportBatch,partialAction,
    el("span",{"aria-live":"polite"},exportPath));
  let verifiedExport=null;
  function resetExport(){
    verifiedExport=null;
    result.hidden=true;
    exportPath.textContent="";
  }
  function showExport(){
    const total=doc.count,count=doc.rows.filter(row=>row.take).length;
    result.hidden=dirty||!count||doc.rows.length!==total;
    exportBatch.hidden=count!==total;
    partialAction.replaceChildren();
    if(count&&count<total)
      partialAction.append(button(()=>q("exportPartial",{count,total}),()=>run(()=>publish(true))));
  }
  async function publish(partial=false,receipt=null){
    if(dirty||!doc||result.hidden)return;
    const takes=doc.rows.filter(row=>row.take),count=takes.length;
    if(!count||doc.rows.length!==doc.count||partial!==(count<doc.count))return;
    cancel.hidden=true;
    verifiedExport=null;
    exportPath.replaceChildren(el("span",{},label("exporting")));
    try{
      const data=receipt||await api({action:partial?"export_partial":"export",id:doc.id,revision:doc.revision,count});
      acceptExport(data,takes,partial);
    }catch(error){
      exportFailure(error.body?.error);
    }
  }
  function acceptExport(data,takes,partial){
    const count=takes.length;
    if(data.revision!==doc.revision||data.count!==count||!data.folder||
       !!data.partial!==partial||(partial&&data.total!==doc.count))throw Error();
    if(!Array.isArray(data.paths)||data.paths.length!==count||
       data.paths.some((path,i)=>typeof path!=="string"||takes[i].take_file.split("/").slice(2).join("/")!==path))throw Error();
    verifiedExport={receipt:{revision:data.revision,count},paths:new Map(takes.map((row,i)=>[row,data.paths[i]]))};
    exportPath.textContent=data.folder;
  }
  function exportFailure(code){
    const why={export_space:label("exportSpace"),export_changed:label("exportChanged"),
      export_collision:label("exportCollision"),stale:label("exportStale")};
    exportPath.replaceChildren(el("span",{},why[code]||label("exportFailed")));
  }
  const problems={
    translation_consent:label("consent"),
    voice_pending:label("pending"),
    voice_review:label("sample"),transcript_review:label("transcriptReview"),
    vulkan_unavailable:label("vulkan"),
    speech_setup:label("asr"),
    translation:label("translation"),
    translation_length:label("translationLength"),
    translation_input:label("translationInput"),
    model_not_ready:label("drama"),
    voice_language:label("language"),unsupported_source:label("unsupportedSource"),
    voice_length:label("length"),
    pronunciation_review:label("pronunciation"),check_failed:label("checkFailed"),
    ending:label("ending"),timing:label("timing"),
    no_activity:label("noActivity"),digital_silence:label("digitalSilence"),no_speech:label("noSpeech"),invalid_reference:label("sample"),
    audio_error:label("audio")
  };
  const assistance=el("div",{className:"stack",hidden:true});
  const setup=el("div",{hidden:true});
  // Session-only opt-in for the selected batch. Never restore permission from a receipt.
  let noncommercial=false;
  const confirmTranslation=el("input",{type:"checkbox",autocomplete:"off"});
  const translationChoice=el("label",{className:"quick-consent",hidden:true},
    confirmTranslation," ",label("confirmTranslation"));
  function setTranslationConsent(enabled){
    noncommercial=enabled===true;
    confirmTranslation.checked=noncommercial;
  }
  confirmTranslation.onchange=()=>setTranslationConsent(confirmTranslation.checked);
  const needs={vulkan_unavailable:"device",speech_setup:"asr",model_not_ready:"drama3",translation:"translation",translation_consent:"consent"};
  const pendingCheck=row=>row.take&&(row.check_pending||row.issue==="speech_setup");
  let pendingSetup,lineConsent;
  const acceptedLine=()=>lineConsent?.doc===doc&&lineConsent.revision===doc.revision&&
    lineConsent.index===doc.resume_line;
  function savedModel(data,texture){
    const waiting=pendingSetup;
    if(!waiting||setup.hidden||!setup.isConnected||busy||dirty||start.disabled||
       waiting.doc!==doc||waiting.revision!==doc.revision||
       waiting.backend!==device.value||waiting.locale!==language.value)return;
    const ready=texture
      ? waiting.issue==="translation"&&(noncommercial||acceptedLine())&&
        data.texture_presets?.some(pin=>pin.id===texture&&pin.task==="print-translation")&&
        data.texture_status?.[texture]==="sizes_match"
      : waiting.issue==="speech_setup"
        ? (data.models.asr?.state==="asr_ready"&&data.models.asr.adapter_available!==false)||
          (waiting.fixedLanguage&&data.models.parakeet?.state==="asr_ready")
        : waiting.issue==="model_not_ready"&&
          (data.drama_selection_saved||data.models.drama3?.state==="available");
    if(!ready)return;
    pendingSetup=null;
    setup.hidden=true;
    note.scrollIntoView({block:"center"});
    resumeOperation(waiting.issue);
  }
  function resumeOperation(issue,accepted=false){
    const index=doc.resume_line;
    if(Number.isInteger(index)){
      const row=doc.rows[index];
      if(!row||row.held||row.issue!==issue||dirty||busy)return;
      return run(async()=>{
        pendingSetup=null;
        const permitted=accepted||acceptedLine();
        const scope=doc.resume_voices;
        const more=remainingVoices(scope,index).length>0;
        stop=false;
        cancel.hidden=!more;
        const retry={index,single_line:true,voice_scope:scope};
        if(pendingCheck(row))await update("check_take",retry);
        else await process(index,{...retry,noncommercial:permitted||noncommercial});
        lineConsent=permitted&&doc.rows[index].issue==="translation"?{doc,index,revision:doc.revision}:null;
        if(more&&!needs[doc.rows[index].issue]){
          try{await renderPending(scope,index);}
          catch(error){show();throw error;}
          openLine(doc.resume_line??index);
        }else refreshEdits(index);
      });
    }
    if(accepted)setTranslationConsent(true);
    resumeButton(issue).click();
  }
  function resumeButton(issue){
    if(doc.translate_only&&["speech_setup","translation","translation_consent"].includes(issue))return translate;
    return doc.transcribe_only&&issue==="speech_setup"?transcribe:start;
  }
  function configure(issue,row){
    if(!setup.childElementCount)setup.append(setupView(savedModel,()=>
      !setup.hidden&&pendingSetup?.issue==="model_not_ready"&&pendingSetup.doc===doc&&
      pendingSetup.revision===doc.revision&&pendingSetup.backend===device.value&&
      pendingSetup.locale===language.value&&!busy&&!dirty?pendingSetup:null));
    setup.hidden=issue?false:!setup.hidden;
    const fixedLanguage=row&&parakeetLanguages.has(pendingCheck(row)?"de":row.source_locale||language.value);
    pendingSetup=issue?{issue,doc,revision:doc.revision,backend:device.value,locale:language.value,fixedLanguage}:null;
    if(setup.hidden)return;
    const key=needs[issue];
    setup.scrollIntoView({block:"start"});
    if(!key)return;
    const origin=document.activeElement,waiting=pendingSetup;
    function reveal(){
      if(setup.hidden||!setup.isConnected||pendingSetup!==waiting||document.activeElement!==origin)return true;
      const target=setup.querySelector('[data-quick-model="'+key+'"]');
      const control=target?.querySelector("summary,input");
      if(!control||control.matches(":disabled"))return false;
      for(let node=target;node&&node!==setup;node=node.parentElement){
        if(node.tagName==="DETAILS")node.open=true;
      }
      if(!control.getClientRects().length)return false;
      control.focus({preventScroll:true});
      control.scrollIntoView({block:"center"});
      return true;
    }
    if(!reveal()){
      const observer=new MutationObserver(()=>{if(reveal())observer.disconnect();});
      observer.observe(setup,{childList:true,subtree:true,attributes:true,attributeFilter:["disabled","hidden"]});
      setTimeout(()=>observer.disconnect(),30000);
    }
  }
  function help(row){
    if(row.issue==="vulkan_unavailable"){
      assistance.hidden=false;
      assistance.replaceChildren(el("strong",{},row.path+" · ",problems[row.issue]),
        button(label("cpu"),()=>{
          if(dirty||busy)return;
          device.value="cpu";
          resumeOperation(row.issue);
        }));
      return true;
    }
    const consent=row.issue==="translation_consent";
    const which={speech_setup:"Faster Whisper",model_not_ready:"Drama 3",translation:"NLLB · CC BY-NC 4.0"}[row.issue];
    if(!consent&&!which)return false;
    assistance.hidden=false;
    const remaining=remainingVoices(doc.resume_voices,doc.resume_line).length;
    const resume=button(consent?label("accept"):remaining?()=>q("resumeVoices",{count:remaining+1}):
      Number.isInteger(doc.resume_line)?label("resumeLine"):label("resume"),()=>{
        if(dirty||busy)return;
        setup.hidden=true;
        resumeOperation(row.issue,consent);
      });
    assistance.replaceChildren(el("strong",{},row.path+" · ",problems[row.issue]),
      el("small",{},()=>consent?q("terms"):
      which+" · "+q("path")),
      el("div",{className:"row"},!consent&&button(label("setup"),()=>configure(row.issue,row)),resume));
    return true;
  }
  const rows=el("div",{className:"stack"});
  function clearRows(){
    cancelSeek?.();
    renderVoices.hidden=true;
    for(const player of panel.querySelectorAll("audio[src]")){
      player.pause();
      URL.revokeObjectURL(player.src);
    }
    rows.replaceChildren();
    rolePanel.hidden=true;
    rolePanel.replaceChildren();
    samplesBox.hidden=true;
    samplesBox.open=false;
    samplesBox.replaceChildren();
  }
  let cancelSeek;
  function seekBeforePlayback(player,offset,loaded){
    return new Promise((resolve,reject)=>{
      const cancel=()=>finish(null);
      cancelSeek=cancel;
      const timer=setTimeout(()=>finish(false),15000);
      function finish(ok){
        if(cancelSeek!==cancel)return;
        cancelSeek=null;
        clearTimeout(timer);
        player.onloadedmetadata=player.onseeked=player.onerror=null;
        if(ok===false)reject(Error(q("audio")));
        else resolve(ok);
      }
      function position(){
        if(cancelSeek!==cancel)return;
        if(offset>=player.duration)return finish(true);
        player.onseeked=()=>finish(true);
        player.currentTime=offset;
        if(!player.seeking)finish(true);
      }
      player.onerror=()=>finish(false);
      if(loaded)position();
      else player.onloadedmetadata=position;
    });
  }
  function audioURL(audio){
    return URL.createObjectURL(new Blob([Uint8Array.from(atob(audio),c=>c.charCodeAt(0))],{type:"audio/wav"}));
  }
  function playback(item,player,playing,index,sync){
    return (name,kind,seek,clip=index)=>{
      const control=button(name,async()=>{
        if(busy)return;
        await run(async()=>{
          const same=player.dataset.clip===String(clip);
          const offset=seek??(same&&sync?.checked&&!player.ended&&player.dataset.kind!==kind?player.currentTime:0);
          pauseOthers(null);
          const {audio}=await api({action:"listen",id:doc.id,index:clip,kind,revision:doc.revision});
          if(!item.open||!item.isConnected||document.querySelector("dialog:modal"))return;
          // The server just verified this same take against the stored hash.
          // Keep the decoded player buffer for consecutive word or pause jumps.
          const loaded=kind==="take"&&same&&player.dataset.kind===kind&&
            player.dataset.hash===doc.rows[clip].take_hash&&player.readyState>=1&&!player.error;
          if(!loaded){
            if(player.src)URL.revokeObjectURL(player.src);
            player.src=audioURL(audio);
            player.dataset.hash=kind==="take"?doc.rows[clip].take_hash:"";
          }
          player.dataset.kind=kind;
          player.dataset.clip=String(clip);
          playing.hidden=false;
          playing.replaceChildren(el("bdi",{},name)," · ",el("bdi",{},kind==="sample"?sampleName(clip-doc.count):doc.rows[clip].path));
          for(const peer of item.querySelectorAll("button[aria-pressed]"))
            peer.setAttribute("aria-pressed",String(peer===control));
          // A slow media seek must not keep the fieldset disabled or trap keyboard focus.
          const url=player.src;
          const play=()=>item.open&&control.isConnected&&player.src===url&&
            !document.querySelector("dialog:modal")?player.play():undefined;
          const failed=error=>{
            if(!control.isConnected||player.src!==url||error.name==="AbortError")return;
            control.setAttribute("aria-pressed","false");
            playing.replaceChildren(el("span",{role:"alert"},label("audio")));
          };
          if(offset>0||loaded)seekBeforePlayback(player,offset,loaded).then(ok=>ok&&play()).catch(failed);
          else play()?.catch(failed);
        });
        if(item.open&&control.isConnected)control.focus({preventScroll:true});
      },{"aria-pressed":"false"});
      return control;
    };
  }
  function pauseOthers(current){
    cancelSeek?.();
    for(const player of panel.querySelectorAll("audio[src]"))if(player!==current)player.pause();
  }
  const review=el("select",{"aria-label":label("reviewLines"),hidden:true});
  let heldTitle=label("held");
  const heldLines=el("select",{"aria-label":()=>heldTitle(),hidden:true});
  function nextReview(){
    const anchor=doc.review_anchor;
    const index=Number.isInteger(anchor?.index)?anchor.index:-1;
    const row=doc.rows[index];
    if(row?.take_hash&&row.take_hash===anchor.take_hash&&reviewable(row)){
      // Undo returns to the reopened line. A completed decision advances.
      if(!reviewed(row))return index;
      const next=doc.rows.findIndex((other,i)=>i>index&&needsReview(other));
      if(next>=0)return next;
    }
    return doc.rows.findIndex(needsReview);
  }
  function openLine(index){
    const item=rows.children[index];
    item.open=true;
    item.firstChild.focus();
    item.firstChild.scrollIntoView({block:"center"});
  }
  for(const menu of [review,heldLines])menu.onchange=()=>{
    if(!menu.value)return;
    openLine(Number(menu.value));
    menu.value="";
  };
  const delivery={auto:label("fromSource"),neutral:label("neutral"),whisper:label("whisper"),
    emphasis:label("emphasis"),joy:label("joy"),sad:label("sad"),fear:label("fear"),anger:label("anger")};
  const flaggedTake=row=>row.issue||row.timing_review||row.contour==="unavailable";
  const reviewable=row=>row.take&&row.take_hash&&!row.held&&!pendingCheck(row)&&flaggedTake(row)&&
    (!row.issue||["timing","pronunciation_review","ending"].includes(row.issue));
  const reviewed=row=>!!reviewable(row)&&row.reviewed_hash===row.take_hash;
  const needsReview=row=>!row.held&&(!row.take?(doc.translate_only?!row.target||!!row.issue:!doc.transcribe_only||!row.source||!!row.issue):
    pendingCheck(row)||(flaggedTake(row)&&!reviewed(row)));
  // Prioritize observable failures in the picker only. Keep the scene order
  // for listening, marking the next line, resuming and exporting.
  function reviewPriority(row){
    if(row.source_error||pendingCheck(row)||row.issue==="ending")return 0;
    if(row.negation_checks?.length)return 1;
    if(!row.take)return row.issue?1:5;
    if(row.issue==="pronunciation_review")return 2;
    if(row.timing_review||row.issue==="timing")return 3;
    return 4;
  }
  // Compare written digits only. Spelled numbers and unit conversions need human review.
  function digitChange(source,target){
    if(!source?.trim()||!target?.trim())return null;
    const groups=text=>text.normalize("NFKC").match(/\p{Nd}+/gu)||[];
    const a=groups(source),b=groups(target);
    return a.join(" ")===b.join(" ")?null:[a.join(" · ")||"∅",b.join(" · ")||"∅"];
  }
  // Report only the saved batch. Local paths, transcripts and voice data stay out.
  const report=el("details",{hidden:true,className:"batch-report"});
  const filterLanguage=row=>canCorrectedHolds&&row.source_locale&&!["auto","batch"].includes(row.source_locale)
      ?row.source_locale:row.detected_language;
  const effectiveVoice=(row,index)=>row.voice??doc.folder_defaults?.[index]??index;
  // Conservative text-length screen for the saved German script. Use the fastest
  // comparable take before global speed-up and the full original clip as budget.
  function paceRisks(rows){
    const rates=new Map(),risks=new Set();
    function sample(row,index){
      if(!row.role||row.held||row.source_error||row.issue||
         !row.target||/\p{N}/u.test(row.target))return;
      const letters=row.target.normalize("NFC").match(/\p{L}/gu)?.length||0;
      if(letters<10)return;
      const key=JSON.stringify([row.role,effectiveVoice(row,index),row.direction||"auto",row.effect||"none"]);
      return {key,letters};
    }
    for(const [index,row] of rows.entries()){
      if(!row.take||row.timing_review||pendingCheck(row)||!(row.duration_ms>0)||!row.attempts)continue;
      const info=sample(row,index);
      if(!info)continue;
      const group=rates.get(info.key)||{texts:new Set(),fastest:Infinity};
      group.texts.add(row.target.trim().toLowerCase());
      group.fastest=Math.min(group.fastest,row.duration_ms*(row.tempo??1)/info.letters);
      rates.set(info.key,group);
    }
    rows.forEach((row,i)=>{
      if(row.take||!(row.source_ms>0))return;
      const info=sample(row,i),group=info&&rates.get(info.key);
      if(group?.texts.size>=2&&group.fastest*info.letters>row.source_ms*1.12+80)risks.add(i);
    });
    return risks;
  }
  function channelCandidate(row){
    return !!(row?.channel_hint&&row.source&&!row.source_error&&!row.held&&
      (!row.effect||row.effect==="none"));
  }
  const channelReview=row=>channelCandidate(row)&&row.dry_choice!==row.source_hash;
  function batchReport(){
    const risks=paceRisks(doc.rows);
    const counts=new Map(),languages=new Map(),devices=new Map(),pendingLanguages=new Map();
    const add=(map,key)=>map.set(key,(map.get(key)||0)+1);
    const clips=Array.from({length:doc.count},(_,i)=>{
      const row=doc.rows[i];
      const status=!row?"awaiting_upload":row.held?(row.held_for_language?"language_hold":"held"):row.issue||(!row.take?(row.target?"translated":row.source?"transcribed":"not_rendered"):
        pendingCheck(row)?"check_failed":row.timing_review?"timing":
        row.contour==="unavailable"?"no_contour":"rendered");
      add(counts,status);
      if(row?.detected_language)add(languages,row.detected_language);
      const pending=!!row&&!row.held&&!row.take;
      const group=pending?filterLanguage(row)||"unknown":null;
      if(pending)add(pendingLanguages,group);
      const backend=row?.take&&["cpu","vulkan"].includes(row.backend)?row.backend:null;
      if(backend)add(devices,backend);
      return {path:row?.path??doc.selection?.[i]?.path??null,status,
        term_review:!!(row?.target&&row.term_hints?.length),
        digit_change:!!digitChange(row?.source,row?.target),
        negation_translation:!!row?.negation_checks?.includes("translation"),
        negation_recording:!!row?.negation_checks?.includes("recording"),
        retry_outcome:row?.retry_outcome||null,
        held:!!row?.held,held_for_language:row?.held_for_language||null,issue:row?.issue||null,
        source_hash:row?.source_hash??doc.selection?.[i]?.source_hash??null,
        exported_path:verifiedExport?.paths.get(row)??null,
        backend,cpu_fallback:backend==="cpu"&&row.cpu_fallback===true,
        original_hash:row?.original_hash,detected_language:row?.detected_language??null,
        source_language:row?.language??null,pending_language:group,take:!!row?.take,take_hash:row?.take?row.take_hash:null,
        transcribed:!!row?.source,needs_review:!!row&&!!needsReview(row),reviewed:!!row&&reviewed(row),source_error:!!row?.source_error,
        reused_from:Number.isInteger(row?.reused_from)?doc.rows[row.reused_from]?.path??null:null,
        channel_hint:row?.channel_hint??null,check_channel:channelReview(row),
        possible_overrun:risks.has(i),source_ms:row?.source_ms??null,
        tempo:row?.tempo??null,attempts:row?.attempts??null,
        duration_ms:row?.duration_ms??null,window_ms:row?.window_ms??null,
        timing_review:!!row?.timing_review,pause_shift_ms:row?.pause_shift_ms??null,check_pending:!!row&&!!pendingCheck(row),
        contour_unavailable:row?.contour==="unavailable"};
    });
    return {schema:"said.quick_audio.batch.v1",revision:doc.revision,total:doc.count,
      intake:doc.intake??null,uploaded:doc.rows.length,takes:clips.filter(c=>c.take).length,
      transcripts:clips.filter(c=>c.transcribed).length,review:clips.filter(c=>c.needs_review).length,by_status:Object.fromEntries(counts),
      reused:clips.filter(c=>c.reused_from).length,
      check_channels:clips.filter(c=>c.check_channel).length,
      possible_overruns:risks.size,
      term_reviews:clips.filter(c=>c.term_review).length,
      digit_changes:clips.filter(c=>c.digit_change).length,
      negation_translations:clips.filter(c=>c.negation_translation).length,
      negation_recordings:clips.filter(c=>c.negation_recording).length,
      rendered_devices:Object.fromEntries(devices),cpu_fallbacks:clips.filter(c=>c.cpu_fallback).length,
      detected_languages:Object.fromEntries(languages),pending_languages:Object.fromEntries(pendingLanguages),
      verified_export:verifiedExport?.receipt.count===doc.count?verifiedExport.receipt:null,
      verified_partial_export:verifiedExport?.receipt.count<doc.count?verifiedExport.receipt:null,clips};
  }
  // Compare original bytes, not editable replacements or the names of game assets.
  function referenceCheck(summary,states,isCurrent){
    const output=el("div",{className:"reference-results",role:"status"});
    const picker=el("input",{type:"file",multiple:true,webkitdirectory:true,hidden:true});
    const choose=button(label("compareFolder"),()=>picker.click());
    let generation=0,comparison=null;
    const save=button(label("saveComparison"),()=>run(async()=>{
      const snapshot=comparison;
      if(!snapshot||!save.isConnected)return;
      if(!await isCurrent()||snapshot!==comparison||!save.isConnected)throw Error(q("exportStale"));
      downloadJSON("said-reference-"+doc.id.slice(0,8)+"-"+summary.revision+".json",
        JSON.stringify(snapshot,null,2));
    }),{hidden:true});
    function resetComparison(){
      comparison=null;
      save.hidden=true;
    }
    const clear=button(label("clearComparison"),()=>{
      resetComparison();
      generation++;
      choose.disabled=false;
      output.replaceChildren();
      clear.hidden=true;
      choose.focus();
    });
    clear.hidden=true;
    picker.onchange=async()=>{
      const selected=Array.from(picker.files);
      picker.value="";
      if(!selected.length||busy||dirty||!output.isConnected)return;
      const current=++generation;
      resetComparison();
      const audio=selected.filter(file=>audioPath.test(file.name));
      clear.hidden=false;
      const ignored=selected.length-audio.length;
      const skipped=el("small",{},label("skipped")," · "+ignored);
      if(!audio.length||audio.length>maxClips){
        output.replaceChildren(skipped,el("p",{},audio.length?()=>q("maxClips",{count:maxClips}):label("rejected")));
        return;
      }
      const groups=new Map();
      function group(hash){
        if(!groups.has(hash))groups.set(hash,{refs:[],clips:[]});
        return groups.get(hash);
      }
      summary.clips.forEach((clip,index)=>group(clip.original_hash||clip.source_hash).clips.push({clip,index}));
      const progress=el("progress",{max:audio.length,value:0,"aria-label":label("compareFolder")});
      output.replaceChildren(progress);
      choose.disabled=true;
      try{
        for(const file of audio){
          if(!output.isConnected||current!==generation)return;
          if(!file.size||file.size>maxBytes){
            output.replaceChildren(skipped,el("p",{},label("rejected")," · ",file.name," · ",
              label(file.size?"tooLarge":"emptyFile")));
            return;
          }
          const hash=await audioHash(await file.arrayBuffer());
          if(current!==generation)return;
          group(hash).refs.push(file.webkitRelativePath||file.name);
          progress.value++;
        }
        if(!await isCurrent()){
          if(current===generation)output.replaceChildren(el("p",{},label("exportStale")));
          return;
        }
        if(current!==generation||!output.isConnected)return;
        let matched=0;
        const differences=el("ul",{}),matches=el("ul",{});
        const breakdown=new Map(),extras=new Map(),entries=[],records=[];
        function tally(map,codes,n,ambiguous){
          if(!n)return [];
          const labels=ambiguous?["ambiguous"]:codes;
          for(const code of labels)map.set(code,(map.get(code)||0)+(ambiguous?n:1));
          return labels;
        }
        const languageOf=clip=>clip.original_hash&&clip.original_hash!==clip.source_hash
          ?"replaced":clip.detected_language||"unknown";
        const names={unknown:label("undetected"),replaced:label("replacedInput"),ambiguous:label("mixedCopies")};
        const name=code=>names[code]||(()=>sourceName(code));
        for(const [hash,{refs,clips}] of groups){
          const count=Math.min(refs.length,clips.length);
          matched+=count;
          // Surplus copies with different results have no unique pairing.
          const codes=clips.map(({clip})=>languageOf(clip));
          const ambiguous=count>0&&clips.length>count&&new Set(codes).size>1;
          const covered=tally(breakdown,codes.slice(0,count),count,ambiguous);
          const surplus=tally(extras,codes.slice(count),clips.length-count,ambiguous);
          for(const code of surplus)covered.push("extra:"+code);
          // Keep the entire hash group. Duplicate names cannot establish pairings.
          records.push({original_sha256:hash,matched:count,missing:refs.length-count,
            extra:clips.length-count,ambiguous_language:ambiguous,
            references:refs.map(path=>path.slice(path.indexOf("/")+1)).sort(),
            clips:clips.map(({clip})=>({path:clip.path,status:clip.status,issue:clip.issue,
              language_result:languageOf(clip),source_sha256:clip.source_hash,
              held:clip.held,needs_review:clip.needs_review}))});
          const equal=refs.length===clips.length;
          const item=el("li",{},label("referenceFiles")," × "+refs.length+" · ",label("batchReport")," × "+clips.length);
          for(const path of refs)item.append(el("div",{dir:"auto"},path));
          if(ambiguous)item.append(el("strong",{},names.ambiguous));
          for(const {clip,index} of clips){
            const jump=button(clip.path,()=>{if(!busy&&!dirty&&item.isConnected)openLine(index);},{dir:"auto"});
            item.append(el("div",{},jump," · ",name(languageOf(clip))," · ",states[clip.status]||label("failed")));
          }
          if(refs.length>clips.length)covered.push("missing");
          if(clips.length>refs.length)covered.push("extra");
          entries.push({item,covered});
          (equal?matches:differences).append(item);
        }
        const totals=el("p",{},label("byteMatches")," · "+matched+" / "+audio.length," · ",
          label("missingFiles")," · "+(audio.length-matched)," · ",label("extraFiles")," · "+(summary.total-matched));
        const details=el("details",{hidden:!matches.childElementCount},el("summary",{},label("byteMatches")),matches);
        output.replaceChildren(totals,skipped);
        {
          const filter=el("select",{"aria-label":label("compareFolder")},el("option",{value:""},label("allGroups")));
          if(audio.length>matched)filter.append(el("option",{value:"missing"},label("missingFiles")));
          if(summary.total>matched)filter.append(el("option",{value:"extra"},label("extraFiles")));
          function languages(map,total,extra){
            if(!total||!map.size)return;
            const counts=el("ul",{className:extra?"extra-languages":"matched-languages"});
            for(const [code,n] of map){
              const caption=()=>name(code)()+" · "+n+" / "+total;
              counts.append(el("li",{},caption));
              filter.append(el("option",{value:extra?"extra:"+code:code},
                extra?()=>q("extraFiles")+" · "+caption():caption));
            }
            output.append(el("strong",{},extra?label("extraFiles"):label("matchedLanguage")),counts);
          }
          languages(breakdown,audio.length,false);
          languages(extras,summary.total-matched,true);
          filter.onchange=()=>{
            for(const {item,covered} of entries)item.hidden=!!filter.value&&!covered.includes(filter.value);
            details.hidden=!matches.querySelector("li:not([hidden])");
            details.open=!!filter.value&&!details.hidden;
          };
          output.append(filter);
        }
        output.append(differences,details);
        comparison={schema:"said.quick_audio.reference.v1",revision:summary.revision,
          reference_total:audio.length,ignored_files:ignored,batch_total:summary.total,
          matched,missing:audio.length-matched,extra:summary.total-matched,
          matched_languages:Object.fromEntries(breakdown),extra_languages:Object.fromEntries(extras),groups:records};
        save.hidden=false;
      }catch{
        if(current===generation)output.replaceChildren(el("p",{},label("failed")));
      }finally{
        if(current===generation)choose.disabled=false;
        if(current===generation&&document.activeElement===document.body&&output.isConnected)choose.focus({preventScroll:true});
      }
    };
    return el("div",{className:"reference-check"},el("small",{},label("compareHint")),
      el("div",{className:"row"},picker,choose,save,clear),output);
  }
  function showReport(){
    const summary=batchReport(),revision=doc.revision,id=doc.id;
    const unchanged=()=>!dirty&&doc?.id===id&&doc.revision===revision;
    async function isCurrent(){
      if(!unchanged())return false;
      const saved=await api({action:"revision",id});
      return unchanged()&&saved.id===id&&saved.revision===revision;
    }
    const states={...problems,held:label("held"),language_hold:label("languageHold"),awaiting_upload:label("awaitingUpload"),
      not_rendered:label("notRendered"),translated:label("translated"),transcribed:label("transcribed"),no_contour:label("noContour"),rendered:label("rendered")};
    const list=el("ul",{});
    const groups=new Map();
    summary.clips.forEach((clip,index)=>{
      if(index>=summary.uploaded)return;
      if(!groups.has(clip.status))groups.set(clip.status,[]);
      groups.get(clip.status).push(index);
    });
    function reportGroup(state,n,indices){
      const entry=el("li",{},n+" · ",state);
      const jump=index=>{
        if(!busy&&unchanged()&&entry.isConnected)openLine(index);
      };
      if(indices?.length===1){
        const index=indices[0];
        entry.append(" ",button(summary.clips[index].path,()=>jump(index),{dir:"auto"}));
      }else if(indices?.length){
        const menu=choice([["","…"],...indices.map(i=>[String(i),summary.clips[i].path])]);
        menu.onchange=()=>{
          if(menu.value!=="")jump(Number(menu.value));
          menu.value="";
        };
        entry.replaceChildren(field(()=>n+" · "+state(),menu));
      }
      list.append(entry);
    }
    for(const [key,n] of Object.entries(summary.by_status))
      reportGroup(states[key]||label("failed"),n,groups.get(key));
    // Advisory only. Do not double-count these clips in the processing totals.
    if(summary.negation_translations)reportGroup(label("negationTranslation"),summary.negation_translations,
      summary.clips.flatMap((clip,i)=>clip.negation_translation?[i]:[]));
    if(summary.negation_recordings)reportGroup(label("negationRecording"),summary.negation_recordings,
      summary.clips.flatMap((clip,i)=>clip.negation_recording?[i]:[]));
    if(summary.term_reviews)reportGroup(label("checkTerms"),summary.term_reviews,
      summary.clips.flatMap((clip,i)=>clip.term_review?[i]:[]));
    if(summary.check_channels)reportGroup(label("checkChannel"),summary.check_channels,
      summary.clips.flatMap((clip,i)=>clip.check_channel?[i]:[]));
    if(summary.reused)reportGroup(label("reused"),summary.reused,
      summary.clips.flatMap((clip,i)=>clip.reused_from?[i]:[]));
    if(summary.possible_overruns)reportGroup(label("possibleOverrun"),summary.possible_overruns,
      summary.clips.flatMap((clip,i)=>clip.possible_overrun?[i]:[]));
    if(summary.digit_changes)reportGroup(label("checkDigits"),summary.digit_changes,
      summary.clips.flatMap((clip,i)=>clip.digit_change?[i]:[]));
    const intake=summary.intake;
    const selection=el("div",{className:"intake"},intake?
      ()=>q("selectionCount",{count:intake.selected,total:intake.presented}):label("selectionUnknown"));
    if(intake&&intake.presented>intake.selected){
      const reasons=el("ul",{});
      for(const [key,n] of Object.entries(intake.excluded))
        if(n)reasons.append(el("li",{},n+" · ",exclusionLabels[key]));
      selection.append(reasons);
    }
    const languages=Object.entries(summary.detected_languages);
    const pending=Object.entries(summary.pending_languages);
    const devices=Object.entries(summary.rendered_devices);
    const checking=el("span",{role:"status"});
    report.replaceChildren(el("summary",{},label("batchReport")," · "+summary.total),selection,list,
      devices.length?el("p",{className:"rendered-devices"},label("device")," · ",
        devices.map(([code,n])=>code.toUpperCase()+" × "+n).join(", "),
        summary.cpu_fallbacks?[" · ",label("cpuFallback")," × "+summary.cpu_fallbacks]:null):"",
      languages.length?el("p",{},label("detected")," · ",
        ()=>languages.map(([code,n])=>sourceName(code)+" × "+n).join(", ")):"",
      pending.length?el("p",{className:"pending-languages"},label("correctedLanguage")," · ",
        ()=>pending.map(([code,n])=>(code==="unknown"?q("undetected"):sourceName(code))+" × "+n).join(", ")):"",
      button(label("saveReport"),()=>run(async()=>{
        if(!unchanged())throw Error(q("exportStale"));
        const takes=doc.rows.filter(row=>row.take);
        if(takes.length&&doc.rows.length===doc.count){
          const count=takes.length,allow_missing=!verifiedExport;
          let checked;
          checking.replaceChildren(el("span",{},label("exporting")));
          try{
            checked=await api({action:"verify_export",id,revision,count,allow_missing});
          }catch(error){
            const code=error.body?.error;
            if(!allow_missing||code!=="export_changed")
              throw Error(q(code==="stale"?"exportStale":code==="export_changed"?"exportChanged":"exportFailed"));
            exportFailure(code);
          }finally{
            checking.replaceChildren();
          }
          if(!unchanged())throw Error(q("exportStale"));
          if(checked&&!(allow_missing&&checked.missing===true))
            acceptExport(checked,takes,count<doc.count);
        }else if(!await isCurrent())throw Error(q("exportStale"));
        downloadJSON("said-batch-"+doc.id.slice(0,8)+"-"+revision+".json",JSON.stringify(batchReport(),null,2));
      })),checking);
    if(summary.uploaded===summary.total&&summary.clips.every(c=>c.original_hash||c.source_hash))
      report.append(referenceCheck(summary,states,isCurrent));
    report.hidden=false;
  }
  function appendTiming(item,row){
    if(!Number.isFinite(row.duration_ms)||!Number.isFinite(row.window_ms))return;
    const delta=row.duration_ms-row.window_ms;
    item.append(el("small",{},label("window")," "+row.window_ms+" ms · DE "+row.duration_ms+
      " ms ("+(delta>0?"+":"")+delta+" ms) · ",label("original")," "+row.slot_ms+" ms"));
    if(Number.isInteger(row.attempts)&&row.attempts>0)
      item.append(el("small",{},label("candidates")," "+row.attempts));
    if(Number.isFinite(row.tempo)&&row.tempo>1)
      item.append(el("small",{},label("speedup")," +"+Number(((row.tempo-1)*100).toFixed(2))+"%"));
  }
  function rowStatus(row){
    const warnings=[];
    if(row.held)return row.held_for_language?q("languageHold"):q("held");
    if(reviewed(row))warnings.push(q("reviewed"));
    if(row.target&&row.term_hints?.length)warnings.push(q("checkTerms"));
    if(row.negation_checks?.includes("translation"))warnings.push(q("negationTranslation"));
    if(row.negation_checks?.includes("recording"))warnings.push(q("negationRecording"));
    if(row.retry_outcome==="selected")warnings.push(q("retrySelected"));
    if(row.retry_outcome==="retained")warnings.push(q("retryRetained"));
    if(row.retry_outcome==="failed")warnings.push(q("alternateFailed"));
    if(pendingCheck(row))warnings.push(q("checkFailed"));
    else if(row.issue)warnings.push(problems[row.issue]?.()||q("failed"));
    if(row.timing_review&&row.issue!=="timing")warnings.push(q("timing"));
    if(row.contour==="unavailable")warnings.push(q("noContour"));
    if(row.contour==="lexical_pitch")warnings.push(q("lexicalPitch"));
    const style=delivery[row.delivery]?.()||({possible_whisper:label("possibleWhisper"),
      unmeasured:label("unmeasured")})[row.delivery]?.();
    return warnings.join(" · ")||(row.take?style||q("german"):row.target?q("translated"):row.source?q("transcribed"):q("notRendered"));
  }

  const choice=items=>el("select",{},items.map(([value,name])=>el("option",{value},name)));
  const folderRoles=el("input",{type:"checkbox"});
  const folderVoice=el("input",{type:"checkbox"});
  const shareVoice=el("label",{hidden:true},folderVoice," ",label("folderVoice"));
  function updateFolderOptions(){
    folderRoles.disabled=folderVoice.disabled=!!doc;
    shareVoice.hidden=!folderRoles.checked;
    if(!folderRoles.checked)folderVoice.checked=false;
  }
  folderRoles.onchange=updateFolderOptions;
  const device=speechDevice(()=>label("device"));
  device.prepend(el("option",{value:"auto",selected:true},label("autoDevice")));
  const sourceLanguages=[],parakeetLanguages=new Set(),languageNames=new Map();
  function sourceName(code){
    const key=document.documentElement.lang+":"+code;
    if(!languageNames.has(key))languageNames.set(key,languageName(code==="zh"?"zh-Hans":code)||code);
    return languageNames.get(key);
  }
  let canSamples=false,canTerms=false,canPreview=false,canFollow=false,canSaveEdits=false,canKeepUnknown=false,canGroup=false,canCorrectedHolds=false,canAlternate=false,canEffect=false,canReviewChannel=false,canSheet=false;
  const scriptPreview=el("div",{role:"status"});
  function sheetRequest(action,fields={}){
    return api({action,id:doc.id,revision:doc.revision,...fields}).catch(error=>{
      const line=error.body?.line;
      const message=error.body?.error==="stale"?q("exportStale"):q("sheetError");
      throw Error(Number.isSafeInteger(line)&&line>0?"TSV #"+line+" · "+message:message);
    });
  }
  const saveSheet=button(label("saveSheet"),()=>run(async()=>{
    if(!doc||dirty)return;
    const {sheet}=await sheetRequest("script_sheet");
    downloadBlob("SAID-"+doc.id.slice(0,8)+".tsv",
      new Blob(["\ufeff",sheet],{type:"text/tab-separated-values;charset=utf-8"}));
  }));
  const pickSheet=el("input",{type:"file",accept:".tsv,.txt",hidden:true});
  const loadSheet=button(label("loadSheet"),()=>pickSheet.click());
  const scriptBox=el("details",{hidden:true,className:"script-sheet"},el("summary",{},label("scriptSheet")),
    el("small",{},label("sheetHint")),el("div",{className:"row"},saveSheet,pickSheet,loadSheet),scriptPreview);
  pickSheet.onchange=()=>run(async()=>{
    const file=pickSheet.files[0];
    pickSheet.value="";
    if(!file||!doc||dirty)return;
    scriptPreview.replaceChildren();
    if(file.size>7*1024**2)throw Error(q("sheetError"));
    let sheet;
    try{sheet=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());}
    catch{throw Error(q("sheetError"));}
    const current=doc,revision=doc.revision;
    const preview=await sheetRequest("preview_script",{sheet});
    if(!preview.edited){
      scriptPreview.append(el("span",{},label("sheetSame")));
      return;
    }
    const apply=button(label("applySheet"),()=>run(async()=>{
      if(dirty||current!==doc||doc.revision!==revision||!apply.isConnected)return;
      const saved=await sheetRequest("apply_script",{sheet,token:preview.token});
      if(saved.id!==current.id||saved.revision!==revision+1)throw Error(q("exportStale"));
      doc=saved;
      pendingSetup=null;
      show();
      return true;
    }).then(done=>{if(done)start.focus();}));
    const cancelSheet=button(label("discard"),()=>{scriptPreview.replaceChildren();loadSheet.focus();});
    scriptPreview.append(el("div",{},label("sheetChanges")," · "+preview.edited+" · ",
      label("sheetRenders")," · "+preview.renders),
      el("details",{},el("summary",{},label("files")," · "+preview.paths.length),
        el("ol",{},preview.paths.map(path=>el("li",{dir:"auto"},path)))),
      el("div",{className:"row"},apply,cancelSheet));
  });

  const groupPanel=el("div",{className:"row",hidden:true});
  function showLanguageGroup(){
    if(!canGroup)return;
    const marked=doc.rows.filter(row=>row.held_for_language);
    const pending=doc.rows.filter(row=>!row.held&&!row.take);
    const counts=new Map();
    const effective=filterLanguage;
    const corrected=pending.some(row=>effective(row)!==row.detected_language);
    for(const row of pending){
      const code=effective(row);
      if(code)counts.set(code,(counts.get(code)||0)+1);
    }
    if(!marked.length&&(!counts.size||[...counts.values()].includes(pending.length)))return;
    const select=choice([["",label("chooseDetected")],...[...counts].map(([code,n])=>
      [code,()=>sourceName(code)+" · "+n+" / "+pending.length])]);
    const unknown=pending.filter(row=>!effective(row)).length;
    const include=el("input",{type:"checkbox"});
    const optional=canKeepUnknown&&!marked.length&&unknown>0;
    const keepUnknown=()=>optional&&!include.checked;
    const toggle=el("label",{hidden:true},include," ",label("holdUnknown")," · "+unknown);
    let count=marked.length,selection;
    const apply=button(marked.length?()=>q("restoreGroup")+" · "+marked.length:
      (canKeepUnknown?label("holdSelection"):label("holdOthers")),()=>run(async()=>{
      if(dirty||!apply.isConnected||groupPanel.hidden||(!marked.length&&!select.value))return;
      try{
        doc=await api({action:"language_holds",id:doc.id,revision:doc.revision,
          language:marked.length?"":select.value,count,selection,...(keepUnknown()?{keep_unknown:true}:{})});
      }catch(error){
        if(error.body?.error==="voice_in_use")throw Error(q("voiceInUse"));
        throw Error(q("exportStale"));
      }
      pendingSetup=null;
      show();
      return true;
    }).then(changed=>{
      if(changed)start.focus();
    }),{disabled:!marked.length});
    const inspect=choice([]);
    const warning=el("span",{role:"status"},label("voiceInUse"));
    const affected=field(label("inspectHolds"),inspect);
    affected.hidden=warning.hidden=true;
    inspect.onchange=()=>{
      if(!inspect.value||busy||dirty||!inspect.isConnected)return;
      openLine(Number(inspect.value));
      inspect.value="";
    };
    select.onchange=include.onchange=()=>{
      toggle.hidden=!optional||!select.value;
      const excluded=new Set();
      if(select.value)doc.rows.forEach((row,index)=>{
        if(!row.held&&!row.take&&effective(row)!==select.value&&
          (effective(row)||!keepUnknown()))excluded.add(index);
      });
      const links=doc.rows.flatMap((row,index)=>
        row.voice!==index&&excluded.has(row.voice)?[index]:[]);
      count=excluded.size;
      selection=canCorrectedHolds?[...excluded]:undefined;
      warning.hidden=!links.length;
      affected.hidden=!excluded.size;
      apply.disabled=!excluded.size||!!links.length;
      preview.textContent=select.value?" · "+count:"";
      inspect.replaceChildren(el("option",{value:""},()=>q("files")+" · "+excluded.size),
        ...links.map(index=>el("option",{value:String(index),dir:"auto"},()=>
          q("voice")+" · "+doc.rows[index].path+" ← "+doc.rows[doc.rows[index].voice].path)),
        ...Array.from(excluded,index=>{
          const row=doc.rows[index];
          return el("option",{value:String(index),dir:"auto"},()=>
            [row.path,effective(row)?sourceName(effective(row)):q("undetected"),
              row.issue&&(problems[row.issue]?.()||q("failed"))].filter(Boolean).join(" · "));
        }));
    };
    const preview=el("span",{});
    apply.append(preview);
    groupPanel.replaceChildren(marked.length?
      el("span",{},label("languageHold")," · ",()=>sourceName(marked[0].held_for_language)):
      field(corrected?label("correctedLanguage"):label("pendingLanguage"),select),toggle,affected,warning,apply);
    groupPanel.hidden=false;
  }
  const language=choice([["auto",label("auto")]]);
  const field=(title,input)=>el("label",{className:"stack"},title,input);
  const samplesBox=el("details",{className:"voice-samples",hidden:true});
  const sampleName=i=>q("savedSample")+" "+(i+1)+" · "+(doc.samples[i].role||doc.samples[i].source.slice(0,40));
  function showSamples(){
    const snapshot=doc,samples=doc.samples||[];
    const player=el("audio",{controls:true,preload:"metadata",onplay:()=>pauseOthers(player)});
    const playing=el("small",{hidden:true,role:"status"});
    const savedPlayer=el("audio",{controls:true,preload:"metadata",onplay:()=>pauseOthers(savedPlayer)});
    const play=playback(samplesBox,savedPlayer,playing,-1);
    const choices=el("div",{className:"stack"});
    const preview=el("div",{className:"stack"});
    function reset(){
      preview.replaceChildren();
      playing.hidden=true;
      player.pause();
      if(player.src){
        URL.revokeObjectURL(player.src);
        player.removeAttribute("src");
        player.load();
      }
    }
    const browse=button(label("browseSamples"),()=>run(async()=>{
      reset();
      const saved=await api({action:"list"});
      const ids=saved.ids.filter(id=>id!==doc.id);
      if(!ids.length)return choices.replaceChildren(el("small",{},label("noSamples")));
      const picker=choice([["",label("browseSamples")],...ids.map(id=>[id,savedLabel(saved,id)])]);
      const list=el("div",{className:"stack"});
      choices.replaceChildren(picker,list);
      picker.onchange=()=>run(async()=>{
        reset();
        list.replaceChildren();
        const origin=picker.value;
        if(!origin)return;
        const batch=await api({action:"voice_list",id:origin});
        if(batch.id!==origin||picker.value!==origin||!picker.isConnected)return;
        if(!batch.voices.length)return list.append(el("small",{},label("noSamples")));
        const select=choice([["",label("original")],...batch.voices.map(v=>
          [String(v.index),v.role?v.role+" · "+v.path:v.path])]);
        list.append(select);
        select.onchange=()=>run(async()=>{
          reset();
          if(select.value==="")return;
          const index=Number(select.value);
          const sample=await api({action:"preview_voice",id:origin,revision:batch.revision,index});
          if(!select.isConnected||Number(select.value)!==index||doc!==snapshot)return;
          player.src=audioURL(sample.audio);
          const copy=button(label("copySample"),()=>run(async()=>{
            if(dirty||doc!==snapshot||!copy.isConnected)return;
            try{
              const saved=await api({action:"copy_voice",id:doc.id,revision:doc.revision,
                origin,index,origin_revision:batch.revision,token:sample.token,sample_count:samples.length});
              if(saved.id!==doc.id||saved.revision!==doc.revision||saved.samples?.length!==samples.length+1)
                throw Error();
              doc=saved;
              show();
              samplesBox.open=true;
              samplesBox.querySelector("summary").focus();
            }catch(error){
              throw Error(error.body?.error==="duplicate"?q("sampleExists"):q("exportStale"));
            }
          }));
          preview.append(el("bdi",{},sample.source),player,copy);
        });
      });
    }),{disabled:samples.length>=32});
    samplesBox.replaceChildren(el("summary",{},label("savedSample")," · "+samples.length+" / 32"),
      el("small",{},label("sampleHint")),browse,choices,preview,samples.length>0&&savedPlayer,playing);
    const groups=new Map();
    if(samples.length)doc.rows.forEach((row,index)=>{
      if(!row.role||row.held||row.source_error||row.take||row.previous_file||row.issue||
         effectiveVoice(row,index)!==index)return;
      if(!groups.has(row.role))groups.set(row.role,[]);
      groups.get(row.role).push(index);
    });
    samples.forEach((s,i)=>{
      const sample=doc.count+i;
      const details=el("div",{className:"stack"});
      samplesBox.append(el("div",{className:"row"},
        play(()=>sampleName(i),"sample",undefined,sample),el("bdi",{},s.source)),details);
      if(!groups.size)return;
      const roles=choice([["",label("role")],...Array.from(groups,([role,items])=>[role,role+" · "+items.length])]);
      const lines=el("div",{className:"stack"});
      details.append(field(label("sampleRole"),roles),lines);
      roles.onchange=()=>{
        lines.replaceChildren();
        const indices=groups.get(roles.value);
        if(!indices)return;
        const selected=new Set(indices);
        const apply=button(label("usePreview"),()=>{
          if(busy||dirty||!selected.size||doc!==snapshot||!apply.isConnected)return;
          for(const pos of selected){
            const row=doc.rows[pos];
            drafts.set(pos,{source:row.source||"",target:row.target||"",role:row.role,
              voice:String(sample),direction:row.direction||"auto",effect:row.effect||"none",
              source_locale:row.source_locale||"batch"});
          }
          refreshEdits(selected.values().next().value);
        });
        for(const pos of indices){
          const check=el("input",{type:"checkbox",checked:true});
          check.onchange=()=>{
            if(check.checked)selected.add(pos);else selected.delete(pos);
            apply.disabled=!selected.size;
          };
          lines.append(el("label",{},check," ",el("bdi",{},doc.rows[pos].path)));
        }
        lines.append(apply);
      };
    });
    samplesBox.ontoggle=()=>{if(!samplesBox.open){player.pause();savedPlayer.pause();}};
  }
  const termsBox=el("details",{className:"project-terms",hidden:true});
  const termPair=t=>el("span",{},el("bdi",{},t.source)," → ",el("bdi",{},t.target));
  function showTerms(){
    const snapshot=doc;
    const entries=doc.terms||[];
    const code=choice(sourceLanguages);
    code.value=doc.rows.find(row=>row.language&&row.language!=="auto")?.language||
      (doc.locale&&doc.locale!=="auto"?doc.locale:"en");
    const original=el("input",{type:"text",maxLength:80});
    const german=el("input",{type:"text",maxLength:80});
    const message=el("small",{role:"alert"});
    const change=(action,term)=>run(async()=>{
      if(dirty||doc!==snapshot||!original.isConnected)return;
      try{
        const saved=await api({action,...(action==="import_terms"?{terms:term}:{term}),
          id:doc.id,revision:doc.revision,terms_revision:doc.terms_revision||0});
        if(saved.id!==doc.id||saved.revision!==doc.revision||
           saved.terms_revision!==(doc.terms_revision||0)+1)throw Error();
        doc=saved;
        show();
        termsBox.open=true;
        termsBox.querySelector("input").focus();
      }catch(error){
        message.textContent=error.body?.error==="invalid_selection"?q("termError"):q("exportStale");
      }
    });
    const add=button(label("addTerm"),()=>change("add_term",
      {language:code.value,source:original.value.trim(),target:german.value.trim()}));
    const sync=()=>{add.disabled=!original.value.trim()||!german.value.trim()||entries.length>=128;};
    original.oninput=german.oninput=sync;
    sync();
    termsBox.replaceChildren(el("summary",{},label("projectTerms")," · "+entries.length),
      el("small",{},label("termHint")),
      el("div",{className:"row"},field(label("language"),code),field(label("original"),original),
        field(label("german"),german),add),message);
    const imports=el("div",{className:"term-import stack"});
    const browse=button(label("copyTerms"),()=>run(async()=>{
      if(dirty||doc!==snapshot)return;
      const saved=await api({action:"list"});
      const ids=saved.ids.filter(id=>id!==doc.id&&saved.term_counts?.[id]);
      if(!ids.length)return imports.replaceChildren(el("small",{},label("noTerms")));
      const picker=choice([["",label("copyTerms")],...ids.map(id=>[id,savedLabel(saved,id)])]);
      const list=el("div",{className:"stack"});
      imports.replaceChildren(picker,list);
      picker.onchange=()=>run(async()=>{
        list.replaceChildren();
        const id=picker.value;
        if(!id||doc!==snapshot||dirty)return;
        const reply=await api({action:"read_terms",id});
        if(reply.id!==id||picker.value!==id||!picker.isConnected)return;
        const selected=new Set();
        const apply=button(label("copySelected"),()=>change("import_terms",[...selected]),{disabled:true});
        for(const entry of reply.terms){
          const existing=entries.find(t=>t.language===entry.language&&
            t.source.toLowerCase()===entry.source.toLowerCase());
          const check=el("input",{type:"checkbox",disabled:!!existing});
          check.onchange=()=>{
            if(check.checked)selected.add(entry);else selected.delete(entry);
            apply.disabled=!selected.size||entries.length+selected.size>128;
          };
          list.append(el("label",{},check," ",()=>sourceName(entry.language)," · ",termPair(entry),
            existing&&el("small",{}," · ",label("projectTerms")," · ",termPair(existing))));
        }
        list.append(apply);
      });
    }));
    termsBox.append(browse,imports);
    for(const entry of entries)termsBox.append(el("div",{className:"row"},
      el("small",{},()=>sourceName(entry.language)),termPair(entry),
      button(label("removeTerm"),()=>change("remove_term",entry))));
  }
  const projects=choice([["",label("new")]]);
  let maxClips=500; // Older servers omit the capacity.
  let files=[],doc,busy=false,dirty=false,stop=false;
  const picker=directory=>el("input",{type:"file",multiple:true,hidden:true,webkitdirectory:directory,
    onchange:e=>run(async()=>{
      const picked=Array.from(e.target.files,file=>({file,path:file.webkitRelativePath||file.name}));
      e.target.value="";
      add(picked);
    })});
  const input=picker(false),folder=picker(true);
  function encodedAudio(file){
    return new Promise((ok,no)=>{
      const reader=new FileReader();
      reader.onerror=()=>no(Error(q("audio")));
      reader.onload=()=>ok(reader.result.split(",")[1]);
      reader.readAsDataURL(file);
    });
  }
  const uncertainRenders=new WeakMap();
  function recoverRender(request){
    return api({action:"recover_render",id:request.id,index:request.index,
      revision:request.revision+1,render_request:request.render_request});
  }
  async function requestRender(request){
    const pending=uncertainRenders.get(doc);
    if(pending&&pending.revision===request.revision){
      const saved=await api({action:"revision",id:request.id});
      if(saved.id!==request.id)throw Error(q("exportStale"));
      if(saved.revision!==request.revision){
        if(saved.revision!==request.revision+1)throw Error(q("exportStale"));
        const change=await recoverRender(pending);
        const {render_request,...previous}=pending;
        if(JSON.stringify(previous)!==JSON.stringify(request)){
          // Keep the new draft. The recovered take belongs to the earlier edit.
          applyChange(previous,change);
          uncertainRenders.delete(doc);
          throw Error(q("exportStale"));
        }
        return change;
      }
    }
    request.render_request=crypto.randomUUID().replaceAll("-","");
    try{return await api(request);}
    catch(error){
      if(error.status||error.name==="AbortError")throw error;
      uncertainRenders.set(doc,request);
      try{return await recoverRender(request);}
      catch{throw error;}
    }
  }
  async function update(action,fields){
    const request={...fields,action,id:doc.id,revision:doc.revision,compact:true};
    if(canTerms)request.terms_revision=doc.terms_revision||0;
    const change=action==="process"?await requestRender(request):await api(request);
    applyChange(request,change);
    uncertainRenders.delete(doc);
  }
  function applyChange(fields,change){
    const action=fields.action,index=action==="add"?doc.rows.length:fields.index;
    if(change.id!==doc.id||change.revision!==doc.revision+1||change.terms_revision!==doc.terms_revision||change.index!==index||
       change.row?.path!==(action==="add"?fields.path:doc.rows[index].path))throw Error(q("exportStale"));
    const linked=change.linked||[];
    if(!Array.isArray(linked)||linked.some(({index:pos,row})=>
        !Number.isInteger(pos)||pos===index||doc.rows[pos]?.path!==row?.path||
        row?.voice!==index||row.issue!=="voice_pending"||row.take))throw Error(q("exportStale"));
    resetExport();
    report.hidden=true;
    doc.rows[index]=change.row;
    if(change.folder_defaults)doc.folder_defaults=change.folder_defaults;
    doc.resume_line=change.resume_line;
    doc.resume_voices=change.resume_voices;
    doc.pending_voice_role=change.pending_voice_role;
    doc.review_anchor=change.review_anchor;
    for(const entry of linked)doc.rows[entry.index]=entry.row;
    if(action==="process"){
      delete doc.transcribe_only;
      delete doc.translate_only;
    }
    Object.assign(doc,{revision:change.revision,locale:change.locale,backend:change.backend});
  }
  const uploadHint=()=>doc.selection?q("selectMissing"):q("again");
  function reselectOriginal(reason,path){
    // A saved upload has a fixed selection. Never shrink it on a failed read.
    files=[];flagDraft(panel,false);
    show();
    throw Error(reason+": "+path+" · "+uploadHint());
  }
  async function refreshUpload(selection,optional=false){
    // A dropped response can leave the server exactly one upload ahead.
    let saved;
    try{saved=await api({action:"open",id:doc.id});}
    catch(error){
      if(!optional||[401,403,409].includes(error.status))throw error;
      return false;
    }
    const added=saved.rows.length-doc.rows.length;
    if(saved.id!==doc.id||saved.count!==selection.length||added<0||added>1||
       saved.revision!==doc.revision+added||saved.rows.some((row,i)=>
         row.path!==selection[i]?.path||row.source_hash!==selection[i]?.source_hash)||
       saved.selection?.some((row,i)=>row.path!==selection[i]?.path||row.source_hash!==selection[i]?.source_hash))
      throw Error(q("exportStale"));
    doc=saved;
    return true;
  }
  const fullscreen=el("input",{type:"checkbox"});
  const fullscreenOption=el("label",{hidden:true},fullscreen," ",label("fullscreenPause"));
  const reuse=el("input",{type:"checkbox"});
  const reuseOption=el("label",{hidden:true},reuse," ",label("reuseExact"));
  const retry=el("input",{type:"checkbox"});
  const retryOption=el("label",{hidden:true},retry," ",label("retryPronunciation"));
  let canLimit=false,rememberOptions=false,canPause=false;
  const retryLimit=el("select",{className:"retry-limit"},el("option",{value:""},label("retryAll")),
    [1,3,5,10,25,50,100].map(n=>el("option",{value:String(n)},String(n))));
  const budget=el("div",{hidden:true,className:"stack"},field(label("retryLimit"),retryLimit),
    el("small",{},label("retryPriority")));
  const showBudget=()=>{budget.hidden=!canLimit||!retry.checked;};
  retry.onchange=showBudget;
  function batchOptions(render){
    const retryEnabled=(render||rememberOptions)&&!retryOption.hidden&&retry.checked;
    return {remember_options:rememberOptions,fullscreen_pause:!fullscreenOption.hidden&&fullscreen.checked,
      retry_pronunciation:retryEnabled,reuse_exact:(render||rememberOptions)&&!reuseOption.hidden&&reuse.checked,
      ...(retryEnabled&&canLimit&&retryLimit.value?{retry_limit:Number(retryLimit.value)}:{})};
  }
  function restoreOptions(prefs={}){
    // A saved pause must not disappear when desktop detection is temporarily unavailable.
    fullscreen.checked=prefs.fullscreen_pause===true;
    fullscreenOption.hidden=!canPause&&!fullscreen.checked;
    reuse.checked=!reuseOption.hidden&&prefs.reuse_exact===true;
    retryLimit.value=String(prefs.retry_limit??"");
    // Never silently turn a saved cap into an unlimited retry run.
    retry.checked=!retryOption.hidden&&prefs.retry_pronunciation===true&&
      (prefs.retry_limit==null||(canLimit&&retryLimit.value!==""));
    showBudget();
    if(fullscreen.checked||reuse.checked||retry.checked)retry.closest("details").open=true;
  }
  const start=button(label("start"),()=>begin(false));
  const transcribe=button(label("transcribe"),()=>begin(true),{hidden:true});
  const translate=button(label("translateOnly"),()=>begin(false,true),{hidden:true});
  function textButton(){
    if(doc?.translate_only&&!translate.hidden)return translate;
    if(doc?.transcribe_only&&!transcribe.hidden)return transcribe;
    return null;
  }
  const continueText=button("",
    ()=>{if(!busy&&!dirty&&!continueText.hidden)textButton()?.click();},{hidden:true});
  function refreshContinuation(){
    translationChoice.hidden=!files.length&&!doc;
    confirmTranslation.checked=noncommercial;
    const next=textButton();
    const field=doc?.translate_only?"target":"source";
    continueText.hidden=!next||next.disabled||!assistance.hidden||(!files.length&&
      !doc.rows.some(row=>!row.held&&!row.take&&!row[field]));
    if(!continueText.hidden)continueText.replaceChildren(el("span",{},label("resume")," · ",
      doc.translate_only?label("translateOnly"):label("transcribe")));
  }
  let canLabelRoles=false;
  const rolePanel=el("details",{className:"role-suggestions",hidden:true});
  function contrastPair(indices){
    const measured=indices.filter(i=>{
      const bands=doc.rows[i].band_balance;
      return Array.isArray(bands)&&bands.length===7&&bands.every(Number.isFinite);
    });
    if(measured.length<3)return [];
    const center=doc.rows[measured[0]].band_balance.map((_,k)=>{
      const levels=measured.map(i=>doc.rows[i].band_balance[k]).sort((a,b)=>a-b);
      return (levels[Math.floor((levels.length-1)/2)]+levels[Math.floor(levels.length/2)])/2;
    });
    const distance=(i,base)=>doc.rows[i].band_balance.reduce((sum,v,k)=>sum+Math.abs(v-base[k]),0);
    const typical=measured.reduce((a,b)=>distance(a,center)<=distance(b,center)?a:b);
    const base=doc.rows[typical].band_balance;
    const candidates=measured.filter(i=>{
      const bands=doc.rows[i].band_balance;
      const low=base[0]-bands[0],high=base.at(-1)-bands.at(-1);
      // A filtered line can lose both edges while its middle stays similar.
      return distance(i,base)>=6*base.length||
        (low*high>0&&Math.abs(low)>=8&&Math.abs(high)>=3);
    });
    if(!candidates.length)return [];
    const different=candidates.reduce((a,b)=>distance(a,base)>=distance(b,base)?a:b);
    return [typical,different];
  }
  function showRoleGroups(){
    if(!canLabelRoles||!doc||files.length||dirty||doc.rows.length!==doc.count)return;
    const groups=new Map();
    doc.rows.forEach((row,index)=>{
      if(row.role||row.held||row.source_error)return;
      const folder=folderOf(row.path);
      const match=row.path.slice(folder.length).match(/^(.{1,80}?)[ _.-]+[0-9]+\.[^.]+$/u);
      const name=match?.[1].trim();
      if(!name||!/[\p{L}]/u.test(name))return;
      const key=folder+name;
      if(!groups.has(key))groups.set(key,{name,indices:[]});
      groups.get(key).indices.push(index);
    });
    const options=[...groups].filter(([,group])=>group.indices.length>=2);
    if(!options.length)return;
    const select=choice(options.map(([key,group])=>[key,key+" · "+group.indices.length]));
    const name=el("input",{maxLength:80});
    const player=el("audio",{controls:true,preload:"none",onplay:()=>pauseOthers(player)});
    const playing=el("small",{className:"listening-path",role:"status",hidden:true});
    const play=playback(rolePanel,player,playing);
    const comparison=el("div",{className:"role-contrast stack",hidden:true});
    const list=el("div",{className:"stack"});
    let selected;
    const count=el("span",{});
    const apply=button([label("labelRoles"),count],()=>run(async()=>{
      if(dirty||!selected.size||!name.value.trim())return;
      pauseOthers(null);
      try{
        doc=await api({action:"label_roles",id:doc.id,revision:doc.revision,
          role:name.value.trim(),indices:[...selected]});
      }catch(error){throw Error(error.body?.error==="stale"?q("exportStale"):q("failed"));}
      show();
      note.prepend(el("span",{},label("labelRoles")," · ",name.value.trim()," · "+selected.size+" "));
    }));
    const refresh=()=>{
      count.textContent=" ("+selected.size+")";
      apply.disabled=!name.value.trim()||!selected.size;
    };
    const choose=()=>{
      if(player.src){player.pause();URL.revokeObjectURL(player.src);player.removeAttribute("src");}
      playing.hidden=true;
      const group=groups.get(select.value);
      name.value=group.name;
      selected=new Set(group.indices);
      const pair=contrastPair(group.indices);
      comparison.hidden=!pair.length;
      comparison.replaceChildren();
      if(pair.length)comparison.append(el("small",{},label("contrastSamples")),
        ...pair.map(i=>play(doc.rows[i].path,"source",undefined,i)));
      list.replaceChildren(...group.indices.map(i=>{
        const row=doc.rows[i],check=el("input",{type:"checkbox",checked:true});
        check.onchange=()=>{if(check.checked)selected.add(i);else selected.delete(i);refresh();};
        return el("div",{className:"row"},el("label",{},check," ",el("bdi",{},row.path)),
          channelReview(row)&&el("small",{},label("checkChannel")),
          play(label("original"),"source",undefined,i));
      }));
      refresh();
    };
    select.onchange=choose;
    name.oninput=refresh;
    rolePanel.ontoggle=()=>{
      if(!rolePanel.open)player.pause();
      else if(!selected)choose();
    };
    rolePanel.append(el("summary",{},label("roleSuggestions")," ("+options.length+")"),
      el("small",{},label("checkSpeaker")),select,field(label("role"),name),comparison,playing,player,apply,list);
    rolePanel.hidden=false;
    if(rolePanel.open)choose();
  }
  let canPilot=false;
  const pilotPanel=el("details",{className:"role-pilot",hidden:true});
  const pilotResults=el("div",{className:"pilot-results stack",hidden:true});
  function showPilot(){
    pilotResults.hidden=true;
    pilotResults.replaceChildren();
    pilotPanel.hidden=true;
    pilotPanel.replaceChildren();
    if(!canPilot||!doc||files.length||doc.rows.length!==doc.count)return;
    const last=doc.last_pilot;
    if(Array.isArray(last)&&last.length&&last.length<=3&&new Set(last).size===last.length&&
       last.every(i=>Number.isInteger(i)&&i>=0&&i<doc.rows.length)){
      pilotResults.append(el("strong",{},label("lastPilot")),...last.map(i=>{
        const row=doc.rows[i];
        const result=el("div",{className:"row"},button(row.path,()=>openLine(i),{dir:"auto"}),
          el("small",{},()=>rowStatus(row)));
        appendTiming(result,row);
        return result;
      }));
      pilotResults.hidden=false;
    }
    if(dirty)return;
    const groups=new Map();
    doc.rows.forEach((row,i)=>{
      if(row.held||row.take||row.source_error||!row.source?.trim()||!row.target?.trim())return;
      const role=row.role||"";
      if(!groups.has(role))groups.set(role,[]);
      groups.get(role).push(i);
    });
    if(!groups.size)return;
    const role=choice([...groups].map(([key,indices])=>[key,()=> (key||q("unassigned"))+" · "+indices.length]));
    const samples=el("ol",{});
    const pick=()=>{
      const sorted=groups.get(role.value).slice().sort((a,b)=>doc.rows[a].target.length-doc.rows[b].target.length);
      const middle=sorted.slice(1,-1);
      const expressive=middle.find(i=>doc.rows[i].direction&&doc.rows[i].direction!=="auto");
      return [...new Set([sorted[0],sorted.at(-1),expressive??middle[Math.floor(middle.length/2)]])]
        .filter(Number.isInteger).sort((a,b)=>a-b);
    };
    const preview=()=>samples.replaceChildren(...pick().map(i=>
      el("li",{},button(doc.rows[i].path,()=>openLine(i),{dir:"auto"}))));
    role.onchange=preview;
    preview();
    const startPilot=button(label("pilotStart"),()=>begin(false,false,pick()));
    pilotPanel.append(el("summary",{},label("pilot")),field(label("role"),role),samples,startPilot);
    pilotPanel.hidden=false;
  }
  const begin=(scan,textOnly=false,pilot=null)=>run(async()=>{
    if(pilot&&(!canPilot||dirty||files.length||pilotPanel.hidden))return;
    if((scan&&transcribe.hidden)||(textOnly&&translate.hidden))return;
    resetOffer();
    pendingSetup=null;
    stop=false;cancel.hidden=false;assistance.hidden=true;
    if(files.length){
      // Keep the original order even after a lost reply advances the server by one.
      const offset=doc?doc.count-files.length:0;
      if(offset<0||offset>(doc?.rows.length||0))throw Error(q("reselect"));
      const selection=(doc?.selection||doc?.rows||[]).slice(0,offset).map(({path,source_hash})=>({path,source_hash}));
      const readable=[],rejected=[];
      for(const [index,entry] of files.entries()){
        const {file,path}=entry;
        if(stop)return;
        note.textContent=(index+1)+" / "+files.length+" · "+path;
        let bytes;
        try{bytes=await file.arrayBuffer();}
        catch(error){
          if(stop)return;
          if(!(error instanceof DOMException))throw error;
          if(doc)reselectOriginal(q("unreadable"),path);
          rejected.push(rejection(path,"unreadable"));
          continue;
        }
        readable.push(entry);
        const source_hash=await audioHash(bytes);
        const expected=doc?.selection?.[offset+index]||doc?.rows[offset+index];
        if(expected&&(expected.path!==path||expected.source_hash!==source_hash)){
          reselectOriginal(q("changed"),path);
        }
        selection.push({path,source_hash});
      }
      if(stop)return;
      if(rejected.length){
        reviewSelection(readable,[],rejected,true,scan?transcribe:textOnly?translate:start);
        return;
      }
      if(doc){
        await refreshUpload(selection);
      }else{
        try{
          doc=await api({action:"create",...batchOptions(!scan&&!textOnly),count:files.length,text_stage:scan?"transcribe":textOnly?"translate":undefined,selection,excluded:exclusionCounts,backend:device.value,locale:language.value,folder_roles:folderRoles.checked,folder_voice:folderVoice.checked});
        }catch(error){
          const {invalid,duplicates}=error.body||{};
          if(!Array.isArray(invalid)||!Array.isArray(duplicates))throw error;
          const conflicts=new Map();
          for(const [indices,reason] of [[invalid,"invalid_path"],[duplicates,"duplicate"]]){
            for(const i of indices){
              if(!Number.isInteger(i)||i<0||i>=files.length||conflicts.has(i))throw error;
              conflicts.set(i,reason);
            }
          }
          if(!conflicts.size)throw error;
          const valid=files.filter((entry,i)=>{
            if(!conflicts.has(i))return true;
            rejected.push(rejection(entry.path,conflicts.get(i)));
            return false;
          });
          reviewSelection(valid,[],rejected,true,scan?transcribe:textOnly?translate:start);
          return;
        }
        projects.add(new Option(selection[0].path+" · 0/"+doc.count+" · "+doc.id.slice(0,6),doc.id,true,true));
        updateFolderOptions();
      }
      for(const {file,path} of files.slice(doc.rows.length-offset)){
        if(stop){
          showReport();
          note.textContent=doc.rows.length+" / "+doc.count;
          return;
        }
        note.textContent=path;
        let audio;
        try{audio=await encodedAudio(file);}
        catch{reselectOriginal(q("unreadable"),path);}
        try{
          await update("add",{path,audio});
        }catch(error){
          report.hidden=true;
          if(error.status===401||error.status===403)throw error;
          if(await refreshUpload(selection,true))showReport();
          throw Error(q("uploadPaused")+" · "+path);
        }
      }
      delete doc.selection;
      files=[];flagDraft(panel,false);
    }
    if(stop)return;
    if(serverBatch){
      let job;
      try{
        job=await api({action:pilot?"pilot_batch":scan?"transcribe_batch":textOnly?"translate_batch":"run_batch",id:doc.id,revision:doc.revision,
          backend:device.value,locale:language.value,noncommercial:!scan&&noncommercial,
          ...batchOptions(!pilot&&!scan&&!textOnly),...(pilot?{indices:pilot}:{})});
      }catch(error){
        throw Error(error.body?.error==="stale"?q("exportStale"):q("watchLost"));
      }
      return watchBatch(job);
    }
    await renderPending();
    if(!stop)await publish();
  });
  const phases={prepare:label("phasePrepare"),recognize:label("phaseRecognize"),
    translate:label("phaseTranslate"),direction:label("phaseDirection"),
    synthesize:label("phaseSynthesize"),verify:label("phaseVerify")};
  const elapsed=seconds=>Math.floor(seconds/60)+":"+String(seconds%60).padStart(2,"0");
  const phaseInfo=el("small",{className:"quick-phase",hidden:true});
  function showPhase(title,seconds){
    phaseInfo.hidden=!title;
    if(title)phaseInfo.replaceChildren(el("span",{},title)," · ",el("time",{},elapsed(seconds)));
    else phaseInfo.replaceChildren();
  }
  let serverBatch=false,watching;
  async function watchBatch(job){
    const token={id:job.id,run:job.run};
    watching=token;
    if(job.batch_preferences||(!job.transcribe_only&&!job.translate_only&&!job.pilot))
      restoreOptions(job.batch_preferences||job);
    fullscreen.checked=job.fullscreen_pause===true;
    report.hidden=true;
    resetExport();
    recent.hidden=true;
    cancel.hidden=stop;
    try{
      if(stop)job=await api({...token,action:"stop_batch"});
      while(job.state==="running"){
        if(job.exporting)cancel.hidden=true;
        resumeDesktop.hidden=stop||!job.waiting_desktop;
        fullscreen.checked=job.fullscreen_pause===true;
        const line=job.retrying&&job.retry_limit?
          (job.retries_used+1)+" / "+Math.min(job.retry_candidates,job.retry_limit)+" · "+(job.path||""):
          (job.index+1)+" / "+job.total+" · "+(job.path||"");
        note.replaceChildren(el("span",{},job.waiting_desktop?(job.desktop_unknown?label("desktopUnknown"):label("waitingDesktop")):job.retrying?label("alternate"):job.transcribe_only?label("transcribe"):job.translate_only?label("translateOnly"):label("background")," · ",job.checking_model?()=>t("modelSetup.state.checking"):job.exporting?label("exporting"):line));
        showPhase(!job.waiting_desktop&&!job.exporting&&phases[job.stage],job.stage_seconds);
        await new Promise(resolve=>setTimeout(resolve,500));
        if(!panel.isConnected)return;
        job=await api({...token,action:"batch_status"});
      }
      const saved=await api({action:"open",id:token.id});
      if(saved.id!==token.id||saved.revision!==job.revision)throw Error(q("exportStale"));
      doc=saved;
      if(job.batch_preferences)restoreOptions(doc.batch_preferences);
      projects.value=doc.id;
      device.value=doc.backend;
      language.value=doc.locale;
      show();
      if(job.state==="stopped")note.prepend(el("span",{},label("stopped")," · "));
      if(job.state==="finished")await publish(false,job.export);
      if(job.retry_limit&&job.retry_candidates>0)note.append(el("small",{className:"retry-count"},
        q("retryCount",{count:job.retries_used,total:job.retry_candidates})));
      if(job.state==="failed"){
        if(job.exporting)exportFailure(job.error);
        else note.prepend(el("span",{},label(job.error==="stale"?"exportStale":"failed")," · "));
      }
    }catch(error){
      if(job.state==="running")throw Error(q("watchLost"));
      throw error;
    }finally{
      showPhase();
      resumeDesktop.hidden=true;
      watching=null;
    }
  }
  const queuedVoice=row=>!row.held&&!row.take&&row.issue==="voice_pending";
  const matchesVoice=(row,scope,role)=>queuedVoice(row)&&(scope==="queued"||row.role===role);
  function remainingVoices(scope,index){
    if(!scope)return [];
    return doc.rows.filter((row,pos)=>pos>index&&matchesVoice(row,scope,doc.rows[index].role));
  }
  const renderVoices=button("",()=>run(async()=>{
    if(dirty||!doc||doc.rows.length!==doc.count)return;
    const role=doc.pending_voice_role;
    const scope=role?"role":"queued";
    const first=doc.rows.findIndex(row=>matchesVoice(row,scope,role));
    if(first<0)return;
    stop=false;cancel.hidden=false;
    try{await renderPending(scope,-1,role);}
    catch(error){show();throw error;}
    openLine(first);
  }),{hidden:true});
  async function renderPending(filter,after=-1,role=doc.rows[after]?.role){
    for(const [index,row] of doc.rows.entries()){
      if(stop)break;
      if(index<=after||filter&&!matchesVoice(row,filter,role))continue;
      if(row.held||(row.take&&!pendingCheck(row)))continue;
      note.textContent=(index+1)+" / "+doc.count+" · "+row.path;
      // A setup pause in a filtered run must never resume the entire batch.
      const scope=filter?{single_line:true,voice_scope:filter}:{};
      if(pendingCheck(row))await update("check_take",{index,...scope});
      else await process(index,scope);
      const processed=doc.rows[index];
      if(needs[processed.issue])break;
    }
    show();
    if(stop)note.prepend(el("span",{},label("stopped")," · "));
  }
  const unmatched=el("div",{hidden:true});
  function skippedList(paths){
    const count=el("span",{}),list=el("ul",{});
    const node=el("details",{},el("summary",{},label("skipped"),count),list);
    function update(){
      node.hidden=!paths.length;
      count.textContent=" · "+paths.length;
      if(node.open)for(let i=list.childElementCount;i<paths.length;i++)
        list.append(el("li",{},paths[i]));
    }
    node.ontoggle=update;
    update();
    return {node,update};
  }
  const skippedPaths=[];
  const {node:skipped,update:updateSkipped}=skippedList(skippedPaths);
  const excluded=el("details",{hidden:true},el("summary",{},label("excluded")),el("ul",{}));
  const offer=el("div",{hidden:true});
  function resetOffer(){
    unmatched.hidden=true;
    unmatched.replaceChildren();
    if(!offer.hidden)flagDraft(panel,dirty||!!files.length);
    offer.hidden=true;
    offer.replaceChildren();
  }
  const exclusionLabels={invalid_path:label("invalidPath"),duplicate:label("duplicatePath"),empty:label("emptyFile"),
    oversized:label("tooLarge"),unreadable:label("unreadable"),unsupported:label("skipped")};
  const exclusionCounts={};
  function clearSkipped(){
    for(const key of Object.keys(exclusionLabels))exclusionCounts[key]=0;
    delete exclusionCounts.unreadable;
    delete exclusionCounts.invalid_path;
    excluded.hidden=true;
    excluded.lastChild.replaceChildren();
    skippedPaths.length=0;
    skipped.open=false;
    updateSkipped();
    skipped.lastChild.replaceChildren();
  }
  function rejection(path,reason){
    return {reason,item:el("li",{},path+" · ",exclusionLabels[reason])};
  }
  function add(next){
    if(dirty||!next.length)return;
    resetOffer();
    const audio=[],unsupported=[];
    for(const entry of next){
      if(audioPath.test(entry.path))audio.push(entry);
      else unsupported.push(entry);
    }
    // Never choose between two incoming originals with the same path.
    const counts=new Map();
    for(const {path} of [...files,...audio]){
      const key=path.toLowerCase();
      counts.set(key,(counts.get(key)||0)+1);
    }
    const accepted=[],rejected=[];
    for(const entry of audio){
      const reason=counts.get(entry.path.toLowerCase())>1?"duplicate":
        entry.unreadable?"unreadable":!entry.file.size?"empty":entry.file.size>maxBytes?"oversized":null;
      if(reason)rejected.push(rejection(entry.path,reason));
      else accepted.push(entry);
    }
    if(files.length+accepted.length>maxClips)throw Error(q("maxClips",{count:maxClips}));
    if(!audio.length){
      // A rejected addition must not alter the previous selection or its report.
      const total=unsupported.length;
      const summary=el("span",{},()=>q("selectionCount",{count:0,total}));
      if(files.length||doc)unmatched.append(el("div",{role:"status"},summary));
      else note.replaceChildren(summary);
      unmatched.hidden=false;
      unmatched.append(skippedList(unsupported.map(entry=>entry.path)).node);
      if(inspectGame&&!files.length&&!doc)
        unmatched.append(button(label("inspectGame"),inspectGame));
      return;
    }
    reviewSelection(accepted,unsupported,rejected);
  }
  function reviewSelection(accepted,unsupported,rejected,replace=false,action=start){
    const resuming=doc&&doc.rows.length<doc.count;
    if(rejected.length&&!resuming){
      offer.hidden=false;
      flagDraft(panel,true);
      const use=accepted.length&&button(()=>q("acceptValid",{count:accepted.length}),async()=>{
        await run(()=>select(accepted,unsupported,rejected,replace));
        if(!action.disabled)action.focus();
      });
      if(use)offer.append(use);
      offer.append(button(label("cancelAdd"),async()=>{
        await run(()=>{
          resetOffer();
          if(files.length)showSelection();
          else show();
        });
        (action.disabled?chooseFiles:action).focus();
      }),el("ul",{},rejected.map(row=>row.item)));
      note.replaceChildren(el("span",{},label("rejected")));
      return;
    }
    select(accepted,unsupported,rejected,replace);
  }
  function select(accepted,unsupported,rejected,replace){
    const all=replace?accepted:[...files,...accepted];
    const sorted=all.sort((a,b)=>a.path.localeCompare(b.path,undefined,{numeric:true}));
    if(doc&&doc.rows.length<doc.count){
      // Preserve the saved order even if the browser now sorts names differently.
      if(doc.selection){
        const missing=doc.selection.slice(doc.rows.length);
        const plan=sorted.length===doc.count?doc.selection:missing;
        if(sorted.length!==plan.length)throw Error(q("selectMissing"));
        const byPath=new Map(sorted.map(entry=>[entry.path,entry]));
        const direct=plan.every(row=>byPath.has(row.path));
        const basename=path=>path.split("/").pop();
        // Individual file pickers omit folders. Only restore unambiguous original paths.
        if(!direct){
          const counts=new Map();
          for(const row of doc.selection){
            const name=basename(row.path).toLowerCase();
            counts.set(name,(counts.get(name)||0)+1);
          }
          if(sorted.some(entry=>entry.path.includes("/"))||
             plan.some(({path})=>!byPath.has(basename(path))||counts.get(basename(path).toLowerCase())!==1))
            throw Error(q("reselect"));
        }
        sorted.splice(0,sorted.length,...plan.map(({path})=>({path,file:byPath.get(direct?path:basename(path)).file})));
      }else if(sorted.length!==doc.count||doc.rows.some((row,i)=>row.path!==sorted[i].path)){
        throw Error(q("reselect"));
      }
    }else{
      if(doc){folderVoice.checked=false;restoreOptions();}
      projects.value="";doc=null;setTranslationConsent(false);lineConsent=null;
    }
    resetOffer();
    if(!files.length)clearSkipped();
    report.hidden=true;
    files=sorted;
    missingList.hidden=true;
    if(rejected.length){
      excluded.hidden=false;
      excluded.open=true;
      for(const {reason,item} of rejected){
        exclusionCounts[reason]=(exclusionCounts[reason]||0)+1;
        excluded.lastChild.append(item);
      }
    }
    if(unsupported.length){
      exclusionCounts.unsupported+=unsupported.length;
      for(const entry of unsupported)skippedPaths.push(entry.path);
      updateSkipped();
    }
    assistance.hidden=setup.hidden=true;
    resetExport();
    updateFolderOptions();
    clearRows();
    groupPanel.hidden=true;groupPanel.replaceChildren();
    termsBox.hidden=true;termsBox.open=false;termsBox.replaceChildren();scriptBox.hidden=true;scriptBox.open=false;scriptPreview.replaceChildren();
    heldLines.hidden=true;
    review.hidden=true;review.replaceChildren();
    pilotPanel.hidden=pilotResults.hidden=true;
    pilotPanel.replaceChildren();
    pilotResults.replaceChildren();
    flagDraft(panel,!!files.length);
    showSelection();
  }
  const fileList=el("details",{hidden:true},el("summary",{},label("files")),el("ol",{}));
  fileList.ontoggle=()=>{
    if(fileList.open&&!fileList.lastChild.childElementCount)
      fileList.lastChild.replaceChildren(...files.map(x=>el("li",{},x.path)));
  };
  function showSelection(){
    fileList.open=false;
    fileList.hidden=files.length<=5;
    fileList.lastChild.replaceChildren();
    note.textContent=files.length+" · "+files.slice(0,5).map(x=>x.path).join(", ")+
      (fileList.hidden?"":" …");
  }
  // Drafts belong to the open batch only. Never persist dialogue in browser storage.
  const drafts=new Map();
  function editOrder(){
    // Render an edited voice prompt before the lines that use it.
    const order=[],seen=new Set();
    function visit(index){
      if(seen.has(index)||!drafts.has(index))return;
      seen.add(index);
      visit(Number(drafts.get(index).voice));
      order.push(index);
    }
    [...drafts.keys()].sort((a,b)=>a-b).forEach(visit);
    return order;
  }
  function sampleError(error){
    const index=error.body?.sample_index;
    const path=Number.isInteger(index)&&(doc?.rows[index]?.path||(doc?.samples?.[index-doc.count]&&sampleName(index-doc.count)));
    const hint=error.body?.missing_text?q("sampleText"):q("sample");
    return Error(path?path+" · "+hint:hint);
  }
  const draftEdits=()=>Array.from(drafts,([index,edit])=>({...edit,index,voice:Number(edit.voice)}));
  let canPreviewEdits=false;
  const impact=el("div",{className:"edit-impact",role:"status",hidden:true});
  const clearImpact=()=>{impact.hidden=true;impact.replaceChildren();};
  for(const field of [language,device])field.addEventListener("change",clearImpact);
  const previewEdits=button(label("previewEdits"),()=>run(async()=>{
    if(!canPreviewEdits||!dirty)return;
    clearImpact();
    const preview=await requestEdits("preview_edits",draftEdits(),language.value,device.value);
    if(preview.id!==doc.id||preview.revision!==doc.revision)throw Error(q("exportStale"));
    impact.append(el("strong",{},label("sheetRenders")," · "+preview.affected.length));
    if(preview.affected.length){
      const menu=choice([["",label("files")],...preview.affected.map(i=>[String(i),doc.rows[i].path])]);
      menu.onchange=()=>{
        if(menu.value!==""&&!busy&&menu.isConnected)openLine(Number(menu.value));
        menu.value="";
      };
      impact.append(field(label("previewEdits"),menu));
    }
    impact.hidden=false;
  }),{hidden:true});
  const saveEdited=button(label("saveEdited"),()=>run(async()=>{
    if(!canSaveEdits||!dirty)return;
    const edits=draftEdits();
    await saveLines(edits,edits[0].index,language.value,device.value);
  }),{hidden:true});
  async function requestEdits(action,edits,locale,backend){
    try{
      return await api({action,id:doc.id,revision:doc.revision,
        locale,backend,edits});
    }catch(error){
      if(error.body?.error==="voice_in_use")throw Error(q("voiceInUse"));
      if(error.body?.error==="voice_review")throw sampleError(error);
      throw Error(error.body?.error==="stale"?q("exportStale"):q("failed"));
    }
  }
  async function saveLines(edits,first,locale,backend){
    doc=await requestEdits("save_edits",edits,locale,backend);
    drafts.clear();
    refreshEdits(first);
    note.prepend(el("span",{},label("editsSaved")," · "+edits.length+" · "));
  }
  const renderEdited=button(label("renderEdited"),()=>run(async()=>{
    stop=false;cancel.hidden=false;
    let current;
    try{
      for(const index of editOrder()){
        if(stop)break;
        current=index;
        note.textContent=(index+1)+" / "+doc.count+" · "+doc.rows[index].path;
        await renderEdit(index,drafts.get(index),true);
        if(!doc.rows[index].take)break;
      }
    }finally{
      if(current!==undefined)refreshEdits(current);
    }
  }),{hidden:true});
  function effectOnly(index,edit){
    const row=doc.rows[index];
    return canEffect&&row.take&&row.issue!=="ending"&&row.take_hash&&
      (row.clean_hash||!row.effect||row.effect==="none")&&edit.effect!==(row.effect||"none")&&
      edit.source===row.source&&edit.target===row.target&&edit.role===(row.role||"")&&
      Number(edit.voice)===effectiveVoice(row,index)&&edit.direction===(row.direction||"auto")&&
      edit.source_locale===(row.source_locale||"batch")&&language.value===doc.locale;
  }
  async function renderEdit(index,edit,editedOnly=false){
    try{
      if(effectOnly(index,edit)){
        pauseOthers(null);
        await update("change_effect",{index,effect:edit.effect,take_hash:doc.rows[index].take_hash});
      }else await process(index,{...edit,voice:Number(edit.voice),single_line:true,edited_only:editedOnly});
    }catch(error){
      // The batch path rebuilds the edited rows before run() handles the error.
      const message=error.body?.error==="stale"?q("exportStale"):error.message||q("failed");
      throw Object.assign(Error(message),{renderIndex:index});
    }
    drafts.delete(index);
  }
  function syncDrafts(){
    dirty=drafts.size>0;
    if(dirty)resetOffer();
    clearImpact();
    previewEdits.hidden=!dirty||!canPreviewEdits;
    saveEdited.hidden=!dirty||!canSaveEdits;
    renderEdited.hidden=!dirty;
    renderVoices.disabled=dirty;
    flagDraft(panel,dirty||!!files.length);
    translate.disabled=transcribe.disabled=start.disabled=projects.disabled=dirty;
    refreshContinuation();
    groupPanel.hidden=dirty||!groupPanel.childElementCount;
    pilotPanel.hidden=dirty||!pilotPanel.childElementCount;
    rolePanel.hidden=dirty||!rolePanel.childElementCount;
    if(dirty)rolePanel.querySelector("audio")?.pause();
    samplesBox.hidden=dirty||!canSamples;
    if(dirty)for(const player of samplesBox.querySelectorAll("audio"))player.pause();
    termsBox.hidden=dirty||!canTerms;
    scriptBox.hidden=dirty||!canSheet;
    if(dirty)scriptPreview.replaceChildren();
    for(const menu of rows.querySelectorAll(".repeat-translation"))menu.hidden=dirty;
    for(const action of rows.querySelectorAll(".role-voice,.repair-source,.hold-line,.mark-reviewed,.alternate-take"))action.disabled=dirty;
    showExport();
    report.hidden=dirty;
  }
  function refreshEdits(index){
    const expanded=Array.from(rows.children,item=>item.open);
    syncDrafts();
    show();
    expanded.forEach((open,i)=>{if(open)rows.children[i].open=true;});
    rows.children[index].open=true;
    rows.children[index].firstChild.focus();
  }
  async function process(index,edit){
    const started=performance.now();
    const tick=()=>showPhase(label("phaseLine"),Math.floor((performance.now()-started)/1000));
    tick();
    const timer=setInterval(tick,1000);
    try{await update("process",{index,backend:device.value,locale:language.value,noncommercial,...edit});}
    catch(error){
      if(error.body?.error==="voice_review")throw sampleError(error);
      const code=error.body?.error;
      if(edit.single_line&&Object.hasOwn(problems,code))throw Error(problems[code]());
      throw error;
    }finally{
      clearInterval(timer);
      showPhase();
    }
  }
  language.addEventListener("change",()=>{
    for(const result of rows.querySelectorAll(".translation-suggestion"))result.replaceChildren();
    for(const menu of rows.querySelectorAll(".saved-translations,.translation-preview,.clip-language-status"))menu.dispatchEvent(new Event("localechange"));
  });
  const folderOf=path=>path.slice(0,path.lastIndexOf("/")+1);
  function useTranslation(target,text){
    target.value=text;
    target.dispatchEvent(new Event("input",{bubbles:true}));
    target.focus();
  }
  function directionExamples(){
    const groups=new Map();
    const key=(row,role)=>JSON.stringify([folderOf(row.path),role]);
    doc.rows.forEach((row,i)=>{
      if(!row.role||row.held||row.source_error||!row.direction||row.direction==="auto"||
         !Object.hasOwn(delivery,row.direction))return;
      const group=key(row,row.role);
      if(!groups.has(group))groups.set(group,[]);
      groups.get(group).push(i);
    });
    return (index,{role,target,direction},play)=>{
      const row=doc.rows[index];
      const menu=el("details",{className:"saved-direction",hidden:true});
      const examples=()=>groups.get(key(row,role.value.trim()))||[];
      const eligible=i=>i!==index&&!drafts.has(i)&&doc.rows[i].direction!==direction.value;
      function refresh(){
        menu.open=false;
        menu.replaceChildren();
        menu.hidden=!examples().some(eligible);
        if(!menu.hidden)menu.append(el("summary",{},()=>q("savedDirection",{role:role.value.trim()})));
      }
      menu.ontoggle=()=>{
        if(!menu.open||menu.childElementCount>1)return;
        const text=target.value.trim();
        const best=new Map();
        for(const i of examples()){
          if(!eligible(i))continue;
          const other=doc.rows[i];
          const rank=Math.abs(index-i)+(text&&text===other.target?0:doc.rows.length);
          if(!best.has(other.direction)||rank<best.get(other.direction).rank)
            best.set(other.direction,{rank,i});
        }
        for(const {i} of [...best.values()].sort((a,b)=>a.rank-b.rank)){
          const other=doc.rows[i],style=delivery[other.direction];
          menu.append(el("div",{className:"row"},
            el("bdi",{},other.path)," · ",el("bdi",{},other.target||other.source||""),
            play(()=>style()+" · A · "+q("original"),"source",undefined,i),
            other.take&&play(()=>style()+" · B · DE","take",undefined,i),
            button(()=>q("usePreview")+" · "+style(),()=>{
              if(busy||!menu.isConnected||!eligible(i)||!examples().includes(i))return;
              direction.value=other.direction;
              direction.dispatchEvent(new Event("input",{bubbles:true}));
              direction.focus();
            })));
        }
      };
      menu.addEventListener("directionchange",event=>{
        if(event.detail===index||examples().includes(event.detail))refresh();
      });
      refresh();
      return menu;
    };
  }
  function translationExamples(){
    // Index saved lines once per view. Drafts shadow them until saved or discarded.
    let bySource;
    return text=>{
      if(!bySource){
        bySource=new Map();
        doc.rows.forEach((row,i)=>{
          if(!row.source||row.held||row.source_error)return;
          if(!bySource.has(row.source))bySource.set(row.source,[]);
          bySource.get(row.source).push(i);
        });
      }
      const indices=new Set(bySource.get(text));
      for(const [i,draft] of drafts)if(draft.source.trim()===text)indices.add(i);
      return indices;
    };
  }
  function pronunciationLine(title,text,ranges,target,expected){
    const chars=Array.from(text),line=el("small",{},label(title)," · ");
    let pos=0;
    for(const [start,end,anchor] of ranges){
      const word=chars.slice(start,end).join("");
      const mark=el("mark",{},word);
      line.append(chars.slice(pos,start).join(""));
      const extra=title==="heard"&&Number.isInteger(anchor);
      if(title==="german"||extra){
        const offset=Array.from(expected).slice(0,extra?anchor:start).join("").length;
        const action=extra?label("locateExtra"):label("selectMismatch");
        const jump=el("button",{type:"button",title:action,
          "aria-label":()=>action()+" · "+word,onclick:()=>{
            if(busy||target.value!==expected)return;
            target.focus();
            target.setSelectionRange(offset,extra?offset:offset+word.length);
          }},mark);
        const sync=()=>{jump.disabled=target.value!==expected;};
        target.addEventListener("input",sync);
        sync();
        line.append(jump);
      }else line.append(mark);
      pos=end;
    }
    line.append(chars.slice(pos).join(""));
    return line;
  }
  function repeatTranslation(index,examplesFor){
    const row=doc.rows[index];
    if(!canSaveEdits||!row.role||!row.source||!row.target||row.source_error||
       !row.language||["de","auto"].includes(row.language))return null;
    const folder=folderOf(row.path);
    const candidates=[...examplesFor(row.source)].filter(i=>{
      const other=doc.rows[i];
      return !other.target&&!other.take&&!other.take_file&&!other.previous_file&&
        !other.held&&!other.source_error&&other.source===row.source&&other.role===row.role&&
        other.language===row.language&&folderOf(other.path)===folder&&
        (!other.issue||["translation","translation_consent","translation_length","translation_input"].includes(other.issue));
    });
    if(!candidates.length)return null;
    const menu=el("details",{className:"repeat-translation",hidden:dirty},
      el("summary",{},()=>q("repeatTranslation",{role:row.role,count:candidates.length})));
    menu.ontoggle=()=>{
      if(!menu.open||menu.childElementCount>1)return;
      const selected=new Set(candidates);
      const snapshot=doc;
      const count=el("span",{}," · "+selected.size);
      const save=button([label("saveEdited"),count],()=>run(async()=>{
        if(dirty||!selected.size||!menu.isConnected)return;
        if(doc!==snapshot)throw Error(q("exportStale"));
        const edits=candidates.filter(i=>selected.has(i)).map(i=>{
          const other=doc.rows[i];
          return {index:i,source:other.source,target:row.target,role:other.role,voice:effectiveVoice(other,i),
            direction:other.direction||"auto",effect:other.effect||"none",source_locale:other.source_locale||"batch"};
        });
        await saveLines(edits,index,doc.locale,doc.backend);
      }));
      menu.append(el("p",{dir:"auto"},row.source+" → "+row.target));
      for(const i of candidates){
        const check=el("input",{type:"checkbox",checked:true});
        check.onchange=()=>{
          if(check.checked)selected.add(i);else selected.delete(i);
          save.disabled=!selected.size;
          count.textContent=" · "+selected.size;
        };
        menu.append(el("label",{},check," ",el("bdi",{},doc.rows[i].path)));
      }
      menu.append(save);
    };
    return menu;
  }
  function savedTranslations(index,source,target,override,role,examplesFor){
    const row=doc.rows[index],folder=folderOf(row.path);
    const choices=el("div",{className:"stack"});
    const menu=el("details",{className:"saved-translations",hidden:true});
    const matches=new Map();
    menu.ontoggle=()=>{
      if(!menu.open||choices.childElementCount)return;
      const speaker=role.value.trim();
      const ordered=Array.from(matches);
      if(speaker)ordered.sort(([,a],[,b])=>Number(b.has(speaker))-Number(a.has(speaker)));
      for(const [translation,examples] of ordered){
        const example=speaker&&examples.has(speaker)?examples.get(speaker):examples.values().next().value;
        const origin=el("small",{dir:"auto"},example.path);
        if(example.role)origin.prepend(el("bdi",{},label("role")," · ",example.role)," · ");
        if(example.draft)origin.append(" · ",el("strong",{},label("draft")));
        choices.append(origin,
          button([label("usePreview")," · ",el("span",{dir:"auto"},translation)],()=>{
            if(!busy&&choices.isConnected&&matches.get(translation)===examples)useTranslation(target,translation);
          }));
      }
    };
    function updateMatches(){
      menu.hidden=true;
      menu.open=false;
      menu.replaceChildren();
      choices.replaceChildren();
      matches.clear();
      const text=source.value.trim();
      const selected=override.value==="batch"?language.value:override.value;
      const locale=selected==="auto"?row.detected_language:selected;
      if(!text||!locale||locale==="auto"||locale==="de")return;
      let unsaved=false;
      for(const i of examplesFor(text)){
        const other=doc.rows[i],edit=drafts.get(i);
        if(i===index||other.held||other.source_error||folderOf(other.path)!==folder)continue;
        const translation=edit?edit.target.trim():other.target;
        const speaker=edit?edit.role.trim():other.role;
        const code=edit?.source_locale==="batch"?language.value:edit?.source_locale;
        const lang=code==="auto"?other.detected_language:code||other.language;
        if((edit?lang:other.language)!==locale||(edit?edit.source.trim():other.source)!==text||
           !translation||translation===target.value||translation.length>target.maxLength)continue;
        if(edit&&translation===other.target&&(other.source!==text||other.language!==locale))continue;
        if(!matches.has(translation))matches.set(translation,new Map());
        const examples=matches.get(translation);
        if(!examples.has(speaker)||(!edit&&examples.get(speaker).draft))
          examples.set(speaker,{path:other.path,role:speaker,draft:!!edit});
        if(edit)unsaved=true;
      }
      if(!matches.size)return;
      menu.hidden=false;
      menu.append(el("summary",{},unsaved?label("usePreview"):label("savedTranslations")," · "+matches.size),choices);
    }
    for(const node of [source,target,override])node.addEventListener("input",updateMatches);
    role.addEventListener("input",()=>{
      menu.open=false;
      choices.replaceChildren();
    });
    menu.addEventListener("localechange",updateMatches);
    menu.addEventListener("draftchange",event=>{
      if(event.detail.index!==index&&event.detail.sources.includes(source.value.trim()))updateMatches();
    });
    updateMatches();
    return menu;
  }
  function translationPreview(index,source,target,override){
    const context=el("input",{type:"checkbox",checked:true});
    const result=el("div",{className:"stack translation-suggestion",role:"status"});
    const locale=()=>override.value==="batch"?language.value:override.value;
    const nearby=neighbours(index);
    const pos=nearby.find(i=>i<index),next=nearby.find(i=>i>index);
    const follow=el("input",{type:"checkbox"});
    const following=doc.rows[next];
    const followLabel=el("label",{hidden:true},follow," ",label("compareNext")," · ",el("bdi",{},following?.path||""));
    const previous=doc.rows[pos];
    const draftChoice=el("input",{type:"checkbox"});
    const draftLabel=el("label",{},draftChoice," ",label("useDraftContext"));
    function availableDraft(){
      const edit=drafts.get(pos),row=doc.rows[index];
      const code=locale()==="auto"?row.detected_language:locale();
      if(!edit||!previous||!code||code==="de"||previous.language!==code||
         edit.source_locale!==(previous.source_locale||"batch")||
         !edit.source.trim()||!edit.target.trim()||
         (edit.source===previous.source&&edit.target===previous.target))return null;
      return {index:pos,source:edit.source,target:edit.target};
    }
    const requestPreview=button(label("requestPreview"),()=>run(async()=>{
      const snapshot={action:"preview_translation",id:doc.id,index,revision:doc.revision,
        locale:locale(),source:source.value,context:context.checked,noncommercial:true};
      if(canTerms)snapshot.terms_revision=doc.terms_revision||0;
      if(follow.checked)snapshot.following=true;
      if(draftChoice.checked){
        snapshot.context_draft=availableDraft();
        if(!snapshot.context_draft)return updatePreview();
        snapshot.context=true;
      }
      const current=target.value;
      const unchanged=()=>doc?.id===snapshot.id&&doc.revision===snapshot.revision&&
        source.value===snapshot.source&&locale()===snapshot.locale&&(context.checked||draftChoice.checked)===snapshot.context&&
        !!snapshot.context_draft===draftChoice.checked&&!!snapshot.following===follow.checked&&target.value===current;
      result.replaceChildren();
      let reply;
      try{reply=await api(snapshot);}
      catch(error){
        const issue=error.body?.error;
        result.replaceChildren(el("strong",{},issue==="stale"?label("exportStale"):problems[issue]||label("failed")));
        return;
      }
      if(!unchanged()||reply.id!==snapshot.id||reply.index!==index||reply.revision!==snapshot.revision||
         typeof reply.target!=="string"||!reply.target.trim()||reply.target.length>target.maxLength){
        result.replaceChildren(el("strong",{},label("exportStale")));
        return;
      }
      if(reply.previous)result.append(el("small",{dir:"auto"},snapshot.context_draft?label("draft"):label("savedContext")," · ",reply.previous.join(" → ")));
      function suggestion(text,title){
        const group=el("div",{className:"stack"});
        if(title){
          group.setAttribute("role","group");
          group.setAttribute("aria-label",title());
          group.append(el("small",{},title));
        }
        group.append(el("strong",{dir:"auto"},text));
        if(reply.negation_checks?.some(key=>reply[key]===text))
          group.append(el("small",{},label("negationTranslation")));
        const terms=Object.entries(reply.term_hints||{}).find(([key])=>reply[key]===text)?.[1];
        if(terms?.length)group.append(el("small",{},label("checkTerms")," · ",...terms.map(i=>termPair(doc.terms[i]))));
        if(text!==current)group.append(button(label("usePreview"),()=>{
          if(busy||!unchanged())return result.replaceChildren(el("strong",{},label("exportStale")));
          box.hidden=true;
          useTranslation(target,text);
        }));
        result.append(group);
      }
      const single=reply.standalone;
      if((reply.previous||reply.following)&&typeof single==="string"&&single.trim()){
        if(reply.previous&&single!==reply.target)suggestion(reply.target,label("withContext"));
        if(reply.following){
          result.append(el("small",{dir:"auto"},label("afterInBatch")," · ",reply.following.join(" → ")));
          const alternative=reply.with_following;
          if(typeof alternative==="string"&&alternative.trim()&&alternative!==single&&
             alternative!==reply.target&&alternative.length<=target.maxLength)
            suggestion(alternative,label("withNext"));
          else result.append(el("small",{},label("noNextVariant")));
        }
        if(single.length<=target.maxLength)suggestion(single,label("withoutContext"));
        else result.append(el("small",{},label("withoutContext")," · ",label("translationLength")));
      }else suggestion(reply.target);
    }));
    const box=el("div",{className:"stack",hidden:true},el("small",{},label("terms")),
      el("label",{},context," ",label("useContext")),draftLabel,followLabel,requestPreview,result);
    const toggle=button(label("previewTranslation"),()=>{
      box.hidden=!box.hidden;
      if(!box.hidden)requestPreview.focus();
    });
    const chooseLanguage=button(label("language"),()=>override.focus());
    function updatePreview(){
      const code=locale()==="auto"?doc.rows[index].detected_language:locale();
      followLabel.hidden=!canFollow||!code||code==="de"||code==="auto"||!following?.target||
        following.language!==code||drafts.has(next);
      if(followLabel.hidden)follow.checked=false;
      draftLabel.hidden=!availableDraft();
      if(draftLabel.hidden)draftChoice.checked=false;
      context.disabled=draftChoice.checked;
      result.replaceChildren();
      const unknown=locale()==="auto"&&!doc.rows[index].detected_language;
      chooseLanguage.hidden=!unknown||!source.value.trim();
      toggle.disabled=!source.value.trim()||unknown;
      if(toggle.disabled)box.hidden=true;
    }
    const preview=el("div",{className:"stack translation-preview"},toggle,chooseLanguage,box);
    preview.addEventListener("draftchange",event=>{
      if(event.detail.index===pos||event.detail.index===next)updatePreview();
    });
    preview.addEventListener("localechange",updatePreview);
    draftChoice.oninput=()=>{
      if(draftChoice.checked)context.checked=false;
      updatePreview();
    };
    for(const node of [source,target,override,context,follow])node.addEventListener("input",updatePreview);
    updatePreview();
    return preview;
  }
  function neighbours(index){
    const origin=folderOf(doc.rows[index].path);
    const near=[];
    for(const step of [-1,1]){
      for(let pos=index+step;doc.rows[pos]&&folderOf(doc.rows[pos].path)===origin;pos+=step){
        const row=doc.rows[pos];
        if(row.held)continue;
        if(row.source&&!row.source_error)near.push(pos);
        break;
      }
    }
    return near;
  }
  function show(){
    showPilot();
    resetExport();
    clearRows();
    showRoleGroups();
    groupPanel.hidden=true;groupPanel.replaceChildren();
    termsBox.hidden=true;termsBox.open=false;termsBox.replaceChildren();scriptBox.hidden=true;scriptBox.open=false;scriptPreview.replaceChildren();
    heldLines.hidden=true;
    review.hidden=true;review.replaceChildren();
    assistance.hidden=true;
    if(doc){
      folderRoles.checked=!!doc.folder_roles;
      folderVoice.checked=!!doc.folder_voice;
    }
    updateFolderOptions();
    report.hidden=true;
    missingList.hidden=true;
    missingList.replaceChildren();
    if(!doc){note.textContent="";return;}
    if(!dirty)showReport();
    if(doc.rows.length&&projects.selectedIndex>0){
      const mode=doc.translate_only?"target":doc.transcribe_only?"source":null;
      const progress=doc.rows.filter(row=>row[mode||"take"]).length;
      const name=doc.rows[0].path+" · "+progress+"/"+doc.count+" · "+doc.id.slice(0,6);
      projects.options[projects.selectedIndex].replaceWith(el("option",{value:doc.id},projectLabel(name,mode)));
      projects.value=doc.id;
    }
    const count=doc.rows.filter(x=>x.take).length;
    const incomplete=doc.rows.length<doc.count;
    note.replaceChildren(el("span",{},doc.rows.length+" / "+doc.count+" · ",
      ()=>q("takes",{count})," · "+doc.output,incomplete&&[" · ",uploadHint]));
    if(!incomplete&&(doc.transcribe_only||doc.translate_only)){
      const done=doc.rows.filter(row=>doc.translate_only?row.target:row.source).length;
      note.replaceChildren(el("span",{},doc.translate_only?label("translated"):label("transcribed")," · "+done+" / "+doc.count,
        count?[" · ",()=>q("takes",{count})]:null));
    }
    if(incomplete){
      if(doc.selection){
        const missing=doc.selection.slice(doc.rows.length);
        missingList.open=false;
        missingList.replaceChildren(el("summary",{},label("missingInputs")," · "+missing.length),
          el("ol",{},missing.map(row=>el("li",{dir:"auto"},row.path))));
        missingList.hidden=false;
      }
      return;
    }
    showExport();
    const role=doc.pending_voice_role;
    const queuedCount=doc.rows.filter(row=>matchesVoice(row,role?"role":"queued",role)).length;
    renderVoices.hidden=!queuedCount||!!doc.resume_voices;
    renderVoices.disabled=dirty;
    renderVoices.replaceChildren(el("span",{},()=>role?q("resumeVoices",{count:queuedCount}):q("renderVoices",{count:queuedCount})));
    if(role)renderVoices.append(" · ",el("bdi",{},role));
    const blocked=doc.rows[doc.resume_line]||doc.rows.find(row=>!row.held&&needs[row.issue]&&
      (doc.translate_only?(!row.take&&!row.target&&["speech_setup","translation","translation_consent"].includes(row.issue)):
        !doc.transcribe_only||row.issue==="speech_setup"));
    if(blocked)help(blocked);
    samplesBox.hidden=!canSamples||dirty;
    if(canSamples)showSamples();
    termsBox.hidden=!canTerms||dirty;
    if(canTerms)showTerms();
    scriptBox.hidden=!canSheet||dirty;
    if(!dirty)showLanguageGroup();
    const heldCount=doc.rows.filter(row=>row.held).length;
    heldLines.hidden=!heldCount;
    heldTitle=doc.rows.some(row=>row.held_for_language)?label("heldGroup"):label("held");
    heldLines.setAttribute("aria-label",heldTitle());
    heldLines.replaceChildren(el("option",{value:""},()=>heldTitle()+" ("+heldCount+")"));
    const flagged=doc.rows.flatMap((row,index)=>needsReview(row)?[index]:[]);
    flagged.sort((a,b)=>reviewPriority(doc.rows[a])-reviewPriority(doc.rows[b]));
    review.hidden=!flagged.length;
    review.append(el("option",{value:""},()=>q("reviewLines")+" ("+flagged.length+")"));
    for(const index of flagged){
      const row=doc.rows[index];
      review.append(el("option",{value:String(index)},()=>rowStatus(row)+" · "+row.path));
    }
    const examplesFor=translationExamples();
    const savedDirection=directionExamples();
    doc.rows.forEach((row,index)=>{
      if(row.held)heldLines.append(el("option",{value:String(index)},row.path));
      const item=el("details",{},el("summary",{},()=>row.path+" · "+(row.language||"?")+" → DE · "+
        (row.backend?row.backend.toUpperCase()+" · ":"")+rowStatus(row)));
      const marker=el("strong",{hidden:!drafts.has(index)}," · ",label("draft"));
      if(row.original_file)item.firstChild.append(el("small",{}," · ",label("corrected")));
      item.firstChild.append(marker);
      item.ontoggle=()=>{
        if(!item.open){item.querySelector("audio")?.pause();return;}
        if(item.childElementCount>1)return;
        const held=!!row.held;
        if(!row.take&&(held||!doc.rows.some((other,pos)=>pos!==index&&other.voice===index))){
          item.append(button(held?label("restoreLine"):label("holdLine"),()=>run(async()=>{
            if(dirty||!item.isConnected||doc.rows[index]!==row)return;
            await update("set_hold",{index,held:!held});
            refreshEdits(index);
          }),{className:"hold-line",disabled:dirty}));
        }
        if(row.source_error&&!held){
          const replacement=el("input",{type:"file",hidden:true,accept:".wav,.flac,.mp3,.ogg,.m4a,.opus",
            onchange:()=>run(async()=>{
              const file=replacement.files[0];
              replacement.value="";
              if(!file||dirty||!item.isConnected||doc.rows[index]!==row)return;
              if(!file.size)throw Error(q("emptyFile"));
              if(file.size>5*1024*1024)throw Error(q("tooLarge"));
              note.textContent=file.name;
              const audio=await encodedAudio(file);
              try{await update("repair",{index,audio});}
              catch(error){
                if(error.status!==409)throw error;
                throw Error(error.body?.error==="stale"?q("exportStale"):
                  error.body?.error==="digital_silence"?q("digitalSilence"):
                  error.body?.error==="voice_length"?q("length"):q("audio"));
              }
              refreshEdits(index);
            })});
          item.append(el("div",{className:"row"},replacement,
            button(label("repair"),()=>replacement.click(),{className:"repair-source",disabled:dirty}),
            el("small",{},label("repairHint"))));
        }
        const player=el("audio",{controls:true,preload:"auto",onplay:()=>pauseOthers(player)});
        const sync=el("input",{type:"checkbox"});
        const playing=el("small",{className:"listening-path",role:"status",hidden:true});
        const play=playback(item,player,playing,index,sync);
        item.append(el("div",{className:"row"},play(()=>"A · "+q("original"),"source"),row.take&&play("B · DE","take"),
          row.previous_file&&play(label("previous"),"previous"),player,playing,
          (row.take||row.previous_file)&&el("label",{},sync," ",label("samePosition"))));
        if(row.take&&row.heard&&row.mismatch_jumps?.length){
          const chars=Array.from(row.heard);
          for(const [ms,start,end] of row.mismatch_jumps){
            if(!Number.isInteger(ms)||ms<0||ms>=row.duration_ms)continue;
            const word=chars.slice(start,end).join("");
            item.append(play(()=>q("hearMismatch")+" · "+word+" · "+ms+" ms","take",
              Math.max(0,ms-400)/1000));
          }
        }
        if(row.take&&row.pause_shift_ms){
          const {original,take}=row.pause_shift_ms;
          const from=gap=>Math.max(0,gap[0]-400)/1000;
          item.append(el("div",{className:"row pause-review"},
            el("strong",{},label("pauseShift")),
            play(()=>"A · "+original.join("–")+" ms","source",from(original)),
            play(()=>"B · "+take.join("–")+" ms","take",from(take))));
        }
        if(canAlternate&&row.take&&row.source&&row.target&&!held){
          const change=(title,action)=>button(title,()=>run(async()=>{
            if(dirty||!item.isConnected||doc.rows[index]!==row)return;
            pauseOthers(null);
            note.replaceChildren(el("span",{},title," · ",row.path));
            try{
              await update(action,{index,take_hash:row.take_hash,noncommercial});
            }catch(error){
              if(error.body?.error==="alternative_failed")throw Error(q("alternateFailed"));
              throw Error(q("exportStale"));
            }
            refreshEdits(index);
          }),{className:"alternate-take",disabled:dirty});
          item.append(el("div",{className:"row"},change(label("alternate"),"alternate_take"),
            row.previous_take&&change(label("swapTake"),"swap_take")));
        }
        if(reviewable(row)){
          const marked=reviewed(row);
          const mark=(title,advance=false)=>button(title,async()=>{
            const saved=await run(async()=>{
              if(dirty||!item.isConnected||doc.rows[index]!==row)return;
              await update("set_review",{index,reviewed:!marked,take_hash:row.take_hash});
              refreshEdits(index);
              return true;
            });
            if(!saved||!advance)return;
            const position=nextReview();
            if(position>=0){
              rows.children[index].open=false;
              openLine(position);
            }
          },{className:"mark-reviewed",disabled:dirty});
          item.append(el("div",{className:"row"},marked?mark(label("undoReview")):mark(label("markReviewed")),
            !marked&&flagged.length>1&&mark(label("reviewNext"),true)));
        }
        if(held)return;
        const source=el("textarea",{value:row.source||"",maxLength:400});
        const target=el("textarea",{value:row.target||"",maxLength:400});
        const role=el("input",{value:row.role||"",maxLength:80,placeholder:label("unknown")});
        const voice=choice(doc.rows.flatMap((v,i)=>v.held||(v.source_error&&i!==index&&i!==row.voice)?[]:[[String(i),v.role?v.role+" · "+v.path:v.path]]));
        (doc.samples||[]).forEach((_,i)=>voice.append(el("option",{value:String(doc.count+i)},()=>sampleName(i))));
        voice.value=String(effectiveVoice(row,index));
        const effect=choice([["none",label("none")],["phone",label("phone")],["radio",label("radio")]]);
        effect.value=row.effect||"none";
        const direction=choice(Object.entries(delivery));
        direction.value=row.direction||"auto";
        const affected=row.role&&row.source&&!row.source_error?doc.rows.filter((other,pos)=>
          !other.held&&other.role===row.role&&(other.voice??pos)!==index).length:0;
        const applyRole=button(()=>q("applyRole",{role:row.role,count:affected}),()=>run(async()=>{
            if(dirty||!affected)return;
            stop=false;cancel.hidden=false;
            try{doc=await api({action:"role_voice",id:doc.id,index,role:row.role,revision:doc.revision});}
            catch(error){
              if(error.body?.error==="voice_review")throw sampleError(error);
              throw error;
            }
            try{await renderPending("role",-1,row.role);}
            catch(error){show();throw error;}
            rows.children[index].open=true;
            rows.children[index].firstChild.focus();
          }),{className:"role-voice",hidden:!affected,disabled:dirty});
        const source_locale=choice([["batch",label("inherit")],["auto",label("auto")],...sourceLanguages]);
        source_locale.value=row.source_locale||"batch";
        const languageStatus=el("small",{className:"clip-language-status",role:"status"});
        function refreshLanguage(){
          languageStatus.replaceChildren(el("span",{},()=>{
            const selected=source_locale.value==="batch"?language.value:source_locale.value;
            const detected=row.detected_language;
            const current=selected==="auto"?detected:selected;
            const display=current&&current!=="auto"?sourceName(current):q("undetected");
            const automatic=selected==="auto"?q("auto")+" · ":"";
            const correction=detected&&detected!==current?" · "+q("auto")+" · "+sourceName(detected):"";
            const target=sourceName("de");
            const next=automatic+display+" → "+target+correction;
            if(!row.take||!row.language||row.language===current)return next;
            const used=row.language==="auto"?q("undetected"):sourceName(row.language);
            return q("existingTake")+" · "+used+" → "+target+" / "+q("nextRender")+" · "+next;
          }));
        }
        languageStatus.addEventListener("localechange",refreshLanguage);
        source_locale.addEventListener("input",refreshLanguage);
        const fields={source,target,role,voice,effect,direction,source_locale};
        const values=()=>Object.fromEntries(Object.entries(fields).map(([key,node])=>[key,node.value]));
        const initial=values();
        const draft=drafts.get(index);
        if(draft)for(const [key,value] of Object.entries(draft))fields[key].value=value;
        refreshLanguage();
        const wording=el("div",{className:"stack negation-check",role:"status"});
        if(row.term_hints?.length)wording.append(el("strong",{},label("projectTerms")),
          ...row.term_hints.map(i=>termPair(doc.terms[i])));
        if(row.negation_checks?.includes("translation"))
          wording.append(el("strong",{},label("negationTranslation")));
        if(row.negation_checks?.includes("recording"))
          wording.append(el("strong",{},label("negationRecording")));
        function refreshWording(){
          wording.hidden=!wording.childElementCount||source.value!==initial.source||
            target.value!==initial.target||source_locale.value!==initial.source_locale;
        }
        for(const node of [source,target,source_locale])node.addEventListener("input",refreshWording);
        refreshWording();
        const numbers=el("small",{className:"digit-change",role:"status"});
        function compareDigits(){
          const change=digitChange(source.value,target.value);
          numbers.hidden=!change;
          numbers.replaceChildren();
          if(change)numbers.append(el("strong",{},label("checkDigits"))," · ",
            el("bdi",{},change[0])," → ",el("bdi",{},change[1]));
        }
        source.addEventListener("input",compareDigits);
        target.addEventListener("input",compareDigits);
        compareDigits();
        const linked=doc.rows.filter((other,pos)=>pos!==index&&other.take&&other.voice===index).length;
        const warning=el("strong",{hidden:!linked||source.value.trim()===initial.source},
          ()=>q("linked",{count:linked}));
        const saveTitle=()=>effectOnly(index,values())?q("applyEffect"):q("render");
        const save=button(saveTitle,()=>run(async()=>{
          await renderEdit(index,values());
          refreshEdits(index);
        }));
        const updateTitle=()=>{save.firstChild.data=saveTitle();};
        languageStatus.addEventListener("localechange",updateTitle);
        const discard=button(label("discard"),()=>{drafts.delete(index);refreshEdits(index);},{hidden:!draft});
        for(const node of Object.values(fields))node.oninput=()=>{
          item.firstElementChild.querySelector(".render-error")?.remove();
          const edit=values();
          updateTitle();
          warning.hidden=!linked||edit.source.trim()===initial.source;
          const changed=Object.keys(fields).some(key=>edit[key]!==initial[key]);
          const previous=drafts.get(index)||initial;
          const wasDraft=drafts.has(index);
          if(changed)drafts.set(index,edit);else drafts.delete(index);
          if(wasDraft!==changed||["role","target","direction"].some(key=>edit[key]!==previous[key]))
            for(const menu of rows.querySelectorAll(".saved-direction"))
              menu.dispatchEvent(new CustomEvent("directionchange",{detail:index}));
          if(wasDraft!==changed||["source","target","source_locale","role"].some(key=>edit[key]!==previous[key])){
            const detail={index,sources:[previous.source.trim(),edit.source.trim()]};
            for(const menu of rows.querySelectorAll(".saved-translations,.translation-preview,.neighbour-audio"))
              menu.dispatchEvent(new CustomEvent("draftchange",{detail}));
          }
          marker.hidden=discard.hidden=!changed;
          syncDrafts();
        };
        for(const pos of neighbours(index)){
          const other=doc.rows[pos],side=pos<index?label("beforeInBatch"):label("afterInBatch");
          const draftText=el("small",{hidden:true});
          const jump=button([label("draft")," · ",el("bdi",{},other.path)],()=>{
            if(!busy&&jump.isConnected)openLine(pos);
          });
          function refreshNeighbour(){
            const edit=drafts.get(pos);
            draftText.hidden=!edit||(edit.source===other.source&&edit.target===other.target);
            if(draftText.hidden)return draftText.replaceChildren();
            draftText.replaceChildren(jump," · ",el("bdi",{},edit.source||"…")," → ",el("bdi",{},edit.target||"…"));
          }
          const neighbour=el("div",{className:"row neighbour-audio"},
            el("small",{},el("bdi",{},other.path)," · ",el("bdi",{},other.source)," → ",el("bdi",{},other.target||"…")),
            play(()=>side()+" · A · "+q("original"),"source",undefined,pos),
            other.take&&play(()=>side()+" · B · DE","take",undefined,pos),draftText);
          neighbour.addEventListener("draftchange",event=>{
            if(event.detail.index===pos)refreshNeighbour();
          });
          refreshNeighbour();
          item.append(neighbour);
        }
        appendTiming(item,row);
        if(channelCandidate(row)){
          const pending=channelReview(row);
          const hint=el("div",{className:"channel-hint row"});
          if(pending)hint.append(el("small",{},label("checkChannel")," · ",
            row.channel_hint==="band_path"?label("bandPath"):label("band")));
          if(canReviewChannel)hint.append(button(pending?label("keepDry"):label("undoDry"),()=>run(async()=>{
            if(dirty||!item.isConnected||doc.rows[index]!==row)return;
            await update("review_channel",{index,source_hash:row.source_hash,keep_dry:pending});
            refreshEdits(index);
          }),{className:"mark-reviewed",disabled:dirty}));
          item.append(hint);
        }
        if(Number.isInteger(row.reused_from)&&doc.rows[row.reused_from])
          item.append(el("small",{},label("reused")," · ",el("bdi",{},doc.rows[row.reused_from].path)));
        if(row.take&&row.cpu_fallback)item.append(el("small",{},label("cpuFallback")));
        if(row.take_file)item.append(el("small",{},row.take_file));
        if(row.pronunciation_ranges?.length===2){
          const [expected,heard]=row.pronunciation_ranges;
          item.append(pronunciationLine("german",row.target,expected,target,row.target),
            pronunciationLine("heard",row.heard,heard,target,row.target));
        }else if(row.heard)item.append(el("small",{},label("heard")," · "+row.heard));
        item.append(field(label("clipLanguage"),source_locale),languageStatus,el("small",{},label("keepText")),
          field(label("original"),source),warning,field(label("german"),target),numbers,wording,
          !row.source_error&&!row.held&&savedDirection(index,fields,play),
          repeatTranslation(index,examplesFor),
          !row.source_error&&savedTranslations(index,source,target,source_locale,role,examplesFor),
          canPreview&&!row.source_error&&translationPreview(index,source,target,source_locale),
          el("div",{className:"row"},field(label("role"),role),field(label("voice"),voice),field(label("effect"),effect),field(label("direction"),direction),save,discard,applyRole));
      };
      rows.append(item);
      if(drafts.has(index))item.open=true;
    });
  }
  async function run(task){
    if(busy)return;
    cancelSeek?.();
    busy=true;panel.disabled=true;
    try{return await task();}
    catch(error){
      if(error instanceof FolderReadError){
        if(files.length)showSelection();
        else note.replaceChildren();
        note.prepend(el("div",{},label("folderReadError")," · ",error.message));
      }else{
        note.textContent=error.message||q("failed");
        if(Number.isInteger(error.renderIndex)){
          const item=rows.children[error.renderIndex];
          if(item){
            item.open=true;
            const summary=item.firstElementChild;
            summary.querySelector(".render-error")?.remove();
            const message=el("span",{className:"render-error",role:"alert"},
              " · ",note.textContent);
            summary.append(message);
            summary.focus();
            message.scrollIntoView({block:"nearest"});
          }
        }
      }
    }
    finally{
      recent.hidden=!hasRecent||!!doc||!!files.length||dirty||!offer.hidden;
      if(!files.length)fileList.hidden=true;
      cancel.hidden=true;
      panel.disabled=false;
      busy=false;
      projects.disabled=dirty||!!files.length;
      translate.disabled=transcribe.disabled=start.disabled=dirty||!offer.hidden||(!files.length&&(!doc||doc.rows.length!==doc.count));
      refreshContinuation();
    }
  }
  let listGeneration=0;
  projects.onchange=()=>run(async()=>{
    const generation=++listGeneration;
    try{doc=projects.value?await api({action:"open",id:projects.value}):null;}
    catch(error){projects.value=doc?.id||"";throw error;}
    resetOffer();
    clearSkipped();
    setTranslationConsent(false);lineConsent=null;setup.hidden=true;
    restoreOptions(doc?.batch_preferences);
    if(!doc)folderVoice.checked=false;
    language.value=doc?.locale||"auto";
    device.value=doc?.backend||"auto";
    show();
    if(!doc&&projects.options.length>1){
      // A slow history refresh must never swallow the next file selection.
      hasRecent=false;
      recent.hidden=true;
      const current=()=>generation===listGeneration&&panel.isConnected&&!doc&&!dirty&&!files.length&&offer.hidden;
      api({action:"list"}).then(saved=>{
        if(!current())return;
        showRecent(saved);
        recent.hidden=busy||!hasRecent;
      }).catch(()=>{
        if(current()&&!busy&&!note.textContent)note.textContent=q("failed");
      });
    }
  });
  const missingList=el("details",{hidden:true,className:"missing-inputs"});
  let hasRecent=false;
  const recent=el("div",{className:"row",hidden:true});
  function projectLabel(name,mode){
    return ()=>mode==="target"?q("translateOnly")+" · "+name:
      mode==="source"?q("transcribe")+" · "+name:name;
  }
  function savedLabel(saved,id){
    const title=projectLabel(saved.labels?.[id]||id,saved.text_modes?.[id]);
    const voices=saved.voice_changes?.[id];
    if(!voices)return title;
    return ()=>q("resumeVoices",{count:voices.count})+(voices.role?" · "+voices.role:"")+" · "+
      (typeof title==="function"?title():title);
  }
  function showRecent(saved){
    recent.replaceChildren();
    const last=saved.last_export,ids=new Set(saved.ids);
    const pending=(saved.review_batches??[saved.review_batch]).filter(entry=>entry&&ids.has(entry.id));
    if(last&&ids.has(last.id))
      addRecent(saved,last.id,last,pending.find(entry=>entry.id===last.id)?.count);
    const unfinished=saved.unfinished_batches??(saved.unfinished?[{id:saved.unfinished}]:[]);
    const open=unfinished.filter(entry=>ids.has(entry.id)&&entry.id!==last?.id);
    if(open.length)addRecent(saved,open[0].id,null,null,open[0].missing);
    moreBatches(saved,open.slice(1),false);
    moreBatches(saved,(saved.completed_text||[]).filter(entry=>ids.has(entry.id)),false,label("completedText"));
    if(pending.length&&pending[0].id!==last?.id)
      addRecent(saved,pending[0].id,null,pending[0].count);
    const others=pending.slice(1).filter(entry=>entry.id!==last?.id);
    moreBatches(saved,others,true);
    hasRecent=recent.childElementCount>0;
  }
  function missingCount(count){
    return count?()=> " · "+q("missingInputs")+" · "+count:null;
  }
  function moreBatches(saved,others,jump,title=jump?label("moreReviews"):label("morePending")){
    if(!others.length)return;
    const more=el("select",{"aria-label":title},
      el("option",{value:""},title," · "+others.length));
    for(const {id,count,missing,held} of others)
      more.append(el("option",{value:id},savedLabel(saved,id),jump?" ("+count+")":missingCount(missing),
        held?()=> " · "+q("heldGroup")+" · "+held:null));
    more.onchange=()=>{
      const id=more.value;
      more.value="";
      if(id)openRecent(saved,id,null,jump);
    };
    recent.append(more);
  }
  async function openRecent(saved,id,last,jump){
    if(busy||dirty||files.length||doc||!offer.hidden)return;
    if(!Array.from(projects.options).some(option=>option.value===id))
      projects.add(el("option",{value:id},savedLabel(saved,id)));
    projects.value=id;
    await projects.onchange();
    if(doc?.id!==id)return;
    if(last&&last.revision===doc.revision&&!result.hidden){
      // This is the last location, not a fresh verification of files on disk.
      exportPath.replaceChildren(el("span",{},label("lastExport")," · ",last.folder));
      if(!jump)return exportBatch.focus();
    }
    if(jump&&!review.hidden){
      const position=nextReview();
      if(position>=0)openLine(position);
    }else if(!renderVoices.hidden)renderVoices.focus();
    else if(doc.resume_voices&&!assistance.hidden&&doc.rows[doc.resume_line]?.issue!=="translation_consent")
      assistance.querySelector("button")?.focus();
    else (start.disabled?chooseFiles:!continueText.hidden?continueText:textButton()||start).focus();
  }
  function addRecent(saved,id,last,count,missing){
    const open=jump=>openRecent(saved,id,last,jump);
    const group=el("div",{className:"row"},el("span",{dir:"auto"},savedLabel(saved,id),missingCount(missing)));
    if(last||!count)group.append(button(last?label("openExport"):label("openPending"),()=>open(false)));
    if(count)group.append(button(()=>q("reviewLines")+" ("+count+")",()=>open(true)));
    recent.append(group);
  }
  const chooseFiles=button(label("files"),()=>input.click());
  const capacity=el("span",{},String(maxClips));
  const panel=el("fieldset",{className:"stack quick-audio"},el("legend",{},label("title")),
    el("strong",{},label("drop")),translationChoice,
    el("div",{className:"row"},input,folder,chooseFiles,button(label("folder"),()=>folder.click()),start,transcribe,translate,button(label("models"),()=>configure()),
      button(label("clear"),()=>{if(!dirty){files=[];flagDraft(panel,false);projects.value="";projects.onchange();}})),
    el("small",{},"WAV · FLAC · MP3 · OGG · M4A · OPUS · 1–15 s · ≤ 5 MiB · ≤ ",capacity),
    el("details",{},el("summary",{},label("details")),
      el("div",{className:"row"},field(label("original"),language),field(label("device"),device),el("label",{},folderRoles," ",label("folderRoles")),shareVoice),retryOption,budget,reuseOption,fullscreenOption,projects),note,phaseInfo,unmatched,recent,continueText,missingList,fileList,offer,excluded,report,samplesBox,termsBox,scriptBox,groupPanel,rolePanel,pilotResults,pilotPanel,review,heldLines,previewEdits,impact,saveEdited,renderEdited,renderVoices,result,skipped,assistance,rows);
  panel.ondragover=e=>{
    e.preventDefault();
    if(busy||dirty)e.dataTransfer.dropEffect="none";
  };
  panel.ondrop=e=>{
    e.preventDefault();
    if(dirty||busy)return;
    run(async()=>{
      // Capture every handle before the first await. Browsers revoke drop access afterwards.
      const items=Array.from(e.dataTransfer.items||[]).filter(item=>item.kind!=="string");
      const fallback=Array.from(e.dataTransfer.files);
      const sources=items.length?items.map((item,index)=>{
        const entry=item.webkitGetAsEntry?.();
        if(entry)return {entry};
        const file=item.getAsFile?.()||(fallback.length===items.length&&fallback[index]);
        if(!file)throw Error(q("unreadable"));
        return {file};
      }):fallback.map(file=>({file}));
      const next=[];
      for(const {entry,file} of sources){
        if(entry)await collect(entry,"",next);
        else next.push({file,path:file.name});
      }
      add(next);
    });
  };
  run(async()=>{
    const result=await api({action:"list"});
    if(Number.isSafeInteger(result.max_clips)&&result.max_clips>0){
      maxClips=result.max_clips;
      capacity.textContent=String(maxClips);
    }
    for(const code of result.parakeet_languages||[])parakeetLanguages.add(code);
    // A server still running the previous release has no language catalogue.
    const codes=result.source_languages||["de","en","fr","es","it","ja","ko","zh","pt","nl","pl"];
    const order=new Intl.Collator(document.documentElement.lang||"en");
    for(const code of codes.sort((a,b)=>order.compare(sourceName(a),sourceName(b)))){
      const name=()=>sourceName(code);
      sourceLanguages.push([code,name]);
      language.append(el("option",{value:code},name));
    }
    for(const id of result.ids)projects.add(el("option",{value:id},savedLabel(result,id)));
    retryOption.hidden=result.retry_pronunciation!==true;
    canLimit=!retryOption.hidden&&result.retry_limit===true;
    rememberOptions=result.remember_options===true;
    showBudget();
    canPause=result.fullscreen_pause===true;
    fullscreenOption.hidden=!canPause;
    reuseOption.hidden=result.reuse_exact!==true;
    canAlternate=result.alternate_take===true;
    canLabelRoles=result.label_roles===true;
    canEffect=result.change_effect===true;
    canReviewChannel=result.review_channel===true;
    canSheet=result.script_sheet===true;
    canGroup=result.language_holds===true;
    canCorrectedHolds=result.corrected_holds===true;
    canSamples=result.sample_copy===true;
    canTerms=result.project_terms===true;
    canPreview=result.translation_preview===true;
    canFollow=result.following_preview===true;
    canSaveEdits=result.save_edits===true;
    canPreviewEdits=result.preview_edits===true;
    canKeepUnknown=result.keep_unknown===true;
    serverBatch=result.server_batch===true;
    transcribe.hidden=!serverBatch||result.transcribe_batch!==true;
    canPilot=serverBatch&&result.pilot_batch===true;
    translate.hidden=!serverBatch||result.translate_batch!==true;
    if(result.active)return watchBatch(result.active);
    showRecent(result);
    if(result.ids.length)note.replaceChildren(el("span",{},()=>q("saved",{count:result.ids.length})));
  });
  const cancel=button(label("stop"),async()=>{
    stop=true;
    cancel.hidden=true;
    const token=watching;
    if(!token)return;
    try{await api({...token,action:"stop_batch"});}
    catch{
      if(watching===token){
        note.textContent=q("watchLost");
        cancel.hidden=false;
      }
    }
  },{hidden:true});
  const resumeDesktop=button(label("resumeDesktop"),async()=>{
    const token=watching;
    if(!token||stop||resumeDesktop.disabled)return;
    resumeDesktop.disabled=true;
    try{
      await api({...token,action:"disable_fullscreen_pause"});
      if(watching===token)resumeDesktop.hidden=true;
    }catch{
      if(watching===token)note.textContent=q("watchLost");
    }finally{
      resumeDesktop.disabled=false;
    }
  },{hidden:true});
  const view=el("div",{className:"stack"},panel,resumeDesktop,cancel,setup);
  view.hasDraft=()=>dirty||!offer.hidden||files.length>0;
  view.hasWork=()=>busy||view.hasDraft()||!!doc||!setup.hidden||
    language.value!=="auto"||device.value!=="auto"||folderRoles.checked;
  return view;
}

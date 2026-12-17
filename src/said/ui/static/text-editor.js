import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {translationSetup,translationRepair} from "./texture-models.js";
import {speechPanel} from "./model-setup.js";
import {openMix} from "./game-mix.js";
import {scenePanel} from "./scene-search.js";
import {flagDraft,button,downloadJSON,el,field,icon,pageTail,voicePreference} from "./dom.js";
import {modIssueLabel} from "./project-external.js";

const drafts=new Map();
let focusTarget=null;
const legacyKey=ws=>"said-dialogue:"+ws.id;
const sourceKey=ws=>JSON.stringify([ws.source_locale,ws.target_locale,ws.source_name]);
const draftKey=(ws,scope)=>"said-dialogue-v2:"+JSON.stringify([scope,ws.id,sourceKey(ws)]);
const unstable=new Set();

export function canEditText(ws){
  return !!(ws?.start && ws.kind==="project" && !ws.read_only && !ws.sandbox);
}

function remember(state){
  flagDraft(state,state.edits.size>0);
  try {
    sessionStorage.setItem(state.key,JSON.stringify({scope:state.scope,source:state.source,
      edits:[...state.edits],offset:state.offset,query:state.query,voiceFilter:state.voiceFilter}));
    unstable.delete(state.key);
  }catch{unstable.add(state.key);}
  document.getElementById("draft-backup")?.refresh?.();
}

function stateFor(ws,scope){
  const key=draftKey(ws,scope);
  if(drafts.has(key))return drafts.get(key);
  const state={key,source:sourceKey(ws),scope,offset:0,query:"",voiceFilter:"",edits:new Map(),undo:new Map()};
  drafts.set(key,state);
  try{
    // Older tabs used one slot per workspace. Only restore a matching source and scope.
    const cache=JSON.parse(sessionStorage.getItem(key)??sessionStorage.getItem(legacyKey(ws)));
    if(cache && scope && scope===cache.scope && cache.source===state.source &&
       Array.isArray(cache.edits) && cache.edits.every(entry=>Array.isArray(entry) && entry.length===2 &&
         typeof entry[0]==="string" && typeof entry[1]?.text==="string" && typeof entry[1].base==="string" &&
         typeof entry[1].source==="string")){
      state.edits=new Map(cache.edits);
      if(Number.isSafeInteger(cache.offset) && cache.offset>=0)state.offset=cache.offset;
      if(typeof cache.query==="string" && cache.query.length<=200)state.query=cache.query;
      if(typeof cache.voiceFilter==="string")state.voiceFilter=cache.voiceFilter;
    }
  }catch{unstable.add(state.key);}
  flagDraft(state,state.edits.size>0);
  return state;
}

export function dialogueBackup(ws,edits){
  return {id:ws.id,label:ws.label,source:sourceKey(ws),dialogue:Object.fromEntries(edits)};
}

export function textDrafts(ws,scope){
  return canEditText(ws)?stateFor(ws,scope).edits:null;
}

export function visitText(ws,id=null){
  focusTarget={workspace:ws.id,id};
  const editor=document.querySelector(".text-editor");
  if(editor?.workspace===ws.id)editor.jump();
}

function localMatches(edits,term,l){
  const matches=new Map();
  for(const [id,draft] of edits){
    if([id,draft.source,draft.text].some(v=>v.toLowerCase().includes(term)))
      matches.set(id,[id,l(saidGermanCopy["text-editor.draft"],"Draft")+" · "+id+" · "+draft.text.slice(0,120)]);
    if(matches.size===6)break;
  }
  return matches;
}

export async function dialogueMatches(ws,query,request,path,scope,l){
  if(!canEditText(ws))return [];
  const term=query.toLowerCase();
  const matches=localMatches(textDrafts(ws,scope),term,l);
  const page=await request(path,{action:"page",offset:0,query}).catch(()=>null);
  for(const item of page?.items||[]){
    if(matches.size===6)break;
    if(!matches.has(item.id)){
      const sample=[item.source,item.text].find(v=>v.toLowerCase().includes(term))||item.source;
      const pos=Math.max(0,sample.toLowerCase().indexOf(term)-34);
      matches.set(item.id,[item.id,l(saidGermanCopy["text-editor.dialogue"],"Dialogue")+" · "+item.id+" · "+(pos?"…":"")+sample.slice(pos,pos+120)]);
    }
  }
  return [...matches.values()];
}

addEventListener("beforeunload",event=>{
  if([...unstable].some(id=>drafts.get(id)?.edits.size)){
    event.preventDefault();
    event.returnValue=true;
  }
});

// Some recorders produce valid FLAC with no packet timestamps. Edge can read
// the duration but fails at playback. Decode this one take at its native rate.
async function recordingPreview(blob){
  if(blob.type!=="audio/flac")return blob;
  const bytes=await blob.arrayBuffer();
  const header=new DataView(bytes);
  if(bytes.byteLength<42 || header.getUint32(0)!==0x664c6143 ||
      (header.getUint8(4)&127)!==0 || (header.getUint32(4)&0xffffff)!==34)throw Error("flac");
  const rate=header.getUint32(18)>>>12,channels=1+((header.getUint8(20)>>1)&7);
  const frames=(header.getUint8(21)&15)*4294967296+header.getUint32(22);
  if(channels>2 || rate<8000 || rate>192000 || !frames || frames>60*rate)throw Error("duration");
  const ctx=new OfflineAudioContext(channels,1,rate);
  const buffer=await ctx.decodeAudioData(bytes);
  if(buffer.length!==frames || buffer.sampleRate!==rate || buffer.numberOfChannels!==channels)throw Error("grid");
  const {takeWav}=await import("./studio.js");
  return new Blob([takeWav(buffer,0,frames).bytes],{type:"audio/wav"});
}

// recordingDesk keeps this string as sandbox.identity. The optional sixth
// field maps native excerpt time t (ms) to firstMs + t / rate in the edit.
// editStartMs is the timeline's rounded origin, never the dialogue start.
export function excerptIdentity(id,detail,variant,clock){
  const {hz,frames,clip:{first,stop},source}=clock;
  const key=[id,variant.guid,first,stop,hz];
  const edit=detail.timeline, rate=variant.rate;
  if(detail.muted===false && variant.selected===true && edit?.linear===true &&
     Number.isFinite(rate) && rate>0 && Number.isFinite(source?.start_ms) &&
     Number.isSafeInteger(edit.start_ms) && edit.start_ms>=0 &&
     Number.isFinite(edit.length_ms) && edit.length_ms>0 &&
     [first,stop,hz,frames].every(Number.isSafeInteger) && hz>0 &&
     first>=0 && first<stop && stop<=frames && (first>0 || stop<frames)){
    const delta=source.start_ms+1000*first/(hz*rate);
    // The source grid snaps at most 1e-5 frames at a boundary.
    if(delta>=-0.01/(hz*rate) && delta<edit.length_ms){
      const firstMs=Math.max(0,delta);
      key.push({rate,firstMs,editStartMs:edit.start_ms,editLengthMs:edit.length_ms});
    }
  }
  return JSON.stringify(key);
}

// The source excerpt deliberately keeps the recorder's pitch and sample rate.
// Only offer it on a verified, linear edit with an exact native frame grid.
async function recordingExcerpt(blob, clock){
  const {hz,frames,clip:{first,stop}}=clock;
  const ctx=new OfflineAudioContext(1,1,hz);
  const buffer=await ctx.decodeAudioData(await blob.arrayBuffer());
  if(buffer.length!==frames || buffer.sampleRate!==hz)throw Error("grid");
  const {takeWav}=await import("./studio.js");
  return new Blob([takeWav(buffer,first,stop).bytes],{type:"audio/wav"});
}

export function textEditor(request,path,ws,l,agent,refresh,scope,desk=null,portTake=null,setupSession=null){
  const state=stateFor(ws,scope);
  const title=l(saidGermanCopy["text-editor.edit_dialogue"],"Edit dialogue");
  const status=el("small",{role:"status"});
  const list=el("div",{className:"stack"});
  const query=el("input",{type:"search",value:state.query,maxLength:200,
    placeholder:l(saidGermanCopy["text-editor.id_source_or_translation"],"ID, source or translation"),"aria-label":title});
  const prev=button(l(saidGermanCopy["text-editor.previous"],"Previous"),()=>load(state.offset-20));
  const next=button(l(saidGermanCopy["text-editor.next"],"Next"),()=>load(state.offset+20));
  const search=button([icon("search"),l(saidGermanCopy["text-editor.search"],"Search")],()=>load(0));
  query.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();load(0);}};
  const categories={
    conflict:l(saidGermanCopy["text-editor.note_differs_from_subtitle"],"Note differs from subtitle"),
    timing:l(saidGermanCopy["text-editor.edit_timing_differs"],"Edit timing differs"),
    muted:l(saidGermanCopy["text-editor.muted_in_timeline"],"Muted in timeline"),
    no_audio:l(saidGermanCopy["text-editor.no_recording"],"No recording"),
    time:l(saidGermanCopy["text-editor.matched_by_time_only"],"Matched by time only"),
    shared:l(saidGermanCopy["text-editor.shared_subtitles"],"Shared subtitles"),
    no_caption:l(saidGermanCopy["text-editor.no_target_subtitle"],"No target subtitle")
  };
  const filter=el("select",{className:"recording-filter"});
  const recordingField=field(l(saidGermanCopy["text-editor.recordings_and_subtitles"],"Recordings and subtitles"),filter);
  recordingField.hidden=true;
  const clear=button(l(saidGermanCopy["text-editor.clear_filters"],"Clear filters"),()=>{
    state.voiceFilter=query.value=filter.value="";
    load(0).then(()=>query.focus({preventScroll:true}));
  });
  clear.hidden=true;
  function showFilters(info){
    if(!info?.review){
      recordingField.hidden=clear.hidden=true;
      state.voiceFilter="";
      return;
    }
    const option=(value,text,count)=>el("option",{value},text+" · "+count);
    filter.replaceChildren(option("",l(saidGermanCopy["text-editor.all_occurrences"],"All occurrences"),info.activities),
      ...Object.entries(categories).map(([id,label])=>option(id,label,info.review[id]??0)));
    filter.value=state.voiceFilter;
    recordingField.hidden=false;
    clear.hidden=!filter.value && !state.query;
  }
  filter.onchange=()=>{
    load(0).then(()=>{if(!recordingField.hidden)filter.focus({preventScroll:true});});
  };
  const tools=el("div",{className:"row"},field(l(saidGermanCopy["text-editor.search_dialogue"],"Search dialogue"),query),recordingField,search,clear,prev,next);
  const badge=el("small",{className:"draft-count"});
  const backup=button(l(saidGermanCopy["text-editor.save_drafts"],"Save drafts"),()=>{
    downloadJSON("said-dialogue-"+ws.id+".json",JSON.stringify(dialogueBackup(ws,state.edits),null,2));
  },{className:"save-drafts"});
  const recovery=el("details",{className:"draft-recovery"},el("summary",{},l("Entwürfe laden","Load drafts")));
  const picker=el("input",{type:"file",accept:".json","aria-label":l("Textsicherung","Text backup")});
  const result=el("div",{role:"status"});
  recovery.append(el("small",{},l("Eigene JSON-Sicherung wählen. Nur passende Zeilen werden als Entwurf ergänzt.",
    "Choose your JSON backup. Only matching lines will be added as drafts.")),picker,result);
  picker.onchange=async()=>{
    const file=picker.files[0];
    if(!file)return;
    picker.disabled=true;
    result.textContent=l("Zeilen werden geprüft …","Checking lines …");
    try{
      if(file.size>32*1024*1024)throw Error();
      const saved=JSON.parse(await file.text());
      const matches=(Array.isArray(saved)?saved:[saved]).filter(x=>x?.id===ws.id && x.dialogue &&
        typeof x.dialogue==="object" && !Array.isArray(x.dialogue) && x.source===state.source);
      if(matches.length!==1)throw Error();
      const entries=Object.entries(matches[0].dialogue);
      if(!entries.length || entries.some(([id,d])=>!id || typeof d?.source!=="string" ||
          typeof d.base!=="string" || typeof d.text!=="string" || d.text.length>16000))throw Error();
      async function reviewFile(){
        const additions=[];
        let revision;
        for(let i=0;i<entries.length;i+=128){
          if(!panel.isConnected)throw Error();
          const block=entries.slice(i,i+128);
          const data=await request(path,{action:"draft_review",ids:block.map(([id])=>id)});
          if(i && revision!==data.revision)throw Error("stale");
          revision=data.revision;
          const rows=new Map(data.items.map(r=>[r.id,r]));
          for(const [id,{text,source,base}] of block){
            const r=rows.get(id);
            if(r && r.source===source && r.text===base && text!==r.text &&
               !state.edits.has(id) && !state.undo.has(id))additions.push([id,{text,source,base}]);
          }
        }
        return {revision,additions};
      }
      const preview=await reviewFile();
      const count=preview.additions.length;
      result.textContent=count+l(" passend, "," matching, ")+(entries.length-count)+l(" übersprungen. Geänderte oder bereits bearbeitete Zeilen bleiben erhalten.",
        " skipped. Changed or edited lines are preserved.");
      if(count){
        const accept=button(l("Als Entwürfe laden","Load as drafts"),async()=>{
          if(busy)return;
          accept.disabled=picker.disabled=true;
          try{
            const checked=await reviewFile();
            if(!panel.isConnected || busy || checked.revision!==preview.revision ||
                JSON.stringify(checked.additions)!==JSON.stringify(preview.additions) ||
                checked.additions.some(([id])=>state.edits.has(id)||state.undo.has(id)))throw Error();
            for(const [id,draft] of checked.additions)state.edits.set(id,draft);
            update();
            result.textContent=l("Geladen. Jede Zeile vor dem Speichern prüfen.","Loaded. Review each line before saving.");
            query.value="";
            await load(0,checked.additions[0][0]);
          }catch{result.textContent=l("Stand geändert. Sicherung erneut prüfen.","Changes detected. Check the backup again.");}
          finally{picker.disabled=false;}
        });
        result.append(accept);
      }
    }catch(error){
      result.textContent=error.message==="stale"?l("Quelle geändert. Projekt erneut öffnen.","Source changed. Reopen the project."):
        l("Sicherung nicht lesbar oder für ein anderes Projekt. JSON bis 32 MiB wählen.",
          "Cannot read this backup or it belongs to another project. Choose JSON up to 32 MiB.");
    }finally{picker.value="";picker.disabled=false;}
  };
  const draftHint=el("small",{className:"draft-hint"});
  const review=button(l(saidGermanCopy["text-editor.first_draft"],"First draft"),()=>visitText(ws,state.edits.keys().next().value));
  const banner=el("div",{className:"row"},draftHint,review,backup);
  function paint(){
    const count=state.edits.size;
    badge.hidden=!count;
    badge.textContent=count?count+l(saidGermanCopy["text-editor._unsaved"]," unsaved"):"";
    banner.hidden=!count;
    draftHint.textContent=unstable.has(state.key)?
      l(saidGermanCopy["text-editor.tab_storage_unavailable_save_drafts_before_leaving_"],"Tab storage unavailable. Save drafts before leaving!"):
      l(saidGermanCopy["text-editor.drafts_stay_in_this_tab_for_this_session_only_save_c"],
        "Drafts stay in this tab for this session. Only Save changes the project.");
  }
  function update(){
    remember(state);
    paint();
    findDrafts();
  }
  paint();
  const local=el("div",{className:"stack local-dialogue-results",hidden:true});
  function findDrafts(){
    const term=query.value.trim().toLowerCase();
    const matches=term && !state.voiceFilter?[...localMatches(state.edits,term,l).values()]:[];
    local.hidden=!matches.length;
    local.replaceChildren(...matches.map(([id,label])=>button(label,()=>visitText(ws,id))));
  }
  const sourcePanel=el("section",{className:"stack voice-import",hidden:true});
  const call=data=>request("/api/project-recording",{workspace:ws.id,...data});
  const at=t=>Math.floor(t/60000)+":"+String(Math.floor(t/1000)%60).padStart(2,"0")+"."+String(t%1000).padStart(3,"0");
  let activePlayer, clearRequest, generation=0;
  function stop(){
    ++generation;
    clearRequest?.();
    clearRequest=null;
    if(activePlayer){
      const audio=activePlayer;
      activePlayer=null;
      audio.pause();
      URL.revokeObjectURL(audio.src);
      audio.removeAttribute("src");
      audio.load();
      audio.remove();
    }
  }
  function showSource(info){
    stop();
    sourcePanel.replaceChildren();
    sourcePanel.hidden=!info;
    if(!info)return;
    if(info.unavailable){
      sourcePanel.textContent=l(saidGermanCopy["text-editor.recording_map_unavailable_check_the_project_files_"],"Recording map unavailable. Check the project files.");
      return;
    }
    sourcePanel.append(el("strong",{},l(saidGermanCopy["text-editor.recordings"],"Recordings")+" · "+info.voiced+" / "+info.activities),
      el("small",{},info.files+l(saidGermanCopy["text-editor._files_at_their_original_location"]," files at their original location")));
    if(!info.connected){
      const input=el("input",{className:"voice-path",autocomplete:"off",maxLength:400});
      const note=el("small",{role:"status"});
      const reconnect=async data=>{
        if(connect.disabled)return;
        connect.disabled=select.disabled=true;
        const offset=page?.offset||0;
        try{
          const answer=await call({action:"connect",...data});
          if(!sourcePanel.isConnected)return;
          if(answer.connected){await load(offset);refresh();}
          else note.textContent=l(saidGermanCopy["text-editor.no_change_"],"No change.");
        }catch(e){note.textContent=l(saidGermanCopy["text-editor.original_not_found_check_the_project_file_and_folder"],"Original not found. Check the project file and folder.");}
        finally{connect.disabled=select.disabled=false;}
      };
      const connect=button(l(saidGermanCopy["text-editor.reconnect_recordings"],"Reconnect recordings"),()=>reconnect({path:input.value.trim().replace(/^"(.+)"$/,"$1")}),{className:"voice-connect"});
      const select=button(l(saidGermanCopy["text-editor.choose_project_folder"],"Choose project folder"),()=>reconnect({}));
      sourcePanel.append(el("small",{},l(saidGermanCopy["text-editor.after_restart_confirm_the_folder_containing_the_orig"],
        "After restart, confirm the folder containing the original project file.")),select,
        el("details",{className:"voice-direct"},el("summary",{},l(saidGermanCopy["text-editor.paste_a_folder_path"],"Paste a folder path")),
          field(l(saidGermanCopy["text-editor.project_folder"],"Project folder"),input),connect),note);
    }
    const lane=el("select",{"aria-label":l(saidGermanCopy["text-editor.subtitle_track"],"Subtitle track")},
      ...[info.source,info.target].map(code=>el("option",{value:code},code)));
    const unlinked=el("input",{type:"checkbox",className:"cue-unlinked"});
    sourcePanel.append(cueList(l(saidGermanCopy["text-editor.both_subtitle_tracks"],"Both subtitle tracks"),null,lane,unlinked));

  }
  function related(cue,current){
    if(!cue.uses)return null;
    const message=el("small",{role:"status"}), compare=el("div",{className:"stack"});
    let offset=0, seq=0;
    const previous=button(l(saidGermanCopy["text-editor.previous"],"Back"),()=>loadGroup(offset-10));
    const more=button(l(saidGermanCopy["text-editor.next"],"Next"),()=>loadGroup(offset+10));
    const pages=el("div",{className:"row",hidden:true},previous,more);
    const group=el("div",{className:"stack subtitle-users",hidden:true},message,compare,pages);
    const open=button(cue.uses>1?l(saidGermanCopy["text-editor.compare_occurrences"],"Compare occurrences"):l(saidGermanCopy["text-editor.show_occurrence"],"Show occurrence"),()=>{
      group.hidden=!group.hidden;
      open.setAttribute("aria-expanded",String(!group.hidden));
      if(!group.hidden && !compare.childElementCount)loadGroup(0);
    },{className:"cue-links","aria-expanded":"false"});
    async function loadGroup(start){
      const token=++seq;
      more.disabled=previous.disabled=true;
      message.textContent=l(saidGermanCopy["text-editor.loading_"],"Loading …");
      try{
        const answer=await call({action:"subtitles",language:cue.language,number:cue.number,offset:start});
        if(token!==seq || !group.isConnected)return;
        if(answer.total!==cue.uses)throw new Error();
        offset=start;
        const reason={
          speaker:l(saidGermanCopy["text-editor.different_or_unknown_speakers_"],"Different or unknown speakers."),
          overlap:l(saidGermanCopy["text-editor.dialogue_times_overlap_"],"Dialogue times overlap."),
          competing_dialogue:l(saidGermanCopy["text-editor.other_dialogue_overlaps_the_subtitle_"],"Other dialogue overlaps the subtitle."),
          link_mismatch:l(saidGermanCopy["text-editor.several_subtitles_are_linked_"],"Several subtitles are linked.")
        };
        message.textContent=[l(saidGermanCopy["text-editor.at_import"],"At import")+" · "+(1+offset)+" – "+(offset+answer.items.length)+" / "+answer.total,
          answer.items.some(v=>v.range)?l(saidGermanCopy["text-editor.highlighting_suggests_a_word_group_check_speakers_an"],
            "Highlighting suggests a word group. Check speakers and punctuation."):
          answer.total>1?(reason[answer.issue]||l(saidGermanCopy["text-editor.review_the_links_individually_"],"Review the links individually.")):""].filter(Boolean).join(" · ");
        compare.replaceChildren(...answer.items.map(v=>{
          const chars=v.range?Array.from(cue.text):null;
          return el("div",{className:"stack cue-use"},
            el("strong",{},[v.speaker,v.id].filter(Boolean).join(" · ")),
            el("small",{},at(v.start_ms)+" – "+at(v.end_ms)+" · "+
              (v.translation==="notes"?l(saidGermanCopy["text-editor.dialogue_note"],"Dialogue note"):l(saidGermanCopy["text-editor.target_subtitle"],"Target subtitle"))),
            el("div",{className:"cue-words",dir:"auto"},v.working_text||l(saidGermanCopy["text-editor._empty_"],"(empty)")),
            chars?el("div",{className:"cue-words",dir:"auto"},chars.slice(0,v.range[0]).join(""),
              el("mark",{},chars.slice(...v.range).join("")),chars.slice(v.range[1]).join("")):null,
            v.id===current?el("small",{},l(saidGermanCopy["text-editor.current_occurrence"],"Current occurrence")):
              button(l(saidGermanCopy["text-editor.go_to_dialogue"],"Go to dialogue"),()=>visitText(ws,v.id)));
        }));
        pages.hidden=answer.total<=10;
        previous.disabled=offset===0;
        more.disabled=offset+10>=answer.total;
      }catch{
        if(token!==seq)return;
        compare.replaceChildren();
        pages.hidden=true;
        message.textContent=l(saidGermanCopy["text-editor.occurrences_unavailable_"],"Occurrences unavailable.");
      }
    }
    return el("div",{className:"stack"},open,group);
  }
  function cueList(title,id,lane=null,unlinked=null){
    const lines=el("ul",{className:"stack"}),note=el("small",{role:"status"});
    let offset=0, seq=0;
    const back=button(l(saidGermanCopy["text-editor.previous"],"Back"),()=>fetchLines(offset-25));
    const forward=button(l(saidGermanCopy["text-editor.next"],"Next"),()=>fetchLines(offset+25));
    back.disabled=forward.disabled=true;
    const group=el("details",{className:lane?"voice-subtitles":"voice-evidence"},el("summary",{},title),
      lane&&el("div",{className:"row"},lane,el("label",{className:"row"},unlinked,
        l(saidGermanCopy["text-editor.not_linked_to_an_occurrence"],"Not linked to an occurrence"))),
      el("div",{className:"row"},back,forward,note),lines);
    const fetchLines=async start=>{
      const token=++seq;
      back.disabled=forward.disabled=true;
      lines.replaceChildren();
      note.textContent=l(saidGermanCopy["text-editor.loading_subtitles_"],"Loading subtitles…");
      try{
        const filter=lane?{language:lane.value,unlinked:unlinked.checked}:{id};
        const answer=await call({action:"subtitles",...filter,offset:start});
        if(token!==seq||!group.isConnected)return;
        offset=start;
        note.textContent=answer.total?(offset+1)+" – "+(offset+answer.items.length)+" / "+answer.total:
          l(saidGermanCopy["text-editor.no_matching_subtitles"],"No matching subtitles");
        lines.replaceChildren(...answer.items.map(cue=>el("li",{className:"stack"},
          el("small",{},cue.language+" #"+cue.number+" · "+at(cue.start_ms)+" – "+at(cue.end_ms)+
            (cue.uses>1?" · "+cue.uses+l(saidGermanCopy["text-editor._occurrences"]," occurrences"):"")),
          el("span",{},cue.text||l(saidGermanCopy["text-editor._empty_"],"(empty)")),related(cue,id))));
        back.disabled=offset===0;
        forward.disabled=offset+25>=answer.total;
      }catch{if(token===seq)note.textContent=l(saidGermanCopy["text-editor.track_unavailable"],"Track unavailable");}
    };
    if(lane)lane.onchange=unlinked.onchange=()=>fetchLines(0);
    group.ontoggle=()=>{if(group.open&&!lines.childElementCount)fetchLines(0);};
    return group;
  }
  function guidance(panel,review,rules){
    const cue=review?.delivery;
    if(cue){
      const heading=cue.mode==="emergency"?l(saidGermanCopy["text-editor.immediate_danger"],"Immediate danger"):
        cue.mode==="possible_alarm"?l(saidGermanCopy["text-editor.possible_warning"],"Possible warning"):l(saidGermanCopy["text-editor.direct_speech"],"Direct speech");
      panel.append(el("div",{className:"agent-warning translation-hint"},el("strong",{},heading),
        cue.mode!=="blunt"&&el("div",{},l(saidGermanCopy["text-editor.would_a_short_warning_like_runter_suit_the_scene_"],
          "Would a short warning like “Runter!” suit the scene?")),
        cue.blunt&&el("div",{},l(saidGermanCopy["text-editor.this_character_speaks_bluntly_check_their_usual_tone"],
          "This character speaks bluntly. Check their usual tone.")),
        cue.courtesy&&el("div",{},l(saidGermanCopy["text-editor.does_bitte_convey_real_fear_here_or_sound_too_polite"],
          "Does “bitte” convey real fear here or sound too polite?")),
        el("div",{},l(saidGermanCopy["text-editor.a_terse_tone_alone_does_not_change_the_form_of_addre"],
          "A terse tone alone does not change the form of address. Check the rules for this line."))));
    }
    if(review?.issues?.length){
      const checks={
        locale_unknown:l(saidGermanCopy["text-editor.set_the_target_language_"],"Set the target language."),
        locale_variant:l(saidGermanCopy["text-editor.check_the_regional_variant_of_the_translation_"],"Check the regional variant of the translation."),
        language_mismatch:l(saidGermanCopy["text-editor.check_the_target_language_against_the_bible_language"],"Check the target language against the Bible language."),
        bible_conflict:l(saidGermanCopy["text-editor.resolve_the_conflicting_instructions_in_the_bible_"],"Resolve the conflicting instructions in the Bible."),
        missing_translation:l(saidGermanCopy["text-editor.enter_a_translation_first_"],"Enter a translation first.")
      };
      for(const issue of new Set(review.issues)){
        panel.append(el("div",{className:"agent-warning"},Object.hasOwn(checks,issue)?checks[issue]:
          l(saidGermanCopy["text-editor.check_the_language_and_context_of_this_line_first_"],"Check the language and context of this line first.")));
      }
      return;
    }
    const kinds={
      approved_term_missing:l(saidGermanCopy["text-editor.check_where_the_glossary_term_is_missing_"],"Check where the glossary term is missing."),
      review_term_inflection:l(saidGermanCopy["text-editor.compare_the_inflected_form_with_the_glossary_"],"Compare the inflected form with the glossary."),
      review_term_overlap:l(saidGermanCopy["text-editor.check_the_term_within_the_longer_phrase_"],"Check the term within the longer phrase."),
      review_term_count:l(saidGermanCopy["text-editor.compare_how_often_the_term_occurs_"],"Compare how often the term occurs."),
      protected_name_missed:l(saidGermanCopy["text-editor.check_the_full_name_and_its_spelling_"],"Check the full name and its spelling."),
      review_name_case:l(saidGermanCopy["text-editor.check_the_capitalization_of_the_name_"],"Check the capitalization of the name."),
      review_name_count:l(saidGermanCopy["text-editor.compare_how_often_the_full_name_occurs_"],"Compare how often the full name occurs."),
      review_address_scope:l(saidGermanCopy["text-editor.check_who_is_speaking_to_whom_and_whether_the_full_f"],
        "Check who is speaking to whom and whether the full form of address fits."),
      review_term_conflict:l(saidGermanCopy["text-editor.check_which_meaning_fits_here_compare_the_bible_entr"],
        "Check which meaning fits here. Compare the Bible entries."),
      term_decision_missed:l(saidGermanCopy["text-editor.compare_the_term_with_the_rule_"],"Compare the term with the rule."),
      address_form_missing:l(saidGermanCopy["text-editor.check_whether_the_form_of_address_needs_to_be_added_"],"Check whether the form of address needs to be added."),
      review_register:l(saidGermanCopy["text-editor.check_how_formally_the_characters_speak_to_each_othe"],"Check how formally the characters speak to each other."),
      review_address_case:l(saidGermanCopy["text-editor.direct_address_or_third_person_check_capitalization_"],
        "Direct address or third person? Check capitalization."),
      review_address_in_context:l(saidGermanCopy["text-editor.check_whether_the_form_of_address_fits_the_listener_"],
        "Check whether the form of address fits the listener.")
    };
    function hint(entry){
      const refs=entry.related_ids||[];
      return el("div",{className:"agent-warning translation-hint"},
        el("strong",{},kinds[entry.issue]),
        entry.expected&&el("div",{},l(saidGermanCopy["text-editor.bible_entry_"],"Bible entry · "),entry.expected),
        entry.original_count>0&&el("div",{},l(saidGermanCopy["text-editor.source_"],"Source ")+entry.original_count+
          l(saidGermanCopy["text-editor._translation_"]," · Translation ")+entry.target_count),
        entry.variants?.length>0&&el("div",{},l(saidGermanCopy["text-editor.found_in_text_"],"Found in text · "),entry.variants.join(" · ")),
        el("small",{},l(saidGermanCopy["text-editor.reference_"],"Reference · "),entry.id),
        refs.length>0&&el("details",{},el("summary",{},l(saidGermanCopy["text-editor.related_references"],"Related references")+" ("+refs.length+")"),
          el("small",{},refs.join(" · "))));
    }
    const notes=(review?.notes||[]).filter(row=>Object.hasOwn(kinds,row.issue));
    const shown=new Set(notes.map(row=>row.expected));
    const other=[...new Set(rules)].filter(value=>!shown.has(value));
    function group(label,rows,render){
      if(!rows.length)return;
      const limit=4;
      panel.append(el("div",{},label+" ("+rows.length+")"));
      for(const row of rows.slice(0,limit))panel.append(render(row));
      if(rows.length>limit){
        const more=el("details",{},el("summary",{},l(saidGermanCopy["text-editor.show_more"],"Show more")+" ("+(rows.length-limit)+")"));
        more.ontoggle=()=>{
          if(!more.open || more.childElementCount>1)return;
          for(const row of rows.slice(limit))more.append(render(row));
        };
        panel.append(more);
      }
    }
    group(l(saidGermanCopy["text-editor.review_notes"],"Review notes"),notes,hint);
    group(l(saidGermanCopy["text-editor.rules_for_this_line"],"Rules for this line"),other,value=>el("div",{},value));
  }
  function captionDifference(change){
    if(!change?.comparison)return null;
    const review=change.comparison;
    const labels={
      no_evidence:l(saidGermanCopy["text-editor.not_enough_text"],"Not enough text"),
      line_break:l(saidGermanCopy["text-editor.check_line_breaks"],"Check line breaks"),
      punctuation:l(saidGermanCopy["text-editor.check_punctuation"],"Check punctuation"),
      number:l(saidGermanCopy["text-editor.check_numbers"],"Check numbers"),
      negation:l(saidGermanCopy["text-editor.check_negation"],"Check negation"),
      proper_name:l(saidGermanCopy["text-editor.check_names"],"Check names"),
      text:l(saidGermanCopy["text-editor.check_wording"],"Check wording")
    };
    const reasons={
      shared:l(saidGermanCopy["text-editor.shared_subtitle_review_the_other_occurrences_too_"],"Shared subtitle. Review the other occurrences too."),
      competing_dialogue:l(saidGermanCopy["text-editor.other_dialogue_overlaps_the_subtitle_"],"Other dialogue overlaps the subtitle."),
      edge_contact:l(saidGermanCopy["text-editor.only_a_brief_overlap_at_the_edge_check_the_original_"],"Only a brief overlap at the edge. Check the original line first."),
      changed_scope:l(saidGermanCopy["text-editor.time_window_and_linked_subtitles_differ_"],"Time window and linked subtitles differ."),
      rolling_text:l(saidGermanCopy["text-editor.review_repeated_lines_separately_"],"Review repeated lines separately."),
      crosses_dialogue:l(saidGermanCopy["text-editor.the_subtitle_extends_beyond_this_occurrence_"],"The subtitle extends beyond this occurrence."),
      empty:l(saidGermanCopy["text-editor.a_linked_text_is_empty_"],"A linked text is empty.")
    };
    const kinds=[...new Set(review.evidence.map(hit=>hit.kind))];
    const label=(kinds.length?kinds:[review.kind]).map(k=>labels[k]).filter(Boolean).join(" · ");
    function highlight(value,side){
      const parts=[],chars=Array.from(value);
      const spans=review.evidence.flatMap(hit=>hit[side]).sort((a,b)=>a[0]-b[0]);
      let cursor=0;
      for(const [from,to] of spans){
        if(to<=cursor || from<0 || to>chars.length)continue;
        if(from>cursor)parts.push(chars.slice(cursor,from).join(""));
        parts.push(el("mark",{},chars.slice(Math.max(from,cursor),to).join("")));
        cursor=to;
      }
      parts.push(chars.slice(cursor).join(""));
      return el("div",{className:"cue-words",dir:"auto"},parts);
    }
    return el("details",{className:"cue-compare"},el("summary",{},label),
      el("div",{className:"stack"},
        el("small",{},l(saidGermanCopy["text-editor.dialogue_note_at_import"],"Dialogue note at import")),highlight(change.note,"translation"),
        el("small",{},l(saidGermanCopy["text-editor.subtitles_at_import"],"Subtitles at import")+" · #"+change.numbers.join(", #")),
        highlight(change.caption,"subtitle"),
        el("small",{},change.issue?(reasons[change.issue]||
          l(saidGermanCopy["text-editor.uncertain_match_compare_the_wording_manually_"],"Uncertain match. Compare the wording manually.")):
          l(saidGermanCopy["text-editor.wording_and_timing_align_check_the_meaning_in_contex"],"Wording and timing align. Check the meaning in context."))));
  }
  function cutReview(id,guid,clock,speed,active){
    const status=el("small",{role:"status"}), findings=el("div",{className:"stack"});
    const signal={
      activity:l(saidGermanCopy["text-editor.signal_present"],"Signal present"),
      low_level:l(saidGermanCopy["text-editor.low_level_signal"],"Low-level signal"),
      impulse_like:l(saidGermanCopy["text-editor.possible_transient"],"Possible transient"),
      single_frame:l(saidGermanCopy["text-editor.one_sample"],"One sample"),
      constant_dc:l(saidGermanCopy["text-editor.constant_level"],"Constant level"),
      digital_silence:l(saidGermanCopy["text-editor.digital_silence_in_checked_part"],"Digital silence in checked part")
    };
    const check=button(l(saidGermanCopy["text-editor.check_cut_edges"],"Check cut edges"),async()=>{
      if(!active() || check.disabled)return;
      check.disabled=true;
      findings.replaceChildren();
      status.textContent=l(saidGermanCopy["text-editor.checking_excluded_audio_"],"Checking excluded audio…");
      try{
        const result=await call({action:"cut_activity",id,guid});
        if(!active() || !check.isConnected)return;
        if(!result.available){
          status.textContent=result.reason==="audio_extra"?
            l(saidGermanCopy["text-editor.this_recording_needs_the_local_audio_extra_"],"This recording needs the local audio extra."):
            l(saidGermanCopy["text-editor.could_not_measure_this_recording_"],"Could not measure this recording.");
          return;
        }
        if(result.edge_rate!==speed||result.sample_rate!==clock.hz||result.start_frame!==clock.clip.first||
          result.end_frame!==clock.clip.stop)throw new Error();
        const text=(frames)=>Number((1000*frames/clock.hz).toFixed(2)).toLocaleString(document.documentElement.lang)+" ms";
        for(const [side,title] of [["head",l(saidGermanCopy["text-editor.before_the_cut"],"Before the cut")],["tail",l(saidGermanCopy["text-editor.after_the_cut"],"After the cut")]]){
          const range=result[side];
          if(!range?.removed_frames)continue;
          const measurement=range.measurement;
          const line=el("div",{className:"stack cut-side"},
            el("strong",{},title+" · "+text(range.removed_frames)+l(saidGermanCopy["text-editor._in_recording"]," in recording")),
            el("small",{},signal[measurement?.signal]||l(saidGermanCopy["text-editor.not_measurable"],"Not measurable")));
          const origin=range.origin_probe;
          if(origin?.available){
            line.append(el("small",{className:"origin-probe"},
              l(saidGermanCopy["text-editor.file_start_checked_separately_"],"File start checked separately · ")+text(origin.end_frame)+
              " · "+(signal[origin.measurement.signal]||l(saidGermanCopy["text-editor.not_measurable"],"Not measurable"))));
            if(origin.unchecked_between_frames)line.append(el("small",{},
              l(saidGermanCopy["text-editor.unchecked_gap_between_file_start_and_edge_scan_"],"Unchecked gap between file start and edge scan ")+text(origin.unchecked_between_frames)));
          }else if(range.unobserved_frames)line.append(el("small",{},l(saidGermanCopy["text-editor.unchecked_"],"Unchecked ")+text(range.unobserved_frames)));
          if(origin && !origin.available)line.append(el("small",{},l(saidGermanCopy["text-editor.file_start_could_not_be_measured_"],"File start could not be measured.")));
          if(measurement){
            const levels=measurement.channels.map((channel,i)=>l(saidGermanCopy["text-editor.channel_"],"Channel ")+(i+1)+" · "+
              (channel.peak_dbfs===null?"−∞":channel.peak_dbfs.toFixed(1))+" dBFS");
            line.append(el("small",{},l(saidGermanCopy["text-editor.peak_"],"Peak ")+levels.join(" / ")));
          }
          const windows=[...(range.edge_windows||[])].sort((a,b)=>a.ms-b.ms);
          if(windows.length){
            const detail=el("details",{className:"cut-closeup"},
              el("summary",{},l(saidGermanCopy["text-editor.at_the_cut_edge"],"At the cut edge")));
            detail.append(el("small",{},l(saidGermanCopy["text-editor.timeline_duration_checked_at_"],"Timeline duration checked at ")+
              Number(speed.toFixed(5)).toLocaleString(document.documentElement.lang)+"×"));
            const table=el("div",{className:"stack"});
            for(const w of windows){
              const value=signal[w.measurement?.signal] || l(saidGermanCopy["text-editor.not_measurable"],"Not measurable");
              // Never label a 3 ms cut as 100 ms of known silence.
              const actual=1000*w.observed_frames/clock.hz/speed;
              const bounded=w.observed_frames<w.target_frames&&w.coverage!=="subframe" ? " ("+
                Number(actual.toFixed(2)).toLocaleString(document.documentElement.lang)+
                l(saidGermanCopy["text-editor._ms_available_"]," ms available)"):"";
              const notes=[];
              if(w.coverage==="partial")notes.push(l(saidGermanCopy["text-editor.partial"],"partial"));
              if(w.coverage==="subframe")notes.push(l(saidGermanCopy["text-editor.less_than_one_sample"],"less than one sample"));
              if(range.edge_hint?.impulse_ms?.includes(w.ms))notes.push(l(saidGermanCopy["text-editor.brief_impulse"],"brief impulse"));
              table.append(el("small",{className:"edge-window"},
                [l(saidGermanCopy["text-editor.up_to_"],"Up to ")+w.ms+" ms"+bounded,value,...notes].join(" · ")));
            }
            detail.append(table);
            line.append(detail);
          }
          findings.append(line);
        }
        status.textContent=l(saidGermanCopy["text-editor.checked_up_to_two_seconds_at_each_edge_this_measurem"],
          "Checked up to two seconds at each edge. This measurement cannot identify words. Compare the raw recording.");
      }catch{
        if(active())status.textContent=l(saidGermanCopy["text-editor.recheck_the_recording_and_cut_"],"Recheck the recording and cut.");
      }finally{check.disabled=false;}
    },{className:"check-edges"});
    return el("div",{className:"stack cut-review"},check,status,findings);
  }
  function recordings(item,chooseCaption){
    const detail=item.voice;
    if(!detail)return null;
    const block=el("section",{className:"stack recorded-line"},
      el("small",{},[detail.speaker,l(saidGermanCopy["text-editor.dialogue_"],"Dialogue ")+at(detail.start_ms)+" – "+at(detail.end_ms),
        detail.method==="time"?l(saidGermanCopy["text-editor.timing_suggestion_check_text"],"Timing suggestion · check text"):l(saidGermanCopy["text-editor.project_id"],"Project ID"),
        detail.muted&&l(saidGermanCopy["text-editor.muted_in_timeline"],"Muted in timeline")].filter(Boolean).join(" · ")));
    if(detail.time_context){
      const ctx=detail.time_context, edge=ctx.shortest_ms<40;
      block.append(el("small",{className:"time-context"+(edge?" agent-warning":"")},
        l(saidGermanCopy["text-editor.no_unique_match_overlap_"],"No unique match. Overlap ")+
        (ctx.shortest_ms===ctx.longest_ms?ctx.shortest_ms:ctx.shortest_ms+"–"+ctx.longest_ms)+
        l(saidGermanCopy["text-editor._ms_check_the_source_text_and_speaker_"]," ms. Check the source text and speaker.")));
    }
    const cutTime=detail.timeline;
    if(cutTime?.changed)block.append(el("small",{className:"cut-window"},
      l(saidGermanCopy["text-editor.edit_"],"Edit ")+at(cutTime.start_ms)+" – "+at(cutTime.end_ms)+
      l(" · Start "," · Start ")+(cutTime.left_ms>0?"+":"")+cutTime.left_ms+
      l(saidGermanCopy["text-editor._ms_end_"]," ms · End ")+(cutTime.right_ms>0?"+":"")+cutTime.right_ms+" ms"));
    if(detail.cues){
      const c=detail.cues;
      const title=l(saidGermanCopy["text-editor.subtitles_for_this_occurrence"],"Subtitles for this occurrence")+" · "+
        page.voice_import.source+" "+c.source+" / "+page.voice_import.target+" "+c.target;
      if(c.different)block.append(el("small",{className:"cue-conflict"},
        l(saidGermanCopy["text-editor.the_imported_note_differs_from_the_subtitles_check_b"],
          "The imported note differs from the subtitles. Check both versions.")));
      if(c.shared)block.append(el("small",{className:"cue-shared"},
        l(saidGermanCopy["text-editor.at_least_one_subtitle_is_linked_to_several_occurrenc"],"At least one subtitle is linked to several occurrences.")));
      if(detail.change){
        const full=captionDifference(detail.change);
        if(full){
          if(detail.change.suggested && !item.text)full.append(chooseCaption);
          block.append(full);
        }else block.append(el("small",{},l(saidGermanCopy["text-editor.long_text_read_the_subtitles_individually_"],"Long text. Read the subtitles individually.")));
      }
      if(c.source+c.target)block.append(cueList(title,item.id));
    }
    if(!detail.variants.length){
      block.append(el("small",{},l(saidGermanCopy["text-editor.no_recording_linked"],"No recording linked")));
      return block;
    }
    const select=el("select",{className:"voice-variant","aria-label":l(saidGermanCopy["text-editor.choose_recording"],"Choose recording")},
      ...detail.variants.map(v=>el("option",{value:v.guid},"Take "+v.number+(v.selected?l(saidGermanCopy["text-editor._selected_in_edit"]," · selected in edit"):""))));
    const initial=detail.variants.find(t=>t.selected);
    if(initial)select.value=initial.guid;
    else{
      select.prepend(el("option",{value:""},l(saidGermanCopy["text-editor.choose_a_take"],"Choose a take")));
      select.value="";
    }
    const hint=el("small"),note=el("small",{role:"status",className:"recording-status"});
    const loadVoice=button(l(saidGermanCopy["text-editor.load_original_take"],"Load original take"),async()=>{
      if(loadVoice.disabled || !select.value)return;
      stop();
      const seq=generation;
      let cut,mode,transfer;
      clearRequest=()=>{cut?.remove();mode?.remove();transfer?.remove();note.textContent="";loadVoice.disabled=!select.value;};
      loadVoice.disabled=true;
      note.textContent=l(saidGermanCopy["text-editor.checking_take_"],"Checking take…");
      try{
        const {audio:original,clock}=await call({action:"audio",id:item.id,guid:select.value});
        if(seq!==generation || !block.isConnected || !panel.open)return;
        let blob;
        try{blob=await recordingPreview(original);}
        catch(error){
          if(seq===generation)note.textContent=error.message==="duration"?
            l(saidGermanCopy["text-editor.flac_preview_requires_mono_or_stereo_8_to_192_khz_up"],
              "FLAC preview requires mono or stereo, 8 to 192 kHz, up to 60 seconds."):
            l(saidGermanCopy["text-editor.this_flac_recording_could_not_be_fully_decoded_"],"This FLAC recording could not be fully decoded.");
          return;
        }
        if(seq!==generation || !block.isConnected || !panel.open)return;
        const audio=el("audio",{controls:true,preload:"metadata",className:"imported-voice"});
        audio.style.width="100%";
        audio.style.minWidth="0";
        audio.onerror=()=>{if(activePlayer===audio)note.textContent=l(saidGermanCopy["text-editor.this_browser_cannot_decode_this_recording_"],"This browser cannot decode this recording.");};
        activePlayer=audio;
        audio.src=URL.createObjectURL(blob);
        const title=l(saidGermanCopy["text-editor.raw_recording"],"Raw recording");
        audio.setAttribute("aria-label", title);
        block.append(audio,sceneSearch(blob));
        const ai=el("input",{type:"checkbox",name:"imported-final-ai"});
        if(desk && blob.size<=24*1024**2)block.append(el("label",{className:"inline"},ai,
          l(saidGermanCopy["text-editor.this_take_is_a_final_ai_voice"],"This take is a final AI voice")));
        let portFile=blob;
        const range=clock?.clip;
        const variant=detail.variants.find(take=>take.guid===select.value);
        const description=[detail.speaker,at(detail.start_ms),"Take "+variant.number].filter(Boolean).join(" · ");
        if(range && range.stop>range.first && clock.frames<=60*clock.hz &&
           (range.first>0 || range.stop<clock.frames)){
          const label=el("small",{className:"excerpt-mode",role:"status"},title);
          let excerpt=false;
          let segment=null;
          const show=l(saidGermanCopy["text-editor.load_used_section"],"Load used section");
          const toggle=button(show,async()=>{
            if(toggle.disabled || seq!==generation || audio!==activePlayer)return;
            toggle.disabled=true;
            audio.pause();
            try{
              const next=excerpt?blob:await recordingExcerpt(blob,clock);
              if(seq!==generation || !mode.isConnected || activePlayer!==audio || !panel.open)return;
              audio.pause();
              URL.revokeObjectURL(audio.src);
              audio.src=URL.createObjectURL(next);
              excerpt=!excerpt;
              portFile=next;
              if(transfer)transfer.textContent=excerpt?l(saidGermanCopy["text-editor.use_section_for_mod"],"Use section for mod"):l(saidGermanCopy["text-editor.use_raw_take_for_mod"],"Use raw take for mod");
              segment?.remove();
              segment=null;
              if(excerpt && desk && next.size<=24*1024**2){
                segment=button(l(saidGermanCopy["text-editor.open_used_section_in_take_editor"],"Open used section in take editor"),()=>{
                  if(seq!==generation || toggle.disabled || !excerpt || activePlayer!==audio)return;
                  audio.pause();
                  const identity=excerptIdentity(item.id,detail,variant,clock);
                  const bounds=range.first+"–"+(range.stop-1);
                  desk.attach(segment,next,identity,description+l(saidGermanCopy["text-editor._used_section_samples_"]," · Used section · samples ")+bounds,blob,ai.checked);
                },{className:"excerpt-edit"});
                mode.append(segment);
              }
              label.textContent=excerpt?l(saidGermanCopy["text-editor.used_section_original_speed_no_effects"],
                "Used section · original speed · no effects"):title;
              audio.setAttribute("aria-label",label.textContent);
              toggle.textContent=excerpt?l(saidGermanCopy["text-editor.load_entire_recording"],"Load entire recording"):show;
            }catch{
              label.textContent=l(saidGermanCopy["text-editor.section_unavailable_raw_recording_remains_loaded_"],
                "Section unavailable. Raw recording remains loaded.");
            }finally{toggle.disabled=false;}
          },{className:"excerpt-switch"});
          mode=el("div",{className:"row"},toggle,label,
            cutReview(item.id,variant.guid,clock,variant.rate,()=>seq===generation && activePlayer===audio && panel.open));
          block.append(mode);
        }
        if(desk && blob.size<=24*1024**2){
          cut=button(l(saidGermanCopy["text-editor.open_raw_recording_in_take_editor"],"Open raw recording in take editor"),()=>{
            if(seq!==generation || activePlayer!==audio)return;
            audio.pause();
            desk.attach(cut,blob,JSON.stringify([item.id,variant.guid]),description,blob,ai.checked);
          },{className:"recording-edit"});
          block.append(cut);
        }
        if(portTake && blob.size<=24*1024**2){
          transfer=button(l(saidGermanCopy["text-editor.use_raw_take_for_mod"],"Use raw take for mod"),()=>{
            if(seq!==generation || activePlayer!==audio || !panel.open || mode?.querySelector(".excerpt-switch:disabled"))return;
            audio.pause();
            portTake(portFile,description,portFile!==blob,{original:blob,declared:ai.checked||voicePreference("import."+ws.id)});
          },{className:"recording-port"});
          block.append(transfer);
        }
        note.textContent=l(saidGermanCopy["text-editor.raw_recording_no_timeline_edits_or_effects"],"Raw recording · no timeline edits or effects");
        if(clock?.hz && clock.source){
          const timing=clock.source;
          note.append(el("small",{className:"source-clock"}," · "+clock.hz+" Hz · "+
            Math.round(timing.inside_ms)+l(saidGermanCopy["text-editor._ms_of_recording_in_edit_window"]," ms of recording in edit window")));
          if(range?.first>=range?.stop)note.append(el("small",{className:"source-empty"},
            l(saidGermanCopy["text-editor.this_section_contains_no_samples_from_this_recording"],"This section contains no samples from this recording.")));
          const gap=Math.max(0,cutTime.length_ms-timing.inside_ms);
          if(gap>1)note.append(el("small",{className:"source-gap"},
            l(saidGermanCopy["text-editor.label"]+Math.round(gap)+saidGermanCopy["text-editor.label_2"],
              " · "+Math.round(gap)+" ms of this edit are not covered by this recording.")));
          if(timing.head_ms>1 || timing.tail_ms>1)note.append(el("div",{},l(
            saidGermanCopy["text-editor.label_3"]+Math.round(timing.head_ms)+saidGermanCopy["text-editor.label_4"]+Math.round(timing.tail_ms)+saidGermanCopy["text-editor.label_5"],
             "At the edit speed, "+Math.round(timing.head_ms)+" ms before the cut and "+Math.round(timing.tail_ms)+" ms after it. This can include silence.")));
        }else note.append(el("small",{className:"source-unknown"},
          l(saidGermanCopy["text-editor.edit_bounds_are_unknown_only_the_original_take_is_av"],
            "Edit bounds are unknown. Only the original take is available.")));
        audio.focus();
      }catch{
        if(seq===generation)note.textContent=l(saidGermanCopy["text-editor.recording_changed_or_unavailable_no_substitute_selec"],
          "Recording changed or unavailable. No substitute selected.");
      }finally{
        if(seq===generation)loadVoice.disabled=!select.value;
      }
    },{className:"voice-load"});
    const update=()=>{
      const v=detail.variants.find(x=>x.guid===select.value);
      hint.textContent=v?l(saidGermanCopy["text-editor.offset_into_recording_"],"Offset into recording ")+Number(v.offset.toFixed(3))+" s · "+Number(v.rate.toFixed(4))+"×":"";
      loadVoice.disabled=!page.voice_import.connected||!v;
    };
    select.onchange=()=>{stop();note.textContent="";update();};
    update();
    block.append(select,hint,loadVoice,note);
    return block;
  }
  let drafting=false;
  const exceptions=el("div",{className:"row"});
  const retrySkipped=button(l("Übersprungene Zeilen erneut prüfen","Retry skipped lines"),()=>{
      runBatch(true);
    },{hidden:true});
  const issues=[];
  const issueLimit=6;
  let issueOffset=0;
  const issueRange=el("small",{role:"status"});
  const earlier=button(l("Zurück","Previous"),()=>showIssues(issueOffset-issueLimit));
  const later=button(l("Weiter","Next"),()=>showIssues(issueOffset+issueLimit));
  const issueNav=el("nav",{className:"row",hidden:true,
    "aria-label":l("Untertitelhinweise","Subtitle issues")},earlier,issueRange,later);
  const issueLabel=reason=>reason==="too_long"?l("Zu lang","Too long"):l("Manuell prüfen","Review manually");
  function showIssues(offset){
    issueOffset=Math.max(0,Math.min(offset,Math.floor((issues.length-1)/issueLimit)*issueLimit));
    const visible=issues.slice(issueOffset,issueOffset+issueLimit);
    exceptions.replaceChildren(...visible.map(([id,reason])=>
      button(issueLabel(reason)+" · "+id,()=>visitText(ws,id))));
    issueNav.hidden=issues.length<=issueLimit;
    earlier.disabled=issueOffset===0;
    later.disabled=issueOffset+visible.length>=issues.length;
    issueRange.textContent=issues.length?
      (issueOffset+1)+"–"+(issueOffset+visible.length)+l(" von "," of ")+issues.length:"";
  }
  const batchStatus=el("small",{role:"status"});
  const batchStop=button(l("Nach diesem Abschnitt pausieren","Pause after this batch"),()=>{
    drafting=false;batchStop.disabled=true;
  },{hidden:true});
  const batchStart=button(l("Fehlende Untertitel übersetzen","Translate missing subtitles"),()=>runBatch(false));
  async function runBatch(retry){
    if(!page||busy||drafting||!(page.subtitle_language||page.game_text_language))return;
    const revision=page.revision;
    drafting=true;batchStop.disabled=false;batchStop.hidden=false;batchStart.disabled=true;
    retrySkipped.hidden=true;
    issues.length=0;
    showIssues(0);
    let retryable=false;
    let done=0, count=0, skipped=0;
    try{
      while(drafting&&panel.isConnected&&panel.open){
        const part=await request(path,{action:"page",offset:done,query:""});
        if(part.revision!==revision||part.offset!==done)throw Error("stale");
        if(!drafting||!panel.isConnected||!panel.open)break;
        const ids=[], reasons=new Map();
        for(const row of part.items){
          if(row.text||row.reference||row.suggestion||row.preserve_target||
            state.edits.has(row.id)||state.undo.has(row.id))continue;
          if(row.draft_issue && !(retry && row.local_draft)){
            if(row.local_draft)retryable=true;
            reasons.set(row.id,row.draft_issue);
          }else if(row.local_draft && (!retry||row.draft_issue))ids.push(row.id);
        }
        skipped+=part.items.length-ids.length;
        if(ids.length){
          const result=await request(path,{action:"subtitle_drafts",ids,revision,noncommercial:true});
          const omitted=result.skipped||[];
          const returned=[...result.items,...omitted].map(item=>item.id);
          if(result.revision!==revision||returned.length!==ids.length||
            new Set(returned).size!==ids.length||returned.some(id=>!ids.includes(id)))throw Error("stale");
          skipped+=omitted.length;
          for(const {id,reason} of omitted){
            retryable=true;
            reasons.set(id,reason);
          }
          count+=result.items.length;
        }
        for(const {id} of part.items){
          if(reasons.has(id)&&!state.edits.has(id)&&!state.undo.has(id))issues.push([id,reasons.get(id)]);
        }
        done+=part.items.length;
        batchStatus.textContent=done+" / "+part.total+" · "+count+l(" neue Vorschläge"," new suggestions");
        if(done>=part.total||!part.items.length)break;
      }
      batchStatus.textContent=(drafting?l("Fertig","Done"):l("Pausiert","Paused"))+" · "+count+l(" neu · "," new · ")+skipped+l(" übersprungen"," skipped");
    }catch(e){
      if(!translationRepair(batchStatus,e,setupSession,l))batchStatus.textContent=l("Angehalten. Gespeicherte Vorschläge bleiben erhalten. ","Stopped. Saved suggestions are kept. ")+message(e);
    }finally{
      drafting=false;batchStop.hidden=true;
      try{
        if(panel.isConnected&&panel.open&&!busy)await load(state.offset);
      }finally{
        showIssues(0);
        retrySkipped.hidden=!retryable;
        batchStart.disabled=false;
      }
    }
  }
  const batch=el("details",{className:"subtitle-drafts",hidden:true},
    el("summary",{},l("Ganze Spur übersetzen","Translate entire track")),
    el("small",{},l("NLLB-200 · Nur nichtkommerziell. Erstellt lokal deutsche Vorschläge für alle Seiten, auch außerhalb des Suchfilters. Bestehende Texte bleiben erhalten. Vor dem Speichern jede Zeile prüfen.",
      "NLLB-200 · Noncommercial only. Drafts German suggestions locally across all pages, including filtered rows. Existing text is preserved. Review each line before saving.")),
    batchStart,batchStop,batchStatus,exceptions,issueNav,
    retrySkipped);
  const setup=el("div",{className:"translation-setup",hidden:true},
    el("small",{},l("Du kannst direkt selbst übersetzen. Für neue deutsche Vorschläge ist die lokale Übersetzung noch nicht bereit.",
      "You can translate manually. Local translation is not ready for new German suggestions.")),
    el("div",{className:"row"},translationSetup(setupSession,l),
      button(l("Erneut prüfen","Check again"),()=>load(state.offset))));
  const panel=el("details",{className:"stack text-editor"},
    el("summary",{},icon("text"),el("span",{},title),el("small",{},ws.source_locale+" → "+ws.target_locale),badge),
    sourcePanel,desk?.panel,banner,setup,batch,tools,recovery,local,status,list);
  panel.addEventListener("toggle",()=>{if(!panel.open){drafting=false;stop();}});
  const observer=new MutationObserver(()=>{
    if(!panel.isConnected){stop();observer.disconnect();}
  });
  observer.observe(document.body,{subtree:true,childList:true});
  const footer=pageTail(status,prev,next);
  panel.append(footer);
  let page,busy=false;
  query.oninput=()=>{
    findDrafts();
    if(query.value===state.query)return;
    stop();
    footer.hidden=true;
    page=null;
    list.replaceChildren();
    prev.disabled=next.disabled=true;
    status.textContent=l(saidGermanCopy["text-editor.press_enter_or_search_to_update_"],"Press Enter or Search to update.");
  };
  function explain(issue) {
    const text=String(issue);
    if(text==="xliff_unchanged")return l(saidGermanCopy["text-editor.this_xliff_status_only_allows_the_previous_translati"],
      "This XLIFF status only allows the previous translation unchanged.");
    if(text==="xliff_placeholders")return l(saidGermanCopy["text-editor.keep_all_original_placeholders_in_order_and_supply_t"],
      "Keep all original placeholders in order and supply translated wording.");
    const detail=text.slice(text.indexOf(":")+1).trim();
    if(text.startsWith("Missing: "))return l(saidGermanCopy["text-editor.missing_"],"Missing: ")+detail;
    if(text.startsWith("Extra: "))return l(saidGermanCopy["text-editor.unexpected_"],"Unexpected: ")+detail;
    if(text.startsWith("layout: "))return l(saidGermanCopy["text-editor.line_breaks_or_spacing_differ_check_how_the_text_fit"],
      "Line breaks or spacing differ. Check how the text fits.");
    if(text.startsWith("style: "))return l(saidGermanCopy["text-editor.formatting_differs_from_the_source_"],"Formatting differs from the source.");
    if(text.startsWith("modifier: "))return l(saidGermanCopy["text-editor.check_the_placeholder_modifiers_"],"Check the placeholder modifiers.");
    if(text==="Numbers differ. Check the values and formatting.")return l(saidGermanCopy["text-editor.label_6"],text);
    if(text.startsWith("Syllable ratio "))return l(saidGermanCopy["text-editor.syllable_count_differs_considerably_check_the_speaki"],
      "Syllable count differs considerably. Check the speaking time.");
    if(text.startsWith("printf: "))return l(saidGermanCopy["text-editor.check_the_order_and_types_of_placeholders_"],"Check the order and types of % placeholders.");
    if(text==="Unbalanced target style")return l(saidGermanCopy["text-editor.check_opening_and_closing_style_tags_"],"Check opening and closing style tags.");
    if(text==="Argument order changed; review meaning")return l(saidGermanCopy["text-editor.label_7"],text);
    if(text==="blocked")return l(saidGermanCopy["text-editor.resolve_open_questions_about_this_line_first_"],"Resolve open questions about this line first.");
    return text;
  }
  function message(e){
    return e.message==="locked"?l(saidGermanCopy["text-editor.the_project_is_busy_please_try_again_shortly_"],"The project is busy. Please try again shortly."):
      e.message==="stale"?l(saidGermanCopy["text-editor.the_project_changed_search_again_and_compare_the_ent"],"The project changed. Search again and compare the entry."):
      e.message==="validation"?l(saidGermanCopy["text-editor.check_placeholders_numbers_and_pending_questions_"],"Check placeholders, numbers and pending questions. ")+(e.body?.errors||[]).map(explain).join(" "):
      l(saidGermanCopy["text-editor.project_unavailable_try_searching_again_"],"Project unavailable. Try searching again.");
  }
  async function load(offset,focus=null){
    if(busy)return;
    busy=true;
    tools.inert=list.inert=footer.inert=true;
    const selected=focus!==null?"":recordingField.hidden?state.voiceFilter:filter.value;
    const voiceFilter=Object.hasOwn(categories,selected)?selected:"";
    const filterChanged=voiceFilter!==state.voiceFilter;
    state.voiceFilter=voiceFilter;
    findDrafts();
    stop();
    status.textContent=l(saidGermanCopy["text-editor.loading_"],"Loading …");
    try{
      const changed=state.query!==query.value;
      state.query=query.value;
      state.offset=changed || filterChanged?0:Math.max(0,offset);
      page=await request(path,{action:"page",query:state.query,offset:state.offset,focus,
        ...(voiceFilter?{voice_filter:voiceFilter}:{})});
      if(!panel.isConnected)return;
      state.offset=page.offset;
      setup.hidden=!page.translation_setup;
      batch.hidden=!(page.subtitle_language||page.game_text_language);
      if(page.game_text_language){
        batch.querySelector("summary").textContent=l("Spieltexte übersetzen","Translate game text");
        batchStart.textContent=l("Fehlende Spieltexte übersetzen","Translate missing game text");
      }
      showSource(page.voice_import);
      showFilters(page.voice_import);
      if(page.notes_unavailable){
        sourcePanel.hidden=false;
        sourcePanel.append(el("small",{className:"xliff-unavailable"},l(
          saidGermanCopy["text-editor.xliff_notes_are_incomplete_check_the_original_file_"],"XLIFF notes are incomplete. Check the original file.")));
      }
      if(state.edits.size)update();
      else remember(state);
      list.replaceChildren(...page.items.map(row));
      prev.disabled=!state.offset;
      next.disabled=state.offset+20>=page.total;
      footer.update(1+Math.floor(state.offset/20),Math.ceil(page.total/20));
      status.textContent=page.items.length?(state.offset+1)+" – "+(state.offset+page.items.length)+" / "+page.total:local.hidden?l(saidGermanCopy["text-editor.no_matches"],"No matches"):l(saidGermanCopy["text-editor.only_unsaved_drafts_match_"],"Only unsaved drafts match.");
    }catch(e){
      page=null;
      list.replaceChildren();
      prev.disabled=next.disabled=true;
      footer.hidden=true;
      status.textContent=message(e);
      if(voiceFilter || state.query)clear.hidden=false;
      if(e.message==="locked")status.append(" ",button(l(saidGermanCopy["text-editor.retry"],"Retry"),()=>load(offset,focus)));
    }
    finally{busy=false;tools.inert=list.inert=footer.inert=false;if(focusTarget)queueMicrotask(panel.jump);}
    if(panel.isConnected && focus!==null && page){
      const index=page.items.findIndex(item=>item.id===focus);
      const area=list.children[index]?.querySelector(".draft-conflict:not([hidden])") ||
        list.children[index]?.querySelector("textarea");
      area?.focus({preventScroll:true});area?.scrollIntoView({block:"center"});
    }
  }
  function inlineCodes(item,input){
    if(item.preserve_target || !item.xliff_codes?.length)return null;
    const toolbar=el("div",{className:"stack inline-markers"},
      el("small",{},l(saidGermanCopy["text-editor.insert_the_placeholders_at_the_cursor_in_their_origi"],
        "Insert the placeholders at the cursor in their original order.")),
      el("div",{className:"row"},item.xliff_codes.map(({id,marker})=>button(id,()=>{
        if(busy || input.value.includes(marker) || input.value.length+marker.length>input.maxLength){
          input.focus();
          return;
        }
        input.setRangeText(marker,input.selectionStart,input.selectionStart,"end");
        input.oninput();
        input.focus();
      },{title:marker,"aria-label":l(saidGermanCopy["text-editor.insert_placeholder_"],"Insert placeholder ")+id}))));
    toolbar.sync=()=>toolbar.querySelectorAll("button").forEach((b,i)=>{
      const {marker}=item.xliff_codes[i];
      b.disabled=input.value.includes(marker)||input.value.length+marker.length>input.maxLength;
    });
    return toolbar;
  }
  function unitNotes(item){
    const group=page.unit_notes?.[item.unit_notes];
    if(!group)return null;
    return el("details",{className:"xliff-notes"},
      el("summary",{},l(saidGermanCopy["text-editor.xliff_notes"],"XLIFF notes")+" · "+group.notes.length),
      el("div",{className:"stack"},
        el("small",{},l(saidGermanCopy["text-editor.unit_"],"Unit ")+group.unit+" · "+l(saidGermanCopy["text-editor.segments_"],"Segments ")+group.count),
        el("small",{},l(saidGermanCopy["text-editor.notes_from_the_original_file_review_them_for_the_who"],
          "Notes from the original file. Review them for the whole unit.")),
        ...group.notes.map(entry=>el("div",{className:"stack"},
          el("small",{},entry.language||l(saidGermanCopy["text-editor.language_unspecified"],"Language unspecified")),
          el("div",{className:"cue-words",dir:"auto"},entry.text)))));
  }
  function sceneSearch(take){
    return scenePanel(take,l,data=>request("/api/scene-rights",{workspace:ws.id,...data}),
      (data,signal)=>request("/api/scene-provider",{workspace:ws.id,...data},null,null,signal),ws.start?.work,request,ws.start?.medium==="game"?data=>openMix(ws,l,data,request):null);
  }
  function personal(item){
    const prefs=item.address;
    if(!prefs)return null;
    const rows={line:prefs.lines[item.id],project:prefs.project,family:prefs.family};
    const labels={line:l(saidGermanCopy["text-editor.this_line"],"This line"),project:l(saidGermanCopy["text-editor.project_language"],"Project language"),family:prefs.franchise};
    const options={inherit:l(saidGermanCopy["text-editor.inherit"],"Inherit"),formal:l(saidGermanCopy["text-editor.formal"],"Formal"),informal:l(saidGermanCopy["text-editor.familiar"],"Familiar")};
    const scope=el("select",{name:"address-scope"},Object.keys(rows).filter(k=>labels[k]).map(k=>el("option",{value:k},labels[k])));
    const form=el("select",{name:"address-form"},Object.entries(options).map(([k,v])=>el("option",{value:k},v)));
    const note=el("input",{type:"text",maxLength:500,name:"address-note"});
    const stateNote=el("small",{role:"status"});
    function draw(){
      const rule=rows[scope.value];
      form.value=rule?.form||"inherit";note.value=rule?.note||"";
    }
    scope.onchange=draw;draw();
    const active=Object.keys(rows).find(k=>rows[k]&&rows[k].form!=="inherit");
    const save=button(l(saidGermanCopy["text-editor.save_address_rule"],"Save address rule"),async()=>{
      if(form.value==="inherit"&&note.value.trim()){
        stateNote.textContent=l(saidGermanCopy["text-editor.choose_a_form_or_clear_the_note_to_inherit_"],"Choose a form, or clear the note to inherit.");return;
      }
      save.disabled=true;
      try{
        await request(path,{action:"address",id:item.id,revision:prefs.revision,scope:scope.value,form:form.value,note:note.value});
        await load(state.offset,item.id);
      }catch{stateNote.textContent=l(saidGermanCopy["text-editor.not_saved_refresh_the_project_"],"Not saved. Refresh the project.");}
      finally{save.disabled=false;}
    });
    return el("details",{className:"personal-address"},el("summary",{},l(saidGermanCopy["text-editor.address"],"Address")+" · "+(active?options[rows[active].form]+" · "+labels[active]:l(saidGermanCopy["text-editor.contextual"],"Contextual"))),
      el("small",{},l(saidGermanCopy["text-editor.line_before_project_language_before_franchise_before"],"Line before project language before franchise before Bible. Notes explain the choice.")),
      el("label",{},l(saidGermanCopy["text-editor.scope"],"Scope"),scope),el("label",{},l(saidGermanCopy["text-editor.form"],"Form"),form),el("label",{},l(saidGermanCopy["text-editor.note"],"Note"),note),save,stateNote);
  }
  function row(item){
    const draft=state.edits.get(item.id);
    const changedSource=draft && draft.source!==item.source;
    const input=el("textarea",{value:changedSource?item.text:draft?.text??item.text,rows:2,maxLength:16000});
    input.readOnly=!!item.preserve_target || !!changedSource;
    const previousSource=changedSource?el("div",{className:"stack draft-source-conflict"},
      el("strong",{},l("Vorherige Quelle","Previous source")),el("span",{},draft.source),
      el("strong",{},l("Bisheriger Entwurf","Previous draft")),el("span",{},draft.text),
      button(l("Alten Entwurf verwerfen","Discard previous draft"),async()=>{
        if(busy || state.edits.get(item.id)!==draft || !confirm(l("Alten Entwurf endgültig verwerfen? Sichere ihn bei Bedarf zuerst.",
          "Permanently discard the previous draft? Back it up first if needed.")))return;
        state.edits.delete(item.id);
        update();
        await load(state.offset,item.id);
      })):null;
    const markers=inlineCodes(item,input);
    const note=el("small",{role:"status"});
    const save=button(l(saidGermanCopy["text-editor.check"],"Check"),submit,{className:"primary"});
    const reset=button(l(saidGermanCopy["text-editor.reset_draft"],"Reset draft"),()=>{
      const current=state.edits.get(item.id);
      if(!current || current.source!==item.source)return;
      state.undo.set(item.id,current);
      state.edits.delete(item.id);
      input.value=item.text;
      update();resetPreview();input.focus();
    });
    function restore(){
      const previous=state.undo.get(item.id);
      if(!previous || previous.source!==item.source || state.edits.has(item.id))return;
      state.edits.set(item.id,previous);
      state.undo.delete(item.id);
      input.value=previous.text;
      update();resetPreview();input.focus();
    }
    const undo=button([icon("undo"),l(saidGermanCopy["text-editor.restore_draft"],"Restore draft")],restore,{className:"undo-draft"});
    input.addEventListener("keydown",event=>{
      if(!undo.hidden && (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey &&
        !event.isComposing && event.key.toLowerCase()==="z"){
        event.preventDefault();
        restore();
      }
    });
    function previewDraft(value){
      const preview=el("p",{dir:"auto"},value);
      const turns=text=>(text.match(/(?:^|[\n\r]|[.!?。！？]\s+)[-–—]\s+(?=\S)/gu)||[]).length;
      const count=turns(value);
      if(count>=2 && count>turns(item.source)){
        preview.prepend(el("strong",{className:"draft-warning"},
          l("Mögliche zusätzliche Antwort. Vergleiche den Vorschlag mit dem Original.",
            "Possible extra reply. Compare the suggestion with the original.")),el("br"));
      }
      return preview;
    }
    function insert(value){
      if(busy || item.text || input.value.trim() || !value || changedSource ||
        !input.isConnected || state.edits.has(item.id))return false;
      if(state.undo.has(item.id) && !confirm(l(
        "Du kannst deinen letzten Entwurf noch zurückholen. Entwurf verwerfen und den Vorschlag einsetzen?",
        "You can still restore your last draft. Discard it and insert the suggestion?")))return false;
      input.value=value;
      input.oninput();
      input.focus();
      return true;
    }
    const localResult=el("div",{role:"status"});
    const translate=button(l(saidGermanCopy["text-editor.translate_locally"],"Translate locally"),async()=>{
      if(busy || translate.disabled)return;
      const revision=page.revision;
      translate.disabled=true;
      localResult.textContent=l(saidGermanCopy["text-editor.translating_"],"Translating …");
      try{
        const result=await request(path,{action:"local_draft",id:item.id,revision,noncommercial:true});
        if(!input.isConnected)return;
        if(page.revision!==revision || result.revision!==revision || result.id!==item.id ||
           result.language!==item.local_draft || !result.draft) throw Error("stale");
        const use=button(l(saidGermanCopy["text-editor.use_as_draft"],"Use as draft"),()=>{
          if(page.revision!==revision || input.value.trim() || busy || changedSource){
            localResult.textContent=l(saidGermanCopy["text-editor.draft_changed_review_again_"],"Draft changed. Review again.");
            return;
          }
          if(insert(result.draft))localResult.replaceChildren();
        });
        localResult.replaceChildren(previewDraft(result.draft));
        if(!input.value.trim() && !item.text && !changedSource)localResult.append(use);
      }catch(e){
        if(translationRepair(localResult,e,setupSession,l))return;
        localResult.textContent=e.message==="busy"?l(saidGermanCopy["text-editor.model_busy_try_again_later_"],"Model busy. Try again later."):
          e.message==="translation_unavailable"?l(saidGermanCopy["text-editor.check_nllb_setup_or_use_a_shorter_sentence_"],"Check NLLB setup or use a shorter sentence."):message(e);
      }finally{translate.disabled=false;}
    });
    const copy=button(l(saidGermanCopy["text-editor.use_as_draft"],"Use as draft"),()=>insert(item.reference),{className:"external-copy"});
    const caption=item.voice?.change?.suggested?button(l(saidGermanCopy["text-editor.use_subtitle_as_draft"],"Use subtitle as draft"),
      ()=>insert(item.voice.change.caption),{className:"cue-copy"}):null;
    const sample=setupSession && !item.preserve_target && !item.xliff_codes && !item.has_tokens ?
      speechPanel(l,async data=>{
        const revision=page.revision;
        if(!item.text || data.text!==item.text || state.edits.has(item.id))throw Error("stale");
        if(data.text.length>400)throw Error("invalid_preview");
        if(data.reference?.scene && item.interval){
          const duration=Math.round(item.interval.end_ms-item.interval.start_ms);
          if(duration>=50 && duration<=30000)data.reference.window_ms=duration;
        }
        const result=await request(path,{...data,action:"speech_preview",revision,id:item.id});
        if(page?.revision!==revision)throw Error("stale");
        if(desk)result.openTake=async(trigger,blob,active)=>{
          const current=await request(path,{action:"draft_review",ids:[item.id]});
          const row=current.items[0];
          if(!active() || revision!==current.revision || row?.source!==item.source ||
              row.text!==data.text || state.edits.has(item.id))throw Error("stale");
          const identity=JSON.stringify(["preview",ws.id,item.id,revision,data.text,result.audio_sha256]);
          const label=l("KI-Probe · ","AI preview · ")+item.id+" · "+data.text;
          trigger.disabled=false;
          return desk.attach(trigger,blob,identity,label,blob,true,true);
        };
        if(item.interval)result.window_ms=item.interval.end_ms-item.interval.start_ms;
        return result;
      },input):null;
    let checked=null,context=null;
    const savedText=el("div",{className:"cue-words",dir:"auto"},item.text);
    const originalBase=el("div",{className:"cue-words",dir:"auto"});
    function conflict(){
      const entry=state.edits.get(item.id);
      return entry && entry.source===item.source && entry.base!==item.text;
    }
    const compare=el("section",{className:"draft-conflict stack",hidden:true,tabIndex:-1},
      el("strong",{role:"alert"},l("Die gespeicherte Übersetzung hat sich geändert.",
        "The saved translation has changed.")),
      el("small",{},l("Jetzt gespeichert","Saved now")),savedText,
      el("details",{},el("summary",{},l("Vorherige Fassung","Previous wording")),originalBase),
      el("small",{},l("Vergleiche sie mit deinem Entwurf. Deine Auswahl speichert noch nichts.",
        "Compare it with your draft. Choosing a version does not save it.")),
      el("div",{className:"row"},button(l("Mit meinem Entwurf weiterarbeiten","Keep editing my draft"),()=>{
        if(busy || !conflict() || !input.isConnected)return;
        state.edits.set(item.id,{...state.edits.get(item.id),base:item.text});
        update();resetPreview();input.focus();
      }),button(l("Gespeicherte Fassung verwenden","Use saved version"),()=>{
        if(!busy && conflict())reset.click();
      })));
    function resetPreview(){
      checked=context=null;
      note.textContent="";
      save.textContent=l(saidGermanCopy["text-editor.check"],"Check");
      markers?.sync();
      copy.disabled=!!input.value.trim()||!!changedSource||!!item.text;
      if(caption)caption.disabled=copy.disabled;
      const unchanged=input.value===item.text;
      if(sample){
        sample.hidden=!item.text || !unchanged || !!changedSource;
        if(sample.hidden)sample.invalidate();
      }
      save.disabled=!!changedSource || !input.value.trim() || (unchanged && !page.bible) || (item.preserve_target && input.value!==item.reference);
      if(unchanged && item.text && page.bible)save.textContent=item.reviewed?
        l(saidGermanCopy["text-editor.bible_confirmed_details"],"Bible confirmed · Details"):l(saidGermanCopy["text-editor.check_bible"],"Check Bible");
      const current=state.edits.get(item.id);
      reset.hidden=current?.source!==item.source;
      undo.hidden=!!current || state.undo.get(item.id)?.source!==item.source;
      compare.hidden=!conflict();
      if(!compare.hidden){
        save.disabled=true;
        const empty=l("Noch keine Übersetzung","No translation yet");
        savedText.textContent=item.text||empty;
        originalBase.textContent=current.base||empty;
      }
    }
    input.oninput=()=>{
      if(changedSource)return;
      state.undo.delete(item.id);
      if(input.value===item.text)state.edits.delete(item.id);
      else state.edits.set(item.id,{text:input.value,
        base:conflict()?state.edits.get(item.id).base:item.text,source:item.source});
      update();
      resetPreview();
    };
    resetPreview();
    if(changedSource)note.textContent=l(saidGermanCopy["text-editor.source_changed_previous_draft_available_via_backup_"],"Source changed. Previous draft available via backup.");
    async function submit(){
      if(busy || conflict())return;
      if(context?.current){resetPreview();return;}
      busy=true;
      list.inert=tools.inert=footer.inert=true;
      const commit=checked===input.value;
      const submitted=state.edits.get(item.id);
      const text=input.value;
      const current=()=>panel.isConnected && input.isConnected && input.value===text &&
        state.edits.get(item.id)===submitted;
      try{
        const result=await request(path,{action:commit?"save":"preview",revision:page.revision,id:item.id,text,
          ...(item.choice?{choice:item.choice.ticket}:{}),
          ...(commit && context?{context:context.token}:{})});
        // A remount or replacement draft can have the same ID and text.
        if(!current())return;
        page.revision=result.revision;
        if(commit){
          item.text=input.value=result.text;
          item.reviewed=!!context;
          if(result.choice)item.choice=result.choice;
          if(submitted?.text===checked && submitted.source===item.source){
            state.edits.delete(item.id);
            update();
          }
          resetPreview();
          note.textContent=l(saidGermanCopy["text-editor.saved_in_project_"],"Saved in project.");
          refresh();
        }else{
          checked=input.value;
          context=result.context;
          save.textContent=context && checked===item.text?l(saidGermanCopy["text-editor.confirm_bible"],"Confirm Bible"):item.text?l(saidGermanCopy["text-editor.save_changes"],"Save changes"):l(saidGermanCopy["text-editor.save_translation"],"Save translation");
          note.textContent=[l(saidGermanCopy["text-editor.preview"],"Preview")+" · "+result.text,...result.warnings.map(explain)].join("\n");
          if(item.choice && !context?.current){
            save.textContent=l(saidGermanCopy["text-editor.save_for_this_occurrence_only"],"Save for this occurrence only");
            note.append(el("div",{},l(saidGermanCopy["text-editor.other_occurrences_will_stay_unchanged_"],"Other occurrences will stay unchanged.")));
          }
          if(context){
            note.append(el("br"),el("strong",{},"Bible · "+context.work+" · "+context.edition+" · v"+context.revision));
            guidance(note,context.guidance,context.rules);
            if(context.partial)note.append(el("div",{},l(saidGermanCopy["text-editor.the_bible_does_not_fully_map_this_line_to_its_contex"],
              "The Bible does not fully map this line to its context, such as a scene or character.")));
            if(context.uncertain)note.append(el("div",{},l(saidGermanCopy["text-editor.uncertain_guidance_"],"Uncertain guidance · ")+context.uncertain));
            if(context.current){
              item.reviewed=true;
              save.textContent=l(saidGermanCopy["text-editor.hide_details"],"Hide details");
              note.append(el("div",{},l(saidGermanCopy["text-editor.this_line_is_already_confirmed_for_the_current_versi"],
                "This line is already confirmed for the current version.")));
              return;
            }
            note.append(el("div",{},l(saidGermanCopy["text-editor.saving_confirms_this_line_for_the_context_shown_"],
              "Saving confirms this line for the context shown.")));
          }
        }
      }catch(e){
        if(current()){
          resetPreview();
          note.textContent=message(e);
          if(e.message==="stale")note.append(" ",button(l("Aktuelle Fassung vergleichen","Compare current version"),()=>visitText(ws,item.id)));
        }
      }
      finally{busy=false;list.inert=tools.inert=footer.inert=false;if(save.isConnected && !save.disabled)save.focus({preventScroll:true});if(focusTarget)queueMicrotask(panel.jump);}
    }
    return el("article",{className:"stack"},el("small",{},item.id),
      item.interval && el("strong",{className:"cue-interval"},[
        item.interval.manual?l("Eigene Zeile","Your line"):item.interval.estimated?l("Erkannt","Estimated"):l("Vorlage","Source"),
        item.interval.speaker,at(item.interval.start_ms)+" – "+at(item.interval.end_ms)].filter(Boolean).join(" · ")),
      el("strong",{},item.source),personal(item),
      item.interval && ws.source_locale===ws.target_locale && !item.text && !draft &&
        button(l("Originaltext als Entwurf","Use source as draft"),()=>insert(item.source)),
      unitNotes(item),markers,recordings(item,caption),
      item.preserve_target && el("div",{className:"xliff-preserve"},l(
        saidGermanCopy["text-editor.additional_xliff_status_you_can_review_this_translat"],
        "Additional XLIFF status. You can review this translation and keep it unchanged. To edit it, resolve its status in the source project first.")),
      item.choice && el("small",{className:"entry-choice"},l(
        saidGermanCopy["text-editor.label_8"]+item.choice.occurrences+saidGermanCopy["text-editor.label_9"],
        "The source appears "+item.choice.occurrences+" times. Your choice here only applies to this occurrence.")),
      item.reference!=null && el("aside",{className:"stack external-reference"},
        el("small",{},l(saidGermanCopy["text-editor.previous_translation_unchecked"],"Previous translation · unchecked")),
        el("span",{dir:"auto"},item.reference),
        item.revision_flags?.length>0 && el("small",{className:"revision-note"},
          l("Gespeicherte Fassung","Saved version")+" · "+item.revision_flags.map(code=>({
            same_as_reference:l("Wortlaut wie bisher","Same wording as before"),
            same_as_source:l("Wortlaut wie im Original","Same wording as source"),
            minor_reference_edit:l("Nur kleine Änderungen","Minor edits only"),
            color_codes_changed:l("Farbcodes weichen vom Original ab","Color codes differ from source")
          })[code]).join(" · ")) ,
        !!item.reference_issues?.length && el("ul",{className:"agent-warning reference-issues"},
          item.reference_issues.map(code=>el("li",{},modIssueLabel(code,l)))),
        !item.text && !!item.reference.trim() && copy),
      item.draft_issue&&!draft&&!item.text&&!item.reference&&el("small",{className:"subtitle-issue"},
        issueLabel(item.draft_issue)+l(" · Übersetzung selbst eintragen"," · Enter translation manually")),
      item.suggestion&&!draft&&!item.text&&el("div",{className:"subtitle-proposal"},
        previewDraft(item.suggestion),
        button(l("Vorschlag einsetzen","Use suggestion"),()=>insert(item.suggestion))),
      item.local_draft && el("details",{className:"local-translation"},
        el("summary",{},l(saidGermanCopy["text-editor.german_draft_local"],"German draft · local")),
        el("small",{},"NLLB-200 · "+item.local_draft+" → de · CC BY-NC 4.0 · "+
          l(saidGermanCopy["text-editor.noncommercial_only_check_names_register_and_meaning_"],"Noncommercial only. Check names, register and meaning.")),
        translate,localResult),
      field(l(saidGermanCopy["text-editor.translation"],"Translation"),input),previousSource,compare,note,sample,
      el("div",{className:"row"},save,reset,undo,!item.preserve_target && button([icon("assistant"),l(saidGermanCopy["text-editor.ai_suggestion"],"AI suggestion")],()=>agent({input,source:item.source}))));
  }
  panel.workspace=ws.id;
  panel.jump=async()=>{
    if(busy || focusTarget?.workspace!==ws.id || !panel.isConnected)return;
    const {id}=focusTarget;
    focusTarget=null;
    panel.open=true;
    if(id===null){
      const before=document.activeElement;
      if(!page)await load(state.offset);
      if(!panel.isConnected || !panel.open || document.activeElement!==before || busy)return;
      query.focus({preventScroll:true});
      query.scrollIntoView({block:"center"});
    }else{
      query.value="";
      load(0,id);
    }
  };
  // One project matcher survives paging. A loaded recording still gets its own bound comparison.
  let matcher;
  panel.ontoggle=()=>{
    if(!panel.open){
      if(matcher)matcher.open=false;
      return;
    }
    if(!matcher){
      matcher=sceneSearch(null);
      list.before(matcher);
    }
    if(!page && !busy)load(state.offset);
  };
  if(focusTarget?.workspace===ws.id)queueMicrotask(panel.jump);
  return panel;
}

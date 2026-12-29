import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, el, field, icon, spanRow, pageTail, voicePreference, voiceToggle} from "./dom.js";
import {player} from "./audio.js";
import {cueFrame, draftRoles, fingerprint, packDraft, peakFrame, unpackDraft} from "./take-draft.js";
import {videoFilters,matchesTrack,matchesDub} from "./progress.js";
import {spectrogram} from "./spectrogram.js";
import {foleyInputs,smartFoley} from "./smart-foley.js";

// Playback addresses only a server-bound ordinal, never a path from the browser.
const names = {video: "Videos", audio: "Audiodateien", banks: "Archivspuren"};
const clock = (seconds,precision=2) => seconds.toFixed(precision).replace(".", ",") + " s";
const drafts = new WeakMap();

export function studioDrafts(sandbox) {
  const store=drafts.get(sandbox);
  if(!store)return [];
  const targets=new Set();
  for(const [name,value] of store){
    if(name==="local-comparison"){targets.add("studio");continue;}
    if(!Array.isArray(value) || !value.length)continue;
    const id=name.replace(/^fx:/,"");
    targets.add(id==="screen" || id===":" ? "studio" : "studio:"+id);
  }
  return [...targets];
}

const dubFormats="audio/wav,audio/mpeg,audio/mp4,audio/ogg,audio/flac";

function dubStatus(duration,meta,checked=false) {
  return {checked,mismatch:!meta.duration || Math.abs(duration-meta.duration)>.12,
    coverage:Math.min(1,duration/(meta.duration||duration))};
}

// Only inspect locally selected files. Limit decoding to one metadata probe at a time.
function dubDuration(file,signal) {
  return new Promise(resolve=>{
    const audio=el("audio",{preload:"metadata"});
    const url=URL.createObjectURL(file);
    const cancel=()=>finish(0);
    const timer=setTimeout(cancel,8000);
    function finish(duration){
      clearTimeout(timer);
      signal.removeEventListener("abort",cancel);
      audio.onerror=audio.onloadedmetadata=null;
      audio.removeAttribute("src");audio.load();URL.revokeObjectURL(url);
      resolve(Number.isFinite(duration) && duration>0?duration:0);
    }
    signal.addEventListener("abort",cancel,{once:true});
    audio.onerror=cancel;
    audio.onloadedmetadata=()=>finish(audio.duration);
    audio.src=url;
  });
}

function matchDubs(entries,position,l,done) {
  const files=position.localDubs??=new Map();
  const stats=position.dubStats;
  const normalize=name=>name.normalize("NFC").toLowerCase();
  const stem=name=>normalize(name.split(/[\\/]/).pop().replace(/\.[^.]+$/,""));
  const videos=new Map();
  for(const row of entries){
    const key=stem(row.item[0]);
    videos.set(key,videos.has(key)?null:row);
  }
  const title=l(saidGermanCopy["studio.match_dubs"],"Match dubs");
  const picker=el("input",{type:"file",multiple:true,accept:dubFormats,"aria-label":title,onchange:inspect});
  const results=el("div",{className:"dub-results",tabIndex:0,"aria-label":title});
  const search=el("input",{type:"search",placeholder:l(saidGermanCopy["studio.filename"],"Filename"),
    "aria-label":l(saidGermanCopy["studio.find_dub_files"],"Find dub files"),oninput:filterRows});
  const show=el("select",{"aria-label":l(saidGermanCopy["studio.filter_matches"],"Filter matches"),onchange:filterRows});
  const modes=[l(saidGermanCopy["studio.all"],"All"),l(saidGermanCopy["studio.matching"],"Matching"),l(saidGermanCopy["studio.check_duration"],"Check duration"),l(saidGermanCopy["studio.unavailable"],"Unavailable"),l(saidGermanCopy["studio.selected"],"Selected")];
  const visible=el("small",{"aria-live":"polite"});
  const filters=el("div",{className:"dub-find",hidden:true},search,show,visible);
  const progress=el("progress",{"aria-label":title,hidden:true});
  function filterRows(){
    const term=normalize(search.value.trim());
    let count=0;
    for(const row of results.children){
      row.hidden=!!((show.selectedIndex===4 ? !row.querySelector("input:checked") : show.selectedIndex>0 && row.filterId!==show.selectedIndex) ||
        (term && !row.dubName.includes(term) && !row.videoName.includes(term)));
      if(!row.hidden) count++;
    }
    results.scrollTop=0;
    visible.textContent=count?l(saidGermanCopy["studio.matches_"],"Matches · ")+count:l(saidGermanCopy["studio.no_matches"],"No matches");
    update();
  }
  const status=el("small",{role:"status"});
  const apply=button(l(saidGermanCopy["studio.apply"],"Apply"),()=>{
    let count=0;
    for(const {box,index,file,stat} of candidates){
      if(!box.checked || files.has(index)) continue;
      files.set(index,file);
      stats.set(index,stat);
      count++;
    }
    dialog.close();
    done(count);
  },{className:"primary",disabled:true});
  const dialog=el("dialog",{className:"dub-match","aria-label":title},
    el("h2",{},title),el("p",{},l(
      saidGermanCopy["studio.match_by_filename_e_g_intro_wav_for_intro_bk2_checks"],
      "Match by filename, e.g. intro.wav for intro.bk2. Checks all videos in this title. Existing dubs are kept. This tab only.")),
    picker,progress,filters,results,
    el("div",{className:"dub-commit"},status,
      button(l(saidGermanCopy["studio.show_selected_pairs"],"Show selected pairs"),()=>{search.value="";show.value="4";filterRows();results.focus();},
        {className:"show-checked",hidden:true}),
      el("div",{className:"row"},button(l(saidGermanCopy["studio.cancel"],"Cancel"),()=>dialog.close()),apply)));
  let controller,candidates=[];
  function update(){
    const selected=candidates.filter(c=>c.box.checked).length;
    const hidden=candidates.filter(c=>c.box.checked && c.box.parentElement.hidden).length;
    status.textContent=selected+" / "+picker.files.length+l(saidGermanCopy["studio._selected_in_total"]," selected in total")+
      (hidden?" · "+hidden+l(saidGermanCopy["studio._hidden"]," hidden"):"");
    const inspect=dialog.querySelector(".show-checked");
    inspect.hidden=!hidden;
    apply.disabled=!selected || !!hidden;
    if(hidden) status.textContent+=l(saidGermanCopy["studio._show_selection_before_applying"]," · Show selection before applying");
    if(show.options.length) show.options[4].textContent=modes[4]+" · "+selected;
  }
  async function inspect(){
    controller?.abort();
    controller=new AbortController();
    const {signal}=controller;
    candidates=[];apply.disabled=true;results.replaceChildren();
    const names=new Map();
    const chosen=Array.from(picker.files);
    filters.hidden=true;
    dialog.querySelector(".show-checked").hidden=true;
    progress.hidden=false;
    progress.max=chosen.length||1;
    progress.value=0;
    search.value="";
    show.replaceChildren();
    for(const file of chosen) names.set(stem(file.name),(names.get(stem(file.name))||0)+1);
    for(const [i,file] of chosen.entries()){
      const name=stem(file.name),row=videos.get(name);
      const text=el("small",{});
      const line=el("label",{},el("span",{},file.name,text));
      line.dubName=normalize(file.name);
      line.videoName=row?normalize(row.item[0]):"";
      line.filterId=3;
      results.append(line);
      progress.value=i;
      status.textContent=l(saidGermanCopy["studio.checking_"],"Checking ")+(i+1)+" / "+chosen.length;
      if(!name || row===null || names.get(name)>1) text.textContent=l(saidGermanCopy["studio.ambiguous_name"],"Ambiguous name");
      else if(!row) text.textContent=l(saidGermanCopy["studio.no_matching_video"],"No matching video");
      else if(!row.item[3]) text.textContent=l(saidGermanCopy["studio.video_found_link_a_local_preview_first"],"Video found · Link a local preview first");
      else if(files.has(row.index)) text.textContent=l(saidGermanCopy["studio.already_assigned"],"Already assigned");
      else {
        const duration=/\.(wav|mp3|m4a|ogg|flac)$/i.test(file.name)?await dubDuration(file,signal):0;
        if(signal.aborted) return;
        if(!duration){text.textContent=l(saidGermanCopy["studio.unreadable_audio"],"Unreadable audio");continue;}
        const stat=dubStatus(duration,row.item[3]);
        const box=el("input",{type:"checkbox",disabled:true,checked:!stat.mismatch,onchange:()=>show.selectedIndex===4?filterRows():update()});
        line.prepend(box);
        text.textContent=row.item[0]+" · "+clock(duration)+(stat.mismatch?
          l(saidGermanCopy["studio._check_duration"]," · Check duration")+(row.item[3].duration?" ("+clock(row.item[3].duration)+")":""):"");
        line.filterId=stat.mismatch?2:1;
        candidates.push({box,index:row.index,file,stat});
      }
    }
    progress.hidden=true;
    const counts=[chosen.length,0,0,0,1];
    for(const row of results.children) counts[row.filterId]++;
    show.replaceChildren(...modes.map((name,i)=>el("option",{value:String(i),disabled:!counts[i]},name+" · "+counts[i])));
    filters.hidden=chosen.length<2;
    for(const {box} of candidates) box.disabled=false;
    filterRows();
  }
  dialog.onclose=()=>{controller?.abort();dialog.remove();};
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

// A dub is an explicit File in the tab. Original tracks come from pinned server ordinals.
function compareAudio(video,meta,position,index,l,endpoint,changed,advance,startDub) {
  const scope=new AbortController();
  const listen=(event,fn)=>video.addEventListener(event,fn,{signal:scope.signal});
  const files=position.localDubs??=new Map();
  const saved=position.trackChoices??=new Map();
  const pcm=meta.pcm || [];
  let usingDub=false,muted=position.muted??video.muted,url="",current=null;
  video.volume=position.volume??video.volume;
  video.muted=muted;
  const dubAudio=el("audio",{preload:"metadata",hidden:true});
  const original=el("audio",{preload:"metadata",hidden:true});
  const note=el("small",{role:"status"},l(saidGermanCopy["studio.dub_stays_in_this_tab_starts_at_0_s"],"Dub stays in this tab · Starts at 0 s"));
  const info=el("small",{role:"status"});
  let replacement;
  const pick=el("input",{type:"file",accept:dubFormats,
    "aria-label":l(saidGermanCopy["studio.choose_dub"],"Choose dub"),onchange:async()=>{
      replacement?.abort();
      const file=pick.files[0];
      if(!file) return;
      if(files.has(index)){
        replacement=new AbortController();
        const {signal}=replacement;
        const valid=await dubDuration(file,signal);
        if(signal.aborted) return;
        if(!valid){
          pick.value="";
          note.textContent=l(saidGermanCopy["studio.replacement_unreadable_keeping_dub_"],"Replacement unreadable. Keeping dub · ")+files.get(index).name;
          return;
        }
      }
      attach(file);
    }});
  const primary=button(pcm.length?"Original":meta.audio?l(saidGermanCopy["studio.video_audio"],"Video audio"):l(saidGermanCopy["studio.silent"],"Silent"),()=>choose(false));
  const dub=button("Dub",()=>choose(true),{disabled:true});
  const track=el("select",{"aria-label":l(saidGermanCopy["studio.bk2_audio_track"],"BK2 audio track"),onchange:()=>{
    loadTrack();
    choose(false);
  }},pcm.map((t,i)=>el("option",{value:String(i)},l(saidGermanCopy["studio.track_"],"Track ")+(i+1)+" · ID "+t.id+" · "+t.channels+" ch · "+t.rate/1000+" kHz")));
  track.value=String(saved.get(index)??0);
  const stats=position.dubStats;
  const check=el("input",{type:"checkbox",disabled:true,onchange:()=>{
    const stat=stats.get(index);
    if(stat) {stat.checked=check.checked;syncLevel();changed();}
  }});
  const unbind=button(l(saidGermanCopy["studio.detach_dub"],"Detach dub"),()=>{
    replacement?.abort();
    choose(false);
    dubAudio.onloadedmetadata=dubAudio.onerror=null;
    dubAudio.removeAttribute("src");dubAudio.load();
    URL.revokeObjectURL(url);url="";
    pick.value="";
    dub.disabled=true;
    files.delete(index);
    stats.delete(index);
    note.textContent=l(saidGermanCopy["studio.detached_file_unchanged_"],"Detached. File unchanged.");
    review.hidden=true;changed();
  });
  const listening=el("small",{});
  const review=el("div",{className:"review-dub",hidden:true},listening,
    el("label",{},check,l(saidGermanCopy["studio.dub_reviewed"],"Dub reviewed")),advance,unbind);
  // A video without embedded audio can have a disabled native speaker button.
  // Separate the user's mute setting from muting the underlying video for an external track.
  const mute=button([],()=>{
    muted=!muted;
    if(ctx || !current) video.muted=muted;
    syncLevel();
  });
  const level=el("input",{type:"range",min:0,max:100,step:1,"aria-label":l(saidGermanCopy["studio.volume"],"Volume"),
    oninput:()=>{video.volume=level.valueAsNumber/100;syncLevel();}});
  const amount=el("span",{});
  const mixer=el("div",{className:"track-level"},mute,level,amount);
  function syncLevel(){
    position.volume=video.volume;
    position.muted=muted;
    listening.textContent=muted || !video.volume ? l(saidGermanCopy["studio.muted_confirmation_applies_to_the_dub"],"Muted · Confirmation applies to the dub") :
      !usingDub && !check.checked ? l(saidGermanCopy["studio.dub_inactive_listen_before_confirming"],"Dub inactive · listen before confirming") : "";
    mixer.hidden=!current && !meta.audio;
    mute.title=muted?l(saidGermanCopy["studio.unmute"],"Unmute"):l(saidGermanCopy["studio.mute"],"Mute");
    mute.setAttribute("aria-label",mute.title);
    mute.replaceChildren(icon(muted?"mute":"volume"));
    amount.textContent=Math.round(video.volume*100)+" %";
    level.value=String(Math.round(video.volume*100));
    level.setAttribute("aria-valuetext",amount.textContent);
    if(current){
      current.volume=video.volume;
      current.muted=muted;
    }
  }
  const group=el("div",{className:"compare-sound"},pcm.length>0 && [
    el("label",{className:"pcm-choice"},"BK2",track),info,original],
    el("div",{className:"row"},primary,dub,el("label",{},l(saidGermanCopy["studio.choose_dub"],"Choose dub"),pick)),mixer,note,review,dubAudio);
  // Suppress the MP4 mix while keeping native volume and mute controls usable for PCM.
  let ctx;
  if(pcm.length && window.AudioContext){
    try {
      ctx=new AudioContext();
      const gain=ctx.createGain();
      gain.gain.value=0;
      ctx.createMediaElementSource(video).connect(gain).connect(ctx.destination);
    } catch {ctx?.close();ctx=null;}
  }
  function align(force=false) {
    if(!current || current.readyState<1) return;
    const at=Math.min(video.currentTime,current.duration);
    if(force || Math.abs(current.currentTime-at)>.075) current.currentTime=at;
    current.playbackRate=video.playbackRate;
  }
  function resume(){
    if(!current || current.readyState<1 || video.paused || video.seeking || video.readyState<3) return;
    align(current.paused);
    if(video.currentTime>=current.duration || !current.paused) return;
    const playing=current;
    playing.play().catch(err=>{
      if(err.name==="AbortError" || current!==playing) return;
      video.pause();
      (usingDub?note:info).textContent=l(saidGermanCopy["studio.press_play_again_or_change_tracks_"],"Press play again or change tracks.");
    });
  }
  function choose(on){
    if(on && dub.disabled && !startDub) return;
    current?.pause();
    const next=on?dubAudio:pcm.length?original:null;
    if(!ctx) video.muted=next?true:muted;
    current=next;
    usingDub=on;
    syncLevel();
    primary.setAttribute("aria-pressed",String(!on));
    dub.setAttribute("aria-pressed",String(on));
    align(true);
    resume();
  }
  function loadTrack(){
    const n=Number(track.value);
    saved.set(index,n);
    info.textContent=l(saidGermanCopy["studio.checking_original_track_"],"Checking original track…");
    original.pause();
    original.onloadedmetadata=()=>{
      info.textContent=l(saidGermanCopy["studio.original_pcm_track_"],"Original PCM · Track ")+(n+1)+" · ID "+pcm[n].id;
      if(current===original) {align(true);resume();}
    };
    original.onerror=()=>{
      if(current===original) video.pause();
      info.textContent=l(saidGermanCopy["studio.original_missing_or_changed_choose_another_track_"],"Original missing or changed. Choose another track.");
    };
    original.src=endpoint+"/sandbox-pcm/"+index+"/"+n;
  }
  function attach(file){
    if(usingDub) choose(false);
    if(url) URL.revokeObjectURL(url);
    dub.disabled=true;
    if(files.get(index)!==file) {stats.delete(index);review.hidden=true;changed();}
    files.set(index,file);
    note.textContent=file.name;
    url=URL.createObjectURL(file);
    dubAudio.onloadedmetadata=()=>{
      if(!Number.isFinite(dubAudio.duration) || dubAudio.duration<=0) return dubAudio.onerror();
      dub.disabled=false;
      if(usingDub) {align(true);resume();}
      const delta=dubAudio.duration-meta.duration;
      check.checked=stats.get(index)?.checked??false;
      check.disabled=review.hidden=false;
      syncLevel();
      stats.set(index,dubStatus(dubAudio.duration,meta,check.checked));
      changed();
      note.textContent=file.name+" · "+dubAudio.duration.toFixed(2)+" s"+
        (Math.abs(delta)>.12?l(saidGermanCopy["studio._duration_differs_"]," · Duration differs ")+(delta>0?"+":"")+delta.toFixed(2)+" s":"");
    };
    dubAudio.onerror=()=>{
      files.delete(index);
      stats.delete(index);review.hidden=true;changed();
      dub.disabled=true;
      if(usingDub) {video.pause();choose(false);}
      note.textContent=l(saidGermanCopy["studio.cannot_read_audio_select_another_file_"],"Cannot read audio. Select another file.");
    };
    dubAudio.src=url;
  }
  for(const event of ["pause","waiting","seeking","ended","emptied","error"]) listen(event,()=>current?.pause());
  listen("playing",resume);
  listen("seeked",()=>{align(true);resume();});
  listen("ratechange",()=>align());
  listen("timeupdate",()=>align());
  listen("volumechange",()=>{
    if(ctx || !current) muted=video.muted;
    else if(!video.muted) video.muted=true;
    syncLevel();
  });
  if(pcm.length) loadTrack();
  choose(false);
  if(files.has(index)) {
    attach(files.get(index));
    if(startDub) choose(true);
  }
  startDub=false;
  return {group,get usingDub(){return usingDub;},dispose(){
    replacement?.abort();
    scope.abort();
    ctx?.close();
    for(const audio of [original,dubAudio]){
      audio.onloadedmetadata=audio.onerror=null;
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
    }
    if(url) URL.revokeObjectURL(url);
  }};
}

// The existing video clock remains authoritative for both PCM and dub playback.
function reviewLoop(video,position,index,l) {
  const ranges=position.reviewRanges??=new Map();
  const values=ranges.get(index)??{start:null,end:null};
  const title=l(saidGermanCopy["studio.listening_loop"],"Listening loop");
  const heading=el("summary",{});
  const message=el("small",{role:"status"});
  let live=false,running=false,frame=0;
  const start=button([icon("clock"),l(saidGermanCopy["studio.start_here"],"Start here")],()=>mark("start"));
  const end=button([icon("clock"),l(saidGermanCopy["studio.end_here"],"End here")],()=>mark("end"));
  const repeat=button([],()=>{
    if(running) return stop();
    running=true;
    paint();
    video.currentTime=values.start;
    play();
  });
  const reset=button(l(saidGermanCopy["studio.reset"],"Reset"),()=>{
    stop();
    values.start=values.end=null;
    ranges.delete(index);
    paint();
  });
  const panel=el("details",{className:"review-loop"},heading,message,
    el("div",{className:"row"},start,end,repeat,reset));
  const ready=()=>!live && !video.error && video.readyState>=1 && Number.isFinite(video.duration);
  function paint(){
    const valid=values.start!==null && values.end!==null && Math.round((values.end-values.start)*100)>=10;
    const time=value=>value===null?"…":value.toLocaleString(document.documentElement.lang,
      {minimumFractionDigits:2,maximumFractionDigits:2})+" s";
    heading.textContent=title+" · "+(running?l(saidGermanCopy["studio.active"],"Active"):"MP4");
    start.disabled=end.disabled=!ready() || video.seeking;
    reset.hidden=values.start===null && values.end===null;
    repeat.disabled=!running && (!ready() || !valid || values.end>video.duration+.005);
    repeat.setAttribute("aria-pressed",String(running));
    repeat.replaceChildren(icon(running?"stop":"play"),running?l(saidGermanCopy["studio.stop_loop"],"Stop loop"):l(saidGermanCopy["studio.repeat"],"Repeat"));
    message.textContent=live?l(saidGermanCopy["studio.switch_to_mp4_to_set_a_range_"],"Switch to MP4 to set a range."):
      reset.hidden?l(saidGermanCopy["studio.seek_in_the_video_mark_the_start_and_end_and_select_"],
        "Seek in the video, mark the start and end and select an audio track."):
      time(values.start)+" – "+time(values.end)+(!valid && values.end!==null && values.start!==null?
        l(saidGermanCopy["studio._choose_an_end_at_least_0_1_s_after_the_start_"]," · Choose an end at least 0.1 s after the start."):"");
  }
  function mark(key){
    stop();
    video.pause();
    values[key]=Math.round(video.currentTime*100)/100;
    ranges.set(index,values);
    paint();
  }
  function stop(){
    if(!running) return;
    running=false;
    cancelAnimationFrame(frame);
    video.pause();
    paint();
  }
  function play(){
    video.play().catch(error=>{
      if(!running || error.name==="AbortError") return;
      stop();
      message.textContent=l(saidGermanCopy["studio.could_not_start_loop_"],"Could not start loop.");
    });
  }
  function check(){
    if(!running || video.seeking || video.paused) return;
    if(video.currentTime>=values.end || video.currentTime<values.start-.01) video.currentTime=values.start;
  }
  function tick(){
    check();
    if(running && !video.paused) frame=requestAnimationFrame(tick);
  }
  video.addEventListener("playing",()=>{cancelAnimationFrame(frame);tick();});
  video.addEventListener("timeupdate",check);
  video.addEventListener("ended",()=>{
    if(running){video.currentTime=values.start;play();}
  });
  video.addEventListener("loadedmetadata",paint);
  for(const event of ["seeked","seeking"]) video.addEventListener(event,()=>{
    start.disabled=end.disabled=!ready() || video.seeking;
  });
  video.addEventListener("error",()=>{stop();paint();});
  paint();
  return {panel,stop,source(isLive){stop();live=isLive;paint();}};
}

// Seek a paused local video, never play its audio or make a transcoded movie.
function captureFrame(video,limit) {
  const ratio=Math.min(limit/video.videoWidth,limit*9/16/video.videoHeight,1);
  const width=Math.max(1,Math.round(video.videoWidth*ratio));
  const height=Math.max(1,Math.round(video.videoHeight*ratio));
  const frame=el("canvas",{width,height});
  frame.getContext("2d").drawImage(video,0,0,width,height);
  return frame;
}

function still(frame,time){
  return new Promise(resolve=>frame.toBlob(blob=>resolve(blob && {
    blob,time:time.toFixed(2),width:frame.width,height:frame.height
  }),"image/jpeg",.85));
}

function previewFrame(src,signal){
  return new Promise(resolve=>{
    const video=el("video",{muted:true,preload:"metadata",playsInline:true});
    const abort=()=>finish(null);
    const timer=setTimeout(abort,8000);
    let retried=false;
    function finish(value){
      clearTimeout(timer);
      signal.removeEventListener("abort",abort);
      video.onerror=video.onloadedmetadata=video.onseeked=null;
      video.removeAttribute("src");
      video.load();
      resolve(value);
    }
    signal.addEventListener("abort",abort,{once:true});
    video.onerror=abort;
    video.onloadedmetadata=()=>{
      if(!Number.isFinite(video.duration) || !video.videoWidth || video.duration<=0) return abort();
      video.currentTime=Math.min(2,video.duration*.25);
    };
    video.onseeked=()=>{
      try{
        const frame=captureFrame(video,240);
        if(!retried){
          // Give black openings one more chance.
          const pixels=frame.getContext("2d").getImageData(0,0,frame.width,frame.height).data;
          let bright=0;
          for(let i=0;i<pixels.length;i+=16) if(pixels[i]+pixels[i+1]+pixels[i+2]>90) bright++;
          if(bright<pixels.length/1600){
            retried=true;
            video.currentTime=video.duration*.6;
            return;
          }
        }
        finish(still(frame,video.currentTime));
      }catch{abort();}
    };
    video.src=src;
  });
}

export function inventory({endpoint, key, url, position = {}, enabled, request, label, showMovie}) {
  const panel = el("section", {className: "stack asset-index"});
  const list = el("ul", {className: "stack"});
  const count = el("small", {role: "status"});
  let entries = [], offset = position.offset || 0;
  const search = el("input", {type: "search", value: position.query || "", placeholder: saidGermanCopy["studio.control"],
    "aria-label": "Index durchsuchen", oninput: () => { offset = 0; draw(); }});
  const prev = button(saidGermanCopy["studio.control_2"], () => { offset -= 20; draw(); });
  const next = button(saidGermanCopy["studio.control_3"], () => { offset += 20; draw(); });
  let active;
  const de=document.documentElement.lang==="de";
  const l=(a,b)=>de?a:b;
  const stats=position.dubStats??=new Map();
  const order=el("select",{"aria-label":l(saidGermanCopy["studio.sort_order"],"Sort order"),onchange:()=>{
    position.sort=order.value;offset=0;draw();
  }},...[
    ["",l(saidGermanCopy["studio.index_order"],"Index order")],["name",l(saidGermanCopy["studio.name_a_to_z"],"Name A to Z")],
    ["long",l(saidGermanCopy["studio.longest_first"],"Longest first")],["short",l(saidGermanCopy["studio.shortest_first"],"Shortest first")],
    ["tracks",l(saidGermanCopy["studio.most_tracks"],"Most tracks")]
  ].map(([value,name])=>el("option",{value},name)));
  order.value=position.sort||"";
  const layout=button([],()=>{position.list=!position.list;paintLayout();});
  const arrange=()=>spanRow(active?.toggle.parentNode);
  const resize=new ResizeObserver(arrange);
  const stills=el("input",{type:"checkbox",checked:!!position.stills,onchange:()=>{
    position.stills=stills.checked;
    cancelFrames();
    for(const toggle of list.querySelectorAll(".index-play[data-ordinal]")){
      const index=Number(toggle.dataset.ordinal),meta=entries[index].item[3];
      if(!meta?.live && !posters.has(index)){
        thumbs.unobserve(toggle.firstElementChild);
        toggle.firstElementChild.replaceWith(poster(index,meta));
      }
    }
    arrange();
  }});
  const stillControl=el("label",{className:"mp4-stills",hidden:true},stills,icon("texture"),
    l(saidGermanCopy["studio.mp4_thumbnails"],"MP4 thumbnails"));
  const tools=el("div",{className:"row video-tools",hidden:true},stillControl,order,layout);
  function paintLayout(){
    const tiles=!position.list;
    list.classList.toggle("movie-grid",tiles);
    layout.replaceChildren(icon(tiles?"lines":"tiles"),tiles?l(saidGermanCopy["studio.list"],"List"):l(saidGermanCopy["studio.grid"],"Grid"));
    arrange();
  }
  const labels=videoFilters(l);
  const modes=Object.entries(labels.modes);
  const choices=el("div",{className:"dub-filters",role:"group","aria-label":l(saidGermanCopy["studio.dub_status"],"Dub status")});
  const tracks=el("select",{"aria-label":l(saidGermanCopy["studio.filter_tracks"],"Filter tracks"),onchange:()=>{
    position.trackFilter=tracks.value;offset=0;draw();
  }},...Object.entries(labels.tracks).map(([value,label])=>el("option",{value},label)));
  tracks.value=position.trackFilter||"";
  const totals=el("div",{className:"dub-total"});
  const filters=el("section",{className:"stack video-filters",hidden:true},totals,choices);
  const buttons=modes.map(([value,title])=>button(title,()=>{
    position.mode=value;offset=0;draw();
  }));
  let matcher;
  const report=el("small",{role:"status",hidden:true});
  const batch=button([icon("layers"),l(saidGermanCopy["studio.match_dubs"],"Match dubs")],()=>{
    active?.video.pause();
    matcher=matchDubs(entries,position,l,count=>{
      report.textContent=count+l(saidGermanCopy["studio._new_dubs_in_this_title_filters_unchanged"]," new dubs in this title · Filters unchanged");
      draw();
      report.hidden=false;
    });
  });
  choices.append(...buttons,tracks,batch);
  filters.append(report);
  function inScope({item}){
    return matchesTrack(item[2],tracks.value);
  }
  function matchesSearch(row,pattern){
    return row.text.includes(pattern) || (stats.has(row.index) &&
      position.localDubs?.get(row.index)?.name.toLowerCase().includes(pattern));
  }
  function matchesMode({index,item},mode){
    return matchesDub(stats.get(index),mode,item[3]);
  }
  function summary(){
    if(filters.hidden) return;
    const scope=entries.filter(inScope);
    const numbers=modes.map(([mode])=>scope.filter(row=>matchesMode(row,mode)).length);
    const {all,linked,with:assigned,ok:reviewed}=Object.fromEntries(modes.map(([id],i)=>[id,numbers[i]]));
    const mode=position.mode||"all";
    buttons.forEach((btn,i)=>{
      if(["missing","linked"].includes(modes[i][0])) btn.hidden=!entries.some(row=>!row.item[3]) && mode!==modes[i][0];
      btn.setAttribute("aria-pressed",String(mode===modes[i][0]));
      btn.textContent=modes[i][1]+" · "+numbers[i];
    });
    const pct=assigned ? new Intl.NumberFormat(de?saidGermanCopy["studio.en"]:"en",{style:"percent",maximumFractionDigits:2}).format(reviewed/assigned):"–";
    totals.style.setProperty("--done",100*reviewed/(all||1)+"%");
    totals.style.setProperty("--linked",100*assigned/(all||1)+"%");
    totals.replaceChildren(el("strong",{},l(saidGermanCopy["studio.dubs_confirmed_"],"Dubs confirmed ")+reviewed+"/"+assigned+(assigned?" · "+pct:"")),
      el("small",{},l(saidGermanCopy["studio.previews_"],"Previews ")+linked+"/"+all),
      el("small",{},l(saidGermanCopy["studio.dub_attached"],"Dub attached")+" "+assigned+"/"+all+" · "+l(saidGermanCopy["studio.in_this_tab"],"In this tab")));
  }
  function updateCard(index,toggle){
    const value=stats.get(index);
    const badge=toggle.querySelector(".dub-badge");
    badge.textContent=value ? (value.checked?l(saidGermanCopy["studio.reviewed"],"Reviewed"):value.mismatch?l(saidGermanCopy["studio.check_duration"],"Check duration"):l(saidGermanCopy["studio.with_dub"],"With dub")):"";
    badge.hidden=!value;
    const file=toggle.querySelector(".dub-file");
    const name=value && position.localDubs?.get(index)?.name;
    file.hidden=!name;
    file.textContent=file.title=name?"Dub · "+name:"";
    toggle.classList.toggle("is-reviewed",!!value?.checked);
    toggle.classList.toggle("has-dub",!!value);
    toggle.classList.toggle("needs-review",!!value?.mismatch);
    toggle.style.setProperty("--covered",100*(value?.coverage||0)+"%");
  }
  const jump=el("input",{type:"number",min:1,step:1,"aria-label":l(saidGermanCopy["studio.page"],"Page")});
  const pages=el("small",{});
  const jumpForm=el("form",{className:"page-jump",onsubmit:event=>{
    event.preventDefault();
    if(jump.valueAsNumber>=1 && jump.checkValidity()){
      offset=(jump.valueAsNumber-1)*20;draw();
    }
  }},jump,pages,el("button",{type:"submit","aria-label":l(saidGermanCopy["studio.go_to_page"],"Go to page")},icon("arrow")));
  const clear=button(l(saidGermanCopy["studio.reset_filters"],"Reset filters"),()=>{
    position.mode="all";tracks.value=position.trackFilter="";search.value="";offset=0;draw();search.focus();
  });
  const emptyMessage=el("span",{});
  const none=el("div",{className:"row empty-movies",hidden:true},emptyMessage,clear);
  // Both lists are projections of the same ordered index. Never resolve a file by basename.
  async function audioLocations(rows){
    if(key!=="audio" || enabled) return [];
    const movies=await request(endpoint+"/sandbox-names/video").catch(()=>[]);
    const locations=[];
    for(const [movieIndex,movie] of movies.entries()){
      for(let n=0;n<movie[2];n++){
        if(rows[locations.length]?.[0]!==movie[0]) return [];
        const info=movie[3]?.pcm?.[n];
        locations.push(info ? {movieIndex,n,info} : null);
      }
    }
    return locations.length===rows.length?locations:[];
  }
  let audition;
  function stopAudio(){
    if(!audition) return;
    const {player,slot,toggle}=audition;
    audition=null;
    player.onerror=player.onloadedmetadata=null;
    player.pause();
    player.removeAttribute("src");
    player.load();
    slot.remove();
    toggle.setAttribute("aria-expanded","false");
  }
  function audioEntry(item,{movieIndex,n,info}){
    const title=l(saidGermanCopy["studio.track_"],"Track ")+(n+1)+" · ID "+info.id;
    const toggle=button([icon("play"),el("span",{},el("strong",{},item[0]),
      el("small",{},title+" · "+item[1])),icon("chevron")],()=>{
      if(audition?.toggle===toggle) return stopAudio();
      const at=audition?.movieIndex===movieIndex?audition.player.currentTime:0;
      stopAudio();
      const player=el("audio",{controls:true,preload:"none","aria-label":item[0]+" · "+title});
      const status=el("small",{role:"status"},l(saidGermanCopy["studio.checking_audio_"],"Checking audio…"));
      const slot=el("div",{className:"pcm-listen",onkeydown:event=>{
        if(event.key==="Escape"){stopAudio();toggle.focus({preventScroll:true});}
      }},player,el("footer",{},status,showMovie && button([icon("chapters"),l(saidGermanCopy["studio.show_video"],"Show video")],()=>{
        player.pause();
        position.returnTrack={movieIndex,n};
        showMovie({movieIndex,n,id:info.id,at:player.currentTime});
      },{className:"open-movie"})));
      audition={player,slot,toggle,movieIndex};
      toggle.after(slot);
      toggle.setAttribute("aria-expanded","true");
      player.onloadedmetadata=()=>{
        if(at>0 && at<player.duration) player.currentTime=at;
        status.textContent="PCM · "+info.channels+" ch · "+info.rate/1000+" kHz · "+player.duration.toFixed(2)+" s";
      };
      player.onerror=()=>{status.textContent=l(saidGermanCopy["studio.track_missing_or_changed_"],"Track missing or changed.");};
      player.src=endpoint+"/sandbox-pcm/"+movieIndex+"/"+n;
      player.play().catch(()=>{
        if(!player.error && audition?.player===player) status.textContent=l(saidGermanCopy["studio.press_play_"],"Press Play.");
      });
    },{className:"index-play","aria-expanded":"false"});
    toggle.dataset.audioTrack=movieIndex+"-"+n;
    return el("li",{className:"index-movie"},toggle);
  }
  const resumeMovie=button([],()=>{
    const saved=position.lastMovie;
    if(saved && !active) openAt(saved);
  },{className:"resume-movie",hidden:true});
  function paintResume(){
    const saved=position.lastMovie;
    const movie=key==="video" && entries[saved?.movieIndex]?.item;
    const canResume=movie?.[3] && movie[0]===saved.name && !active;
    resumeMovie.hidden=!canResume;
    if(key==="video") panel.querySelector(".muted").hidden=!!canResume;
    if(!canResume) return;
    const at=saved.at.toLocaleString(de?saidGermanCopy["studio.en"]:"en",{minimumFractionDigits:2,maximumFractionDigits:2});
    resumeMovie.replaceChildren(icon("clock"),el("span",{},l(saidGermanCopy["studio.last_position"],"Last position")+" · "+at+" s"),
      el("strong",{},saved.name),icon("arrow"));
  }
  function openAt(source){
    const movie=entries[source.movieIndex]?.item;
    if(!movie?.[3]) return;
    panel.classList.add("focus-movie");
    list.replaceChildren(videoEntry(movie,source.movieIndex,source,source.dub===true));
    list.querySelector(".index-play").click();
    active.video.focus({preventScroll:true});
  }
  function closePreview(focus=false){
    stopAudio();
    if(!active) return;
    const {video,slot,toggle,sound,loop}=active;
    const movieIndex=Number(toggle.dataset.ordinal);
    if(!video.error && video.readyState>=1 && Number.isFinite(video.currentTime) &&
       !(video.currentTime===0 && toggle.dataset.dubResult)){
      if(video.ended || video.currentTime===0){
        if(position.lastMovie?.movieIndex===movieIndex) position.lastMovie=null;
      } else {
        position.lastMovie={movieIndex,name:entries[movieIndex].item[0],at:video.currentTime,dub:sound.usingDub};
      }
    }
    loop.stop();
    sound.dispose();
    active=null;
    paintResume();
    video.pause();
    video.removeAttribute("src");
    video.load();
    slot.remove();
    toggle.setAttribute("aria-expanded","false");
    if(panel.classList.contains("focus-movie")){
      const resumed=toggle.dataset.resumed==="true";
      panel.classList.remove("focus-movie");
      if(focus){
        draw();
        (resumed && !resumeMovie.hidden?resumeMovie:search).focus({preventScroll:true});
        panel.scrollIntoView({block:"start"});
      }
      return;
    }
    if(focus){
      const row=entries[movieIndex];
      if(!matchesMode(row,position.mode) || !matchesSearch(row,search.value.trim().toLowerCase())) {
        draw();choices.querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
      } else toggle.focus({preventScroll:true});
    }
  }
  const autoPosters=position.autoPosters??=new Map();
  let queue=Promise.resolve(),frameBatch=new AbortController();
  function cancelFrames(){
    frameBatch.abort();
    frameBatch=new AbortController();
    queue=Promise.resolve();
  }
  function queueFrame(target){
    const {signal}=frameBatch;
    queue=queue.then(async()=>{
      if(signal.aborted || !target.isConnected) return;
      const index=Number(target.dataset.frame);
      const saved=await previewFrame(endpoint+"/sandbox-video/"+index,signal);
      if(signal.aborted || !target.isConnected) return;
      if(!saved) return target.replaceWith(icon("play"));
      if(autoPosters.size>=64) autoPosters.delete(autoPosters.keys().next().value);
      autoPosters.set(index,saved);
      target.replaceWith(poster(index,entries[index].item[3]));
    }).catch(()=>target.replaceWith(icon("play")));
  }
  const thumbs=new IntersectionObserver(items=>{
    for(const {target,isIntersecting} of items) if(isIntersecting && target.isConnected){
      thumbs.unobserve(target);
      if(target.dataset.frame!==undefined) queueFrame(target);
      else target.src=target.dataset.preview;
    }
  // On narrow layouts .shell scrolls independently of the page viewport.
  // Extend nested scroll clips too, keeping the same preload distance.
  },"scrollMargin" in IntersectionObserver.prototype ?
    {scrollMargin:"0px 0px 140px"} : {rootMargin:"0px 0px 140px"});
  let disposed=false;
  panel.dispose=()=>{disposed=true;matcher?.close();cancelFrames();thumbs.disconnect();resize.disconnect();closePreview();};
  // The tab holds only a small JPEG and its time, never a second copy of the movie.
  const posters=position.posters??=new Map();
  function poster(index,meta,immediate=false) {
    const saved=posters.get(index) || (stills.checked && autoPosters.get(index));
    if(saved){
      const canvas=el("canvas",{className:"movie-thumb",width:saved.width,height:saved.height,
        title:(posters.has(index)?l(saidGermanCopy["studio.custom_preview"],"Custom preview"):l(saidGermanCopy["studio.mp4_preview"],"MP4 preview"))+" · "+saved.time+" s","aria-hidden":"true"});
      createImageBitmap(saved.blob).then(bitmap=>{
        try {canvas.getContext("2d").drawImage(bitmap,0,0);}
        finally {bitmap.close();}
      }).catch(()=>canvas.replaceWith(icon("play")));
      return canvas;
    }
    if(!meta.live){
      if(!stills.checked) return icon("play");
      const placeholder=el("span",{className:"movie-thumb loading-still","aria-hidden":"true"},icon("play"));
      placeholder.dataset.frame=String(index);
      if(immediate) queueFrame(placeholder);
      else thumbs.observe(placeholder);
      return placeholder;
    }
    const image=el("img",{className:"movie-thumb",alt:"",decoding:"async",onerror:()=>image.replaceWith(icon("play"))});
    image.dataset.preview=endpoint+"/sandbox-thumb/"+index;
    if(immediate) image.src=image.dataset.preview;
    else thumbs.observe(image);
    return image;
  }
  function posterTools(video,toggle,index,meta){
    const reset=button(l(saidGermanCopy["studio.automatic"],"Automatic"),()=>{posters.delete(index);refresh();});
    const note=el("small",{role:"status"});
    const take=button([icon("texture"),l(saidGermanCopy["studio.use_this_frame"],"Use this frame")],()=>{
      if(video.readyState<2 || video.seeking || !video.videoWidth) return;
      const failed=()=>{note.textContent=l(saidGermanCopy["studio.frame_unavailable_try_another_position_"],"Frame unavailable. Try another position.");};
      try {
        still(captureFrame(video,320),video.currentTime).then(saved=>{
          if(!saved) return failed();
          posters.set(index,saved);
          if(toggle.isConnected) refresh();
        }).catch(failed);
      } catch {failed();}
    });
    function status(){
      const selected=posters.get(index);
      reset.hidden=!selected;
      note.textContent=selected ? selected.time+" s · "+l(saidGermanCopy["studio.this_tab_only"],"This tab only"):
        l(saidGermanCopy["studio.pause_the_video_at_the_desired_frame_"],"Pause the video at the desired frame.");
    }
    function refresh(){
      thumbs.unobserve(toggle.firstElementChild);
      toggle.firstElementChild.replaceWith(poster(index,meta,true));
      status();
    }
    const enabled=()=>{take.disabled=video.readyState<2 || video.seeking || !!video.error;};
    for(const event of ["loadeddata","seeking","seeked","emptied","error"]) video.addEventListener(event,enabled);
    enabled();
    status();
    return el("details",{className:"poster-tools"},el("summary",{},l(saidGermanCopy["studio.choose_thumbnail"],"Choose thumbnail")),
      el("div",{className:"row"},take,reset),note);
  }
  let visibleOrder=[];
  function nextDub(index){
    const i=visibleOrder.findIndex(row=>row.index===index);
    for(let step=1;step<visibleOrder.length;step++){
      const row=visibleOrder[(i+step)%visibleOrder.length];
      if(matchesMode(row,"pending") && matchesMode(row,position.mode)) return row.index;
    }
    return null;
  }
  function videoEntry(item,index,jumpSource=null,startDub=false){
    const meta=item[3];
    const duration=Math.round(meta.duration);
    const toggle=button([poster(index,meta),el("span",{},el("strong",{},item[0]),el("small",{className:"dub-badge",hidden:true}),
      el("small",{},item[1]," · ",Math.floor(duration/60)+":"+String(duration%60).padStart(2,"0"),
        " · ",item[2]===1?l(saidGermanCopy["studio.1_bink_track"],"1 Bink track"):item[2]?item[2]+l(saidGermanCopy["studio._bink_tracks"]," Bink tracks"):l(saidGermanCopy["studio.no_bink_audio"],"No Bink audio")),el("small",{className:"dub-file",hidden:true})),icon("chevron")],()=>{
      if(active?.toggle===toggle) return closePreview(true);
      closePreview();
      const video=el("video",{controls:true,playsInline:true,preload:jumpSource?"metadata":"none","aria-label":item[0]});
      const status=el("small",{role:"status"},l(saidGermanCopy["studio.loading_preview_"],"Loading preview…"));
      const advance=button([l(saidGermanCopy["studio.next_unreviewed_dub"],"Next unreviewed dub"),icon("arrow")],()=>{
        const target=nextDub(index);
        if(target===null) return;
        draw(target);
        const item=list.querySelector('[data-ordinal="'+target+'"]');
        if(!item) return;
        item.click();
        active?.video.focus({preventScroll:true});
      },{className:"dub-next",hidden:true});
      const sound=compareAudio(video,meta,position,index,l,endpoint,()=>{
        summary();
        updateCard(index,toggle);
        advance.hidden=panel.classList.contains("focus-movie") || nextDub(index)===null;
      },advance,startDub);
      startDub=false;
      let live=false,mp4Time=0;
      const openedAt=jumpSource?.at;
      let seekOnLoad=openedAt;
      function transportStatus(){
        if(openedAt==null || live || !video.currentSrc || video.error || !video.readyState) return;
        status.textContent=video.paused ? l(saidGermanCopy["studio.paused_at_"],"Paused at ")+video.currentTime.toLocaleString(de?saidGermanCopy["studio.en"]:"en",
          {minimumFractionDigits:2,maximumFractionDigits:2})+" s" : (meta.pcm || sound.usingDub ?
          l(saidGermanCopy["studio.mp4_picture_separate_audio"],"MP4 picture · Separate audio"):l(saidGermanCopy["studio.mp4_preview_2"],"MP4 preview"));
      }
      for(const event of ["playing","pause","seeked"]) video.addEventListener(event,transportStatus);
      const mp4=button("MP4",()=>{if(live || video.error) start(false);},{
        title:l(saidGermanCopy["studio.switch_to_mp4_at_the_current_position"],"Switch to MP4 at the current position")});
      const liveSafe=!item[2] || meta.pcm?.length===item[2];
      const native=button("BK2 · CPU",()=>{if((!live || video.error) && liveSafe) start(true);},{
        disabled:!liveSafe,title:l(saidGermanCopy["studio.start_live_preview_from_the_beginning"],"Start live preview from the beginning")});

      const slot=el("div",{className:"index-player",onkeydown:event=>{
        if(event.key==="Escape" && !document.fullscreenElement) closePreview(true);
      }},video,el("div",{className:"section-head"},meta.live && [mp4,native],status,
        button(jumpSource?l(saidGermanCopy["studio.video_list"],"Video list"):l(saidGermanCopy["studio.close"],"Close"),()=>closePreview(true))));
      const loop=reviewLoop(video,position,index,l);
      slot.append(sound.group,loop.panel,posterTools(video,toggle,index,meta));
      active={video,slot,toggle,sound,loop};
      paintResume();
      toggle.after(slot);
      arrange();
      toggle.setAttribute("aria-expanded","true");
      video.onloadedmetadata=()=>{
        if(!live && seekOnLoad!=null){
          video.currentTime=Math.max(0,Math.min(video.duration,seekOnLoad));
          seekOnLoad=null;
          if(jumpSource){
            jumpSource=null;
            transportStatus();
            return;
          }
        }
        if(live) {
          status.textContent=l(saidGermanCopy["studio.live_bk2_cpu_from_start"], "Live BK2 · CPU · From start")+
            (meta.pcm?"":l(saidGermanCopy["studio._silent"]," · Silent"));
          return;
        }
        if(meta.live && !liveSafe) {
          status.textContent=l(saidGermanCopy["studio.mp4_only_verified_bk2_audio_missing"],"MP4 only · Verified BK2 audio missing");
          return;
        }
        if(meta.pcm){status.textContent=l(saidGermanCopy["studio.mp4_picture_separate_audio"],"MP4 picture · Separate audio");return;}
        status.textContent=l(saidGermanCopy["studio.mp4_preview_2"],"MP4 preview")+" · "+(meta.audio?
          l(saidGermanCopy["studio.preview_audio_not_an_analysis_source"],"Preview audio, not an analysis source"):
          l(saidGermanCopy["studio.no_embedded_audio"],"No embedded audio"))+(meta.audio!==item[2]?l(saidGermanCopy["studio._track_count_differs"]," · Track count differs"):"")+
          (meta.rates_differ?l(saidGermanCopy["studio._sample_rate_differs"]," · Sample rate differs"):"");
      };
      video.onerror=()=>{status.textContent=live?l(saidGermanCopy["studio.bk2_unavailable_or_decoder_busy_select_mp4_"],"BK2 unavailable or decoder busy. Select MP4."):l(saidGermanCopy["studio.mp4_missing_changed_or_unsupported_check_the_local_e"],
        "MP4 missing, changed or unsupported. Check the local export.");};
      function start(useLive){
        const returning=live && !useLive;
        const keepPaused=returning && (video.paused || video.ended || !!video.error || video.readyState<2);
        // Keep a fallback for a decoder that fails before its first frame.
        if(useLive && !live) mp4Time=video.currentTime || seekOnLoad || 0;
        if(returning) seekOnLoad=video.readyState>=2 || video.currentTime>0 ? video.currentTime : mp4Time;
        if(useLive) seekOnLoad=null;
        loop.source(useLive);
        video.defaultPlaybackRate=video.playbackRate;
        video.pause();
        live=useLive;
        mp4.setAttribute("aria-pressed",String(!live));
        native.setAttribute("aria-pressed",String(live));
        status.textContent=live?l(saidGermanCopy["studio.checking_and_decoding_locally_"],"Checking and decoding locally…"):l(saidGermanCopy["studio.loading_"],"Loading…");
        if(keepPaused) video.preload="auto";
        video.src=endpoint+(live?"/sandbox-live/":"/sandbox-video/")+index;
        if(keepPaused || (jumpSource && !live)) return;
        jumpSource=null;
        video.play().catch(error=>{
          if(error.name!=="AbortError" && !video.error && active?.video===video)
            status.textContent=l(saidGermanCopy["studio.press_play_to_start_"],"Press Play to start.");
        });
      }
      start(false);
      (list.classList.contains("movie-grid") ? slot : toggle).scrollIntoView({block:"start"});
    },{className:"index-play","aria-expanded":"false"});
    toggle.dataset.ordinal=String(index);
    if(jumpSource?.name) toggle.dataset.resumed="true";
    if(jumpSource?.file) toggle.dataset.dubResult="true";
    updateCard(index,toggle);
    return el("li",{className:"index-movie"},toggle);
  }
  function draw(target=null) {
    cancelFrames();
    thumbs.disconnect();
    closePreview();
    if(key==="video" && position.fromDub){
      const source=position.fromDub;
      delete position.fromDub;
      if(entries[source.movieIndex]?.item[3] && position.localDubs?.get(source.movieIndex)===source.file &&
         stats.has(source.movieIndex)){
        openAt(source);
        return;
      }
    }
    const fromAudio=position.fromAudio;
    if(fromAudio && key==="video"){
      delete position.fromAudio;
      const {movieIndex,n,id}=fromAudio;
      const movie=entries[movieIndex]?.item;
      if(id!=null && movie?.[3]?.pcm?.[n]?.id===id){
        (position.trackChoices??=new Map()).set(movieIndex,n);
        openAt(fromAudio);
        return;
      }
    }
    const pattern = search.value.trim().toLowerCase();
    summary();
    const matches = entries.filter(row => matchesSearch(row,pattern) && inScope(row) && matchesMode(row,position.mode));
    if(order.value==="name") matches.sort((a,b)=>a.item[0].localeCompare(b.item[0],undefined,{numeric:true}));
    if(order.value==="long" || order.value==="short") {
      const direction=order.value==="long"?-1:1;
      matches.sort((a,b)=>direction*((a.item[3]?.duration||0)-(b.item[3]?.duration||0)));
    }
    if(order.value==="tracks") matches.sort((a,b)=>b.item[2]-a.item[2]);
    visibleOrder=matches;
    if(target!==null) offset=Math.floor(Math.max(0,matches.findIndex(row=>row.index===target))/20)*20;
    if (offset >= matches.length) offset = Math.max(0,Math.floor((matches.length-1)/20)*20);
    report.hidden=true;
    none.hidden=matches.length>0 || filters.hidden;
    if(!none.hidden){
      const completed=position.mode==="pending" && !pattern && entries.some(row=>inScope(row) && matchesMode(row,"ok"));
      emptyMessage.textContent=completed?l(saidGermanCopy["studio.all_assigned_dubs_in_this_selection_are_reviewed_"],"All assigned dubs in this selection are reviewed."):
        l(saidGermanCopy["studio.no_matching_videos_"],"No matching videos.");
    }
    jumpForm.hidden=matches.length<=20;
    prev.hidden=next.hidden=count.hidden=!none.hidden;
    jump.max=Math.ceil(matches.length/20);
    jump.value=offset/20+1;
    pages.textContent="/ "+jump.max;
    Object.assign(position, {offset, query: search.value});
    count.textContent = matches.length ? (offset + 1) + " – " + Math.min(offset + 20, matches.length) +
      saidGermanCopy["studio.control_4"] + matches.length : saidGermanCopy["studio.control_5"];
    prev.disabled = offset === 0;
    next.disabled = offset + 20 >= matches.length;
    footer.update(offset/20+1,Math.ceil(matches.length/20));
    list.replaceChildren(...matches.slice(offset, offset + 20).map(({item, index, location}) =>
      location ? audioEntry(item,location) : key==="video" && item[3] ? videoEntry(item,index,null,index===target) : el("li", {}, icon(key === "video" ? "chapters" : "takes"),
        el("div", {}, el("strong", {}, item[0]), el("small", {}, item[1],
          key === "video" && [item[1] && " · ",l(saidGermanCopy["studio.bink_tracks_"],"Bink tracks ")+item[2]]),
          key==="video" && !enabled && el("small",{className:"missing-preview"},l(saidGermanCopy["studio.index_only_no_local_preview_linked"],"Index only · No local preview linked"))),
        enabled && el("a", {href: url("studio:" + key + ":" + index),
          onclick: () => { position.item = index; }}, "Demo ansehen", icon("arrow")))));
  }
  const pager=el("div",{className:"section-head index-pager"},prev,count,jumpForm,next);
  const footer=pageTail(pager,prev,next);
  panel.append(el("div",{className:"section-head movie-heading"},el("h2", {}, label || names[key]),tools),
    el("p", {className: "muted"}, key === "banks" ? saidGermanCopy["studio.control_6"]
      : !enabled ? saidGermanCopy["studio.control_7"] : saidGermanCopy["studio.control_8"]),
    resumeMovie, filters, search, pager, none, list,footer);
  request(endpoint + "/sandbox-names/" + key).then(async rows => {
    if(disposed) return;
    const locations=key==="audio"?await audioLocations(rows):[];
    if(disposed) return;
    if(locations.some(Boolean)) panel.querySelector(".muted").textContent=l(
      saidGermanCopy["studio.choose_a_track_to_listen_changing_tracks_in_the_same"],
      "Choose a track to listen. Changing tracks in the same video keeps the playhead.");
    filters.hidden=key!=="video" || !rows.some(row=>row[3]);
    tools.hidden=filters.hidden;
    if(key==="video" && filters.hidden && (position.trackFilter || position.mode && position.mode!=="all")){
      tracks.value=position.trackFilter="";
      position.mode="all";
      panel.querySelector(".muted").textContent=l(saidGermanCopy["studio.no_preview_linked_dub_filters_unavailable_showing_al"],
        "No preview linked. Dub filters unavailable. Showing all index entries.");
    }
    stillControl.hidden=filters.hidden || !rows.some(row=>row[3] && !row[3].live);
    if(!filters.hidden && panel.isConnected){
      position.videoRows=rows;
      search.placeholder=l(saidGermanCopy["studio.video_or_dub_filename"],"Video or dub filename");
      search.title=l(saidGermanCopy["studio.quick_access_ctrl_k_and_dub_"],"Quick access · Ctrl+K and dub:");
      position.list??=window.matchMedia("(max-width: 640px)").matches;
      paintLayout();
      resize.observe(list);
    }
    if(!filters.hidden) panel.querySelector(".muted").textContent=
      rows.some(row=>row[3]?.live)?l(saidGermanCopy["studio.mp4_for_seeking_live_bk2_from_the_start_dubs_stay_in"],"MP4 for seeking · Live BK2 from the start · Dubs stay in this tab"):
      l(saidGermanCopy["studio.select_a_bk2_to_play_its_existing_local_mp4_source_f"],
        "Select a BK2 to play its existing local MP4. Source files stay unchanged.");
    if(key==="video" && !enabled && rows.some(row=>!row[3])) {
      const note=panel.querySelector(".muted");
      const help=l(saidGermanCopy["studio.for_entries_without_a_preview_link_the_matching_mp4_"],
        "For entries without a preview, link the matching MP4 export folder at startup.");
      note.textContent=filters.hidden ? help : note.textContent+" "+help;
    }
    entries = rows.map((item, index) => ({item,index,location:locations[index],
      text:(item.slice(0,3).join(" ")+(locations[index]?" ID "+locations[index].info.id:"")).toLowerCase()}));
    paintResume();
    draw();
    if(key==="video" && position.focusFilter && panel.isConnected){
      delete position.focusFilter;
      const target=filters.hidden ? panel.querySelector(".muted") :
        position.trackFilter && position.mode==="all" ? tracks : filters.querySelector('[aria-pressed="true"]');
      if(filters.hidden) target.tabIndex=-1;
      target.focus({preventScroll:true});
      target.scrollIntoView({block:"center",behavior:"instant"});
    }
    if(key==="audio" && position.returnTrack && panel.isConnected){
      const {movieIndex,n}=position.returnTrack;
      delete position.returnTrack;
      const target=list.querySelector('[data-audio-track="'+movieIndex+'-'+n+'"]');
      if(target){target.focus({preventScroll:true});target.scrollIntoView({block:"center"});}
    }
    if (position.item != null && panel.isConnected) {
      if (document.activeElement === document.body) list.querySelector('a[href$=":' + position.item + '"]')?.focus();
      position.item = null;
    }
  }).catch(() => { count.textContent = saidGermanCopy["studio.control_9"]; });
  return panel;
}

// Audition only: overlapping Hann grains shift pitch without moving the selection endpoints.
function variant(base, alternate, edit) {
  const rate = base.sampleRate, start = Math.round(edit.start * rate);
  const end = Math.min(base.length, Math.round(edit.end * rate));
  const result = new AudioBuffer({length: base.length, numberOfChannels: base.numberOfChannels, sampleRate: rate});
  const hop = Math.round(rate * .024), ratio = 2 ** (edit.pitch / 12);
  const fade = Math.max(1, Math.min(rate * .012, (end - start) / 2));
  for (let c = 0; c < base.numberOfChannels; c++) {
    const input = (edit.infill ? alternate : base).getChannelData(c);
    const out = result.getChannelData(c);
    out.set(base.getChannelData(c));
    for (let i = start; i < end; i++) {
      let sample = 0;
      const anchor = Math.floor(i / hop) * hop;
      for (let center = anchor; center <= anchor + hop; center += hop) {
        const at = Math.min(end - 1, Math.max(start, center + (i - center) * ratio));
        const lo = Math.floor(at), fraction = at - lo;
        const value = input[lo] + (input[Math.min(lo + 1, end - 1)] - input[lo]) * fraction;
        sample += value * (.5 + .5 * Math.cos(Math.PI * (i - center) / hop));
      }
      out[i] += (sample - out[i]) * Math.min(1, (i - start) / fade, (end - 1 - i) / fade);
    }
  }
  return result;
}

function waveform(canvas, buffer, start, end) {
  const data = buffer.getChannelData(0), ctx = canvas.getContext("2d");
  const step = (end - start) * buffer.sampleRate / canvas.width;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = getComputedStyle(canvas).color;
  for (let x = 0; x < canvas.width; x++) {
    const first = Math.floor(start * buffer.sampleRate + x * step);
    let low = 0, high = 0;
    for (let i = first; i < Math.min(first + step, data.length); i++) {
      low = Math.min(low, data[i]);
      high = Math.max(high, data[i]);
    }
    const half = canvas.height / 2;
    ctx.fillRect(x, half * (1 - high), 1, Math.max(1, (high - low) * half));
  }
}

export async function loadSample(endpoint,name,signal,context) {
  const response=await fetch(endpoint+"/sandbox-clip/"+name,{signal});
  if(!response.ok) throw new Error("Missing sample");
  return name.endsWith(".wav") ? context.decodeAudioData(await response.arrayBuffer()) : response.blob();
}

// Write the current A buffer before device resampling. No source tags or file paths.
export function takeWav(buffer,first,stop) {
  const {sampleRate:rate,numberOfChannels:channels,length}=buffer;
  if(![1,2].includes(channels) || !Number.isInteger(rate) || rate<8000 || rate>192000 ||
     !Number.isSafeInteger(length) || length>60*rate || !Number.isSafeInteger(first) ||
     !Number.isSafeInteger(stop) || first<0 || stop>length || stop<=first) throw Error("grid");
  const frames=stop-first,align=4*channels,size=frames*align;
  const bytes=new ArrayBuffer(58+size),view=new DataView(bytes);
  const u32=(at,n)=>view.setUint32(at,n,true);
  const u16=(at,n)=>view.setUint16(at,n,true);
  const tag=(at,id)=>{for(let i=0;i<4;i++) view.setUint8(at+i,id.charCodeAt(i));};
  tag(0,"RIFF"); u32(4,bytes.byteLength-8); tag(8,"WAVE");
  tag(12,"fmt "); u32(16,18); u16(20,3); u16(22,channels); u32(24,rate);
  u32(28,rate*align); u16(32,align); u16(34,32); u16(36,0);
  tag(38,"fact"); u32(42,4); u32(46,frames);
  tag(50,"data"); u32(54,size);
  let peak=0;
  for(let ch=0;ch<channels;ch++){
    const samples=buffer.getChannelData(ch);
    if(samples.length!==length) throw Error("grid");
    for(let i=first,p=58+ch*4;i<stop;i++,p+=align){
      const value=samples[i];
      if(!Number.isFinite(value)) throw Error("sample");
      peak=Math.max(peak,Math.abs(value));
      view.setFloat32(p,value,true);
    }
  }
  return {bytes,peak};
}

// Match said.core.wav_mark on the local Float32 take layout. Audio stays in the tab.
async function markTakeWav(bytes,settings) {
  const version=document.documentElement.dataset.saidVersion;
  if(!version) throw Error("version");
  const digest=async data=>new Uint8Array(await crypto.subtle.digest("SHA-256",data));
  const content_sha256=Array.from(await digest(bytes),v=>v.toString(16).padStart(2,"0")).join("");
  const raw=new TextEncoder().encode(JSON.stringify({
    schema:"said.render.v1",kind:"wav",said_version:version,content_sha256,settings
  }));
  const token=(await digest(raw)).slice(0,12);
  const packed=new Uint8Array(await new Response(new Blob([raw]).stream()
    .pipeThrough(new CompressionStream("deflate"))).arrayBuffer());
  if(raw.length>32768 || packed.length>16384) throw Error("mark");
  const n=bytes.byteLength,pcm=new DataView(bytes),offsets=[];
  let silent=true;
  for(let at=58;at<n && offsets.length<96;at+=4){
    const value=pcm.getUint32(at,true)&0x7fffffff;
    if(value) silent=false;
    if(value>=0x00800000 && value<0x3f800000) offsets.push(at);
  }
  const embedded=offsets.length===96;
  const size=21+packed.length+(embedded?12:0);
  const trail=new Uint8Array(8+size+(size&1)),info=new DataView(trail.buffer);
  trail.set([115,65,73,68]); // sAID
  info.setUint32(4,size,true);
  trail.set([83,87,77,49,embedded?2:silent?1:0],8); // SWM1
  trail.set(token,13);
  info.setUint32(25,packed.length,true);
  trail.set(packed,29);
  if(embedded) offsets.forEach((at,i)=>{
    const original=pcm.getUint8(at),bit=i&7;
    trail[29+packed.length+(i>>3)]|=(original&1)<<bit;
    pcm.setUint8(at,(original&254)|((token[i>>3]>>bit)&1));
  });
  pcm.setUint32(4,n+trail.length-8,true);
  return new Blob([bytes,trail],{type:"audio/wav"});
}

// Mix only the listening copy. The clean voice and the original stay available for comparison.
function audition(base,cues) {
  const audible=cues.filter(c=>c.level>0);
  if(!audible.length) return {buffer:base,gain:1};
  const channels=Math.max(base.numberOfChannels,...audible.map(c=>c.buffer.numberOfChannels));
  const result=new AudioBuffer({length:base.length,sampleRate:base.sampleRate,numberOfChannels:channels});
  let peak=1;
  for(let ch=0;ch<channels;ch++){
    const out=result.getChannelData(ch);
    out.set(base.getChannelData(ch%base.numberOfChannels));
    for(const cue of audible){
      const samples=cue.buffer.getChannelData(ch%cue.buffer.numberOfChannels);
      const offset=cueFrame(cue);
      for(let i=cue.trim;i<samples.length && i+offset<out.length;i++)
        out[i+offset]+=samples[i]*cue.level/100;
    }
    for(const sample of out) peak=Math.max(peak,Math.abs(sample));
  }
  if(peak>1) for(let ch=0;ch<channels;ch++){
    const data=result.getChannelData(ch);
    for(let i=0;i<data.length;i++) data[i]/=peak;
  }
  return {buffer:result,gain:1/peak};
}

// decodeAudioData resamples to the context rate. Inspect the reference first,
// including any padded RIFF metadata preceding the format chunk.
export function referenceFormat(bytes) {
  const view=new DataView(bytes);
  const u32=offset=>view.getUint32(offset,true);
  const u16=offset=>view.getUint16(offset,true);
  if(view.byteLength<12 || view.getUint32(0)!==0x52494646 || view.getUint32(8)!==0x57415645)
    throw Error("reference");
  const end=u32(4)+8;
  if(end>bytes.byteLength) throw Error("reference");
  let format, dataSize, dataOffset;
  for(let offset=12;offset+8<=end;){
    const tag=view.getUint32(offset),size=u32(offset+4),start=offset+8;
    if(start+size>end) throw Error("reference");
    if(tag===0x666d7420){
      if(format || size<16) throw Error("reference");
      const channels=u16(start+2),rate=u32(start+4),align=u16(start+12),width=u16(start+14);
      let type=u16(start),bits=width;
      if(size!==16 && (size<18 || u16(start+16)>size-18)) throw Error("reference");
      if(type===0xfffe){
        const tail=[0,0,16,0,128,0,0,170,0,56,155,113];
        if(size<40 || u16(start+16)<22 || tail.some((byte,i)=>view.getUint8(start+28+i)!==byte))
          throw Error("reference");
        const mask=u32(start+20);
        if(mask && mask!==(channels===1?4:3)) throw Error("reference");
        bits=u16(start+18)||width;
        type=u32(start+24);
      }
      if(![1,3].includes(type) || ![1,2].includes(channels) || rate<8000 || rate>192000 ||
         (type===3 ? ![32,64].includes(width) || bits!==width : ![8,16,24,32].includes(width)) ||
         bits>width || align!==channels*width/8 ||
         u32(start+8)!==rate*align) throw Error("reference");
      format={channels,rate,align,bits,width,encoding:type===3?"Float":"PCM"};
    } else if(tag===0x64617461){
      if(dataSize!==undefined) throw Error("reference");
      dataSize=size;
      dataOffset=start;
    }
    offset=start+size+(size&1);
  }
  if(!format || !dataSize || dataSize%format.align || dataSize>60*format.rate*format.align) throw Error("reference");
  return {...format,dataOffset,frames:dataSize/format.align};
}

const downmixed=new WeakSet();
function matchChannels(buffer,channels) {
  if(!channels || buffer.numberOfChannels===channels) return buffer;
  const result=new AudioBuffer({length:buffer.length,sampleRate:buffer.sampleRate,numberOfChannels:channels});
  const left=buffer.getChannelData(0);
  if(channels===2) {
    result.copyToChannel(left,0);
    result.copyToChannel(left,1);
  } else {
    downmixed.add(result);
    const right=buffer.getChannelData(1),out=result.getChannelData(0);
    for(let i=0;i<out.length;i++) out[i]=(left[i]+right[i])*.5;
  }
  return result;
}

// Normalize to the same float samples as said.review.audio before any rate conversion.
// Browser integer WAV decoders can otherwise scale positive PCM16 by 1/32767.
function nativeWav(bytes,spec,context) {
  const {channels,frames,rate,width,dataOffset,encoding}=spec;
  const reader=new DataView(bytes);
  const buffer=context.createBuffer(channels,frames,rate);
  const read=encoding==="Float" ? (width===32 ? p=>reader.getFloat32(p,true) : p=>reader.getFloat64(p,true)) :
    width===8 ? p=>(reader.getUint8(p)-128)/128 :
    width===16 ? p=>reader.getInt16(p,true)/32768 :
    width===24 ? p=>(reader.getUint16(p,true)|(reader.getInt8(p+2)<<16))/8388608 :
    p=>reader.getInt32(p,true)/2147483648;
  for(let ch=0;ch<channels;ch++){
    const output=buffer.getChannelData(ch);
    for(let i=0,p=dataOffset+ch*width/8;i<frames;i++,p+=spec.align){
      output[i]=read(p);
      if(!Number.isFinite(output[i])) throw Error("sample");
    }
  }
  return buffer;
}

async function decodeWav(file,context,channels,raw,format) {
  if(!file || file.size>24*1024**2) throw Error("size");
  const bytes=raw??await file.arrayBuffer(),header=new DataView(bytes);
  if(header.getUint32(0)!==0x52494646 || header.getUint32(8)!==0x57415645) throw Error("WAV");
  const spec=format??referenceFormat(bytes);
  const source=nativeWav(bytes,spec,context);
  if(spec.rate===context.sampleRate) return matchChannels(source,channels);
  // decodeAudioData can produce 88199 frames for exactly 2 s at 44.1 kHz.
  // Render the nearest whole target frame count directly from the float source.
  const count=Math.round(spec.frames*context.sampleRate/spec.rate);
  if(!count) throw Error("format");
  const render=new OfflineAudioContext(spec.channels,count,context.sampleRate);
  const node=render.createBufferSource();
  node.buffer=source;
  node.connect(render.destination);
  node.start();
  const decoded=await render.startRendering();
  if(decoded.numberOfChannels!==spec.channels || decoded.length!==count) throw Error("format");
  return matchChannels(decoded,channels);
}

// The processor receives isolated PCM, never filenames, the video or the effects bus.
function voicePacket(buffer) {
  const {bytes}=takeWav(buffer,0,buffer.length);
  const raw=new Uint8Array(bytes,58);
  const parts=[];
  for(let i=0;i<raw.length;i+=24576) parts.push(btoa(String.fromCharCode(...raw.subarray(i,i+24576))));
  return {channels:buffer.numberOfChannels,rate:buffer.sampleRate,audio:parts.join("")};
}

function markedTake(bytes){
  const view=new DataView(bytes);
  if(bytes.byteLength<12 || view.getUint32(0)!==0x52494646 || view.getUint32(8)!==0x57415645)return false;
  for(let i=12;i+8<=bytes.byteLength;){
    if(view.getUint32(i)===0x73414944)return true;
    const size=view.getUint32(i+4,true);
    i+=8+size+(size&1);
  }
  return false;
}

async function projectVoice(request,bytes,declared,inspect=false){
  if(!declared && !markedTake(bytes))return {state:"unknown"};
  const parts=[],raw=new Uint8Array(bytes);
  for(let i=0;i<raw.length;i+=24576)parts.push(btoa(String.fromCharCode(...raw.subarray(i,i+24576))));
  const data=await request("/api/sound-studio",{action:inspect?"voice_origin":"voice_take",
    wav:parts.join(""),declared_ai:declared});
  if(data.problem || !data.state)throw Error(data.problem||"voice_input");
  return data;
}

export async function finalVoiceFile(file,request,declared=false,original=null){
  if(!voicePreference() || !file || !request || file.ref || file.size>24*1024**2 || !/\.wav$/i.test(file.name))return file;
  if(original && original!==file){
    const parent=await projectVoice(request,await original.arrayBuffer(),false,true);
    if(!["ai","unknown"].includes(parent.state))return file;
    declared=declared || parent.state==="ai";
  }
  const data=await projectVoice(request,await file.arrayBuffer(),declared);
  if(!data.wav)return file;
  return new File([Uint8Array.from(atob(data.wav),c=>c.charCodeAt(0))],file.name,{type:"audio/wav"});
}

async function voiceBuffer(result,source){
  const r=result.report;
  if(r?.frames!==source.length || r.rate!==source.sampleRate || r.channels!==source.numberOfChannels)throw Error("grid");
  const raw=Uint8Array.from(atob(result.audio),v=>v.charCodeAt(0));
  if(raw.length!==4*r.frames*r.channels || await fingerprint(raw.buffer)!==r.output_sha256)throw Error("hash");
  const out=new AudioBuffer({length:r.frames,numberOfChannels:r.channels,sampleRate:r.rate});
  const pcm=new DataView(raw.buffer);
  for(let c=0;c<r.channels;c++){
    const channel=out.getChannelData(c);
    for(let i=0;i<r.frames;i++)channel[i]=pcm.getFloat32((i*r.channels+c)*4,true);
  }
  return out;
}

export function studio(options) {
  if(!options.standalone) return takeEditor(options);
  const panel=el("div");
  let current;
  function replaceTake(){
    current?.dispose();
    current=takeEditor({...options,replaceTake});
    panel.replaceChildren(current.panel);
  }
  replaceTake();
  return {panel,hasLocalTake:()=>options.standalone && drafts.get(options.sandbox)?.has("local-take"),
    dispose:()=>current.dispose()};
}

function takeEditor({sandbox, standalone=false, replaceTake, soundStudio=false, plan, returnDemo, endpoint, key, ordinal, request, t, workspace=""}) {
  const l=(de,en)=>document.documentElement.lang==="de"?de:en;
  const panel = el("section", {className: "studio stack"});
  const status = el("p", {role: "status"}, standalone?"":"Lade lokale Vorschau …");
  const heading = el("h2", {tabIndex: -1}, "Take-Editor", key === "take" && /^[0-9a-f]{8}$/.test(ordinal)
    && " · #" + String(parseInt(ordinal, 16) + 1).padStart(6, "0"));
  const fileLabel = el("small", {className: "studio-file"});
  if (Object.hasOwn(sandbox.index, key) && /^\d+$/.test(ordinal)) {
    request(endpoint + "/sandbox-names/" + key).then(rows => {
      const row = rows[Number(ordinal)];
      if (row && !custom && !disposed) fileLabel.textContent = "Index · " + row[0] + " · " + row[1];
    }).catch(() => { if(!custom && !disposed) fileLabel.textContent = saidGermanCopy["studio.control_10"]; });
  }
  panel.append(heading, fileLabel, el("p", {className: "studio-note"},
    standalone ? l(saidGermanCopy["studio.local_preview_in_this_tab_save_edits_before_reloadin"],"Local preview in this tab. Save edits before reloading.") :
    saidGermanCopy["studio.control_11"]), status);
  const controller = new AbortController();
  const video = el("video", {muted: true, playsInline: true, preload: "auto", "aria-label": saidGermanCopy["studio.control_12"]});
  const precise=seconds=>clock(seconds,(standalone || sandbox.screen) && Math.round(seconds*1000)%10 ? 3 : 2);
  const spectrum = spectrogram(t, precise);
  let context=standalone ? null : new OfflineAudioContext(1,1,22050);
  let reference;
  const formatLabel=el("small",{className:"take-format",role:"status"});
  const downmixNote=el("small",{className:"take-downmix",hidden:true});
  if(standalone) fileLabel.after(formatLabel,downmixNote);
  const channelLabel=n=>n===1?"Mono":n===2?"Stereo":n+" ch";
  function describeFormat(output) {
    if(!standalone || !context || !mix) return;
    const source=reference ? l(saidGermanCopy["studio.source"],"Source")+" · "+reference.encoding+" "+reference.bits+" Bit" :
      l(saidGermanCopy["studio.no_source_default"],"No source · Default");
    const channels=mix.numberOfChannels;
    const folded=[downmixed.has(dub) && l(saidGermanCopy["studio.dub"],"Dub"),downmixed.has(alternate) && l(saidGermanCopy["studio.alternate"],"Alternate"),
      cues.some(c=>downmixed.has(c.buffer)) && "FX"].filter(Boolean);
    downmixNote.hidden=!folded.length;
    downmixNote.textContent=folded.join(", ")+l(saidGermanCopy["studio._stereo_mixed_to_mono_out_of_phase_sounds_can_cancel"],
      " · Stereo mixed to mono. Out-of-phase sounds can cancel.");
    const label=source+" · "+context.sampleRate+" Hz · "+channelLabel(channels);
    formatLabel.textContent=label+(output?.outputRate && (output.outputRate!==context.sampleRate || output.outputChannels!==channels) ?
      l(saidGermanCopy["studio._browser_output_"]," | Browser output · ")+output.outputRate+" Hz · "+channelLabel(output.outputChannels) : "");
  }
  let clip, custom = false, active, original, dub, alternate, mix, duration, from, to, start, end;
  let disposed = false, position = 0, zoom = false, drag = null, lastTrack = "A";
  if (!drafts.has(sandbox)) drafts.set(sandbox, new Map());
  // Chapter links address regions of the same screen clip, not distinct takes.
  const screen=sandbox.screen;
  const store=drafts.get(sandbox), id=screen?"screen":[key,ordinal].join(":");
  let edits=store.get(id)||[];
  const settingsKey=screen?"screen-state":"settings:"+id;
  // Screen chapters share a clip. Game takes have independent selections and
  // must not retain audio undo stacks just because someone browsed a take.
  const state=!standalone && (store.get(settingsKey)||(screen?{past:[],future:[]}:{}));
  if(screen) store.set(settingsKey,state);
  let past=state?.past??[], future=state?.future??[];
  const clips=el("div",{className:"row clip-picks"});
  const chapters=screen?.markers??[saidGermanCopy["studio.example_chapter"],saidGermanCopy["studio.example_chapter_2"],saidGermanCopy["studio.example_chapter_3"]].map((title,i)=>({
    title,start_ms:i*4000,end_ms:(i+1)*4000
  }));
  function selectChapter(i){
    const row=chapters[i];
    if(!row || !Number.isFinite(row.start_ms) || !Number.isFinite(row.end_ms) ||
       row.start_ms<0 || row.end_ms-row.start_ms<50 || row.end_ms>Math.round(duration*1000)){
      status.textContent=document.documentElement.lang==="de"?
        saidGermanCopy["studio.control_13"]:"Chapter outside preview or too short.";
      return;
    }
    select(row.start_ms/1000,row.end_ms/1000);
  }
  const undo = button(t("editUndo"), () => restore(past, future), {title: "Ctrl + Z"});
  const redo = button(t("editRedo"), () => restore(future, past), {title: "Ctrl + Y"});
  const pause = button("Pause", () => sound.togglePause(), {disabled: true});
  let cues=store.get("fx:"+id)??[],selected=0,openStudio,adding=false,modal;
  const route=location.hash;
  const currentTake=()=>!disposed && panel.isConnected && route===location.hash &&
    (!standalone || !!panel.closest("dialog[open]"));
  const lanes=el("div",{className:"fx-lanes"});
  const fxCursor=el("i",{className:"fx-cursor"});
  const fxPanel=el("div",{className:"wave-board fx-board",hidden:true},el("strong",{},"FX"),lanes);
  const automatic=standalone && soundStudio ? foleyInputs(sandbox) : null;
  const fxStatus=el("small",{role:"status",className:"foley-status",hidden:true});
  const info=el("small",{role:"status"});
  const headroom=el("small");
  const cueName=el("strong");
  const cueTime=el("input",{type:"number",min:"0",step:".001"});
  const level=el("input",{type:"range",min:"0",max:"200",step:"1"});
  const amount=el("output");
  const peak=el("input",{type:"checkbox"});
  const peakHint=el("small");
  const peakOption=el("label",{className:"inline"},peak,l(saidGermanCopy["studio.align_peak"],"Align peak"));
  const contact=el("input",{type:"checkbox"});
  const snap=el("label",{className:"inline"},contact,l(saidGermanCopy["studio.align_impact"],"Align impact"));
  const dry=el("input",{type:"checkbox",onchange:()=>{sound.stop();rebuild();paint();}});
  const fxEdit=el("div",{className:"fx-edit row",hidden:true},cueName,
    field(l(saidGermanCopy["studio.position_s_"],"Position (s)"),cueTime),
    el("label",{className:"inline"},l(saidGermanCopy["studio.level"],"Level"),level,amount),snap,peakOption,peakHint,
    button(l(saidGermanCopy["studio.at_selection"],"At selection"),()=>move(start*1000)),
    button(l(saidGermanCopy["studio.repeat_effect"],"Repeat effect"),()=>{
      const c=cues[selected];
      add({...c,ms:c.ms+Math.ceil((c.buffer.length-c.trim)*1000/c.buffer.sampleRate)});
    }),button(l(saidGermanCopy["studio.remove_from_take"],"Remove from take"),()=>change(()=>cues.splice(selected,1))),
    el("label",{className:"inline"},dry,l(saidGermanCopy["studio.mute_fx"],"Mute FX")),headroom);
  const localFx=el("input",{type:"file",accept:".wav,audio/wav",hidden:true,onchange:async()=>{
    const file=localFx.files[0];
    localFx.value="";
    if(file) await insert({label:file.name,at_ms:Math.round(start*1000)},file);
  }});
  const localAdd=button([icon("projects"),l(saidGermanCopy["studio.sound_effect_from_wav"],"Sound effect from WAV")],()=>localFx.click());
  const studioAdd=button([icon("brand"),l(saidGermanCopy["studio.open_sound_studio"],"Open sound studio")],async()=>{
    sound.stop();
    try {
      openStudio??=(await import("./sound-studio.js")).soundStudio(request,{onEffect:insert,workspace});
      if(currentTake()) {
        openStudio();
        modal=document.querySelector("dialog.sound-studio[open]");
      }
    } catch { info.textContent=l(saidGermanCopy["studio.sound_studio_unavailable_"],"Sound studio unavailable."); }
  },{hidden:!soundStudio});
  let draftBusy=false,inputHashes;
  const draftNote=el("small",{role:"status"});
  const encode=buffer=>takeWav(buffer,0,buffer.length).bytes;
  function decodeEffect(bytes,decoder=context,ref=reference) {
    const spec=referenceFormat(bytes);
    if(spec.encoding!=="Float" || spec.width!==32 || spec.rate!==decoder.sampleRate ||
       spec.dataOffset!==58 || spec.frames*spec.align+58!==bytes.byteLength ||
       (ref && spec.channels!==ref.channels)) throw Error("draft");
    return nativeWav(bytes,spec,decoder);
  }
  async function draftAction(file) {
    if(!currentTake() || !standalone || !custom || !inputHashes || adding || draftBusy || modal?.open) return;
    const owner=dub, prior=mix;
    if(pendingFinish){draftNote.textContent=l(saidGermanCopy["studio.wait_for_voice_processing_"],"Wait for voice processing.");return;}
    draftBusy=panel.inert=true;
    sound.stop();
    draftNote.textContent=l(saidGermanCopy["studio.checking_edit_file_"],"Checking edit file …");
    try {
      if(file) {
        const edit=await unpackDraft(file,inputHashes,duration,decodeEffect,
          state=>renderMix(state.edits,state.cues,state.dry).buffer,encode);
        if(edit.voice?.reference && (!roleFile.files[0] || await fingerprint(await roleFile.files[0].arrayBuffer())!==edit.voice.reference))throw Error("sources");
        if(!currentTake() || owner!==dub || prior!==mix) return;
        for(const c of edit.cues) if(c.folded) downmixed.add(c.buffer);
        clearFinish();
        future.length=0;
        restore([edit],past);
        restoreRecipe(edit.voice);
        if(autoVoice || edit.voice?.active)queueMicrotask(finishVoice);
        if(past.length>50) past.shift();
        draftNote.textContent=l(saidGermanCopy["studio.edits_restored_undo_returns_to_the_previous_state_"],
          "Edits restored. Undo returns to the previous state.");
      } else {
        const blob=await packDraft(inputHashes,snapshot(),duration,priorVoice??prior,encode,downmixed,voiceRecipe());
        if(!currentTake() || owner!==dub || prior!==mix) return;
        download(blob,"SAID-"+inputHashes[1].slice(0,12)+".saidtake");
        draftNote.textContent=polish?l(saidGermanCopy["studio.edits_and_voice_settings_saved_keep_the_raw_take_and"],
          "Download requested for edits and voice settings. Keep the raw take and reference."):
          l(saidGermanCopy["studio.edit_file_download_requested_"],"Edit file download requested.");
      }
    } catch(error) {
      draftNote.textContent=error.message==="sources" ?
        l(saidGermanCopy["studio.wav_files_do_not_match_the_saved_roles_"],"WAV files do not match the saved roles.") :
        error.message==="mix" ? l(saidGermanCopy["studio.audition_differs_from_saved_audio_"],"Audition differs from saved audio.") :
        error.message==="size" ? l(saidGermanCopy["studio.effects_exceed_128_mib_"],"Effects exceed 128 MiB.") :
        l(saidGermanCopy["studio.edit_file_invalid_or_unavailable_"],"Edit file invalid or unavailable.");
    } finally {
      draftBusy=panel.inert=false;
      if(currentTake()) (file?loadDraft:saveDraft).focus({preventScroll:true});
    }
  }
  const draftInput=el("input",{type:"file",accept:".saidtake",hidden:true,onchange:()=>{
    const file=draftInput.files[0];
    draftInput.value="";
    if(file) draftAction(file);
  }});
  const saveDraft=button(l(saidGermanCopy["studio.save_edits"],"Save edits"),()=>draftAction());
  const loadDraft=button(l(saidGermanCopy["studio.load_edits"],"Load edits"),()=>draftInput.click());
  const draftTools=standalone && el("div",{className:"stack take-draft"},
    el("div",{className:"row"},sandbox.generated && button(l("KI-Rohaufnahme sichern","Save raw AI take"),()=>{
      if(inputHashes?.[1] && selectedFiles?.[2]===sandbox.recording)
        download(sandbox.recording,"SAID-"+inputHashes[1].slice(0,12)+".wav");
    }),saveDraft,loadDraft,draftInput),
    sandbox.generated && el("small",{},l("Zum Fortsetzen Rohaufnahme und Schnitt mit derselben Kennung aufbewahren.",
      "Keep both the raw recording and the edit file with the same ID to resume.")),
    el("small",{},l(saidGermanCopy["studio.includes_variants_and_effect_audio_reopen_with_the_s"],
      "Includes variants and effect audio. Reopen with the same voice WAVs. Video stays separate.")),draftNote);
  function download(blob,name) {
    const url=URL.createObjectURL(blob);
    try {el("a",{href:url,download:name}).click();}
    finally {setTimeout(()=>URL.revokeObjectURL(url),30000);}
  }
  const exportFormat=el("small",{}),exportStatus=el("small",{role:"status"});
  let polish=null,priorVoice=null,wasFinished=false,pendingFinish=false,finishGeneration=0,sourceRate;
  const finishStatus=el("small",{role:"status"});
  const aiTake=el("input",{type:"checkbox",name:"final-ai"});
  let autoVoice=false,sourceModels=[],voiceOrigin="unknown",autoFailed=false;
  const check=(on=false)=>el("input",{type:"checkbox",checked:on});
  const space=check(true), match=check(), adapt=check(), warmth=check();
  const lavaChoice=el("option",{value:"lava",disabled:true},l(saidGermanCopy["studio.lavasr_v2_fast"],"LavaSR v2 · fast"));
  const mossChoice=el("option",{value:"moss",disabled:true},"MOSS");
  const neural=el("select",{className:"voice-restoration"},
    el("option",{value:"off"},l(saidGermanCopy["studio.no_restoration"],"No restoration")),lavaChoice,mossChoice);
  const roleFile=el("input",{type:"file",accept:".wav,audio/wav"});
  let pendingRecipe=null;
  function needsFinish(){
    return !!pendingRecipe || (autoVoice && (!polish || autoFailed));
  }
  function voiceRecipe(){
    if(pendingRecipe)return {...pendingRecipe};
    if(!polish && voiceOrigin!=="ai" && !autoVoice)return null;
    return {active:!!polish || autoVoice,automatic:autoVoice,match:match.checked,room:space.checked,
      texture:warmth.checked,adaptive:adapt.checked,model:neural.value,reference:polish?.reference??null};
  }
  function restoreRecipe(v){
    pendingRecipe=v?.active && !wasFinished ? {...v}:null;
    if(!v || wasFinished)return;
    if(pendingRecipe)discardVoice.hidden=false;
    autoVoice=v.active && v.automatic && ["unknown","ai"].includes(voiceOrigin);
    if(!v.reference)roleFile.value="";
    match.checked=v.match;
    space.checked=v.room;
    warmth.checked=v.texture;
    adapt.checked=v.adaptive;
    neural.value=v.model;
    voiceBox.open=v.active;
  }
  const option=(box,title)=>el("label",{className:"inline"},box,title);
  const processVoice=button(l(saidGermanCopy["studio.process_voice"],"Process voice"),finishVoice,{className:"primary"});
  const discardVoice=button(l(saidGermanCopy["studio.remove_processing"],"Remove processing"),()=>{
    pendingRecipe=null;
    autoVoice=autoFailed=false;
    discardVoice.hidden=true;
    aiTake.checked=false;
    clearFinish();
    finishStatus.textContent=l(saidGermanCopy["studio.processing_removed"],"Processing removed");
    processVoice.focus();
  },{hidden:true});
  const beforeVoice=button(l(saidGermanCopy["studio.before"],"Before"),()=>play("P"),{disabled:true,"aria-pressed":"false"});
  const afterVoice=button(l(saidGermanCopy["studio.after"],"After"),()=>play("A"),{disabled:true,"aria-pressed":"false"});
  const voiceOptions=el("fieldset",{className:"stack"},
    el("legend",{},l(saidGermanCopy["studio.isolated_speech_only"],"Isolated speech only")),
    option(match,l(saidGermanCopy["studio.match_the_role_reference"],"Match the role reference")),
    field(l(saidGermanCopy["studio.separate_role_reference_wav_at_24_khz_or_higher"],"Separate role reference · WAV at 24 kHz or higher"),roleFile),
    el("small",{},l(saidGermanCopy["studio.matching_uses_the_original_if_no_separate_file_is_se"],
      "Matching uses the original if no separate file is selected. Use isolated speech from the same role without music or effects.")),
    option(space,l(saidGermanCopy["studio.short_room"],"Short room")),
    field(l(saidGermanCopy["studio.restore_missing_high_frequencies"],"Restore missing high frequencies"),neural),
    el("small",{},l(saidGermanCopy["studio.only_runs_at_a_detected_cutoff_disabled_models_are_n"],
      "Only runs at a detected cutoff. Disabled models are not configured.")),
    el("details",{},el("summary",{},l(saidGermanCopy["studio.fine_tuning"],"Fine tuning")),
      option(adapt,l(saidGermanCopy["studio.smooth_pitch_dependent_peaks"],"Smooth pitch-dependent peaks")),
      option(warmth,l(saidGermanCopy["studio.subtle_saturation"],"Subtle saturation"))));
  const voiceBox=el("details",{className:"voice-finish stack"},
    el("summary",{},l(saidGermanCopy["studio.voice_processing_before_and_after"],"Voice processing · Before and after")),
    el("small",{},l(saidGermanCopy["studio.said_processes_edited_speech_before_effects_the_wav_"],
      "SAID processes edited speech before effects. The WAV contains the result. To edit later, save the edits and keep the raw take and reference.")),
    voiceOptions,el("div",{className:"row"},processVoice,beforeVoice,afterVoice,discardVoice),finishStatus);
  const voiceKey=()=>JSON.stringify(edits.filter(e=>e.enabled).map(e=>[e.start,e.end,e.pitch,e.infill]));
  const sceneSource=el("input",{type:"file",accept:".wav",name:"scene-source"});
  const useClip=check();
  const clipOption=option(useClip,l(saidGermanCopy["studio.use_sound_from_the_loaded_video_mono_or_stereo"],"Use sound from the loaded video · mono or stereo"));
  const sceneDry=el("input",{type:"file",accept:".wav",name:"scene-dry"});
  const sceneFilter=check();
  const sceneMode=el("select",{name:"scene-mode"},
    el("option",{value:"pair"},l(saidGermanCopy["studio.isolated_speech_optional_exact_dry_reference"],"Isolated speech · optional exact dry reference")),
    el("option",{value:"mix"},l(saidGermanCopy["studio.mixed_audio_separate_dialogue_and_estimate_room"],"Mixed audio · separate dialogue and estimate room")),
    el("option",{value:"stem"},l(saidGermanCopy["studio.separated_dialogue_estimate_room_automatically"],"Separated dialogue · estimate room automatically")));
  const sceneInfo=el("small",{role:"status"}),sceneResults=el("div",{className:"stack"});
  let sceneRevision=0,sceneUrls=[];
  function invalidateScene(){
    ++sceneRevision;
    for(const a of sceneResults.querySelectorAll("audio"))a.pause();
    for(const url of sceneUrls)URL.revokeObjectURL(url);
    sceneUrls=[];
    sceneResults.replaceChildren();
    sceneInfo.textContent="";
  }
  controller.signal.addEventListener("abort",invalidateScene,{once:true});
  const separation=el("div",{hidden:true});
  let choice;
  async function prepareDialogue(){
    const {dialogueChoice}=await import("./sound-studio.js");
    if(!choice){
      choice=dialogueChoice(request,workspace,(_row,prev)=>{if(prev)invalidateScene();});
      separation.append(choice.box);
    }
    return choice.refresh(true);
  }
  const sceneRun=button(l(saidGermanCopy["studio.build_spatial_preview"],"Build spatial preview"),async()=>{
    if(sceneRun.disabled || !currentTake())return;
    invalidateScene();
    if(pendingFinish || needsFinish()){
      sceneInfo.textContent=l(saidGermanCopy["studio.finish_voice_processing_first_"],"Finish voice processing first.");
      return;
    }
    const automatic=sceneMode.value!=="pair";
    if(!automatic && polish?.report.settings.room && sceneDry.files.length){
      sceneInfo.textContent=l(saidGermanCopy["studio.turn_off_short_room_and_reprocess_the_voice_before_m"],"Turn off Short room and reprocess the voice before matching reverb.");
      voiceBox.open=true;
      return;
    }
    const fromVideo=sceneMode.value==="mix" && useClip.checked;
    let source=fromVideo?selectedFiles?.[0]:sceneSource.files[0]??selectedFiles?.[1];
    const dryFile=sceneDry.files[0];
    const revision=sceneRevision;
    if(fromVideo && (!source || source.size>128*1024**2)){
      sceneInfo.textContent=l(saidGermanCopy["studio.load_a_video_up_to_128_mib_or_select_a_wav_"],"Load a video up to 128 MiB or select a WAV.");
      return;
    }
    if(!fromVideo && (!source || (source.size+(automatic?0:dryFile?.size||0))>32*1024**2)){
      sceneInfo.textContent=l(saidGermanCopy["studio.select_isolated_original_speech_both_references_toge"],"Select isolated original speech. Both references together may use up to 32 MiB.");
      return;
    }
    sceneRun.disabled=true;
    sceneInfo.textContent=sceneMode.value==="mix"?
      l(saidGermanCopy["studio.separating_dialogue_locally_and_checking_room_acoust"],"Separating dialogue locally and checking room acoustics …"):
      l(saidGermanCopy["studio.checking_channel_movement_and_control_windows_"],"Checking channel movement and control windows …");
    try{
      let base=polish?.buffer??renderMix(edits,[],true).buffer,receipt=polish?.report??null;
      if(automatic && polish?.report.settings.room){
        const clean=polish.clean;
        const result=await renderFinish(clean,polish.ref,false);
        if(revision!==sceneRevision)return;
        base=await voiceBuffer(result,clean);
        receipt={...polish.report,...result.report};
      }
      if(fromVideo){
        const decoded=await new OfflineAudioContext(2,1,base.sampleRate).decodeAudioData(await source.arrayBuffer()).catch(()=>null);
        if(!decoded || decoded.numberOfChannels>2 || Math.abs(decoded.length-base.length)>base.sampleRate*.04)
          throw Error("scene_video");
        const aligned=new AudioBuffer({numberOfChannels:decoded.numberOfChannels,length:base.length,sampleRate:base.sampleRate});
        for(let c=0;c<decoded.numberOfChannels;c++)aligned.copyToChannel(decoded.getChannelData(c).subarray(0,base.length),c);
        source=new Blob([takeWav(aligned,0,aligned.length).bytes],{type:"audio/wav"});
      }
      const encodeFile=async file=>{
        const bytes=new Uint8Array(await file.arrayBuffer()),parts=[];
        for(let i=0;i<bytes.length;i+=24576)parts.push(btoa(String.fromCharCode(...bytes.subarray(i,i+24576))));
        return parts.join("");
      };
      const packet={action:"voice_scene",voice:voicePacket(base),source:await encodeFile(source),
        scene_mode:sceneMode.value,dry:!automatic && dryFile?await encodeFile(dryFile):null,
        filter:!automatic && sceneFilter.checked,finish:receipt};
      if(sceneMode.value==="mix"){
        packet.workspace=workspace;
        if(choice?.selected)packet.model=choice.selected.model;
      }
      if(revision!==sceneRevision)return;
      const result=await request("/api/sound-studio",packet,undefined,undefined,controller.signal);
      if(!currentTake() || revision!==sceneRevision)return;
      if(!result.wav)throw Error(result.problem);
      const wav=new Blob([Uint8Array.from(atob(result.wav),v=>v.charCodeAt(0))],{type:"audio/wav"});
      const {channels,pan,effects}=result.report;
      const mode=({room:l(saidGermanCopy["studio.reverb"],"Reverb"),filter:l(saidGermanCopy["studio.filter_response"],"Filter response"),echo:l("Echo","Echo"),
        saturation:l(saidGermanCopy["studio.saturation"],"Saturation"),distance:l(saidGermanCopy["studio.level_movement"],"Level movement"),
        moving_delay:l(saidGermanCopy["studio.moving_reflection"],"Moving reflection")})[effects.effect];
      const layout=({1:"Mono",2:"Stereo",6:"5.1",8:"7.1"})[channels];
      const sep=result.report.separation;
      sceneInfo.textContent=(sep?(sep.engine==="mdx23c"?"MDX23C":"TIGER DnR")+" · "+sep.device.toUpperCase()+" · ":"")+
        (effects.estimated?(effects.rt60_ms?l(saidGermanCopy["studio.estimated_decay_"],"Estimated decay · ")+effects.rt60_ms+" ms · ":
          effects.reflection_ms?l(saidGermanCopy["studio.estimated_echo_"],"Estimated echo · ")+effects.reflection_ms+" ms · ":
          l(saidGermanCopy["studio.reverb_uncertain_kept_dry_"],"Reverb uncertain, kept dry · ")):"")+
        layout+" · "+pan.confirmed+"/"+pan.active+l(saidGermanCopy["studio._windows_"]," windows · ")+
        (pan.moving?l(saidGermanCopy["studio.motion"],"Motion"):l(saidGermanCopy["studio.fixed_position"],"Fixed position"))+" · "+
        (mode??(effects.reason==="filter"?l(saidGermanCopy["studio.filter_skipped_to_protect_speech"],"Filter skipped to protect speech"):
          effects.reason==="tone"?l(saidGermanCopy["studio.effect_skipped_to_protect_tone"],"Effect skipped to protect tone"):
          l(saidGermanCopy["studio.no_verified_effect_applied"],"No verified effect applied")));
      const player=el("audio",{controls:true,preload:"metadata"});
      player.style.width="100%";
      const sources=[source,new Blob([takeWav(base,0,base.length).bytes],{type:"audio/wav"}),wav];
      sceneUrls=sources.map(f=>URL.createObjectURL(f));
      const choices=[l(saidGermanCopy["studio.source"],"Original"),l(saidGermanCopy["studio.before"],"Before"),l(saidGermanCopy["studio.spatial_preview"],"Spatial preview")].map((label,i)=>
        button(label,()=>{
          const time=player.currentTime,playing=!player.paused;
          choices.forEach((b,k)=>b.setAttribute("aria-pressed",String(k===i)));
          player.src=sceneUrls[i];
          player.currentTime=time;
          if(playing)player.play().catch(()=>{});
        },{"aria-pressed":String(i===2)}));
      player.src=sceneUrls[2];
      player.onplay=()=>sound.stop();
      sceneResults.append(el("div",{className:"row"},choices),player,
        button(l(saidGermanCopy["studio.save_spatial_track"],"Save spatial track"),()=>download(wav,"SAID-"+layout+".wav")));
    }catch(error){
      if(revision!==sceneRevision)return;
      sceneInfo.textContent=({
        scene_grid:l(saidGermanCopy["studio.match_both_originals_to_the_take_length_use_a_synchr"],"Match both originals to the take length. Use a synchronized mono dry reference."),
        scene_video:l(saidGermanCopy["studio.video_audio_unavailable_or_duration_mismatch_choose_"],"Video audio unavailable or duration mismatch. Choose a matching WAV."),
        scene_model:l(saidGermanCopy["studio.check_the_dialogue_model_download_and_runtime_or_use"],"Check the dialogue model download and runtime or use a separated track."),
        mdx_scene_size:l(saidGermanCopy["studio.mdx23c_needs_mono_or_stereo_up_to_30_seconds_for_roo"],"MDX23C needs mono or stereo up to 30 seconds for room preview."),
        scene_stereo:l(saidGermanCopy["studio.the_target_is_already_spatial_use_dry_mono_speech_"],"The target is already spatial. Use dry mono speech."),
        scene_layout:l(saidGermanCopy["studio.choose_a_wav_with_an_explicit_speaker_layout_"],"Choose a WAV with an explicit speaker layout."),
        scene_size:l(saidGermanCopy["studio.select_a_shorter_take_for_this_channel_count_"],"Select a shorter take for this channel count."),
        scene_unclear:l(saidGermanCopy["studio.ambiguous_position_use_isolated_speech_without_overl"],"Ambiguous position. Use isolated speech without overlapping voices.")
      })[error.message]??l(saidGermanCopy["studio.no_preview_created_check_wav_format_length_and_level"],"No preview created. Check WAV format, length and level.");
    }finally{sceneRun.disabled=false;}
  });
  const sceneBox=el("details",{className:"voice-scene stack"},
    el("summary",{},l(saidGermanCopy["studio.match_original_acoustics"],"Match original acoustics")),
    field(l(saidGermanCopy["studio.available_audio"],"Available audio"),sceneMode),separation,clipOption,
    el("small",{},l(saidGermanCopy["studio.select_a_matching_excerpt_or_use_the_linked_original"],
      "Select a matching excerpt or use the linked original. Only the new voice is exported. Browser playback may fold surround to stereo.")),
    field(l(saidGermanCopy["studio.original_with_acoustics_wav_up_to_7_1"],"Original with acoustics · WAV up to 7.1"),sceneSource),
    field(l(saidGermanCopy["studio.optional_for_effects_identical_dry_mono_original_in_"],"Optional for effects · identical dry mono original in sync"),sceneDry),
    option(sceneFilter,l(saidGermanCopy["studio.allow_filters_and_saturation_even_with_treble_loss"],"Allow filters and saturation even with treble loss")),
    sceneRun,sceneInfo,sceneResults);
  clipOption.hidden=true;
  useClip.onchange=()=>{
    invalidateScene();
    sceneSource.disabled=sceneMode.value==="mix" && useClip.checked;
  };
  sceneMode.onchange=()=>{
    separation.hidden=sceneMode.value!=="mix";
    if(!separation.hidden)void prepareDialogue().catch(()=>{sceneInfo.textContent=l(saidGermanCopy["studio.model_choice_unavailable_"],"Model choice unavailable.");});
    clipOption.hidden=sceneMode.value!=="mix" || !selectedFiles?.[0];
    if(clipOption.hidden)useClip.checked=false;
    useClip.onchange();
    for(const node of [sceneDry,sceneFilter]){
      node.disabled=sceneMode.value!=="pair";
      node.parentElement.hidden=node.disabled;
    }
  };
  for(const node of [sceneSource,sceneDry,sceneFilter])node.onchange=invalidateScene;
  function clearFinish(){
    ++finishGeneration;
    if(!polish)return;
    sound.stop();
    polish=priorVoice=null;
    lastTrack="A";
    beforeVoice.disabled=afterVoice.disabled=discardVoice.hidden=true;
    finishStatus.textContent=l(saidGermanCopy["studio.processing_removed"],"Processing removed");
    rebuild();
    paint();
  }
  voiceOptions.onchange=e=>{
    if(e.target===roleFile)match.checked=!!roleFile.files.length;
    clearFinish();
    if(autoVoice)void finishVoice();
  };
  voiceBox.ontoggle=async()=>{
    if(!voiceBox.open || voiceBox.dataset.checked)return;
    voiceBox.dataset.checked="1";
    if(wasFinished){
      voiceOptions.disabled=processVoice.disabled=true;
      finishStatus.textContent=l(saidGermanCopy["studio.this_wav_already_carries_a_processing_record_open_th"],
        "This WAV already carries a processing record. Open the unprocessed take.");
      return;
    }
    try{
      const state=await request("/api/sound-studio",{action:"voice_status"});
      if(!currentTake())return;
      mossChoice.disabled=!state.moss;
      lavaChoice.disabled=!state.lava;
      if(!state.audio){
        processVoice.disabled=true;
        finishStatus.textContent=l(saidGermanCopy["studio.install_the_said_audio_extra_first_"],"Install the SAID audio extra first.");
      }else if(!state.moss && !state.lava && !pendingFinish && !polish){
        finishStatus.textContent=l(saidGermanCopy["studio.restoration_models_are_unavailable_other_steps_are_a"],
          "Restoration models are unavailable. Other steps are available.");
      }
    }catch{delete voiceBox.dataset.checked;}
  };
  async function renderFinish(clean,ref,room){
    const data=await request("/api/sound-studio",{action:"voice_finish",voice:voicePacket(clean),
      reference:ref?voicePacket(ref):null,options:{room,moss:neural.value==="moss",
        input_rate:edits.some(e=>e.enabled && e.infill)?clean.sampleRate:sourceRate,
        lava:neural.value==="lava",adaptive:adapt.checked,texture:warmth.checked}},
      undefined,undefined,controller.signal);
    if(data.problem)throw Error(data.problem);
    return data;
  }
  async function finishVoice(){
    if(!currentTake() || wasFinished || pendingFinish || adding || draftBusy)return;
    const generation=++finishGeneration, key=voiceKey(), owner=dub;
    const valid=()=>currentTake() && finishGeneration===generation && key===voiceKey() && owner===dub;
    pendingFinish=processVoice.disabled=voiceOptions.disabled=true;
    finishStatus.textContent=l(saidGermanCopy["studio.processing_speech_"],"Processing speech …");
    try{
      const refFile=roleFile.files[0];
      let ref=null,reference=null;
      if(match.checked){
        if(!refFile)ref=original;
        else if(refFile.size<=24*1024**2){
          const bytes=await refFile.arrayBuffer(),spec=referenceFormat(bytes);
          reference=await fingerprint(bytes);
          if(spec && spec.rate>=24000)ref=await decodeWav(refFile,new OfflineAudioContext(spec.channels,1,spec.rate),null,bytes,spec);
        }
        if(!ref || ref.sampleRate<24000 || ref.duration>60)throw Error("voice_reference");
      }
      if(!valid())return;
      const clean=renderMix(edits,[],true).buffer;
      const data=await renderFinish(clean,ref,space.checked);
      const buffer=await voiceBuffer(data,clean);
      if(!valid())return;
      sound.stop();
      pendingRecipe=null;
      autoFailed=false;
      if(autoVoice)Object.assign(data.report,{automatic:true,origin:voiceOrigin==="ai"?"receipt":"declared",input_file_sha256:inputHashes[1]});
      polish={key,buffer,clean,report:data.report,reference,ref};
      lastTrack="A";
      rebuild();
      paint();
      beforeVoice.disabled=afterVoice.disabled=discardVoice.hidden=false;
      finishStatus.textContent=(autoVoice?l(saidGermanCopy["studio.automatic_"],"Automatic · "):"")+l(saidGermanCopy["studio.wav_export_includes_processing"],"WAV export includes processing")+
        (ref?" · EQ 65 %":"")+(data.report.weights?" · "+data.report.restoration+
          " · "+data.report.crossover_hz+" Hz":neural.value!=="off"?
          l(saidGermanCopy["studio._no_usable_cutoff_skipped_model"]," · No usable cutoff, skipped model"):"")+" · "+
        data.report.sibilant_frames+l(saidGermanCopy["studio._sibilant_frames"]," sibilant frames");
    }catch(error){
      if(valid() && (pendingRecipe || autoVoice)){autoFailed=true;discardVoice.hidden=false;}
      if(valid())finishStatus.textContent=error.message==="voice_reference"?
        l(saidGermanCopy["studio.choose_an_isolated_voice_wav_at_24_khz_or_higher_up_"],
          "Choose an isolated voice WAV at 24 kHz or higher up to 60 seconds, or turn off matching."):
        error.message==="lava_model"?
        l(saidGermanCopy["studio.lavasr_v2_failed_check_onnx_files_and_runtime_"],"LavaSR v2 failed. Check ONNX files and runtime."):
        error.message.startsWith("moss")?
        l(saidGermanCopy["studio.moss_failed_check_the_model_and_runtime_or_deselect_"],
          "MOSS failed. Check the model and runtime or deselect MOSS."):
        l(saidGermanCopy["studio.processing_failed_check_speech_level_and_audio_depen"],
          "Processing failed. Check speech level and audio dependencies. Previous state retained.");
    }finally{
      pendingFinish=processVoice.disabled=voiceOptions.disabled=false;
      if(currentTake() && generation===finishGeneration && key!==voiceKey()){
        finishStatus.textContent=l(saidGermanCopy["studio.edits_changed_process_again_"],"Edits changed. Process again.");
        if(autoVoice)queueMicrotask(finishVoice);
      }
    }
  }
  let exportGain=1;
  async function saveTake(selection,transfer=false) {
    if(!standalone || !custom || !currentTake() || !mix || adding || modal?.open) return;
    if(pendingFinish){exportStatus.textContent=l(saidGermanCopy["studio.wait_for_voice_processing_"],"Wait for voice processing.");return;}
    if(needsFinish()){
      voiceBox.open=true;
      exportStatus.textContent=l(saidGermanCopy["studio.complete_voice_processing_first_"],"Complete voice processing first.");
      return;
    }
    const rate=mix.sampleRate;
    const first=selection?Math.round(start*rate):0;
    const stop=selection?Math.min(mix.length,Math.round(end*rate)):mix.length;
    try {
      const {bytes,peak}=takeWav(mix,first,stop);
      const snapshot=mix;
      const blob=await markTakeWav(bytes,{
        workflow:"take",workflow_version:1,models:[...sourceModels,...(polish?.report.weights?[polish.report.restoration]:[])],sample_rate:rate,channels:mix.numberOfChannels,
        ...(polish?{voice_finish:polish.report}:wasFinished?{voice_finish:{inherited:true}}:{}),
        start_frame:first,stop_frame:stop,gain:exportGain,dry:dry.checked,
        edits:edits.filter(e=>e.enabled).map(e=>({start:e.start,end:e.end,pitch:e.pitch,infill:e.infill})),
        effects:(dry.checked?[]:cues).filter(c=>c.level>0).map(c=>({
          frame:cueFrame(c),trim:c.trim,level:c.level,frames:c.buffer.length
        }))
      });
      if(!panel.isConnected || !currentTake() || snapshot!==mix) return;
      if(transfer){
        sandbox.reviewMod(new File([blob],"remaster.wav",{type:"audio/wav"}));
        return;
      }
      download(blob,"SAID-A-"+rate+"Hz-"+first+"-"+stop+".wav");
      exportStatus.textContent=l(saidGermanCopy["studio.download_requested_"],"Download requested · ")+(stop-first)+" Frames"+
        l(saidGermanCopy["studio._render_record_included"]," · Render record included")+
        (peak>1?l(saidGermanCopy["studio._above_full_scale_check_levels_before_conversion_"],
          " · Above full scale. Check levels before conversion."):"");
    } catch {
      exportStatus.textContent=l(saidGermanCopy["studio.could_not_create_wav_check_selection_and_samples_"],
        "Could not create WAV. Check selection and samples.");
    }
  }
  const exportTools=standalone && el("fieldset",{className:"stack take-export"},
    el("legend",{},l(saidGermanCopy["studio.audition_a_float32_wav"],"Audition A · Float32 WAV")),exportFormat,
    el("div",{className:"row"},
      button(l(saidGermanCopy["studio.save_entire_take"],"Save entire take"),()=>saveTake(false)),
      button(l(saidGermanCopy["studio.save_selection"],"Save selection"),()=>saveTake(true)),
      sandbox.reviewMod && button(l(saidGermanCopy["studio.review_whole_take_for_mod"],"Review whole take for mod"),()=>saveTake(false,true),{className:"primary"})),
    el("small",{},l(saidGermanCopy["studio.dub_a_as_indicated_above_excludes_original_track_and"],
      "Dub A as indicated above. Excludes original track and listening padding.")),
    exportStatus);
  const fxTools=el("div",{className:"stack fx-tools"},
    el("div",{className:"row"},studioAdd,localAdd,localFx,
      el("small",{},l(saidGermanCopy["studio.use_authorised_effects_only_a_wav_starts_at_the_sele"],
        "Use authorised effects only. A WAV starts at the selection."))),fxEdit,info);
  async function fillGaps(input,raw){
    const owner=dub, before=mix, ref=sandbox.reference;
    const current=()=>currentTake() && owner===dub && before===mix && !cues.length &&
      !edits.length && !dry.checked && !modal?.open && !draftBusy && ref===sandbox.reference;
    const notice=text=>{fxStatus.hidden=false;fxStatus.textContent=text;};
    async function readTrack(url,expected) {
      if(!current()) throw Error();
      const response=await fetch(url,{signal:controller.signal,redirect:"error"});
      if(!response.ok) throw Error();
      const file=await response.blob();
      if(file.size>24*1024**2) throw Error();
      const bytes=await file.arrayBuffer();
      if(expected && await fingerprint(bytes)!==expected) throw Error();
      return decodeWav(file,context,expected?dub.numberOfChannels:null,bytes);
    }
    try {
      adding=localAdd.disabled=studioAdd.disabled=exportTools.disabled=draftTools.inert=true;
      const found=await smartFoley({input,raw,dub,original,ref,hashes:inputHashes,request,current,notice,video:input.video,
        readTrack,decode:file=>decodeWav(file,context,null)});
      if(!current()) throw Error();
      if(found.length){
        if(audition(dub,found).gain<1) throw Error();
        change(()=>{cues=found;selected=0;});
        notice((found.length===1 ? l(saidGermanCopy["studio.one_ai_effect_added_"],"One AI effect added.") :
          found.length+l(saidGermanCopy["studio._ai_effects_added_"]," AI effects added."))+
          l(saidGermanCopy["studio._compare_with_the_base_take_or_undo_"]," Compare with the base take or undo."));
      } else if(input.mode!=="off" && (input.video || input.scene || input.bed || input.mode!=="auto" || ref))
        notice(l(saidGermanCopy["studio.no_clear_gap_detected_take_unchanged_"],"No clear gap detected. Take unchanged."));
    } catch(error) {
      if(!currentTake()) return;
      notice(error.message==="model" ? l(saidGermanCopy["studio.small_sfx_is_not_configured_nothing_added_"],
        "Small-SFX is not configured. Nothing added.") :
        error.message==="visual" ? l(saidGermanCopy["studio.video_could_not_be_checked_reliably_maximum_60_secon"],
        "Video could not be checked reliably. Maximum 60 seconds. Nothing added.") :
        error.message==="bed" ? l(saidGermanCopy["studio.game_effects_at_the_cue_are_unknown_nothing_added_"],
        "Game effects at the cue are unknown. Nothing added.") :
        error.message==="context" ? l(saidGermanCopy["studio.audio_context_and_tracks_do_not_match_nothing_added_"],
        "Audio context and tracks do not match. Nothing added.") :
        l(saidGermanCopy["studio.check_interrupted_or_uncertain_nothing_added_"],"Check interrupted or uncertain. Nothing added."));
    } finally {
      adding=localAdd.disabled=studioAdd.disabled=exportTools.disabled=draftTools.inert=false;
    }
  }
  function maxMs(){return Math.max(0,Math.floor(duration*1000)-1);}
  function change(fn) {
    fxStatus.hidden=true;
    checkpoint();
    sound.stop();
    point(start);
    fn();
    selected=Math.max(0,Math.min(selected,cues.length-1));
    if(!custom) store.set("fx:"+id,cues);
    info.textContent="";
    rebuild();
    paint();
  }
  const minMs=c=>c.peak?Math.ceil((c.peak-.5)*1000/c.buffer.sampleRate):0;
  function move(value){
    const c=cues[selected],ms=Math.min(maxMs(),Math.max(minMs(c),Math.round(value)));
    if(!Number.isFinite(ms) || c.ms===ms) {cueTime.value=c.ms/1000;return;}
    change(()=>{c.ms=ms;});
  }
  function add(cue){
    if(cues.length>=16) {info.textContent=l(saidGermanCopy["studio.maximum_16_effects_per_take_"],"Maximum 16 effects per take.");return false;}
    if(cue.ms>maxMs()) {info.textContent=l(saidGermanCopy["studio.position_outside_the_take_"],"Position outside the take.");return false;}
    change(()=>{selected=cues.push(cue)-1;dry.checked=false;});
    return true;
  }
  async function insert(meta,file){
    if(!currentTake() || adding || (meta.url && !modal?.open)) throw Error("Editor unavailable");
    if(cues.length>=16){
      info.textContent=l(saidGermanCopy["studio.maximum_16_effects_per_take_"],"Maximum 16 effects per take.");
      if(meta.url) throw Error(info.textContent);
      return;
    }
    const owner=custom,sourceModal=file?null:modal;
    if(exportTools) exportTools.disabled=true;
    adding=localAdd.disabled=studioAdd.disabled=true;
    try {
      if(!file) {
        if(!/^[a-f0-9]{32}$/.test(meta.id) || meta.url!=="/api/sound-studio/"+meta.id+"/0.wav") throw Error();
        const response=await fetch(meta.url,{signal:controller.signal,redirect:"error"});
        if(!response.ok) throw Error();
        file=await response.blob();
      }
      const buffer=await decodeWav(file,context,reference?.channels);
      if(!currentTake() || custom!==owner || (sourceModal && !sourceModal.open)) throw Error();
      const ms=meta.at_ms;
      if(!Number.isSafeInteger(ms) || ms<0 || ms>maxMs()) {
        info.textContent=l(saidGermanCopy["studio.position_outside_the_take_"],"Position outside the take.");
        throw Error(info.textContent);
      }
      const anchor=Math.round((meta.contact_frames||0)*buffer.sampleRate/48000);
      if(anchor<0 || anchor>=buffer.length) throw Error();
      if(!add({buffer,name:meta.label,ms,level:100,anchor,trim:0})) throw Error(info.textContent);
      if(zoom && (ms/1000<from || ms/1000>=to)) select(0,duration);
      fxPanel.scrollIntoView({block:"nearest"});
    } catch(error) {
      info.textContent=error.message?.includes("Take")?error.message:l(saidGermanCopy["studio.cannot_load_effect_check_position_and_wav_mono_stere"],
        "Cannot load effect. Check position and WAV (mono/stereo, up to 60 s and 24 MiB).");
      if(!meta.url) return;
      throw error;
    } finally {
      if(exportTools) exportTools.disabled=false;
      adding=localAdd.disabled=studioAdd.disabled=false;
    }
  }
  cueTime.onchange=()=>move(cueTime.valueAsNumber*1000);
  level.oninput=()=>{amount.value=level.value+" %";};
  level.onchange=()=>change(()=>{cues[selected].level=level.valueAsNumber;});
  contact.onchange=()=>change(()=>{const cue=cues[selected];cue.trim=contact.checked?cue.anchor:0;cue.peak=0;});
  peak.onchange=()=>change(()=>{
    const c=cues[selected];
    c.peak=peak.checked?peakFrame(c.buffer):0;
    c.trim=0;
  });
  function inspectCue(index){
    selected=index;
    const c=cues[index];
    cueName.textContent=c.name;
    cueTime.min=minMs(c)/1000;
    cueTime.max=maxMs()/1000;
    const frame=standalone?peakFrame(c.buffer):0;
    peakOption.hidden=peakHint.hidden=!frame;
    peak.checked=!!c.peak;
    peak.disabled=Math.round(c.ms*c.buffer.sampleRate/1000)<frame;
    const earliest=minMs({...c,peak:frame})/1000;
    peakHint.textContent=earliest>maxMs()/1000 ? l(saidGermanCopy["studio.german_help"],saidGermanCopy["studio.english_help"]) :
      peak.disabled ? l(saidGermanCopy["studio.to_keep_the_lead_in_set_position_from_"],"To keep the lead-in, set position from ")+earliest.toFixed(3)+" s." :
      l(saidGermanCopy["studio.lead_in_preserved_"],"Lead-in preserved · ")+(frame/c.buffer.sampleRate*1000).toFixed(2)+" ms";
    cueTime.value=c.ms/1000;
    level.value=c.level;
    level.oninput();
    snap.hidden=!c.anchor;
    contact.checked=!!c.trim;
    lanes.querySelectorAll("button").forEach((b,i)=>b.setAttribute("aria-pressed",String(i===index)));
    const tail=(cueFrame(c)+c.buffer.length)/c.buffer.sampleRate;
    const clipped=tail>duration;
    if((cueFrame(c)+c.trim)/c.buffer.sampleRate>=listenTo() || tail<=listenFrom()){
      info.textContent=l(saidGermanCopy["studio.outside_the_audition_range_select_the_full_take_to_l"],
        "Outside the audition range. Select the full take to listen.");
      return;
    }
    info.textContent=clipped ? l(saidGermanCopy["studio.the_tail_extends_past_the_take_and_is_clipped_in_pre"],
      "The tail extends past the take and is clipped in preview.") : "";
  }
  function paintCues(){
    fxPanel.hidden=fxEdit.hidden=!cues.length;
    lanes.replaceChildren(fxCursor);
    if(!cues.length) {dry.checked=false;info.textContent="";return;}
    cues.forEach((c,i)=>{
      const lane=el("div",{className:"fx-lane"});
      const length=(c.buffer.length-c.trim)/c.buffer.sampleRate;
      const chip=button(c.name,()=>inspectCue(i),{title:c.name,"aria-label":c.name});
      const place=ms=>{
        const at=(cueFrame(c,ms)+c.trim)/c.buffer.sampleRate;
        chip.style.left="min("+percent(Math.max(from,at))+", calc(100% - 2.75rem))";
        lane.style.setProperty("--cue",percent(Math.max(from,ms/1000)));
        chip.style.width=Math.max(0,100*(Math.min(to,at+length)-Math.max(from,at))/(to-from))+"%";
      };
      const first=(cueFrame(c)+c.trim)/c.buffer.sampleRate;
      lane.hidden=chip.hidden=first>=to || first+length<=from;
      place(c.ms);
      lane.append(chip);
      lanes.append(lane);
      let moving;
      chip.onpointerdown=e=>{
        if(e.button!==0 || !e.isPrimary) return;
        inspectCue(i);
        sound.stop();
        chip.setPointerCapture(e.pointerId);
        moving={x:e.clientX,ms:c.ms,id:e.pointerId};
      };
      chip.onpointermove=e=>{
        if(moving?.id!==e.pointerId) return;
        moving.ms=Math.round(Math.max(minMs(c),from*1000,Math.min(maxMs(),to*1000-1,
          c.ms+1000*(to-from)*(e.clientX-moving.x)/lane.clientWidth)));
        cueTime.value=moving.ms/1000;
        place(moving.ms);
      };
      chip.onpointercancel=()=>{moving=null;place(c.ms);inspectCue(i);};
      chip.onpointerup=e=>{
        if(moving?.id!==e.pointerId) return;
        move(moving.ms);
        moving=null;
      };
      chip.onkeydown=e=>{
        if(!["ArrowLeft","ArrowRight"].includes(e.key)) return;
        e.preventDefault();
        inspectCue(i);
        move(c.ms+(e.key==="ArrowLeft"?-1:1)*(e.shiftKey?100:10));
        lanes.querySelectorAll("button")[i].focus({preventScroll:true});
      };
    });
    inspectCue(selected);
  }
  function snapshot() {
    return {start, end, pitch: pitch.value, infill: infill.checked, dry:dry.checked, cues:cues.map(c=>({...c})), edits: edits.map(edit => ({...edit}))};
  }
  function checkpoint() {
    past.push(snapshot());
    if (past.length > 50) past.shift();
    future.length = 0;
  }
  function restore(source, destination) {
    if (!source.length) return;
    fxStatus.hidden=true;
    destination.push(snapshot());
    const previous = source.pop();
    edits = previous.edits;
    cues=previous.cues??[];
    dry.checked=!!previous.dry;
    selected=Math.min(selected,Math.max(0,cues.length-1));
    if(!custom) store.set("fx:"+id,cues);
    pitch.value = previous.pitch;
    pitchText.textContent = pitch.value + " HT";
    infill.checked = previous.infill;
    lastTrack = "A";
    if (!custom) store.set(id, edits);
    rebuild();
    select(previous.start, previous.end);
    if (document.activeElement === document.body) heading.focus({preventScroll: true});
  }
  const playhead = el("div", {className: "playhead"});
  const markers = el("div", {className: "variant-marks", "aria-hidden": "true"});
  const selection = el("div", {className: "wave-selection"},
    el("i", {className: "edge left-edge"}), el("i", {className: "edge right-edge"}));
  const timer = el("output", {className: "studio-clock"}, clock(0));
  const current = el("small", {className: "selection-length"});
  let selectedFiles;
  const editTime = el("small",{className:"excerpt-time",hidden:true});
  function updateEditTime(a,b) {
    editTime.hidden=true;
    if(!standalone || !sandbox.recording || selectedFiles?.[2]!==sandbox.recording)return;
    let key;
    try{key=JSON.parse(sandbox.identity);}catch{return;}
    if(!Array.isArray(key) || key.length!==6 || !key[5] || !(key[4]>0))return;
    const {rate,firstMs,editStartMs,editLengthMs}=key[5];
    if(![rate,firstMs,editStartMs,editLengthMs,a,b].every(Number.isFinite) || rate<=0)return;
    const left=firstMs+1000*Math.min(a,b)/rate;
    const right=firstMs+1000*Math.max(a,b)/rate;
    if(left<0 || left>=editLengthMs || right>editLengthMs+1000/(key[4]*rate))return;
    editTime.textContent=l(saidGermanCopy["studio.original_speed_in_edit_approx_"],"Original speed · In edit approx. ")+
      Math.round(editStartMs+left)+"–"+Math.round(editStartMs+Math.min(right,editLengthMs))+
      " ms · "+rate+"×";
    editTime.hidden=false;
  }
  const timeline = el("div", {className: "studio-tracks"});
  const ticks = el("div", {className: "time-scale"});
  const wave = () => el("canvas", {width: 1800, height: 150, "aria-hidden": "true"});
  const upper = wave(), lower = wave();
  const num = label => el("input", {type: "number", step: screen || standalone ? .001 : .01, min: 0, "aria-label": label});
  const left = num("Start in Sekunden"), right = num(saidGermanCopy["studio.control_14"]);
  const repeat = el("input", {type: "checkbox"});
  const padding = el("input", {type: "checkbox", onchange: () => { sound.stop(); point(start); video.currentTime = start; paint(); }});
  const listenFrom = () => Math.max(0, start - (padding.checked ? .5 : 0));
  const listenTo = () => Math.min(duration, end + (padding.checked ? .5 : 0));
  const pitch = el("input", {type: "range", min: -6, max: 6, step: .5, value: 0, "aria-label": saidGermanCopy["studio.control_15"]});
  const pitchText = el("output", {}, "0 HT");
  const infill = el("input", {type: "checkbox"});
  function rememberSettings(){
    if(!state || custom || !duration) return;
    state.pitch=pitch.value;
    state.infill=infill.checked;
    if(!screen){
      if(start>0 || end<duration || Number(pitch.value) || infill.checked)store.set(settingsKey,state);
      else store.delete(settingsKey);
    }
  }
  if(state?.pitch!=null){
    pitch.value=state.pitch;
    pitchText.textContent=pitch.value+" HT";
    infill.checked=state.infill;
  }
  const versions = el("div", {className: "studio-versions"});
  const buttons = new Map();
  const sound = player(state => {
    if(state?.playing && !active?.playing) describeFormat(state);
    if (active?.playing !== state?.playing) {
      pause.textContent = !state || state.playing ? "Pause" : saidGermanCopy["studio.control_3"];
      pause.title = t(!state || state.playing ? "pausePlayback" : "resumePlayback");
    }
    pause.disabled = !state;
    active = state;
    const running = Boolean(state?.playing);
    if (state) point(state.position);
    if (!running || !clip) video.pause();
    else if(clip) {
      if (Math.abs(video.currentTime - position) > .09) video.currentTime = position;
      if (video.paused) video.play().catch(() => {});
    }
    for (const [label, node] of buttons) node.setAttribute("aria-pressed", String(running && label === state?.label));
    beforeVoice.setAttribute("aria-pressed",String(running && state.label==="P"));
    afterVoice.setAttribute("aria-pressed",String(!!polish && running && state.label==="A"));
  });
  const percent = seconds => (seconds - from) / (to - from) * 100 + "%";
  function point(seconds) {
    position = seconds;
    fxCursor.style.left = playhead.style.left = percent(position);
    timer.textContent = clock(position);
    spectrum.position(position);
  }
  function showSpectrum() {
    spectrum.update({label: lastTrack, buffer: lastTrack === "O" ? original : lastTrack === "B" ? dub : lastTrack==="P" && priorVoice ? priorVoice : mix, position, start: listenFrom(), end: listenTo()});
  }
  function paint() {
    from = zoom ? listenFrom() : 0;
    to = zoom ? listenTo() : duration;
    ticks.replaceChildren(...Array.from({length: 5}, (_, i) => el("small", {}, clock(from + (to - from) * i / 4))));
    paintCues();
    if(original) waveform(upper, original, from, to);
    waveform(lower, mix, from, to);
    markers.replaceChildren();
    edits.forEach((edit, index) => {
      if (!edit.enabled || edit.start >= to || edit.end <= from) return;
      const mark = el("span", {}, "V" + (index + 1));
      mark.style.left = percent(Math.max(edit.start, from));
      mark.style.right = 100 * (to - Math.min(edit.end, to)) / (to - from) + "%";
      markers.append(mark);
    });
    selection.style.left = percent(start);
    selection.style.width = 100 * (end - start) / (to - from) + "%";
    point(position);
    showSpectrum();
  }
  function select(a, b) {
    if (!Number.isFinite(a) || !Number.isFinite(b)) return;
    sound.stop();
    start = Math.min(duration - .05, Math.max(0, a));
    end = Math.min(duration, Math.max(start + .05, b));
    left.value = start.toFixed(screen || standalone?3:2);
    right.value = end.toFixed(screen || standalone?3:2);
    if(!custom){
      if(state) state.range=[start,end];
      for(const [i,node] of Array.from(clips.children).entries()){
        const match=chapters[i].start_ms===Math.round(start*1000) && chapters[i].end_ms===Math.round(end*1000);
        node.setAttribute("aria-pressed",String(match));
      }
    }
    current.textContent = saidGermanCopy["studio.control_16"] + precise(end - start);
    updateEditTime(start,end);
    video.currentTime = start;
    point(start);
    paint();
  }
  function play(label) {
    if(label==="O" && !original) return;
    const resume = active && position < listenTo() ? position : listenFrom();
    lastTrack = label;
    showSpectrum();
    video.currentTime = resume;
    sound.play(label, async () => ({buffer: label === "O" ? original : label === "B" ? dub : label==="P" && priorVoice ? priorVoice : mix,
      range: {start_s: listenFrom(), end_s: listenTo(), loop: repeat.checked, gain_db: 0, position_s: resume}
    })).catch(() => { status.textContent = saidGermanCopy["studio.control_17"]; });
  }
  function playButton(label, title) {
    const node = button([icon("play"), title], () => play(label), {"aria-pressed": "false"});
    buttons.set(label, node);
    return node;
  }
  function renderMix(variants,effects,muted,voice=dub,alt=alternate) {
    variants.forEach(edit=>{if(edit.enabled) voice=variant(voice,alt,edit);});
    return audition(voice,muted?[]:effects);
  }
  function rebuild() {
    invalidateScene();
    if(polish && polish.key!==voiceKey()){
      clearFinish();
      finishStatus.textContent=l(saidGermanCopy["studio.edits_changed_process_again_"],"Edits changed. Process again.");
      if(autoVoice)queueMicrotask(finishVoice);
      return;
    }
    const preview=polish?audition(polish.buffer,dry.checked?[]:cues):renderMix(edits,cues,dry.checked);
    priorVoice=polish?audition(polish.clean,dry.checked?[]:cues).buffer:null;
    mix=preview.buffer;
    exportGain=preview.gain;
    if(exportTools){
      const audible=dry.checked?[]:cues.filter(c=>c.level>0);
      const cut=audible.some(c=>cueFrame(c)+c.buffer.length>mix.length);
      exportFormat.textContent=(polish?l(saidGermanCopy["studio.processed_"],"Processed · "):"")+mix.sampleRate+" Hz · "+channelLabel(mix.numberOfChannels)+" · "+
        (audible.length?audible.length+" FX":l(saidGermanCopy["studio.no_fx"],"No FX"))+
        (cut?l(saidGermanCopy["studio._effects_end_at_the_take_boundary_"]," · Effects end at the take boundary."):"");
      exportStatus.textContent="";
    }
    describeFormat();
    if(buttons.has("A")) {
      const title=(custom?l(saidGermanCopy["studio.dub"],"Dub"):l(saidGermanCopy["studio.german"],"German"))+(polish?l(saidGermanCopy["studio._processed"]," · Processed"):"")+(cues.length && !dry.checked ? " + FX" : "");
      buttons.get("A").replaceChildren(icon("play"),title);
    }
    headroom.textContent=preview.gain<1 ? l(saidGermanCopy["studio.preview_attenuated_"],"Preview attenuated · ")+(-20*Math.log10(preview.gain)).toFixed(1)+" dB" : "";
    undo.disabled = !past.length;
    redo.disabled = !future.length;
    versions.replaceChildren(...edits.map((edit, index) => {
      const row = button([icon(edit.enabled ? "done" : "layers"),
        "V" + (index + 1) + " · " + precise(edit.start) + " – " + precise(edit.end) +
        " · " + edit.pitch + " HT" + (edit.infill ? " · Infill" : "")], () => {
          checkpoint();
          choose(edit, !edit.enabled);
          versions.children[index].focus({preventScroll: true});
        }, {"aria-pressed": String(edit.enabled)});
      return row;
    }));
    status.textContent = edits.length ? "Aktiv · " +
      (edits.map((edit, i) => edit.enabled ? "V" + (i + 1) : "").filter(Boolean).join(" + ") || "Basis")
      : saidGermanCopy["studio.control_18"];
  }
  function choose(edit, enabled) {
    if (enabled) {
      for (const other of edits) if (other.start < edit.end && other.end > edit.start) other.enabled = false;
    }
    edit.enabled = enabled;
    pitch.value = edit.pitch;
    pitchText.textContent = edit.pitch + " HT";
    infill.checked = edit.infill;
    rebuild();
    lastTrack = "A";
    select(edit.start, edit.end);
  }
  function create() {
    if (edits.length >= 24) { status.textContent = "Maximal 24 Varianten pro Demo-Take."; return; }
    if (!infill.checked && Number(pitch.value) === 0) {
      status.textContent = saidGermanCopy["studio.control_19"];
      pitch.focus();
      return;
    }
    const edit = {start, end, pitch: Number(pitch.value), infill: infill.checked};
    checkpoint();
    edits.push(edit);
    if (!custom) store.set(id, edits);
    choose(edit, true);
    versions.lastChild.focus();
  }

  let rememberLocal;
  function localPreview(clips) {
    const l=(de,en)=>document.documentElement.lang==="de"?de:en;
    const savedKey=standalone?"local-take":"local-comparison";
    const controls=el("div",{className:"row local-session"});
    const note=panel.querySelector(".studio-note");
    note.after(controls);
    function remember(){
      store.set(savedKey,{files:[...selectedFiles.slice(0,4),roleFile.files[0]],edit:{...snapshot(),voice:voiceRecipe()},past,future,declared:aiTake.checked});
    }
    function renderSession(){
      const saved=store.get(savedKey);
      if(standalone) {
        local.hidden=custom || !!saved;
        loadLocal.disabled=custom || !!saved;
        controls.replaceChildren();
        if(saved && !custom) controls.append(button(l(saidGermanCopy["studio.retry"],"Retry"),()=>load(saved.files,saved)));
        if(!sandbox.recording && (custom || saved)) controls.append(button(l(saidGermanCopy["studio.open_another_take"],"Open another take"),()=>{
          if(!window.confirm(l(saidGermanCopy["studio.discard_this_tab_draft_files_stay_unchanged_"],"Discard this tab draft? Files stay unchanged."))) return;
          rememberLocal=null;
          store.delete(savedKey);
          replaceTake();
        }));
        return;
      }
      local.hidden=!!saved || custom;
      loadLocal.disabled=!!saved || custom;
      controls.replaceChildren();
      if(custom){
        note.textContent=saved?l(saidGermanCopy["studio.kept_in_this_tab_only_reloading_ends_this_comparison"],
          "Kept in this tab only. Reloading ends this comparison."):
          l(saidGermanCopy["studio.leaving_discards_local_variants_keep_them_in_this_ta"],
            "Leaving discards local variants. Keep them in this tab until reload if needed.");
        if(!saved) controls.append(button([icon("layers"),l(saidGermanCopy["studio.keep_in_tab"],"Keep in tab")],()=>{
          remember();
          rememberLocal=remember;
          renderSession();
          controls.querySelector("button")?.focus();
        }));
        controls.append(button([icon("arrow"),l(saidGermanCopy["studio.back_to_demo"],"Back to demo")],()=>{
          if(!saved && edits.length && !window.confirm(l(saidGermanCopy["studio.return_to_demo_and_discard_the_unsaved_variants_"],
            "Return to demo and discard the unsaved variants?"))) return;
          returnDemo();
        }));
      } else if(saved){
        controls.append(button([icon("layers"),l(saidGermanCopy["studio.resume_comparison"],"Resume comparison")],()=>load(saved.files,saved)),
          button(l(saidGermanCopy["studio.forget_comparison"],"Forget comparison"),()=>{
            if(!window.confirm(l(saidGermanCopy["studio.forget_this_comparison_and_its_variants_in_the_tab_f"],
              "Forget this comparison and its variants in the tab? Files stay unchanged."))) return;
            store.delete(savedKey);
            local.append(feedback);
            feedback.textContent="";
            renderSession();
            heading.focus();
          }),el("small",{},saved.files[0].name));
      }
    }
    const file = (label, accept) => el("input", {type: "file", accept, "aria-label": label});
    const picture = file("Video", "video/mp4,video/webm");
    const source = file("O-Ton", "audio/wav");
    const translated = file(standalone?l(saidGermanCopy["studio.dub_wav"],"Dub · WAV"):saidGermanCopy["studio.control_20"], "audio/wav");
    const other = file("Alternative Einsprechung", "audio/wav");
    const feedback = el("small", {role: "status"});
    const loadLocal=button(standalone?l(saidGermanCopy["studio.open_take"],"Open take"):saidGermanCopy["studio.control_21"],()=>load([picture,source,translated,other].map(input=>input.files[0])));
    let busy=false, fileRevision=0;
    automatic?.panel.addEventListener("change",()=>{fileRevision++;});
    const selectedInputs=new Set();
    function changedInput(input){
      fileRevision++;
      if(selectedInputs.has(input) && automatic?.reset())
        feedback.textContent=l(saidGermanCopy["studio.file_changed_details_from_the_previous_take_were_cle"],
          "File changed. Details from the previous take were cleared.");
      if(input.files.length) selectedInputs.add(input);
      else selectedInputs.delete(input);
    }
    for(const input of [source,picture,translated,other])
      input.addEventListener("change",()=>changedInput(input));
    async function load(files,saved,draftFile){
      if(busy || custom || store.get(savedKey)!==saved) return;
      const revision=fileRevision;
      const [movie,a,b,c]=files;
      const autoInput=automatic && !sandbox.recording && !saved && !draftFile && automatic.read();
      if ((!standalone && (!movie || !a)) || !b || movie?.size > 256 * 1024 ** 2 ||
          [a, b, c].some(x => x && x.size > 24 * 1024 ** 2)) {
        feedback.textContent = standalone?l(saidGermanCopy["studio.choose_a_wav_up_to_24_mib_optional_video_up_to_256_m"],"Choose a WAV up to 24 MiB. Optional video up to 256 MiB."):saidGermanCopy["studio.control_22"];
        return;
      }
      busy=true;
      feedback.textContent=l(saidGermanCopy["studio.checking_files_locally_"],"Checking files locally …");
      if(saved) controls.append(feedback);
      loadLocal.disabled=true;
      for(const node of controls.querySelectorAll("button")) node.disabled=true;
      sound.stop();
      const url = movie && URL.createObjectURL(movie);
      const probe = document.createElement("video");
      try {
        const audio=standalone ? await Promise.all([a,b,c].map(f=>f?.arrayBuffer())) : [];
        if(revision!==fileRevision || !currentTake()) throw Error("changed");
        const raw=audio[0];
        if(standalone){
          aiTake.checked=saved?.declared??sandbox.declared??aiTake.checked;
          // A linear excerpt has a fresh WAV header. Inspect the pinned parent
          // so cutting a finished or intermediate voice cannot bypass its state.
          const inspection=sandbox.original && sandbox.original!==b ? await sandbox.original.arrayBuffer() : audio[1];
          const sourceInfo=await projectVoice(request,inspection,false,true);
          wasFinished=sourceInfo.state==="finished";
          voiceOrigin=sourceInfo.state;
          sourceModels=sourceInfo.models||[];
          autoVoice=voicePreference() && (voiceOrigin==="ai" || (voiceOrigin==="unknown" && aiTake.checked));
          sourceRate=referenceFormat(audio[1]).rate;
        }
        const hashes=standalone ? await Promise.all(audio.map(bytes=>bytes?fingerprint(bytes):null)) : null;
        const spec=raw ? referenceFormat(raw) : null;
        const decoder=standalone ? new OfflineAudioContext(spec?.channels??2,1,spec?.rate??48000) : context;
        const ready = url && new Promise((resolve, reject) => {
          probe.onloadedmetadata = resolve;
          probe.onerror = reject;
          probe.preload = "metadata";
          probe.src = url;
        });
        const decode = (f,bytes) => f && decodeWav(f,decoder,spec?.channels,bytes);
        const [en, de, alt] = await Promise.all([a && decodeWav(a,decoder,null,raw,spec),
          decode(b,audio[1]),decode(c,audio[2]),ready]);
        if(revision!==fileRevision || !currentTake()) throw Error("changed");
        if(spec && (en.sampleRate!==spec.rate || en.numberOfChannels!==spec.channels || en.length!==spec.frames))
          throw Error("reference");
        if ((movie && (!Number.isFinite(probe.duration) || Math.abs(probe.duration - de.duration) > .12)) ||
            de.duration < .1 || (en && de.length !== en.length) ||
            (alt && (alt.length !== de.length || alt.numberOfChannels !== de.numberOfChannels))) {
          throw new Error("duration");
        }
        let initial=saved?.edit;
        if(draftFile) {
          initial=await unpackDraft(draftFile,hashes,de.duration,bytes=>decodeEffect(bytes,decoder,spec),
            state=>renderMix(state.edits,state.cues,state.dry,de,alt).buffer,encode);
          if(revision!==fileRevision || !currentTake()) throw Error("changed");
          for(const cue of initial.cues) if(cue.folded) downmixed.add(cue.buffer);
          draftNote.textContent=l(saidGermanCopy["studio.edits_restored_"],"Edits restored.");
        }
        sound.stop();
        context=decoder;
        reference=spec;
        original = en;
        dub = de;
        alternate = alt;
        duration = de.duration;
        left.max = right.max = duration;
        clips.hidden = true;
        rememberSettings();
        infill.checked = false;
        infill.disabled = !alternate;
        padding.checked = false;
        custom = true;
        selectedFiles=files;
        if(initial?.voice?.reference){
          const ref=files[4];
          if(!ref || await fingerprint(await ref.arrayBuffer())!==initial.voice.reference)throw Error("sources");
          const transfer=new DataTransfer();
          transfer.items.add(ref);
          roleFile.files=transfer.files;
        }
        restoreRecipe(initial?.voice);
        inputHashes=hashes;
        past=saved?.past??[];
        future=saved?.future??[];
        edits=initial?.edits??[];
        cues=initial?.cues??[];
        selected=0;
        dry.checked=!!initial?.dry;
        if(saved || standalone) rememberLocal=remember;
        if(clip) URL.revokeObjectURL(clip);
        clip = url;
        if(clip) {video.src=clip;video.load();}
        if(standalone) mount();
        fileLabel.textContent = files.filter(Boolean).map(file=>file.name).join(" · ");
        heading.textContent = standalone?l(saidGermanCopy["studio.dub"],"Dub"):saidGermanCopy["studio.control_23"];
        buttons.get("O").hidden=!en;
        upper.hidden=!en;
        buttons.get("O").replaceChildren(icon("play"), "O-Ton");
        buttons.get("A").replaceChildren(icon("play"), saidGermanCopy["studio.control_24"]);
        panel.querySelector(".variant-tools h3").replaceChildren(icon("layers"), "Varianten");
        panel.querySelector(".wave-labels").replaceChildren(...(en?[el("strong", {}, "O")]:[]), el("strong", {}, "A"));
        pitch.value=initial?.pitch??0;
        pitchText.textContent=pitch.value+" HT";
        infill.checked=initial?.infill??false;
        lastTrack = "A";
        rebuild();
        select(initial?.start??0,initial?.end??duration);
        feedback.textContent = "";
        heading.focus({preventScroll:true});
        heading.scrollIntoView({block:"start"});
        if(autoInput) await fillGaps({...autoInput,video:movie?probe:null},audio[1]);
        if((autoVoice || initial?.voice?.active) && currentTake()){
          const ticket=finishGeneration;
          voiceBox.open=true;
          try{
            const ready=await request("/api/sound-studio",{action:"voice_status"});
            if(!currentTake() || ticket!==finishGeneration)return;
            lavaChoice.disabled=!ready.lava;
            mossChoice.disabled=!ready.moss;
            neural.value=initial?.voice?.model??(ready.lava?"lava":"off");
            await finishVoice();
            if(!ready.lava && !initial?.voice && polish)finishStatus.textContent+=l(saidGermanCopy["studio._lavasr_missing_no_high_frequency_restoration"]," · LavaSR missing, no high-frequency restoration");
          }catch{
            if(!currentTake() || ticket!==finishGeneration)return;
            autoFailed=true;
            discardVoice.hidden=false;
            finishStatus.textContent=l(saidGermanCopy["studio.automatic_processing_unavailable_retry_"],"Automatic processing unavailable. Retry.");
          }
        }
      } catch (error) {
        if (url && clip !== url) URL.revokeObjectURL(url);
        feedback.textContent = saved && standalone ?
          l(saidGermanCopy["studio.could_not_reopen_the_saved_take_check_that_the_files"],
            "Could not reopen the saved take. Check that the files are still available.") : revision!==fileRevision ?
          l(saidGermanCopy["studio.file_selection_changed_open_the_take_with_the_new_se"],
            "File selection changed. Open the take with the new selection.") : draftFile ?
          l(saidGermanCopy["studio.could_not_verify_edits_check_wav_files_edit_file_and"],
            "Could not verify edits. Check WAV files, edit file and optional video.") : error.message==="reference" ?
          l(saidGermanCopy["studio.unsupported_source_choose_a_readable_mono_or_stereo_"],
            "Unsupported source. Choose a readable mono or stereo PCM or float WAV. No fallback to 48 kHz.") : standalone ? l(saidGermanCopy["studio.check_wav_mono_stereo_0_1_to_60_s_all_tracks_must_ma"],"Check WAV (mono/stereo, 0.1 to 60 s). All tracks must match in length.") : saidGermanCopy["studio.control_25"];
      } finally {
        probe.removeAttribute("src");
        probe.load();
        busy=false;
        if(!disposed){
          renderSession();
          if(saved && !custom) controls.append(feedback);
        }
      }
    }
    function reopenDraft() {
      const draft=file(l(saidGermanCopy["studio.edit_file"],"Edit file"),".saidtake,.wav");
      draft.multiple=true;
      const wavs=file(l(saidGermanCopy["studio.voice_files"],"Voice files"),".wav");
      wavs.multiple=wavs.hidden=true;
      const addFiles=button(l(saidGermanCopy["studio.add_voice_files"],"Add voice files"),()=>wavs.click());
      addFiles.disabled=wavs.disabled=true;
      const names=[l(saidGermanCopy["studio.source"],"Source"),l(saidGermanCopy["studio.dub"],"Dub"),l(saidGermanCopy["studio.alternate"],"Alternate"),l(saidGermanCopy["studio.role_reference"],"Role reference")];
      const status=el("small",{role:"status"}),list=el("div",{className:"stack"});
      const matches=new Map();
      let roles,chosen,serial=0;
      const open=button(l(saidGermanCopy["studio.open_edits"],"Open edits"),()=>{
        if(!open.disabled && roles && chosen) load([picture.files[0],...roles.map(id=>matches.get(id))],undefined,chosen);
      },{disabled:true});
      function show() {
        list.replaceChildren();
        if(!roles) return;
        roles.forEach((id,i)=>{
          if(id) list.append(el("small",{},names[i]+" · "+(matches.get(id)?.name??l(saidGermanCopy["studio.missing"],"missing"))));
        });
        open.disabled=!roles.every(id=>!id || matches.has(id));
      }
      draft.onchange=async()=>{
        const ticket=++serial;
        fileRevision++;
        roles=chosen=null;
        matches.clear();
        open.disabled=addFiles.disabled=wavs.disabled=true;
        if(!busy) feedback.textContent="";
        status.textContent="";
        show();
        const batch=Array.from(draft.files);
        if(!batch.length)return;
        const edits=batch.filter(f=>f.name.toLowerCase().endsWith(".saidtake"));
        if(edits.length!==1 || batch.length>5){
          status.textContent=l("Eine .saidtake-Datei und bis zu vier WAVs auswählen.","Select one .saidtake file and up to four WAVs.");
          return;
        }
        const f=edits[0];
        try {
          const ids=await draftRoles(f);
          if(!currentTake() || ticket!==serial) return;
          chosen=f;
          roles=ids;
          if(batch.length>1)await matchFiles(batch.filter(file=>file!==f));
          else{
            addFiles.disabled=wavs.disabled=false;
            show();
          }
        } catch {
          if(ticket===serial) status.textContent=l(saidGermanCopy["studio.invalid_edit_file_"],"Invalid edit file.");
        }
      };
      wavs.onchange=()=>matchFiles(Array.from(wavs.files));
      async function matchFiles(batch){
        wavs.value="";
        if(!roles || !batch.length)return;
        const ticket=++serial;
        fileRevision++;
        if(!busy) feedback.textContent="";
        addFiles.disabled=wavs.disabled=open.disabled=true;
        status.textContent=l(saidGermanCopy["studio.checking_wav_files_"],"Checking WAV files …");
        let skipped=0;
        try {
          if(batch.length>4) throw Error();
          for(const f of batch) {
            if(f.size>24*1024**2) {skipped++;continue;}
            const id=await fingerprint(await f.arrayBuffer());
            if(!currentTake() || ticket!==serial) return;
            if(roles.includes(id)) matches.set(id,f);
            else skipped++;
          }
          status.textContent=skipped?l(saidGermanCopy["studio.unmatched_files_skipped_"],"Unmatched files skipped."):"";
        } catch {
          if(ticket===serial) status.textContent=l(saidGermanCopy["studio.choose_up_to_four_readable_wav_files_"],"Choose up to four readable WAV files.");
        } finally {
          if(ticket===serial) {addFiles.disabled=wavs.disabled=false;show();}
        }
      };
      return el("details",{className:"take-reopen"},el("summary",{},l(saidGermanCopy["studio.reopen_saved_edits"],"Reopen saved edits")),
        el("small",{},l("Schnittdatei und WAVs gemeinsam auswählen oder WAVs nachreichen. SAID prüft den Inhalt. Vergleiche den Wortlaut mit der aktuellen Übersetzung.",
          "Select the edit file and WAVs together or add WAVs later. SAID checks file contents. Compare the recording with the current translation.")),
        field(l(saidGermanCopy["studio.edit_file"],"Edit file"),draft),addFiles,wavs,list,status,open);
    }
    function bookmarkedReference(){
      const ref=sandbox.reference;
      if(!ref || !/^\/api\/sound-studio\/[a-f0-9]{32}\/[12]\.wav$/.test(ref.url)) return null;
      const message=el("small",{role:"status"});
      let revision=0;
      const apply=button(l(saidGermanCopy["studio.use_as_original"],"Use as original"),async()=>{
        if(busy || custom || apply.disabled || source.files.length || !currentTake()) return;
        const ticket=revision;
        apply.disabled=true;
        message.textContent=l(saidGermanCopy["studio.checking_track_"],"Checking track …");
        try {
          const response=await fetch(ref.url,{signal:controller.signal,redirect:"error"});
          if(!response.ok) throw Error();
          const bytes=await response.arrayBuffer();
          if(bytes.byteLength>24*1024**2 || await fingerprint(bytes)!==ref.sha) throw Error();
          if(!currentTake() || sandbox.reference!==ref || busy || custom || ticket!==revision ||
             source.files.length || store.has(savedKey)) return;
          referenceFormat(bytes);
          const dt=new DataTransfer();
          dt.items.add(new File([bytes],"SAID-"+ref.sha.slice(0,12)+".wav",{type:"audio/wav"}));
          source.files=dt.files;
          changedInput(source);
          source.closest("details").open=true;
          message.textContent=l(saidGermanCopy["studio.selected_as_the_original_this_excerpt_starts_at_0_s_"],
            "Selected as the original. This excerpt starts at 0 s.");
        } catch {
          if(currentTake() && ticket===revision)
            message.textContent=l(saidGermanCopy["studio.track_unavailable_or_changed_"],"Track unavailable or changed.");
        } finally {
          apply.disabled=!!source.files.length;
        }
      });
      for(const field of [source,picture,translated,other]) field.addEventListener("change",()=>{
        revision++;
        apply.disabled=!!source.files.length;
        message.textContent="";
      });
      return el("div",{className:"stack"},el("small",{},l(saidGermanCopy["studio.bookmarked_"],"Bookmarked · ")+ref.label),
        apply,message);
    }
    const local=standalone ? el("div",{className:"local-audition stack"},
      el("p",{},l(saidGermanCopy["studio.select_your_dubbed_wav_up_to_60_seconds_and_24_mib_p"],
        "Select your dubbed WAV. Up to 60 seconds and 24 MiB per track. Tracks must match in length and start at zero. Video audio is muted.")),
      el("small",{},l(saidGermanCopy["studio.sample_rate_and_channels_follow_the_original_wav_mon"],
        "Sample rate and channels follow the original WAV (mono or stereo). Defaults to 48 kHz without a reference.")),
      field(l(saidGermanCopy["studio.dub_wav"],"Dub · WAV"),translated),bookmarkedReference(),
      voiceToggle("auto",l(saidGermanCopy["studio.automatic_voice_polish_for_ai_voices_across_projects"],"Automatic Voice Polish for AI voices across projects in this browser")),
      option(aiTake,l(saidGermanCopy["studio.final_ai_voice_without_a_said_record"],"Final AI voice without a SAID record")),
      el("small",{},l(saidGermanCopy["studio.recognized_ai_voices_are_processed_automatically_on_"],
        "Recognized AI voices are processed automatically on the SAID host. Select only after the last conversion.")),
      el("details",{},el("summary",{},l(saidGermanCopy["studio.optional_video_source_and_alternate"],"Optional · Video, source and alternate")),
        [picture,source,other].map(node=>field(node.getAttribute("aria-label"),node))),
      automatic?.panel,loadLocal,reopenDraft(),feedback) : el("details", {className: "local-audition"},
      el("summary", {}, saidGermanCopy["studio.control_26"]),
      el("p", {}, saidGermanCopy["studio.control_27"]),
      [picture, source, translated, other].map((node, i) => el("label", {className: "field"},
        el("small", {}, node.getAttribute("aria-label") + (i === 3 ? " (optional)" : "")), node)), loadLocal, feedback);
    renderSession();
    if(standalone && sandbox.recording instanceof File){
      local.replaceChildren(feedback);
      if(!store.has(savedKey)){
        const source=sandbox.reviewMod?sandbox.recording:undefined;
        queueMicrotask(()=>{if(!disposed)load([undefined,source,sandbox.recording,undefined]);});
      }
    }
    if(standalone && store.has(savedKey)){
      const saved=store.get(savedKey);
      queueMicrotask(()=>{if(!disposed) load(saved.files,saved);});
    }
    return local;
  }

  function mount() {
    duration = Math.min(dub.duration, original?.duration??Infinity, alternate?.duration??Infinity);
    left.max = right.max = duration;
    const zoomButton = button(saidGermanCopy["studio.control_28"], () => {
      zoom = !zoom;
      zoomButton.setAttribute("aria-pressed", String(zoom));
      zoomButton.textContent = zoom ? "Gesamtansicht" : saidGermanCopy["studio.control_28"];
      paint();
    }, {"aria-pressed": "false"});
    pitch.oninput = () => { pitchText.textContent = pitch.value + " HT"; };
    left.onchange = () => select(left.value ? Math.min(+left.value, end - .05) : start, end);
    right.onchange = () => select(start, right.value ? +right.value : end);
    repeat.onchange = () => {
      if (active?.playing) play(lastTrack);
      else if (active) select(start, end);
    };
    timeline.append(ticks, upper, lower, markers, selection, playhead);
    const time = event => {
      const bounds = timeline.getBoundingClientRect();
      return Math.min(to, Math.max(from, from + (event.clientX - bounds.left) / bounds.width * (to - from)));
    };
    timeline.onpointerdown = event => {
      if (event.button !== 0 || drag) return;
      sound.stop();
      timeline.setPointerCapture(event.pointerId);
      const at = event.target.classList.contains("left-edge") ? end :
        event.target.classList.contains("right-edge") ? start : time(event);
      drag = {at, pointer: event.pointerId};
    };
    timeline.onpointermove = event => {
      if (drag?.pointer !== event.pointerId) return;
      const at = time(event);
      selection.style.left = percent(Math.min(at, drag.at));
      selection.style.width = 100 * Math.abs(at - drag.at) / (to - from) + "%";
      current.textContent = saidGermanCopy["studio.control_16"] + clock(Math.abs(at - drag.at));
    updateEditTime(drag.at,at);
    };
    timeline.onpointerup = event => {
      if (drag?.pointer !== event.pointerId) return;
      const a = drag.at, b = time(event);
      drag = null;
      if (Math.abs(a - b) < .05) select(a, a < end - .05 ? end : duration);
      else select(Math.min(a, b), Math.max(a, b));
    };
    timeline.onpointercancel = () => { drag = null; select(start, end); };
    chapters.forEach((row,i)=>{
      const label=String(i+1).padStart(2,"0")+" · "+row.title;
      clips.append(button(screen?[icon("chapters"),label]:label,()=>selectChapter(i)));
    });
    const compare = playButton("B", saidGermanCopy["studio.control_29"]);
    panel.append(el("div", {className: "studio-layout"},
      clip ? el("div", {className: "video-wrap"}, video, timer) : timer,
      el("div", {className: "variant-tools stack"},
        el("h3", {}, icon("layers"), saidGermanCopy["studio.control_30"]),
        el("label", {className: "pitch-line"}, "Pitch", pitch, pitchText),
        el("label", {className: "inline"}, infill, "Infill mit anderer Sprechweise"),
        el("small", {}, saidGermanCopy["studio.control_31"]),
        el("div", {className: "row"}, button(saidGermanCopy["studio.control_32"], create, {className: "primary"}), compare))),
      el("div", {className: "row studio-play"},
        playButton("O", "O-Ton · EN"), playButton("A", saidGermanCopy["studio.german"]), pause,
        button([icon("stop"), "Stopp"], () => { sound.stop(); video.pause(); }),
        el("label", {className: "inline"}, repeat, "Schleife"),
        el("label", {className: "inline"}, padding, saidGermanCopy["studio.control_33"]), current,editTime),
      el("div", {className: "wave-board"}, el("div", {className: "wave-labels"},
        el("strong", {}, "EN"), el("strong", {}, "DE")), timeline),
      standalone && voiceBox,standalone && sceneBox,fxPanel,fxTools,fxStatus,
      el("div", {className: "row selection-tools"},
        el("label", {}, saidGermanCopy["studio.control_34"], left), el("label", {}, "Bis (s)", right), zoomButton,
        button(saidGermanCopy["studio.control_35"], () => select(0, duration)),
        plan && button([icon("layers"),"Ausschnitt planen"],()=>plan.add({
          take:custom ? "Lokale Vorschau" : key==="take" ? "#"+String(parseInt(ordinal,16)+1).padStart(6,"0")
            : sandbox.screen?.file || "Demo · "+(key || "Studio")+(ordinal ? " "+ordinal : ""),
          methods:["infill"],range_ms:[Math.round(start*1000),Math.round(end*1000)]
        }))),
      clips, el("div", {className: "row version-tools"}, undo, redo,
        el("small", {}, standalone ? l(saidGermanCopy["studio.a_dub_b_base_space_pause"],"A · Dub    B · Base    Space · Pause") : saidGermanCopy["studio.control_36"])),
      versions, ...(standalone ? [draftTools,exportTools] : []), spectrum.details);
    if(!standalone) panel.append(localPreview(clips));
    window.addEventListener("keydown", event => {
      if (event.defaultPrevented || event.repeat || event.altKey || event.isComposing ||
          [...document.querySelectorAll("dialog[open]")].some(d=>!d.contains(panel)) ||
          draftBusy || !currentTake() || !document.getElementById("shortcut-toggle").checked ||
          event.target.closest("input,textarea,select,[contenteditable=true]")) return;
      const key = event.key.toLowerCase();
      if (event.ctrlKey || event.metaKey) {
        if (key === "z" && !event.shiftKey) undo.click();
        else if (key === "y" || (key === "z" && event.shiftKey)) redo.click();
        else return;
      } else if (["o", "a", "b"].includes(key)) play(key.toUpperCase());
      else if (key === " " && !event.target.closest("button,summary,a")) {
        if (active) sound.togglePause();
        else play(lastTrack);
      } else return;
      event.preventDefault();
    }, {signal: controller.signal});
    spectrum.details.open = true;
    rebuild();
    if(state?.range) select(...state.range);
    else select(0,duration);
    if(screen && key==="marker") selectChapter(Number(ordinal));
    heading.focus({preventScroll: true});
    heading.scrollIntoView({block: "start"});
  }
  const load=name=>loadSample(endpoint,name,controller.signal,context);
  if(standalone) panel.append(localPreview(clips));
  else Promise.all(["original.wav", "dub.wav", "alternate.wav", "preview.mp4"].map(load)).then(result => {
    if (disposed) return;
    [original, dub, alternate] = result;
    clip = URL.createObjectURL(result[3]);
    video.src = clip;
    mount();
  }).catch(() => { if (!disposed) status.textContent = saidGermanCopy["studio.control_37"]; });
  return {panel, dispose() {
    if(disposed) return;
    if(modal?.open) modal.close();
    spectrum.details.open=false;
    rememberSettings();
    rememberLocal?.();
    disposed = true;
    controller.abort();
    sound.stop();
    video.pause();
    if (clip) URL.revokeObjectURL(clip);
  }};
}

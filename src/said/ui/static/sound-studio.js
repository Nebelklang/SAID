import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button,el,field,icon} from "./dom.js";

import {player} from "./audio.js";

const endpoint="/api/sound-studio";
const jobId=/^[a-f0-9]{32}$/;
const l=(de,en)=>document.documentElement.lang==="de"?de:en;

// Share one bounded player across all results. Each verified source window
// retains its own cursor and replay mark. Individual WAV controls stay available.
function monitorChannel(mode) {
  if(mode==="stereo") return undefined;
  return (buffer,context)=>{
    if(buffer.numberOfChannels!==2) throw new Error("invalid_workspace_data");
    const mono=context.createBuffer(1,buffer.length,buffer.sampleRate);
    if(mode==="mono"){
      const a=buffer.getChannelData(0),b=buffer.getChannelData(1),out=mono.getChannelData(0);
      for(let i=0;i<out.length;++i) out[i]=(a[i]+b[i])*.5;
    } else mono.copyToChannel(buffer.getChannelData(mode==="left"?0:1),0);
    return mono;
  };
}

function comparisonPlayer(output) {
  const groups=new Map();
  let active=null, playing=false, loading=false, generation=0;
  const sound=player((state,pending)=>{
    if(!active) return;
    playing=!!state?.playing;
    loading=pending;
    if(state) active.position=state.position>=state.end ? 0 : state.position;
    active.paint();
  });
  function stop(){
    ++generation;
    if(playing) sound.togglePause();
    const old=active;
    active=null;
    playing=loading=false;
    sound.stop();
    old?.paint();
  }
  async function listen(group,mark=false){
    stop();
    for(const audio of output.querySelectorAll("audio")) audio.pause();
    const ticket=generation;
    active=group;
    group.error.textContent="";
    if(mark) group.position=group.mark;
    const url=group.select.value;
    const pos=group.position;
    const monitor=monitorChannel(group.mode);
    try {
      await sound.play(url,()=>({url,monitor,range:{start_s:pos,end_s:group.duration,gain_db:0,loop:false}}));
    } catch {
      if(ticket!==generation) return;
      stop();
      group.error.textContent=l(saidGermanCopy["sound-studio.track_unavailable_check_the_selection_and_source_"],
        "Track unavailable. Check the selection and source.");
    }
  }
  function create(meta){
    const select=el("select",{"aria-label":l(saidGermanCopy["sound-studio.comparison_track"],"Comparison track")});
    const duration=meta.frames/meta.rate;
    const clock=el("span",{});
    const error=el("small",{role:"status"});
    const slider=el("input",{type:"range",min:"0",max:String(Math.max(0,meta.frames-1)),step:"1",value:"0",
      "aria-label":l(saidGermanCopy["sound-studio.listening_position"],"Listening position")});
    const group={select,error,duration,position:0,mark:0,meta,count:0,mode:"stereo",stereo:new Set()};
    const channels=el("fieldset",{className:"monitor-channels",hidden:true},
      el("legend",{},l(saidGermanCopy["sound-studio.monitor_only"],"Monitor only")));
    const setMode=mode=>{
      group.mode=mode;
      for(const b of channels.querySelectorAll("button")) b.setAttribute("aria-pressed",String(b.value===mode));
    };
    for(const [value,label] of [["stereo","Stereo"],["left",l(saidGermanCopy["sound-studio.left"],"Left")],["right",l(saidGermanCopy["sound-studio.right"],"Right")],["mono","Mono"]]){
      channels.append(button(label,()=>{
        if(value===group.mode) return;
        setMode(value);
        if(isActive()) listen(group);
      },{value}));
    }
    group.syncChannels=()=>{
      channels.hidden=!group.stereo.has(select.value);
      setMode(channels.hidden?"stereo":group.mode);
    };
    const isActive=()=>active===group && (playing || loading);
    const toggle=button("",()=>isActive()?stop():listen(group));
    const mark=button(l(saidGermanCopy["sound-studio.mark_position"],"Mark position"),()=>{group.mark=group.position;group.paint();});
    const replay=button("",()=>listen(group,true));
    const seconds=v=>v.toFixed(3)+" s";
    group.paint=()=>{
      const running=isActive();
      const frame=Math.min(meta.frames-1,Math.round(group.position*meta.rate));
      slider.value=String(frame);
      const time=seconds(frame/meta.rate);
      slider.setAttribute("aria-valuetext",time);
      clock.textContent=time+" · "+l(saidGermanCopy["sound-studio.from_track_start_"],"From track start ")+seconds((meta.first+frame)/meta.rate);
      const action=running?(loading?l(saidGermanCopy["sound-studio.cancel_loading"],"Cancel loading"):"Pause"):
        l(saidGermanCopy["sound-studio.play_comparison"],"Play comparison");
      if(toggle.textContent!==action) toggle.textContent=action;
      const text=l(saidGermanCopy["sound-studio.from_mark_"],"From mark ")+seconds(group.mark);
      if(replay.textContent!==text) replay.textContent=text;
    };
    select.onchange=()=>{
      group.syncChannels();
      error.textContent="";
      if(isActive()) listen(group);
    };
    slider.oninput=()=>{
      const value=slider.valueAsNumber/meta.rate;
      if(active===group) stop();
      group.position=value;
      group.paint();
    };
    group.panel=el("fieldset",{className:"stack sound-compare"},
      el("legend",{},l(saidGermanCopy["sound-studio.compare_tracks"],"Compare tracks")),select,channels,slider,clock,
      el("div",{className:"row"},toggle,mark),replay,error);
    group.paint();
    return group;
  }
  function attach(data,tracks){
    const meta=data.comparison;
    const swapped=meta?.route==="swap";
    if(!meta || !jobId.test(meta.root) || !Number.isSafeInteger(meta.rate) || meta.rate<8000 || meta.rate>96000 ||
       !Number.isSafeInteger(meta.first) || meta.first<0 || !Number.isSafeInteger(meta.frames) ||
       meta.frames<1 || meta.frames>30*meta.rate || tracks.length!==data.tracks.length ||
       !tracks.every((t,i)=>t.url===endpoint+"/"+data.id+"/"+(swapped?i+1:i)+".wav")) return null;
    let group=groups.get(meta.root);
    const extract=meta.route==="extract" && tracks.length===1 && tracks[0].mono_loss?.length;
    if(data.id===meta.root && !group && (extract || (meta.route==="separate" && [3,4,5].includes(tracks.length)))){
      group=create(meta);
      groups.set(meta.root,group);
    } else if(!group || data.id===meta.root ||
              (swapped?tracks.length!==2:tracks.length!==4 || !["split_original","split_dialogue"].includes(meta.route)) ||
              ["rate","first","frames"].some(k=>meta[k]!==group.meta[k])) return null;
    const child=data.id!==meta.root;
    const prefix=child?(swapped?l(saidGermanCopy["sound-studio.swap"],"Swap"):meta.route==="split_original"?l(saidGermanCopy["sound-studio.direct"],"Direct"):l(saidGermanCopy["sound-studio.from_dialogue"],"From dialogue"))+
      " "+(++group.count)+(data.split_channel?" "+data.split_channel:"")+
      (data.fade_frames?" · "+data.fade_frames+" Samples":"")+" · ":"";
    for(const track of tracks.slice(child&&!swapped?1:0)){
      if(track.channels===2) group.stereo.add(track.url);
      group.select.append(el("option",{value:track.url},prefix+track.label));
    }
    group.syncChannels();
    if(!child){
      const windows=[];
      for(const track of tracks) {
        if(!Array.isArray(track.mono_loss)) continue;
        for(const row of track.mono_loss){
          if(!Number.isSafeInteger(row?.first) || !Number.isSafeInteger(row.end) ||
             row.first<0 || row.first>=row.end || row.end>meta.frames) continue;
          windows.push({track,...row});
        }
      }
      if(windows.length){
        windows.sort((a,b)=>a.first-b.first);
        const point=el("select",{"aria-label":l(saidGermanCopy["sound-studio.review_interval"],"Review interval")},
          windows.map((row,i)=>el("option",{value:String(i)},row.track.label+" · "+
            (row.first/meta.rate).toFixed(3)+"–"+(row.end/meta.rate).toFixed(3)+" s")));
        const jump=button(l(saidGermanCopy["sound-studio.go_to_interval"],"Go to interval"),()=>{
          const row=windows[point.selectedIndex];
          if(!row) return;
          stop();
          for(const audio of output.querySelectorAll("audio")) audio.pause();
          group.select.value=row.track.url;
          group.syncChannels();
          group.position=row.first/meta.rate;
          group.error.textContent="";
          group.paint();
          group.select.focus({preventScroll:true});
        });
        group.panel.append(el("small",{},l(
          saidGermanCopy["sound-studio.mixing_to_mono_reduces_the_level_here_by_at_least_12"],
          "Mixing to mono reduces the level here by at least 12 dB. Check each channel separately if needed. Times from clip start.")),point,jump);
      }
    }
    return group.panel;
  }
  return {stop,attach,position:root=>{
    const g=groups.get(root);
    return g?Math.min(g.meta.frames-1,Math.round(g.position*g.meta.rate)):null;
  }};
}

export function dialogueChoice(request,workspace,changed) {
  const title=id=>id==="mdx23c"?"MDX23C":"TIGER DnR";
  const list=el("select",{name:"dialogue-default"},
    workspace && el("option",{value:"inherit"},l(saidGermanCopy["sound-studio.use_global_default"],"Use global default")),
    ...["tiger-dnr","mdx23c"].map(value=>el("option",{value},title(value))));
  const auto=el("input",{type:"checkbox",name:"dialogue-auto"});
  const msg=el("small",{role:"status"});
  const box=el("details",{className:"dialogue-choice"},
    el("summary",{},l(saidGermanCopy["sound-studio.dialogue_separation"],"Dialogue separation")),
    field(workspace?l(saidGermanCopy["sound-studio.for_this_project"],"For this project"):l(saidGermanCopy["sound-studio.for_all_projects"],"For all projects"),list),
    !workspace && el("label",{},auto," ",l(saidGermanCopy["sound-studio.download_tiger_when_needed_17_2_mb"],"Download TIGER when needed · 17.2 MB")),msg);
  let current,serial=0,timer;
  const refresh=async (prepare=false,patch={})=>{
    clearTimeout(timer);
    const id=++serial;
    list.disabled=auto.disabled=true;
    try {
      const row=await request(endpoint,{action:"dialogue_preferences",workspace,prepare,...patch});
      if(serial!==id || !row.model)return;
      const prev=current;
      current=row;
      list.value=row.selection;
      auto.checked=row.auto;
      const waiting=["queued","installing"].includes(row.state);
      const ready=row.state==="ready";
      const text=ready?l(saidGermanCopy["sound-studio.ready"],"Ready"):waiting?l(saidGermanCopy["sound-studio.downloading_or_queued"],"Downloading or queued"):
        row.state==="runtime"?l(saidGermanCopy["sound-studio.files_present_check_python_runtime_"],"Files present. Check Python runtime."):
        l(saidGermanCopy["sound-studio.check_model_and_runtime_in_model_setup_"],"Check model and runtime in model setup.");
      box.querySelector("summary").textContent=l(saidGermanCopy["sound-studio.dialogue_separation_"],"Dialogue separation · ")+title(row.model)+(ready?"":" · "+text);
      msg.textContent=text+(row.model==="mdx23c"?l(saidGermanCopy["sound-studio._room_preview_up_to_30_s_mono_or_stereo_includes_sin"]," · Room preview up to 30 s, mono or stereo. Includes singing."):"");
      if(!prev || prev.model!==row.model || prev.state!==row.state || patch.value)changed(row,prev,!!patch.value);
      if(waiting)timer=setTimeout(()=>{if(box.isConnected && !box.closest("[hidden]"))refresh();},1500);
      return row;
    } catch {
      msg.textContent=l(saidGermanCopy["sound-studio.setting_not_confirmed_reopen_to_check_"],"Setting not confirmed. Reopen to check.");
      if(current){list.value=current.selection;auto.checked=current.auto;}
    } finally {if(serial===id)list.disabled=auto.disabled=false;}
  };
  list.onchange=()=>refresh(true,{revision:current?.revision,value:list.value});
  auto.onchange=()=>refresh(auto.checked,{revision:current?.revision,auto:auto.checked});
  return {box,refresh,get selected(){return current;}};
}

export function soundStudio(request, {onEffect,referenceTarget,workspace=""}={}) {
  let transferring=false, lastReference, jobTarget;
  let catalog, source, jobLabel, polling=false, busy=false, job="", timer, mode="effect";
  const option=(value,title)=>el("option",{value},title);
  const number=(max,step="1")=>el("input",{type:"number",min:"0",max:String(max),step,value:"0",required:true});
  const effect=el("select",{onchange:describe});
  const engine=el("select",{onchange:populateEffects});
  const selections=new Map();
  let previousEngine="";
  const prompt=el("textarea",{rows:2,maxLength:300});
  const at=number(86400,"0.001"),seed=number(2147483647);
  const examples=el("div",{className:"row effect-examples"});
  const effectNames=new Map([
    ["auto","Automatic"],["table-hit","Wooden table hit"],["door-knock","Door knock"],
    ["footsteps","Footsteps"],["cloth","Fabric rustle"],["door-close","Door closing"],["footstep","One step"]
  ]);
  const trackNames=new Map([
    [saidGermanCopy["sound-studio.sound_effect"],"Sound effect"],[saidGermanCopy["sound-studio.voices"],"Voices"],[saidGermanCopy["sound-studio.remainder_music_and_effects_"],"Remainder (music and effects)"],
    [saidGermanCopy["sound-studio.remainder_mono_"],"Remainder (mono)"],[saidGermanCopy["sound-studio.dialogue"],"Dialogue"],[saidGermanCopy["sound-studio.music"],"Music"],[saidGermanCopy["sound-studio.effects"],"Effects"],
    [saidGermanCopy["sound-studio.remainder"],"Remainder"],[saidGermanCopy["sound-studio.scene"],"Scene"]
  ]);
  const description=field(l(saidGermanCopy["sound-studio.description"],"Description"),prompt);
  const catalogHint=el("small",{},l(saidGermanCopy["sound-studio.this_model_only_uses_the_listed_effects_"],"This model only uses the listed effects."));
  const effectPane=el("div",{className:"stack"},
    el("small",{},l(saidGermanCopy["sound-studio.single_sound_effect_without_a_source_track_no_music_"],"Single sound effect without a source track. No music or speech.")),
    field(l(saidGermanCopy["sound-studio.generator"],"Generator"),engine),catalogHint,
    field(l(saidGermanCopy["sound-studio.sound_effect"],"Sound effect"),effect),examples,description,
    el("div",{className:"alpha-start-fields"},field(l(saidGermanCopy["sound-studio.position_s_"],"Position (s)"),at),
      field(l(saidGermanCopy["sound-studio.variation_seed_"],"Variation (seed)"),seed)));
  const model=el("select"),file=el("strong"),limit=el("small");
  let manualModel="";
  model.addEventListener("change",()=>{manualModel=model.value;});
  const start=number(0,"0.001"),end=number(0,"0.001");
  const rights=el("input",{type:"checkbox",autocomplete:"off"});
  let localURL="",generation=0;
  const localMedia=el("div",{className:"stack sound-direct"}),
        previewNote=el("small",{role:"status"}),cursor=number(0,"0.001");
  function releaseMedia(){
    generation++;
    const active=localMedia.firstChild;
    if(active){active.pause();active.removeAttribute("src");active.load();}
    localMedia.replaceChildren();
    if(localURL) URL.revokeObjectURL(localURL);
    localURL="";
    previewNote.textContent="";
  }
  async function listenSource(picture,advance=0){
    if(!source || busy || !rights.checked || !cursor.validity.valid)return;
    const selected=source,at=Math.max(0,ms(cursor)+advance);
    if(at>=(selected.limit_ms??86400000))return;
    releaseMedia();
    const serial=generation;
    cursor.value=String(at/1000);
    lock(true);
    previewNote.textContent=l(saidGermanCopy["sound-studio.loading_local_preview_"],"Loading local preview…");
    try {
      const media=await request(endpoint,{action:"listen",revision:selected.revision,
        confirmed:true,picture,start_ms:at});
      if(!dialog.open || serial!==generation || selected!==source)return;
      const video=media.type==="video/mp4";
      localURL=URL.createObjectURL(media);
      const player=el(video?"video":"audio",{controls:true,playsInline:true,src:localURL});
      player.onerror=()=>{if(serial===generation)previewNote.textContent=l(saidGermanCopy["sound-studio.cannot_play_preview_"],"Cannot play preview.");};
      localMedia.append(player);
      previewNote.textContent=(selected.title||selected.name)+" · "+(at/1000)+" s";
      await player.play().catch(()=>{});
    } catch {
      if(serial===generation)previewNote.textContent=l(saidGermanCopy["sound-studio.preview_failed_check_another_track_or_the_local_deco"],
        "Preview failed. Check another track or the local decoder.");
    } finally {lock(false);}
  }
  const hearSource=button(l(saidGermanCopy["sound-studio.listen_to_track"],"Listen to track"),()=>listenSource(false));
  const seeSource=button(l(saidGermanCopy["sound-studio.play_with_video"],"Play with video"),()=>listenSource(true));
  const back=button("−30 s",()=>listenSource(source.video!=null,-30000));
  const next=button("+30 s",()=>listenSource(source.video!=null,30000));
  const direct=el("div",{className:"stack"},
    field(l(saidGermanCopy["sound-studio.preview_from_s_"],"Preview from (s)"),cursor),
    el("div",{className:"row"},hearSource,seeSource,back,next),localMedia,previewNote,
    el("small",{},l(saidGermanCopy["sound-studio.up_to_30_s_directly_from_the_file_no_project_copy_"],
                    "Up to 30 s directly from the file. No project copy.")));
  rights.addEventListener("change",()=>{if(!rights.checked)releaseMedia();});
  cursor.addEventListener("input",releaseMedia);
  let streams=[];
  const track=el("select",{onchange:()=>selectStream(streams.find(t=>t.revision===track.value))});
  const search=el("input",{type:"search",autocomplete:"off"});
  const count=el("small",{role:"status"});
  const filterBox=el("div",{hidden:true},field(l(saidGermanCopy["sound-studio.find_audio_track"],"Find audio track"),search),count);
  const trackField=el("div",{hidden:true},filterBox,field(l(saidGermanCopy["sound-studio.audio_track"],"Audio track"),track));
  function filterTracks() {
    const query=search.value.trim().toLowerCase();
    const keep=track.value;
    const visible=streams.filter(t=>!query || [t.title,t.language,t.codec,"#"+t.index]
      .some(v=>String(v??"").toLowerCase().includes(query)));
    count.textContent=visible.length+l(saidGermanCopy["sound-studio._of_"]," of ")+streams.length;
    track.replaceChildren(option("",l(saidGermanCopy["sound-studio.select_audio_track"],"Select audio track")),...visible.map(t=>{
      const item=option(t.revision||"",["#"+t.index,t.language,t.title,t.codec,t.channels?t.channels+" ch":"",
        t.available?"":l(saidGermanCopy["sound-studio.unsupported"],"unsupported")].filter(Boolean).join(" · "));
      item.disabled=!t.available;
      return item;
    }));
    if(keep && visible.some(t=>t.revision===keep)) track.value=keep;
    else if(keep) {selectStream(null);update();}
  }
  search.addEventListener("input",filterTracks);
  const channel=el("select",{onchange:()=>{rights.checked=false;}});
  const channelHint=el("small");
  const channelField=el("div",{hidden:true},field(l(saidGermanCopy["sound-studio.single_channel"],"Single channel"),channel),channelHint);
  function channelName(id) {
    const names={FL:[saidGermanCopy["sound-studio.front_left"],"Front left"],FR:[saidGermanCopy["sound-studio.front_right"],"Front right"],
      FC:["Center","Center"],LFE:[saidGermanCopy["sound-studio.low_frequency"],"Low frequency"],BL:[saidGermanCopy["sound-studio.back_left"],"Back left"],
      BR:[saidGermanCopy["sound-studio.back_right"],"Back right"],SL:[saidGermanCopy["sound-studio.side_left"],"Side left"],SR:[saidGermanCopy["sound-studio.side_right"],"Side right"]};
    return names[id]?id+" · "+l(...names[id]):l(saidGermanCopy["sound-studio.channel_"],"Channel ")+id;
  }
  function selectStream(row) {
    releaseMedia();
    cursor.value="0";cursor.max=String(((row?.limit_ms??86400000)-1)/1000);
    const choices=row?.channel_choices||[];
    channelField.hidden=!choices.length;
    const pair=row?.channels===2;
    channel.replaceChildren(option("",pair?l(saidGermanCopy["sound-studio.both_channels"],"Both channels"):l(saidGermanCopy["sound-studio.select_a_channel"],"Select a channel")),
      ...choices.map(id=>option(id,channelName(id))));
    channelHint.textContent=pair?l(saidGermanCopy["sound-studio.the_channels_may_cancel_in_mono_during_speaker_separ"],
      "The channels may cancel in mono during speaker separation. Try #1 or #2 individually if needed."):row?.layout?row.layout+l(saidGermanCopy["sound-studio._the_center_may_include_effects_"]," · The center may include effects."):
      l(saidGermanCopy["sound-studio.unknown_speaker_layout_check_the_channel_by_ear_"],"Unknown speaker layout. Check the channel by ear.");
    rights.checked=false;
    previousResults();
    source=row;
    full=!!row && row.limit_ms>catalog.limit_seconds*1000;
    range.hidden=!row;
    if(!row) {file.textContent="";return;}
    if(row.preview_only){file.textContent=[row.name,row.title,row.codec].filter(Boolean).join(" · ");return;}
    const duration=(row.limit_ms??Math.ceil(row.seconds*1000))/1000;
    file.textContent=[row.name,(row.seconds??duration).toFixed(3)+" s",row.rate+" Hz",row.channels+(row.channels===1?l(saidGermanCopy["sound-studio._channel"]," channel"):l(saidGermanCopy["sound-studio._channels"]," channels"))].join(" · ");
    start.max=end.max=String(duration);
    start.value="0";
    end.value=String(Math.min(catalog.limit_seconds,Number(end.max)));
  }
  const pick=button([icon("projects"),l(saidGermanCopy["sound-studio.choose_audio"],"Choose audio")],async()=>{
    if(busy) return;
    lock(true);
    note.textContent=l(saidGermanCopy["sound-studio.choose_a_file_on_the_said_computer_"],"Choose a file on the SAID computer…");
    try {
      const row=await request(endpoint,{action:"pick"});
      note.textContent="";
      if(row.cancelled) return;
      streams=row.tracks||[];
      trackField.hidden=!streams.length;
      search.value="";
      filterBox.hidden=streams.length<6;
      filterTracks();
      selectStream(row.tracks?null:row);
      if(catalog.dialogue_defaults && mode==="separate" && !source?.preview_only && (!model.value || model.value==="tiger-dnr"))void preference.refresh(true);
      if(row.capped) note.textContent=l(saidGermanCopy["sound-studio.showing_the_first_4096_matches_"],"Showing the first 4096 matches.");
      else if(streams.length) note.textContent=row.name+" · "+l(saidGermanCopy["sound-studio.file_metadata_listen_before_use_"],"File metadata. Listen before use.");
      if(row.missing_lz4){
        note.textContent+=(note.textContent?" ":"")+row.missing_lz4+l(
          " komprimierte BSA-Einträge benötigen LZ4. Installiere die optionale Erweiterung [bsa] und öffne das Archiv erneut.",
          " compressed BSA entries need LZ4. Install the optional [bsa] extra and reopen the archive.");
      }
    } catch {
      releaseMedia();
      trackField.hidden=true;
      channelField.hidden=true;
      previousResults();
      source=null;
      rights.checked=false;
      file.textContent="";
      range.hidden=true;
      note.textContent=l(saidGermanCopy["sound-studio.cannot_read_file_check_its_format_and_local_decoder_"],"Cannot read file. Check its format and local decoder.");
    } finally {lock(false);}
  });
  let full=false;
  const supportsFull=()=>["mdx23c","tiger-dnr"].includes(model.value);
  const whole=()=>supportsFull() && full;
  function setScope(value) {
    if(full!==value) rights.checked=false;
    full=value;
    update();
  }
  const wholeButton=button(l(saidGermanCopy["sound-studio.full_track"],"Full track"),()=>setScope(true));
  const clipButton=button(l(saidGermanCopy["sound-studio.selection"],"Selection"),()=>setScope(false));
  const scope=el("div",{className:"row",hidden:true},wholeButton,clipButton);
  const clipRange=el("div",{className:"stack"},limit,
    el("div",{className:"alpha-start-fields"},field(l(saidGermanCopy["sound-studio.from_s_"],"From (s)"),start),field(l(saidGermanCopy["sound-studio.to_s_"],"To (s)"),end)));
  const fullHint=el("small",{hidden:true});
  let protectGaps=true;
  const bedField=button(l(saidGermanCopy["sound-studio.preserve_speech_gaps_12_ms_fades"],"Preserve speech gaps · 12 ms fades"),()=>{
    protectGaps=!protectGaps;
    bedField.setAttribute("aria-pressed",String(protectGaps));
    bedField.textContent=protectGaps?l(saidGermanCopy["sound-studio.preserve_speech_gaps_12_ms_fades"],"Preserve speech gaps · 12 ms fades"):
      l(saidGermanCopy["sound-studio.gap_protection_off_separated_tracks_only"],"Gap protection off · separated tracks only");
    update();
  },{"aria-pressed":"true",className:"speech-bed"});
  const range=el("div",{className:"stack",hidden:true},scope,fullHint,bedField,clipRange,
    el("label",{className:"inline"},rights,l(saidGermanCopy["sound-studio.i_have_permission_to_play_and_process_this_file_loca"],"I have permission to play and process this file locally.")),direct);
  const speakers=el("small",{hidden:true},l(saidGermanCopy["sound-studio.stereo_is_mixed_to_mono_voices_a_and_b_may_switch_be"],
    "Stereo is mixed to mono. Voices A and B may switch between excerpts."));
  const mdxHint=el("small",{hidden:true},l(
    saidGermanCopy["sound-studio.mdx23c_separates_voices_including_singing_from_the_r"],
    "MDX23C separates voices including singing from the rest. CPU processing can take several minutes."));
  const processing=field(l(saidGermanCopy["sound-studio.processing"],"Processing"),model);
  const preference=dialogueChoice(request,workspace,(row,prev,explicit)=>{
    if(explicit)manualModel="";
    if(manualModel || job)return;
    if(row.state==="ready" && !Array.from(model.options).some(o=>o.value===row.model)){
      if(!busy)void load();
      return;
    }
    if(explicit || !prev || !model.value || model.value===prev.model || row.model!==prev.model){
      model.value=row.state==="ready"?row.model:"";
      if(catalog)update();
    }
  });
  const formats=el("small",{});
  const formatHelp=el("details",{},el("summary",{},l(saidGermanCopy["sound-studio.file_formats_and_decoders"],"File formats and decoders")),formats);
  const splitPane=el("div",{className:"stack",hidden:true},
    el("small",{},l(saidGermanCopy["sound-studio.separated_tracks_may_contain_voice_remnants_separati"],
      "Separated tracks may contain voice remnants. Separation does not identify speakers.")),
    el("small",{},l(saidGermanCopy["sound-studio.mono_stereo_or_multichannel_audio_"],"Mono, stereo or multichannel audio · "),"WAV, FLAC, MKV, MP4, BIK, BK2, BSA, BA2, FUZ, XWM, ADX, DSP, VAG, AFS, ZIP, …"),
    pick,trackField,file,formatHelp,channelField,preference.box,processing,speakers,mdxHint,range);
  const unavailable=el("details",{},el("summary",{},l(saidGermanCopy["sound-studio.unavailable_models"],"Unavailable models")));
  const create=button("",submit,{className:"primary"});
  const reason=el("small",{role:"status"});
  const modes=["effect","separate","listen"];
  const tabs=modes.map((id,i)=>button([icon(i?"layers":"brand"),
    [l(saidGermanCopy["sound-studio.sound_effect"],"Sound effect"),l(saidGermanCopy["sound-studio.separate_audio"],"Separate audio"),l(saidGermanCopy["sound-studio.play_media"],"Play media")][i]],
    ()=>{if(mode!==id){previousResults();releaseMedia();}mode=id;update();
      if(id==="separate" && catalog?.dialogue_defaults)void preference.refresh(!!source && !source.preview_only);
    }));
  const controls=el("fieldset",{className:"stack",hidden:true,oninput:update,onchange:update},
    el("div",{className:"row"},tabs),effectPane,splitPane,unavailable,reason,create);
  const note=el("p",{role:"status"});
  const progress=el("progress",{hidden:true,"aria-label":l(saidGermanCopy["sound-studio.local_processing"],"Local processing")});
  const retry=button(l(saidGermanCopy["sound-studio.check_again"],"Check again"),()=>job?poll():load(),{hidden:true});
  const output=el("div",{className:"stack sound-results"});
  const compare=comparisonPlayer(output);
  const chosen=new Map(),titles=new Map();
  const timeline=el("div",{className:"stack"});
  const entries=()=>[...chosen.values()].flatMap(group=>group.rows);
  function addCue(group,copy) {
    const {cue,rows}=group;
    const pos=number(86400,"0.001"),level=number(200);
    pos.value=String((copy?Math.min(86400000,ms(copy.pos)+Math.ceil(cue.length48/48)):cue.at_ms)/1000);
    level.min="1";
    level.value=copy?copy.level.value:"100";
    const contact=el("input",{type:"checkbox",autocomplete:"off"});
    contact.checked=!!copy?.contact.checked;
    const row={cue,pos,level,contact};
    const repeat=button(l(saidGermanCopy["sound-studio.repeat"],"Repeat"),()=>addCue(group,row));
    const remove=button(l(saidGermanCopy["sound-studio.remove"],"Remove"),()=>{
      rows.splice(rows.indexOf(row),1);
      row.node.remove();
      if(!rows.length) {
        chosen.delete(cue.id);
        group.check.checked=false;
        group.check.focus();
      } else rows[0].pos.focus();
      refreshScene();
    });
    row.repeat=repeat;
    row.node=el("div",{className:"stack sound-placement"},
      el("strong",{},titles.get(cue.id)),
      el("div",{className:"alpha-start-fields"},field(l(saidGermanCopy["sound-studio.cue_s_"],"Cue (s)"),pos),
        field(l(saidGermanCopy["sound-studio.level_"],"Level (%)"),level)),
      ...(cue.contact_frames?[el("label",{className:"inline"},contact,
        l(saidGermanCopy["sound-studio.time_the_first_contact"],"Time the first contact"))]:[]),
      el("div",{className:"row"},repeat,remove));
    rows.push(row);
    timeline.append(row.node);
    refreshScene();
    if(copy) pos.focus();
  }
  const sceneNote=el("small",{role:"status"});
  const preview=button(l(saidGermanCopy["sound-studio.create_scene_preview"],"Create scene preview"),()=>{
    if(busy || job || preview.disabled) return;
    pause();
    const placements=entries().map(r=>({id:r.cue.id,at_ms:ms(r.pos),percent:r.level.valueAsNumber,
      ...(r.contact.checked?{contact:true}:{})}));
    jobLabel=l(saidGermanCopy["sound-studio.scene_preview"],"Scene preview")+" · "+placements.length;
    startJob({action:"scene",placements});
  });
  const scene=el("fieldset",{className:"stack",hidden:true,oninput:refreshScene,onchange:refreshScene},
    el("legend",{},l(saidGermanCopy["sound-studio.scene_effects"],"Scene effects")),timeline,sceneNote,preview);
  function refreshScene() {
    const items=entries();
    const rows=items.map(r=>({...r.cue,at_ms:ms(r.pos),trim:r.contact.checked?r.cue.contact_frames:0}));
    const invalid=items.some(r=>!r.pos.validity.valid || !r.level.validity.valid);
    const duplicate=new Set(rows.map(c=>c.id+"/"+(c.at_ms*48-c.trim))).size!==rows.length;
    items.forEach(r=>{r.repeat.disabled=items.length>=16 || !r.pos.validity.valid || !r.level.validity.valid ||
      ms(r.pos)+Math.ceil(r.cue.length48/48)>86400000;});
    const start=Math.max(0,Math.min(...rows.map(c=>c.at_ms))-1000);
    const fits=rows.every(c=>(c.at_ms-start)*48+c.length48-c.trim<=30*48000);
    scene.hidden=!rows.length;
    preview.disabled=busy || invalid || duplicate || !rows.length || rows.length>16 || !fits;
    sceneNote.textContent=invalid?l(saidGermanCopy["sound-studio.cue_0_to_86400_s_level_1_to_200_in_whole_numbers_"],
        "Cue 0 to 86400 s, level 1 to 200% in whole numbers."):
      duplicate?l(saidGermanCopy["sound-studio.same_effect_twice_at_the_same_time_"],"Same effect twice at the same time."):
      rows.length>16?l(saidGermanCopy["sound-studio.choose_up_to_16_effects_"],"Choose up to 16 effects."):
      !fits?l(saidGermanCopy["sound-studio.selection_including_lead_in_exceeds_30_s_choose_effe"],
        "Selection including lead-in exceeds 30 s. Choose effects closer together."):
      rows.length+l(saidGermanCopy["sound-studio._selected_up_to_1_s_lead_in_times_refer_to_clip_star"],
        " selected · up to 1 s lead-in. Times refer to clip starts unless contact is selected.");
  }
  const dialog=el("dialog",{className:"sound-studio","aria-label":l(saidGermanCopy["sound-studio.sound_studio"],"Sound studio")},
    el("div",{className:"section-head"},el("h2",{},icon("brand"),l(saidGermanCopy["sound-studio.sound_studio"],"Sound studio")),
      button(l(saidGermanCopy["sound-studio.close"],"Close"),()=>{if(!transferring) dialog.close();})),
    el("small",{},l(saidGermanCopy["sound-studio.local_to_the_said_computer_no_upload_results_stay_se"],
      "Local to the SAID computer. No upload. Results stay separate from the project.")),
    controls,note,progress,retry,scene,output);
  function pause() { compare.stop(); for(const audio of output.querySelectorAll("audio")) audio.pause(); }
  dialog.oncancel=event=>{if(transferring) event.preventDefault();};
  dialog.onclose=()=>{clearTimeout(timer);releaseMedia();pause();rights.checked=false;update();dialog.remove();};
  function populateEffects() {
    if(effect.value) selections.set(previousEngine,effect.value);
    previousEngine=engine.value;
    const selected=catalog.models.find(m=>m.task==="effects" && m.available && m.id===engine.value);
    const allowed=catalog.effects.filter(e=>selected ? e.id!=="auto" &&
      (selected.effect_ids===undefined || (Array.isArray(selected.effect_ids) && selected.effect_ids.includes(e.id))) :
      !e.model_only);
    effect.replaceChildren(...allowed.map(e=>option(e.id,l(e.name,effectNames.get(e.id) || e.name))));
    const remembered=selections.get(engine.value);
    if(allowed.some(e=>e.id===remembered)) effect.value=remembered;
    else if(allowed.some(e=>e.id==="table-hit")) effect.value="table-hit";
    effect.disabled=!allowed.length;
    catalogHint.hidden=!engine.value;
    describe();
  }
  function describe() {
    const row=catalog.effects.find(item=>item.id===effect.value);
    // Only automatic mode actually reads a prompt. Preserve the user's words
    // while trying a fixed effect, but never submit the hidden description.
    const auto=!engine.value && row?.id==="auto";
    description.hidden=prompt.disabled=examples.hidden=!auto;
    examples.replaceChildren();
    if(!auto)return;
    const local=l(row.examples?.[0] || saidGermanCopy["sound-studio.fist_hitting_a_wooden_table"],"Fist hitting a wooden table");
    const soft=l(row.examples?.[1] || saidGermanCopy["sound-studio.soft_fabric_rustle"],"Soft fabric rustle");
    prompt.placeholder=local;
    examples.append(el("small",{},l(saidGermanCopy["sound-studio.use_an_example"],"Use an example")),...[local,soft].map(text=>
      button(text,()=>{
        if(prompt.value.trim() && ![local,soft].includes(prompt.value) &&
           !confirm(l(saidGermanCopy["sound-studio.replace_the_description_with_this_example_"],"Replace the description with this example?")))return;
        prompt.value=text;
        prompt.dispatchEvent(new Event("input",{bubbles:true}));
        prompt.focus();
      })));
  }
  function update() {
    if (!catalog) return;
    const split=mode!=="effect";
    const all=whole();
    const previewOnly=mode==="listen" || !!source?.preview_only;
    processing.hidden=previewOnly;
    preference.box.hidden=previewOnly || !catalog.dialogue_defaults;
    formatHelp.hidden=!split;
    seeSource.hidden=source?.video==null;
    hearSource.hidden=source?.channels===0 || source?.audio===null;
    const off=busy || !rights.checked || !cursor.validity.valid;
    hearSource.disabled=seeSource.disabled=off;
    back.disabled=off || ms(cursor)<=0;
    next.disabled=off || ms(cursor)+30000>=(source?.limit_ms??86400000);
    if(!split || !rights.checked)releaseMedia();
    scope.hidden=previewOnly || !supportsFull();
    wholeButton.setAttribute("aria-pressed",String(all));
    clipButton.setAttribute("aria-pressed",String(!all));
    channelField.hidden=previewOnly || all || !source?.channel_choices?.length;
    clipRange.hidden=all || previewOnly;
    fullHint.hidden=!all || previewOnly;
    bedField.hidden=!all || previewOnly || !catalog?.speech_bed;
    if(all && source){
      const protect=!bedField.hidden && protectGaps;
      const size=(source.rate*source.channels*source.limit_ms/1000*(protect?16:12)/1024**3).toFixed(2);
      fullHint.textContent=(protect?l(saidGermanCopy["sound-studio.four_wav_files_about_"],"Four WAV files · about "):l(saidGermanCopy["sound-studio.all_channels_three_wav_files_about_"],"All channels · three WAV files · about "))+size+
        l(saidGermanCopy["sound-studio._gib_full_movies_may_take_a_long_time_on_cpu_restart"],
          " GiB. Full movies may take a long time on CPU. Restart the same track after an interruption to check the last saved position.");
    }
    mdxHint.hidden=previewOnly || model.value!=="mdx23c" || all;
    speakers.hidden=previewOnly || !catalog.models.some(m=>m.id===model.value && m.task==="speakers");
    splitPane.hidden=!split;
    effectPane.hidden=split;
    tabs.forEach((tab,i)=>tab.setAttribute("aria-pressed",String(modes[i]===mode)));
    create.textContent=split && all?l(saidGermanCopy["sound-studio.separate_full_track"],"Separate full track"):split?(model.value==="extract"?l(saidGermanCopy["sound-studio.save_clip"],"Save clip"):l(saidGermanCopy["sound-studio.separate_selection"],"Separate selection")):l(saidGermanCopy["sound-studio.create_sound_effect"],"Create sound effect");
    reason.textContent=mode==="listen" ? (!source?l(saidGermanCopy["sound-studio.choose_a_file_and_a_track_if_needed_"],"Choose a file and a track if needed."):
      !rights.checked?l(saidGermanCopy["sound-studio.confirm_local_playback_"],"Confirm local playback."):""):split && previewOnly?l(saidGermanCopy["sound-studio.playback_only_separation_is_unavailable_for_this_sou"],"Playback only. Separation is unavailable for this source."):split ?
      !model.value ? l(saidGermanCopy["sound-studio.choose_processing_"],"Choose processing.") :
      !source ? l(saidGermanCopy["sound-studio.choose_a_file_and_an_audio_track_"],"Choose a file and an audio track.") :
      !all && source.channel_choices && source.channels!==2 && !channel.value ? l(saidGermanCopy["sound-studio.select_one_channel_"],"Select one channel.") :
      !all && (!start.validity.valid || !end.validity.valid || end.valueAsNumber<=start.valueAsNumber ||
        ms(end)-ms(start)>catalog.limit_seconds*1000) ? limit.textContent :
      !rights.checked ? l(saidGermanCopy["sound-studio.confirm_permission_for_this_source_"],"Confirm permission for this source.") : "" :
      !effect.value ? l(saidGermanCopy["sound-studio.no_sound_effect_available_"],"No sound effect available.") :
      effect.value==="auto" && !prompt.value.trim() ? l(saidGermanCopy["sound-studio.describe_the_sound_for_automatic_selection_"],"Describe the sound for automatic selection.") :
      !at.validity.valid || !seed.validity.valid ? l(saidGermanCopy["sound-studio.time_0_to_86400_s_integer_seed_0_to_2147483647_"],"Time 0 to 86400 s, integer seed 0 to 2147483647.") : "";
    create.disabled=!!reason.textContent || busy;
    create.hidden=split && previewOnly;
    reason.hidden=!reason.textContent;
  }
  function lock(value) {
    busy=controls.disabled=scene.disabled=value;
    for(const action of output.querySelectorAll(".split-dialogue,.sound-to-take,.swap-controls")) action.disabled=value;
    for(const input of output.querySelectorAll(".sound-cue")) input.disabled=value;
    refreshScene();
    progress.hidden=!value;
    if(!value) progress.removeAttribute("value");
    if(catalog) update();
  }
  const ms=input=>Math.round(input.valueAsNumber*1000);
  async function load() {
    lock(true);
    retry.hidden=true;
    try {
      const data=await request(endpoint);
      const available=task=>data.models.filter(m=>m.available && task.includes(m.task));
      const split=available(["dialogue","speakers"]);
      model.replaceChildren(option("",l(saidGermanCopy["sound-studio.choose"],"Choose")),
        ...(data.extract?[option("extract",l(saidGermanCopy["sound-studio.original_only_no_ai"],"Original only · no AI"))]:[]),...split.map(m=>option(m.id,
        (m.id==="mdx23c"?l(saidGermanCopy["sound-studio.vocals_and_remainder"],"Vocals and remainder"):m.task==="speakers"?l(saidGermanCopy["sound-studio.voices"],"Voices"):l(saidGermanCopy["sound-studio.dialogue"],"Dialogue"))+" · "+m.name)));
      pick.disabled=model.disabled=!split.length && !data.extract;
      engine.replaceChildren(option("",l(saidGermanCopy["sound-studio.local_synthetic_sound_effect"],"Local · Synthetic sound effect")),
        ...available(["effects"]).map(m=>option(m.id,l(saidGermanCopy["sound-studio.local_ai_"],"Local AI · ")+m.name)));
      const missing=data.models.filter(m=>!m.available);
      unavailable.hidden=!missing.length;
      unavailable.replaceChildren(unavailable.firstChild,...missing.map(m=>el("p",{},m.name," · ",m.reason===saidGermanCopy["sound-studio.source_message"]?l(m.reason,"Local runtime or model files missing"):m.reason)));
      limit.textContent=l(saidGermanCopy["sound-studio.from_audio_track_start_start_before_end_at_most_"],"From audio track start, start before end, at most ")+data.limit_seconds+" s.";
      catalog=data;
      const preferred=preference.selected;
      if(manualModel && Array.from(model.options).some(o=>o.value===manualModel))model.value=manualModel;
      else if(preferred?.state==="ready")model.value=preferred.model;
      if(data.dialogue_defaults && mode==="separate")void preference.refresh();
      formats.textContent=[(data.playback?.extensions||[]).join(", "),
        data.playback?.vgmstream?l(saidGermanCopy["sound-studio.vgmstream_found_"],"vgmstream found."):l("vgmstream optional.","vgmstream optional."),
        data.playback?.bink_tools?l(saidGermanCopy["sound-studio.bink_tools_configured_"],"Bink tools configured."):
          l(saidGermanCopy["sound-studio.bk2_needs_a_compatible_bink_2_decoder_"],"BK2 needs a compatible Bink 2 decoder."),
        l(saidGermanCopy["sound-studio.open_game_archives_directly_unreal_pak_godot_pck_and"],
          "Open game archives directly. Unreal PAK, Godot PCK and, with optional readers, Unity AudioClips and IoStore. Some games use protected or custom formats."),
        l(saidGermanCopy["sound-studio.extensions_are_hints_playback_depends_on_the_data_in"],
          "Extensions are hints. Playback depends on the data in the file.")].join(" ");
      populateEffects();
      controls.hidden=false;
      note.textContent="";
    } catch {
      note.textContent=l(saidGermanCopy["sound-studio.sound_studio_unavailable_check_your_session_"],"Sound studio unavailable. Check your session.");
      retry.hidden=false;
    } finally {lock(false);}
  }
  function receive(data) {
    if(!jobId.test(data.id) || (job && job!==data.id) || !["running","ready","failed"].includes(data.state)) throw Error();
    const checkpoint=Number.isSafeInteger(data.checkpoint_frames) && data.checkpoint_frames>0 && data.rate>0;
    const position=frames=>{
      const ms=Math.round(1000*frames/data.rate);
      const two=n=>String(Math.floor(n)).padStart(2,"0");
      return [two(ms/3600000),two(ms/60000%60),two(ms/1000%60)].join(":")+
        l(saidGermanCopy["sound-studio._"],".")+String(ms%1000).padStart(3,"0");
    };
    if(data.state==="running") {
      job=data.id;
      if(data.total>0 && data.processed>=0) {
        progress.max=data.total;
        progress.value=data.processed;
      }
      note.textContent=data.phase==="lookup"?l(saidGermanCopy["sound-studio.checking_audio_and_previous_results_"],"Checking audio and previous results…"):
        data.phase==="verify"?l(saidGermanCopy["sound-studio.checking_output_files_"],"Checking output files…"):
        data.phase==="speech_bed"?l(saidGermanCopy["sound-studio.speech_protection_"],"Speech protection · ")+(data.total?Math.floor(100*data.processed/data.total)+" %":"…"):
        data.phase==="checkpoint"?l(saidGermanCopy["sound-studio.checking_saved_progress_"],"Checking saved progress…"):
        checkpoint && data.total>0 && data.processed>=data.checkpoint_frames ?
          l(saidGermanCopy["sound-studio.resuming_from_"],"Resuming from ")+position(data.checkpoint_frames)+" · "+Math.floor(100*data.processed/data.total)+" %":
        data.total>0 ? l(saidGermanCopy["sound-studio.full_track_"],"Full track · ")+Math.floor(100*data.processed/data.total)+" %":
        data.phase==="queued" && data.full_track ? l(saidGermanCopy["sound-studio.waiting_for_processing_capacity_for_the_full_track_"],"Waiting for processing capacity for the full track.") :
        data.phase==="queued" ? l(saidGermanCopy["sound-studio.waiting_for_a_cpu_slot_up_to_10_minutes_"],"Waiting for a CPU slot · up to 10 minutes.") :
        Number.isSafeInteger(data.batches) && data.batches>0 ?
          l(saidGermanCopy["sound-studio.mdx23c_on_cpu_processed_blocks_"],"MDX23C on CPU · processed blocks ")+data.batches :
        data.message || l(saidGermanCopy["sound-studio.processing_locally_"],"Processing locally…");
      if(dialog.open) timer=setTimeout(poll,1200);
      return;
    }
    job="";
    lock(false);
    if(data.state==="failed") {
      note.textContent=data.failure==="invalid_result" ?
        l(saidGermanCopy["sound-studio.could_not_verify_the_saved_separation_files_unchange"],"Could not verify the saved separation. Files unchanged. Check the output folder.") + " " + (data.check_folder || "") :
        checkpoint && data.failure==="full_track" ?
        l(saidGermanCopy["sound-studio.separation_interrupted_progress_saved_at_"],"Separation interrupted. Progress saved at ")+position(data.checkpoint_frames)+
        l(saidGermanCopy["sound-studio._select_separate_full_track_to_verify_and_resume_"],'. Select “Separate full track” to verify and resume.') :
        data.failure==="full_busy" ? l(saidGermanCopy["sound-studio.a_full_track_is_already_being_processed_"],"A full track is already being processed.") :
        data.failure==="full_track" ? l(saidGermanCopy["sound-studio.separation_interrupted_restart_the_same_track_to_che"],"Separation interrupted. Restart the same track to check for a saved position.") :
        data.failure==="timeline" ?
        l(saidGermanCopy["sound-studio.cannot_verify_a_continuous_audio_timeline_choose_a_c"],"Cannot verify a continuous audio timeline. Choose a continuous track.") :
        data.failure==="mono_cancel" ?
        l(saidGermanCopy["sound-studio.both_channels_cancel_in_mono_choose_channel_1_or_2_f"],
          "Both channels cancel in mono. Choose channel #1 or #2 for voice separation on the result or source and confirm again.") :
        data.failure==="admission" ?
        l(saidGermanCopy["sound-studio.cpu_admission_unconfirmed_source_tracks_are_preserve"],"CPU admission unconfirmed. Source tracks are preserved.") :
        data.failure==="space"?l(saidGermanCopy["sound-studio.not_enough_free_space_for_the_requested_wav_files_"],"Not enough free space for the requested WAV files."):
        data.failure==="publish"?l(saidGermanCopy["sound-studio.output_folder_locked_or_occupied_working_files_are_r"],"Output folder locked or occupied. Working files are retained."):
        data.failure==="dialogue"?l(saidGermanCopy["sound-studio.source_track_missing_or_changed_"],"Source track missing or changed."):
        data.message===saidGermanCopy["sound-studio.source_message_2"]?l(data.message,"Check the source, selection or local model installation."):
        data.message || l(saidGermanCopy["sound-studio.processing_failed_check_source_and_model_"],"Processing failed. Check source and model.");
      if(dialog.open && checkpoint && data.failure==="full_track" && !create.disabled && whole()) {
        create.focus({preventScroll:true});
        note.scrollIntoView({block:"nearest"});
      }
      if(dialog.open && data.failure==="mono_cancel") note.scrollIntoView({block:"nearest"});
      return;
    }
    if(data.full_track && data.folder && data.rate>0 && data.frames>0) {
      note.textContent=data.reused?l(saidGermanCopy["sound-studio.existing_tracks_verified_no_new_separation_needed_"],"Existing tracks verified. No new separation needed."):
        data.resumed_frames>0?l(saidGermanCopy["sound-studio.full_track_saved_resumed_from_"],"Full track saved. Resumed from ")+position(data.resumed_frames)+".":
        l(saidGermanCopy["sound-studio.full_track_saved_"],"Full track saved.");
      const location=el("code",{style:"overflow-wrap:anywhere",tabIndex:0},data.folder);
      const copy=button(l(saidGermanCopy["sound-studio.copy_folder_path"],"Copy folder path"),async()=>{
        try {
          await navigator.clipboard.writeText(data.folder);
          copy.textContent=l(saidGermanCopy["sound-studio.copied"],"Copied");
        } catch {location.focus();}
      });
      output.prepend(el("section",{className:"stack"},el("strong",{},jobLabel),
        el("small",{},data.rate+" Hz · "+data.channels+(data.channels===1?l(saidGermanCopy["sound-studio._channel_"]," channel · "):l(saidGermanCopy["sound-studio._channels_"]," channels · "))+(data.frames/data.rate).toFixed(3)+" s"),
        el("div",{},l("0.wav · Original","0.wav · Original")),
        el("div",{},l(saidGermanCopy["sound-studio.1_wav_voices"],"1.wav · Voices")),
        el("div",{},l(saidGermanCopy["sound-studio.2_wav_remainder_music_and_effects_"],"2.wav · Remainder (music and effects)")),
        location,copy,
        data.bed_folder && el("div",{className:"stack"},
          el("strong",{},l(saidGermanCopy["sound-studio.3_wav_background_with_protected_pauses"],"3.wav · Background with protected pauses")),
          el("small",{},data.speech_count+l(saidGermanCopy["sound-studio._detected_speech_regions_listen_before_use_original_"]," detected speech regions · listen before use. Original samples are preserved elsewhere.")),
          el("code",{style:"overflow-wrap:anywhere",tabIndex:0},data.bed_folder)),
        data.bed_issue && el("small",{role:"alert"},l(saidGermanCopy["sound-studio.separated_tracks_are_saved_check_storage_and_local_s"],
          "Separated tracks are saved. Check storage and local speech detection to retry gap protection."))));
      return;
    }
    const path=new RegExp("^"+endpoint+"/"+data.id+"/[0-9]+\\.wav$");
    const tracks=data.tracks.filter(t=>typeof t.url==="string" && path.test(t.url))
      .map(t=>({...t,label:l(t.label,trackNames.get(t.label)||t.label)}));
    if(!tracks.length) throw Error();
    note.textContent=l(saidGermanCopy["sound-studio.ready_press_play_to_listen_"],"Ready · Press play to listen.");
    const label=jobLabel, onReference=jobTarget;
    const canSplit=data.can_split_dialogue && catalog.models.some(m=>m.id==="tiger-speech" && m.available);
    const splitChannel=canSplit && tracks[0]?.channels===2 && tracks[1]?.channels===2 ?
      el("select",{className:"split-dialogue"},option("",l(saidGermanCopy["sound-studio.mix_both_to_mono"],"Mix both to mono")),
        option("#1",l(saidGermanCopy["sound-studio.left_only_1_"],"Left only (#1)")),option("#2",l(saidGermanCopy["sound-studio.right_only_2_"],"Right only (#2)"))):null;
    function split(action){
      if(busy||job) return;
      pause();
      const selected=splitChannel?.value;
      const title=action==="split_original"?l(saidGermanCopy["sound-studio.voices_from_original"],"Voices from original"):
        l(saidGermanCopy["sound-studio.voices_from_dialogue"],"Voices from dialogue");
      jobLabel=label+" · "+title+(selected?" · "+selected:"");
      startJob({action,parent:data.id,confirmed:true,...(selected?{split_channel:selected}:{})},onReference);
    }
    const next=canSplit?el("div",{className:"stack"},
      el("small",{},l(saidGermanCopy["sound-studio.the_dialogue_track_may_have_lost_speech_compare_agai"],
        "The dialogue track may have lost speech. Compare against direct separation. A and B may switch.")),
      splitChannel?field(l(saidGermanCopy["sound-studio.channel_for_voice_separation"],"Channel for voice separation"),splitChannel):null,
      button(l(saidGermanCopy["sound-studio.separate_voices_from_the_original"],"Separate voices from the original"),
        ()=>split("split_original"),{className:"split-dialogue"}),
      button(l(saidGermanCopy["sound-studio.separate_two_voices_from_dialogue"],"Separate two voices from dialogue"),
        ()=>split("split_dialogue"),{className:"split-dialogue"})):null;
    const details=[];
    if(data.can_swap===true && data.comparison){
      const {frames,rate,root}=data.comparison;
      const number=(max,value)=>el("input",{type:"number",min:"0",max:String(max),step:"1",value});
      const first=number(frames-1,""),end=number(frames,String(frames));
      const fade=el("select",{},option("0",l(saidGermanCopy["sound-studio.off_exact_swap"],"Off · exact swap")),
        ...[1,5,10,20].map(ms=>option(String(ms),ms+" ms")));
      const fadeFrames=()=>Math.round(rate*Number(fade.value)/1000);
      const fits=()=>{
        const edges=Number(first.valueAsNumber>0)+Number(end.valueAsNumber<frames);
        return !fadeFrames() || (edges>0 && edges*fadeFrames()<=end.valueAsNumber-first.valueAsNumber);
      };
      const status=el("small",{role:"status"});
      const time=n=>(n/rate).toFixed(4)+" s";
      const valid=()=>Number.isInteger(first.valueAsNumber) && Number.isInteger(end.valueAsNumber) &&
        first.valueAsNumber>=0 && first.valueAsNumber<end.valueAsNumber && end.valueAsNumber<=frames;
      const updateRange=()=>{
        status.textContent=!valid()?l(saidGermanCopy["sound-studio.set_a_start_before_the_end_"],"Set a start before the end."):
          !fits()?l(saidGermanCopy["sound-studio.shorten_the_fade_or_turn_it_off_for_a_full_clip_"],"Shorten the fade or turn it off for a full clip."):
          time(first.valueAsNumber)+" – "+time(end.valueAsNumber)+(fadeFrames()?" · "+fadeFrames()+
            l(saidGermanCopy["sound-studio._samples_per_cut"]," samples per cut"):"");
        apply.disabled=!valid() || !fits();
      };
      const here=input=>{
        pause();
        const pos=compare.position(root);
        if(pos!==null) input.value=String(pos);
        updateRange();
      };
      const apply=button(l(saidGermanCopy["sound-studio.swap_into_new_tracks"],"Swap into new tracks"),()=>{
        if(busy || job || !valid() || !fits()) return;
        pause();
        const a=first.valueAsNumber,b=end.valueAsNumber;
        jobLabel=label+" · "+l(saidGermanCopy["sound-studio.swap"],"Swap")+" ["+a+", "+b+")";
        if(fadeFrames()) jobLabel+=" · "+fade.value+" ms";
        startJob({action:"swap",parent:data.id,first:a,end:b,confirmed:true,
          ...(fadeFrames()?{fade_frames:fadeFrames()}:{})},onReference);
      },{className:"swap-apply"});
      fade.onchange=first.oninput=end.oninput=updateRange;
      updateRange();
      details.push(el("details",{className:"speaker-swap",ontoggle:updateRange},
        el("summary",{},l(saidGermanCopy["sound-studio.swap_a_and_b_in_a_range"],"Swap A and B in a range")),
        el("fieldset",{className:"stack swap-controls"},el("small",{},l(saidGermanCopy["sound-studio.set_the_comparison_cursor_where_voices_switch_sample"],
          "Set the comparison cursor where voices switch. Samples from clip start, end excluded. Hard cuts may click. Originals are preserved.")),
        field(l(saidGermanCopy["sound-studio.start_sample"],"Start sample"),first),button(l(saidGermanCopy["sound-studio.start_at_cursor"],"Start at cursor"),()=>here(first)),
        field(l(saidGermanCopy["sound-studio.end_sample"],"End sample"),end),button(l(saidGermanCopy["sound-studio.end_at_cursor"],"End at cursor"),()=>here(end)),
        button(l(saidGermanCopy["sound-studio.to_clip_end"],"To clip end"),()=>{end.value=String(frames);updateRange();}),
        field(l(saidGermanCopy["sound-studio.fade_per_cut"],"Fade per cut"),fade),
        el("small",{},l(saidGermanCopy["sound-studio.inside_the_selection_only_both_voices_briefly_mix_an"],
          "Inside the selection only. Both voices briefly mix and may become quieter. Listen before using.")),status,apply)));
    }
    if(data.cue?.id===data.id) {
      const {id,at_ms,length48,contact_frames}=data.cue;
      const url=endpoint+"/"+id+"/0.wav";
      if(typeof onEffect==="function" && data.tracks.length===1 && tracks[0].url===url &&
        Number.isSafeInteger(at_ms) && at_ms>=0 && at_ms<=86400000 &&
        Number.isSafeInteger(length48) && length48>0 && length48<=240000 &&
        (contact_frames===undefined || (Number.isSafeInteger(contact_frames) && contact_frames>=0 && contact_frames<length48))) {
        const feedback=el("small",{role:"status"});
        const transfer=button(l(saidGermanCopy["sound-studio.add_to_take"],"Add to take"),async()=>{
          if(busy || job || transferring || !dialog.open) return;
          transferring=true;
          pause();
          lock(true);
          feedback.textContent=l(saidGermanCopy["sound-studio.loading_effect_"],"Loading effect …");
          try {
            await onEffect({id,label,url,at_ms,length48,...(contact_frames===undefined?{}:{contact_frames})});
            feedback.textContent="";
            dialog.close();
          } catch {
            feedback.textContent=l(saidGermanCopy["sound-studio.could_not_add_effect_check_the_track_and_session_"],
              "Could not add effect. Check the track and session.");
          } finally {
            transferring=false;
            lock(false);
            if(dialog.open) transfer.focus();
          }
        },{className:"sound-to-take"});
        details.push(transfer,feedback);
      }
      titles.set(data.id,label);
      let group;
      const check=el("input",{type:"checkbox",className:"sound-cue",autocomplete:"off",onchange:()=>{
        if(check.checked) {
          group??={cue:data.cue,check,rows:[]};
          chosen.set(data.id,group);
          if(group.rows.length) group.rows.forEach(row=>timeline.append(row.node));
          else addCue(group);
        } else {
          chosen.get(data.id)?.rows.forEach(row=>row.node.remove());
          chosen.delete(data.id);
        }
        refreshScene();
      }});
      details.push(el("label",{className:"inline"},check,l(saidGermanCopy["sound-studio.select_for_scene"],"Select for scene")));
    }
    if(data.placements?.length) {
      const list=[...data.placements].sort((a,b)=>a.at_ms-b.at_ms);
      details.push(el("details",{},el("summary",{},l(saidGermanCopy["sound-studio.cues_and_levels"],"Cues and levels")),
        list.map(c=>el("p",{},(c.at_ms/1000).toFixed(3)+" s · "+c.percent+" % · "+
          (c.contact?l(saidGermanCopy["sound-studio.contact"],"Contact"):l(saidGermanCopy["sound-studio.clip_start"],"Clip start"))+" · "+(titles.get(c.id)||c.id)))));
    }
    if(data.clock) {
      const time=(data.clock.start_ms/1000).toFixed(3);
      details.push(el("small",{},l(saidGermanCopy["sound-studio.starts_at_"],"Starts at ")+time+" s · 48 kHz · Stereo"+
        (data.clock.gain<1?l(saidGermanCopy["sound-studio._preview_attenuated_by_"]," · Preview attenuated by ")+
          (-20*Math.log10(data.clock.gain)).toFixed(2)+" dB":"")));
    }
    if(typeof onReference==="function" && data.comparison && jobId.test(data.id)) {
      const voices=tracks.filter(t=>/^[a-f0-9]{64}$/.test(t.reference_sha256) &&
        [1,2].some(i=>t.url===endpoint+"/"+data.id+"/"+i+".wav"));
      if(voices.length) {
        const pick=el("select",{"aria-label":l(saidGermanCopy["sound-studio.reference_track"],"Reference track")},
          voices.map((t,i)=>option(String(i),t.label)));
        const result=el("small",{role:"status"});
        details.push(el("div",{className:"stack"},pick,
          button(l(saidGermanCopy["sound-studio.bookmark_as_original"],"Bookmark as original"),()=>{
            const t=voices[pick.selectedIndex];
            if(!t) return;
            const ok=onReference({url:t.url,sha:t.reference_sha256,label:label+" · "+t.label});
            if(lastReference) lastReference.textContent="";
            lastReference=result;
            result.textContent=ok?l(t.label+saidGermanCopy["sound-studio.label"],
              t.label+" bookmarked. Apply in the take editor for a new take."):
              l(saidGermanCopy["sound-studio.project_changed_reopen_sound_studio_"],"Project changed. Reopen sound studio.");
          }),result));
      }
    }
    output.prepend(el("section",{className:"stack"},el("small",{className:"current-result"},l(saidGermanCopy["sound-studio.latest_result"],"Latest result")),el("strong",{},label),...details,compare.attach(data,tracks),
      el("details",{},el("summary",{},l(saidGermanCopy["sound-studio.output_folder"],"Output folder")),el("code",{},data.folder)),tracks.map(t=>{
      const audio=el("audio",{controls:true,preload:"none","aria-label":t.label,src:t.url});
      audio.onplay=()=>{compare.stop();for(const other of output.querySelectorAll("audio")) if(other!==audio) other.pause();};
      audio.onerror=()=>audio.after(el("small",{},l(saidGermanCopy["sound-studio.track_unavailable_check_the_local_folder_"],"Track unavailable. Check the local folder.")));
      return el("div",{},el("strong",{},t.label),audio);
    }),...(next?[next]:[])));
    if(dialog.open) output.firstElementChild.scrollIntoView({block:"start"});
  }
  async function poll() {
    if(!job || !dialog.open || polling) return;
    clearTimeout(timer);
    polling=true;
    retry.hidden=true;
    progress.hidden=false;
    try {
      receive(await request(endpoint+"?id="+encodeURIComponent(job)));
    } catch {
      progress.hidden=true;
      note.textContent=l(saidGermanCopy["sound-studio.status_unknown_check_again_without_restarting_"],"Status unknown. Check again without restarting.");
      retry.hidden=false;
    } finally {polling=false;}
  }
  async function submit() {
    if(busy || job) return;
    update();
    if(create.disabled) return;
    pause();
    if(mode==="separate" && whole()){
      jobLabel=[source.name,"#"+source.index,l(saidGermanCopy["sound-studio.full_track"],"Full track"),model.value==="tiger-dnr"?"TIGER DnR":"MDX23C"].join(" · ");
      await startJob({action:"separate_full",model:model.value,revision:source.revision,confirmed:true,
        ...(!bedField.hidden && protectGaps?{speech_bed:true}:{})});
      return;
    }
    const data=mode==="separate" ? {...(model.value==="extract"?{action:"extract"}:{action:mode,model:model.value}),revision:source.revision,
      ...(source.channel_choices && channel.value?{channel:channel.value}:{}),start_ms:ms(start),end_ms:ms(end),confirmed:true} :
      {action:mode,effect:effect.value,prompt:prompt.disabled?"":prompt.value.trim(),at_ms:ms(at),seed:seed.valueAsNumber,
        ...(engine.value?{model:engine.value}:{})};
    jobLabel=mode==="separate" ? [source.name,streams.length?"#"+source.index:"",channel.value?channelName(channel.value):"",model.selectedOptions[0].textContent,start.value+"–"+end.value+" s"].filter(Boolean).join(" · ") :
      [effect.selectedOptions[0].textContent,engine.selectedOptions[0].textContent,l(saidGermanCopy["sound-studio.source_at_"],"Source at ")+at.value+" s","Seed "+seed.value].join(" · ");
    await startJob(data);
  }
  function previousResults(){
    for(const badge of output.querySelectorAll(".current-result")){
      badge.className="muted";
      badge.textContent=l(saidGermanCopy["sound-studio.history_previous_job"],"History · previous job");
    }
  }
  async function startJob(data,target) {
    previousResults();
    jobTarget=data.action==="separate"?referenceTarget?.():target;
    lock(true);
    note.textContent=l(saidGermanCopy["sound-studio.starting_job_"],"Starting job…");
    try { receive(await request(endpoint,data)); }
    catch {
      note.textContent=l(saidGermanCopy["sound-studio.result_unconfirmed_check_source_model_and_local_outp"],
        "Result unconfirmed. Check source, model and local output before retrying.");
      lock(false);
    }
  }
  return ()=>{
    if(dialog.open) return;
    document.body.append(dialog);
    dialog.showModal();
    if(job) poll();
    else if(!catalog && !busy) load();
    else if(!busy && catalog?.dialogue_defaults && mode==="separate")void preference.refresh();
  };
}

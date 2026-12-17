import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {mixTracks} from "./mix-tracks.js";
import {button,el,field,downloadJSON} from "./dom.js";

// A portable cue list contains basenames. Only an explicit project save copies media.
const players=new Map();
export function openMix(ws,l,matched=null,request=null){
  if(!players.has(ws.id))players.set(ws.id,makePlayer(ws,l,request));
  players.get(ws.id).show(matched);
}

function makePlayer(ws,l,request){
  const option=(value,text)=>el("option",{value},text);
  const title=ws.start?.medium==="game"?l(saidGermanCopy["game-mix.compare_game_mixes"],"Compare game mixes"):l(saidGermanCopy["game-mix.compare_tracks"],"Compare tracks");
  const box=el("dialog",{className:"game-mix","aria-label":title});
  const v=el("video",{playsInline:true,preload:"auto"}),alt=new Audio();
  const status=el("small",{role:"status"}),clock=el("output",{});
  const pick=el("select",{"aria-label":l(saidGermanCopy["game-mix.cue"],"Cue")});
  const seek=el("input",{type:"range",min:0,max:1,step:.01,value:0,"aria-label":l("Position","Position")});
  const file=accept=>el("input",{type:"file",accept});
  const picture=file("video/mp4,video/webm,audio/*"),other=file("audio/*,video/mp4,video/webm");
  const source=el("select",{},option("A",l(saidGermanCopy["game-mix.video_has_original_mix"],"Video has original mix")),
    option("B",l(saidGermanCopy["game-mix.video_has_dubbed_mix"],"Video has dubbed mix")));
  const delay=el("input",{type:"number",value:0,step:1,min:-3600000,max:3600000});
  const load=file(".json,video/*,audio/*");load.multiple=true;
  const cueName=el("input",{placeholder:l(saidGermanCopy["game-mix.cue_name"],"Cue name"),maxLength:100});
  let rows=[],at=0,mode="A",epoch=0,playing=false,frame=0,media=null,urls=[];
  const selected=()=>rows[at];
  const format=s=>Math.floor(s/60)+":"+String(Math.floor(s%60)).padStart(2,"0")+"."+String(Math.floor(s*100)%100).padStart(2,"0");
  const a=button(l(saidGermanCopy["game-mix.a_original_mix"],"A · Original mix"),()=>change("A"));
  const b=button(l(saidGermanCopy["game-mix.b_dub_mix"],"B · Dub mix"),()=>change("B"));
  const play=button("",()=>playing||tracks.running?pause():start());
  const back=button("◀",()=>go(at-1,true),{title:l(saidGermanCopy["game-mix.previous_cue"],"Previous cue")});
  const next=button("▶",()=>go(at+1,true),{title:l(saidGermanCopy["game-mix.next_cue"],"Next cue")});
  const replay=button(l(saidGermanCopy["game-mix.replay_cue"],"Replay cue"),()=>go(at,true));
  const setup=el("details",{open:true},el("summary",{},l(saidGermanCopy["game-mix.recordings_and_offset"],"Recordings and offset")));
  const timer=()=>v.currentTime+(selected()?.delta||0);
  const solo=el("audio",{preload:"metadata",hidden:true});
  let isolated=false,soloURL,activeTile;
  const stem=button(l(saidGermanCopy["game-mix.solo_take"],"Solo take"),()=>{
    if(!selected()?.take)return;
    const index=at;
    go(index,false);
    isolated=true;
    soloURL=selected().take.url||URL.createObjectURL(selected().take);solo.src=soloURL;
    stem.setAttribute("aria-pressed","true");
    v.muted=alt.muted=true;
    a.setAttribute("aria-pressed","false");b.setAttribute("aria-pressed","false");
    start();
  });
  function exitSolo(){
    if(!isolated)return;
    isolated=false;solo.pause();solo.removeAttribute("src");solo.load();
    URL.revokeObjectURL(soloURL);soloURL=null;stem.setAttribute("aria-pressed","false");
    change(mode);
  }
  solo.onended=()=>{pause();exitSolo();};
  const search=el("input",{type:"search",placeholder:l(saidGermanCopy["game-mix.search_takes_roles_or_files"],"Search takes, roles or files")});
  const count=el("small",{}),grid=el("div",{className:"mix-grid","aria-label":l(saidGermanCopy["game-mix.cues"],"Cues")});
  function highlight(){
    activeTile?.removeAttribute("aria-current");
    activeTile=grid.children[at];
    activeTile?.setAttribute("aria-current","true");
    if(activeTile&&!activeTile.hidden&&!grid.matches(":hover")&&!grid.contains(document.activeElement)){
      const rect=activeTile.getBoundingClientRect(),area=grid.getBoundingClientRect();
      if(rect.top<area.top||rect.bottom>area.bottom)grid.scrollTop+=rect.top-area.top;
    }
  }
  function filter(){
    const term=search.value.trim().toLocaleLowerCase();
    let shown=0;
    for(const tile of grid.children){
      tile.hidden=!tile.title.toLocaleLowerCase().includes(term);
      if(!tile.hidden)shown++;
    }
    count.textContent=shown+" / "+rows.length;
    grid.scrollTop=0;
  }
  search.oninput=filter;
  function tiles(){
    grid.replaceChildren(...rows.map((r,i)=>{
      const name=r.take?.name||r.video.name;
      const title=[r.name,name,r.video.name,format(r.t)].join(" · ");
      return button([el("strong",{},r.name),el("small",{},name),el("time",{},format(r.t))],
        ()=>go(i,true),{title,className:"mix-tile"});
    }));
    search.value="";filter();highlight();
  }
  function pause(){
    if(tracks.running)tracks.stop();
    playing=false;epoch++;cancelAnimationFrame(frame);frame=0;v.pause();alt.pause();solo.pause();
    play.textContent=l(saidGermanCopy["game-mix.play"],"Play");
  }
  function release(){
    pause();exitSolo();
    for(const node of [v,alt]){node.removeAttribute("src");node.load();}
    urls.forEach(url=>URL.revokeObjectURL(url));urls=[];media=null;
  }
  function change(key){
    if(tracks.running){tracks.stop();change(key);start();return;}
    const row=selected();
    if(!row)return;
    if(isolated)exitSolo();
    mode=row.other?key:row.embedded;
    a.disabled=!row.other&&row.embedded!=="A";b.disabled=!row.other&&row.embedded!=="B";
    a.setAttribute("aria-pressed",String(mode==="A"));b.setAttribute("aria-pressed",String(mode==="B"));
    v.muted=mode!==row.embedded;alt.muted=!v.muted;
  }
  function draw(){
    const t=v.currentTime;
    seek.value=t;clock.textContent=format(t)+" / "+format(v.duration||0);
    if(!v.seeking&&playing&&!isolated){
      const list=media.points;
      let lo=0,hi=list.length;
      while(lo<hi){const mid=(lo+hi)>>1;if(list[mid].t<=t+.001)lo=mid+1;else hi=mid;}
      const here=list[Math.max(0,lo-1)].index;
      if(here!==at){at=here;update();}
    }
  }
  function tick(){
    if(!playing)return;
    draw();
    if(isolated&&!v.seeking&&!solo.seeking){
      const offset=v.currentTime-selected().t;
      if(offset>=solo.duration){pause();exitSolo();return;}
      if(offset>=0&&Math.abs(solo.currentTime-offset)>.055)solo.currentTime=offset;
    }
    tracks.paint(v.currentTime,isolated);
    if(selected().other&&!v.seeking&&!alt.seeking){
      const goal=timer();
      if(goal<0||goal>=alt.duration){
        if(v.muted&&!isolated){pause();status.textContent=l(saidGermanCopy["game-mix.outside_the_second_recording_"],"Outside the second recording.");return;}
        alt.pause();
      }else if(Math.abs(alt.currentTime-goal)>.055||alt.paused){
        alt.currentTime=goal;
        if(alt.paused&&!v.paused)alt.play().catch(()=>{});
      }
    }
    frame=requestAnimationFrame(tick);
  }
  function fail(){
    pause();status.textContent=l(saidGermanCopy["game-mix.playback_unavailable_check_files_and_range_"],"Playback unavailable. Check files and range.");
  }
  async function start(){
    if(!media)return;
    pause();const id=epoch;
    playing=true;play.textContent=l("Pause","Pause");status.textContent="";
    try{
      if(v.ended)v.currentTime=selected().t;
      const pending=[v.play()];
      if(isolated){solo.currentTime=Math.max(0,v.currentTime-selected().t);pending.push(solo.play());}
      if(selected().other&&timer()>=0){
        alt.currentTime=timer();pending.push(alt.play());
      }
      await Promise.all(pending);
      if(id===epoch)tick();
    }catch{if(id===epoch)fail();}
  }
  const actor=el("input",{maxLength:100,placeholder:l(saidGermanCopy["game-mix.speaker_or_role"],"Speaker or role")});
  const reference=el("input",{type:"number",min:0,step:"any",placeholder:l(saidGermanCopy["game-mix.source_duration_in_seconds"],"Source duration in seconds")});
  const replacement=file("audio/*");
  function update(){
    tracks.show();highlight();stem.disabled=!selected().take;
    pick.value=String(at);back.disabled=at===0;next.disabled=at===rows.length-1;
    const r=selected();
    actor.value=r.speaker||"";reference.value=r.originalDuration||"";replacement.value="";
    delay.value=Math.round(r.delta*1000);source.value=r.embedded;
    label.textContent=r.video.name+" · "+(r.other?.name||l(saidGermanCopy["game-mix.second_mix_missing"],"Second mix missing"));
    change(mode);
  }
  function go(index,run){
    if(!rows[index])return;
    pause();exitSolo();at=index;
    const r=selected();status.textContent="";
    if(!media||media.video!==r.video||media.other!==r.other||media.embedded!==r.embedded){
      release();
      media={video:r.video,other:r.other,embedded:r.embedded,points:rows.map((p,index)=>({...p,index}))
        .filter(p=>p.video===r.video&&p.other===r.other&&p.embedded===r.embedded).sort((a,b)=>a.t-b.t)};
      v.hidden=r.video.type.startsWith("audio/");
      v.src=r.video.url||URL.createObjectURL(r.video);urls.push(v.src);
      if(r.other){alt.src=r.other.url||URL.createObjectURL(r.other);urls.push(alt.src);}
    }
    update();v.currentTime=r.t;draw();if(run)start();
  }
  function install(items,index=0){
    release();rows=items;
    pick.replaceChildren(...rows.map((r,i)=>option(String(i),r.name+" · "+format(r.t))));
    tiles();tracks.prepare(rows);controls.hidden=false;go(index,false);setup.open=false;
  }
  const label=el("small",{className:"mix-files"});
  const tracks=mixTracks(l,v,grid,()=>at,()=>{pause();exitSolo();},()=>change(mode),text=>{status.textContent=text;});
  const controls=el("div",{className:"mix-controls",hidden:true},v,solo,
    el("div",{className:"mix-bar"},seek,clock),
    el("div",{className:"mix-transport"},
      el("div",{className:"mix-pair"},a,b),stem,play,replay),
    tracks.node,el("div",{className:"mix-selector"},el("div",{className:"mix-nav"},back,pick,next),
      el("div",{className:"mix-filter"},search,count)),grid,label);
  v.onloadedmetadata=()=>{seek.max=v.duration;if(selected().t>=v.duration)fail();else draw();};
  solo.onerror=()=>{if(isolated){exitSolo();fail();}};
  v.onerror=alt.onerror=fail;v.onended=()=>{if(!tracks.running)pause();};
  v.onwaiting=()=>{if(frame&&playing&&v.readyState<2){alt.pause();solo.pause();}};
  v.onplaying=()=>{if(frame&&playing&&isolated&&solo.paused)solo.play().catch(fail);};
  pick.onchange=()=>go(Number(pick.value),true);
  seek.oninput=()=>{tracks.stop();exitSolo();v.currentTime=Number(seek.value);draw();};
  function validDelay(){return delay.value!==""&&delay.validity.valid;}
  function configure(){
    if(!validDelay()||(!picture.files.length&&!selected())){status.textContent=l(saidGermanCopy["game-mix.check_video_and_offset_"],"Check video and offset.");return;}
    const second=other.files[0];
    if(picture.files.length){
      const video=picture.files[0];
      install([...rows,{video,other:second,embedded:source.value,delta:Number(delay.value)/1000,t:0,name:video.name}],rows.length);
    }else{
      const r=selected();
      install(rows.map(p=>p.video!==r.video?p:{...p,other:second||p.other,embedded:source.value,delta:p.delta+(Number(delay.value)-Math.round(r.delta*1000))/1000}),at);
    }
    picture.value=other.value="";
  }
  let revision=null,loading=false,uploaded=new WeakMap();
  async function snapshot(action,blob=new Blob(["0"])){
    return request("/api/mix-store",{options:{workspace:ws.id,action,revision},blob});
  }
  const reloadButton=button(l(saidGermanCopy["game-mix.load_saved_comparison"],"Load saved comparison"),async()=>{
    if(loading||storeButton.disabled)return;
    if(rows.length&&!confirm(l(saidGermanCopy["game-mix.replace_edits_in_this_tab_with_the_saved_comparison_"],"Replace edits in this tab with the saved comparison? Unsaved edits will be lost.")))return;
    await restore(true);
  },{className:"mix-reload",hidden:true});
  async function restore(explicit=false){
    if(!request||ws.kind!=="project"||ws.read_only||loading||(!explicit&&revision!==null))return;
    loading=true;
    reloadButton.disabled=true;
    const initial=rows, initialPlan=explicit&&rows.length?buildList()?.json:null;
    const conflict=()=>{
      if(!box.open)return true;
      if(rows!==initial||(!explicit&&rows.length)||(initialPlan&&buildList()?.json!==initialPlan)){
        status.textContent=l(saidGermanCopy["game-mix.a_comparison_already_exists_load_it_or_save_your_cue"],"A comparison already exists. Load it or save your cue list separately.");
        reloadButton.hidden=false;
        return true;
      }
      return false;
    };
    try{
      const data=await snapshot("load");
      if(data.media?.length){
        if(conflict())return;
        const inputs=data.media.map(([name,type,size,ref])=>{
          const url="/api/mix-media?"+new URLSearchParams({workspace:ws.id,file:ref});
          const read=async()=>{
            const response=await fetch(url);
            if(!response.ok)throw Error();
            return response;
          };
          return {name,type,size,ref,url,text:async()=>(await read()).text(),arrayBuffer:async()=>(await read()).arrayBuffer()};
        });
        if(!await importList(inputs,conflict))return;
      }else if(data.blob){
        const header=await data.blob.slice(0,4).arrayBuffer();
        let offset=4+new DataView(header).getUint32(0);
        if(offset>4000000)throw Error();
        const names=JSON.parse(await data.blob.slice(4,offset).text());
        const inputs=names.map(([name,type,size])=>{
          if(!Number.isSafeInteger(size)||size<=0||offset+size>data.blob.size)throw Error();
          const file=new File([data.blob.slice(offset,offset+size)],name,{type});
          offset+=size;return file;
        });
        if(offset!==data.blob.size)throw Error();
        if(conflict()||!await importList(inputs,conflict))return;
      }else if(explicit){
        status.textContent=l(saidGermanCopy["game-mix.no_saved_comparison_found_your_edits_are_still_open_"],"No saved comparison found. Your edits are still open.");
      }
      revision=data.revision;
      reloadButton.hidden=true;
      if(explicit)uploaded=new WeakMap();
    }catch{
      status.textContent=l(saidGermanCopy["game-mix.cannot_read_the_snapshot_retry_loading_or_save_the_c"],"Cannot read the snapshot. Retry loading or save the cue list separately.");
      reloadButton.hidden=false;
    }finally{loading=false;reloadButton.disabled=false;}
  }
  const storeButton=button(l(saidGermanCopy["game-mix.save_with_project"],"Save with project"),async()=>{
    if(!rows.length){status.textContent=l(saidGermanCopy["game-mix.apply_a_recording_first_"],"Apply a recording first.");return;}
    if(loading){status.textContent=l(saidGermanCopy["game-mix.still_loading_the_saved_comparison_"],"Still loading the saved comparison.");return;}
    if(revision===null){reloadButton.hidden=false;status.textContent=l(saidGermanCopy["game-mix.load_the_saved_comparison_first_or_save_the_cue_list"],"Load the saved comparison first or save the cue list separately.");return;}
    storeButton.disabled=true;
    try{
      const originalRows=rows, bundle=buildList();
      if(!bundle)return;
      const files=[new File([bundle.json],"SAID-mix.json",{type:"application/json"}),...bundle.files.values()];
      const reuse=f=>f.ref||uploaded.get(f)||null;
      const header=new TextEncoder().encode(JSON.stringify(files.map(f=>[f.name,f.type,f.size,reuse(f)])));
      if(header.length>4000000){
        status.textContent=l(saidGermanCopy["game-mix.too_many_file_names_for_a_snapshot_save_your_cue_lis"],"Too many file names for a snapshot. Save your cue list separately.");
        return;
      }
      const prefix=new DataView(new ArrayBuffer(4));prefix.setUint32(0,header.length);
      const blob=new Blob([prefix,header,...files.filter(f=>!reuse(f))]);
      status.textContent=l(saidGermanCopy["game-mix.saving_comparison_keep_this_tab_open_"],"Saving comparison. Keep this tab open.");
      const saved=await snapshot("save",blob);
      revision=saved.revision;
      uploaded=new WeakMap(files.map((file,i)=>[file,saved.media[i][3]]));
      status.textContent=rows===originalRows&&buildList()?.json===bundle.json?l(saidGermanCopy["game-mix.comparison_saved_with_project_"],"Comparison saved with project."):l(saidGermanCopy["game-mix.snapshot_saved_save_again_to_include_later_edits_"],"Snapshot saved. Save again to include later edits.");
    }catch(e){if(e.message==="mix_conflict")reloadButton.hidden=false;
      status.textContent=e.message==="mix_conflict"?l(saidGermanCopy["game-mix.newer_version_exists_save_the_list_separately_"],"Newer version exists. Save the list separately."):l(saidGermanCopy["game-mix.could_not_save_check_free_space_and_save_the_cue_lis"],"Could not save. Check free space and save the cue list separately.");}
    finally{storeButton.disabled=false;}
  },{className:"mix-save"});
  const removeButton=button(l(saidGermanCopy["game-mix.remove_project_snapshot"],"Remove project snapshot"),async()=>{
    if(loading||storeButton.disabled)return;
    if(!revision){status.textContent=l(saidGermanCopy["game-mix.no_saved_comparison_loaded_"],"No saved comparison loaded.");return;}
    const streaming=rows.some(r=>r.video.ref||r.other?.ref||r.take?.ref);
    if(!confirm(streaming?l(saidGermanCopy["game-mix.delete_the_snapshot_and_close_the_comparison_unsaved"],"Delete the snapshot and close the comparison? Unsaved edits will be lost."):l(saidGermanCopy["game-mix.delete_the_saved_comparison_copy_only_"],"Delete the saved comparison copy only?")))return;
    loading=true;
    try{
      revision=(await snapshot("remove")).revision;
      uploaded=new WeakMap();
      if(streaming){players.get(ws.id).dispose();players.delete(ws.id);}
      else status.textContent=l(saidGermanCopy["game-mix.copy_removed_"],"Copy removed.");
    }catch(e){
      if(e.message==="mix_conflict")reloadButton.hidden=false;
      status.textContent=l(saidGermanCopy["game-mix.copy_retained_check_the_saved_comparison_"],"Copy retained. Check the saved comparison.");
    }
    finally{loading=false;}
  });
  function buildList(){
    if(!rows.length)return;
    const files=new Map();
    for(const r of rows)for(const f of [r.video,r.other,r.take].filter(Boolean)){
      if(files.has(f.name)&&files.get(f.name)!==f){status.textContent=l(saidGermanCopy["game-mix.duplicate_filenames_"],"Duplicate filenames.");return;}
      files.set(f.name,f);
    }
    const plan={schema:"said.mix.v1",rows:rows.map(r=>({...r,video:r.video.name,other:r.other?.name,take:r.take?.name}))};
    if(!validPlan(plan,files)||[...files.keys()].some(name=>/\.json$/i.test(name))){
      status.textContent=l(saidGermanCopy["game-mix.check_cues_use_at_most_4096_cues_unique_media_files_"],"Check cues. Use at most 4096 cues, unique media files and offsets within one hour.");
      return;
    }
    const json=JSON.stringify(plan);
    if(new Blob([json]).size>planLimit){
      status.textContent=l(saidGermanCopy["game-mix.cue_list_too_large_shorten_cue_names_"],"Cue list too large. Shorten cue names.");
      return;
    }
    return {files,json};
  }
  function save(){
    const out=buildList();
    if(out)downloadJSON("SAID-mix.json",out.json);
  }
  const planLimit=16*1024**2;
  function validPlan(plan,map){
    return plan?.schema==="said.mix.v1"&&Array.isArray(plan.rows)&&plan.rows.length>0&&plan.rows.length<=4096&&
      plan.rows.every(r=>r&&map.has(r.video)&&(!r.other||map.has(r.other))&&(!r.take||map.has(r.take))&&
        ["A","B"].includes(r.embedded)&&Number.isFinite(r.t)&&r.t>=0&&Number.isFinite(r.delta)&&
        Math.abs(r.delta)<=3600&&typeof r.name==="string"&&r.name.length<=240);
  }
  load.onchange=()=>importList([...load.files]);
  async function importList(files,conflict=null){
    try{
      const map=new Map(files.map(f=>[f.name,f]));
      const plans=files.filter(f=>/\.json$/i.test(f.name));
      if(map.size!==files.length||plans.length!==1||plans[0].size>planLimit)throw Error();
      const plan=JSON.parse(await plans[0].text());
      map.delete(plans[0].name);
      if(!validPlan(plan,map))throw Error();
      const items=plan.rows.map(r=>{
        const video=map.get(r.video),other=map.get(r.other);
        return {name:r.name,t:r.t,delta:r.delta,embedded:r.embedded,video,other,take:map.get(r.take),
          speaker:typeof r.speaker==="string"?r.speaker.slice(0,100):"",
          originalDuration:Number.isFinite(r.originalDuration)&&r.originalDuration>0?r.originalDuration:undefined,
          overlap:["intentional","review"].includes(r.overlap)?r.overlap:""};
      });
      // Only isolated replacement cues are eligible. Never process either full mix.
      const previous=rows,ready=new Map();
      for(const row of items){
        if(!row.take || row.take.ref || !request || ws.read_only)continue;
        if(!ready.has(row.take)){
          const {finalVoiceFile}=await import("./studio.js");
          ready.set(row.take,await finalVoiceFile(row.take,request));
        }
        row.take=ready.get(row.take);
      }
      if(!box.open || rows!==previous || (conflict&&conflict()))return false;
      install(items);
      return true;
    }catch(error){if(conflict)throw error;
      status.textContent=l(saidGermanCopy["game-mix.select_one_valid_cue_list_together_with_all_its_medi"],"Select one valid cue list together with all its media.");}
    finally{load.value="";}
  };
  const finalAI=el("input",{type:"checkbox",name:"final-ai"});
  replacement.addEventListener("change",()=>{finalAI.checked=false;});
  setup.append(el("div",{className:"stack"},
    el("details",{},el("summary",{},l(saidGermanCopy["game-mix.edit_current_cue"],"Edit current cue")),
      field(l(saidGermanCopy["game-mix.replace_voice_recording"],"Replace voice recording"),replacement),actor,reference,
      el("label",{className:"inline"},finalAI,l(saidGermanCopy["game-mix.final_ai_voice_without_a_said_record"],"Final AI voice without a SAID record")),
      button(l(saidGermanCopy["game-mix.update_cue"],"Update cue"),async()=>{
        if(!selected()||!reference.validity.valid)return;
        const prior=selected(),file=replacement.files[0],declared=finalAI.checked;
        const row={...prior,speaker:actor.value.trim(),originalDuration:Number(reference.value)||undefined};
        if(file){
          try{
            const {finalVoiceFile}=await import("./studio.js");
            row.take=await finalVoiceFile(file,request,declared);
          }catch{
            status.textContent=l(saidGermanCopy["game-mix.voice_unchanged_check_wav_and_models_"],"Voice unchanged. Check WAV and models.");
            return;
          }
          if(!box.open || selected()!==prior || file!==replacement.files[0] || declared!==finalAI.checked)return;
        }
        install(rows.map((item,i)=>i===at?row:item),at);
        finalAI.checked=false;
      })) ,
    el("small",{},l(saidGermanCopy["game-mix.each_version_needs_its_full_game_mix_leave_video_emp"],"Each version needs its full game mix. Leave video empty to update the current scene.")),
    field(l(saidGermanCopy["game-mix.video_or_audio_drama"],"Video or audio drama"),picture),source,
    field(l(saidGermanCopy["game-mix.second_mix_as_audio_or_video"],"Second mix as audio or video"),other),
    field(l(saidGermanCopy["game-mix.second_file_offset_ms_can_be_negative_"],"Second file offset (ms, can be negative)"),delay),
    button(l(saidGermanCopy["game-mix.apply_recordings"],"Apply recordings"),configure),
    el("small",{},l("Schon eine Einsatzliste? Wähle die JSON-Datei gemeinsam mit den darin genannten Videos, Tonspuren und Takes. Die Dateinamen müssen übereinstimmen.",
      "Already have a cue list? Select the JSON file together with the videos, mixes and takes it names. File names must match.")),
    field(l(saidGermanCopy["game-mix.open_cue_list_and_media_together"],"Open cue list and media together"),load),
    request&&ws.kind==="project"&&!ws.read_only&&el("div",{className:"stack"},
      el("small",{},l(saidGermanCopy["game-mix.identical_data_is_stored_once_per_project_large_medi"],"Identical data is stored once per project. Large media streams on demand.")),storeButton,reloadButton,removeButton),
    button(l(saidGermanCopy["game-mix.save_cue_list"],"Save cue list"),save),
    button(l(saidGermanCopy["game-mix.remove_comparison_from_this_tab"],"Remove comparison from this tab"),()=>{
      if(loading||storeButton.disabled){status.textContent=l(saidGermanCopy["game-mix.wait_for_loading_or_saving_to_finish_"],"Wait for loading or saving to finish.");return;}
      if(rows.length&&!confirm(l(saidGermanCopy["game-mix.remove_the_list_from_this_tab_unsaved_cues_will_be_l"],"Remove the list from this tab? Unsaved cues will be lost.")))return;
      players.get(ws.id).dispose();players.delete(ws.id);
    }),
    cueName,button(l(saidGermanCopy["game-mix.mark_cue_here"],"Mark cue here"),()=>{
      if(!media||!cueName.value.trim())return;
      const item={...selected(),take:undefined,originalDuration:undefined,speaker:"",overlap:"",t:v.currentTime,name:cueName.value.trim()};
      const nextRows=rows.slice();
      if(rows.some(p=>p.video===item.video&&Math.abs(p.t-item.t)<.001)){status.textContent=l(saidGermanCopy["game-mix.this_position_is_already_marked_"],"This position is already marked.");return;}
      const idx=nextRows.findIndex(p=>p.video===item.video&&p.t>item.t);
      nextRows.splice(idx<0?nextRows.length:idx,0,item);install(nextRows,nextRows.indexOf(item));cueName.value="";
    })));
  box.append(el("div",{className:"mix-head"},el("strong",{},title),button(l(saidGermanCopy["game-mix.close"],"Close"),()=>box.close())),
    controls,status,setup);
  box.onkeydown=e=>{
    if(e.altKey||e.ctrlKey||e.metaKey||e.target.matches("input,select,textarea"))return;
    if(e.code==="KeyA"||e.code==="KeyB"){e.preventDefault();change(e.code.slice(-1));}
    if(e.code==="Space"&&!e.target.closest("button,summary,a,[contenteditable]")){e.preventDefault();play.click();}
  };
  box.oncancel=pause;
  box.onclose=()=>{release();box.remove();};
  const leave=()=>{pause();box.close();};
  box.addEventListener("close",()=>window.removeEventListener("hashchange",leave));
  return {
    show(matched){
      void restore();
      if(!box.open){document.body.append(box);box.showModal();window.addEventListener("hashchange",leave);}
      if(matched){
        const items=matched.rows.filter(p=>p.hit).map(p=>({video:p.hit.video.file,take:p.voice.file,speaker:p.cue.speaker||"",originalDuration:p.voice.duration,embedded:"A",delta:0,t:p.hit.time,name:p.voice.file.name||"Take"}));
        if(items.length){
          const chosen=items[Math.max(0,matched.rows.filter(p=>p.hit).indexOf(matched.active))];
          const all=rows.slice();
          const same=(a,b)=>a.video===b.video&&a.name===b.name&&a.t===b.t;
          for(const item of items)if(!all.some(p=>same(p,item)))all.push(item);
          install(all,all.findIndex(p=>same(p,chosen)));
        }
        setup.open=true;
      }else if(rows.length)go(at,false);
    },
    dispose(){tracks.dispose();release();box.close();box.remove();}
  };
}

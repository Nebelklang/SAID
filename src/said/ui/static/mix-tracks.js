import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button,el} from "./dom.js";

const RATE=48000;
const sample=t=>Math.round(t*RATE);
const speaker=r=>r.speaker||r.name;
const lengths=new WeakMap();

// Times are integer sample positions on one clock, with exclusive ends.
export function groupClips(rows){
  const clips=rows.flatMap((r,i)=>{
    const start=sample(r.t),length=lengths.get(r.take);
    return length?[{r,i,start,end:start+length}]:[];
  }).sort((a,b)=>a.start-b.start||a.i-b.i);
  const groups=new Map(),index=new Map();
  for(const clip of clips){
    const r=clip.r;
    if(!groups.has(r.video))groups.set(r.video,new Map());
    const sources=groups.get(r.video);
    if(!sources.has(r.other))sources.set(r.other,new Map());
    const byMix=sources.get(r.other);
    let group=byMix.get(r.embedded);
    if(!group||clip.start>=group.end-1){
      group={start:clip.start,end:clip.end,other:r.other,embedded:r.embedded,clips:[]};
      byMix.set(r.embedded,group);
    }
    let concurrent=1;
    for(const prev of group.clips){
      if(prev.end<=clip.start+1)continue;
      concurrent++;
      const duration=prev.r.originalDuration;
      const kind=Number.isFinite(duration)?
        (prev.start+sample(duration)>clip.start+1?"reference":"extended"):"unknown";
      if(!prev.kind||kind==="extended")prev.kind=kind;
      if(!clip.kind||kind==="extended")clip.kind=kind;
    }
    group.peak=Math.max(group.peak||1,concurrent);
    group.end=Math.max(group.end,clip.end);
    group.clips.push(clip);
    index.set(clip.i,group);
  }
  return index;
}

export function mixTracks(l,v,grid,select,stopMix,resetMix,report){
  const run=button(l(saidGermanCopy["mix-tracks.play_group"],"Play group"),()=>running?stop():playGroup());
  const info=el("small",{}),lanes=el("div",{className:"mix-lanes"});
  const intent=el("select",{"aria-label":l(saidGermanCopy["mix-tracks.direction"],"Direction")},
    ["", "intentional","review"].map((k,i)=>el("option",{value:k},
      [l(saidGermanCopy["mix-tracks.unchecked"],"Unchecked"),l(saidGermanCopy["mix-tracks.intentional"],"Intentional"),l(saidGermanCopy["mix-tracks.review_timing"],"Review timing")][i])));
  const node=el("div",{className:"tracks",hidden:true},el("div",{className:"track-head"},run,info,intent),lanes);
  let rows=[],index=new Map(),group,context,running=false,revision=0,job=0,frame,clock,previous=[];
  let solo="",gain=new Map(),muted=new Set(),sources=[];
  const message=k=>({reference:l(saidGermanCopy["mix-tracks.also_in_source"],"Also in source"),extended:l(saidGermanCopy["mix-tracks.new_from_longer_take"],"New from longer take"),
    unknown:l(saidGermanCopy["mix-tracks.no_reference"],"No reference")})[k];
  function paint(time,one=false){
    const now=sample(time);
    const active=one?[]:(group?.clips||[]).filter(p=>p.start<=now&&now<p.end);
    const tiles=active.map(p=>grid.children[p.i]).filter(Boolean);
    for(const tile of previous)if(!tiles.includes(tile))tile.classList.remove("mix-live");
    for(const tile of tiles)tile.classList.add("mix-live");
    previous=tiles;
    if(group)lanes.style.setProperty("--playhead",Math.max(0,Math.min(100,(now-group.start)*100/(group.end-group.start)))+"%");
  }
  function stop(){
    job++;cancelAnimationFrame(frame);
    for(const s of sources){s.stop();s.disconnect();}
    for(const node of gain.values())node.disconnect();
    sources=[];gain.clear();
    if(running){running=false;v.pause();report("");resetMix();}
    run.textContent=l(saidGermanCopy["mix-tracks.play_group"],"Play group");
    paint(-1);
  }
  function levels(){
    for(const [name,node] of gain)node.gain.value=(solo?name===solo:!muted.has(name))?1/group.peak:0;
    for(const b of lanes.querySelectorAll("button")){
      const name=b.dataset.speaker;
      b.setAttribute("aria-pressed",String(b.dataset.action==="solo"?solo===name:muted.has(name)));
    }
  }
  function render(){
    node.hidden=!group||group.clips.length<2;
    if(node.hidden)return;
    const clips=group.clips;
    const kind=clips.some(c=>c.kind==="extended")?"extended":clips.some(c=>c.kind==="unknown")?"unknown":"reference";
    info.textContent=clips.length+l(saidGermanCopy["mix-tracks._takes_"]," takes · ")+message(kind);
    intent.value=clips[0].r.overlap||"";
    lanes.replaceChildren();
    for(const name of new Set(clips.map(c=>speaker(c.r)))){
      const toggle=(action,label)=>button(label,()=>{
        if(action==="solo")solo=solo===name?"":name;
        else{solo="";if(muted.has(name))muted.delete(name);else muted.add(name);}
        levels();
      },{title:label+" · "+name,"aria-label":label+" · "+name});
      const s=toggle("solo","Solo"),m=toggle("mute",l(saidGermanCopy["mix-tracks.mute"],"Mute"));
      s.dataset.action="solo";m.dataset.action="mute";s.dataset.speaker=m.dataset.speaker=name;
      const lane=el("div",{className:"track-axis"});
      for(const c of clips.filter(c=>speaker(c.r)===name)){
        const bar=el("span",{title:c.r.name});
        bar.style.left=(c.start-group.start)*100/(group.end-group.start)+"%";
        bar.style.width=(c.end-c.start)*100/(group.end-group.start)+"%";
        lane.append(bar);
      }
      lanes.append(el("div",{className:"track-row"},el("small",{title:name},name),lane,s,m));
    }
    levels();
  }
  intent.onchange=()=>{for(const c of group.clips)c.r.overlap=intent.value;};
  function show(){
    const next=index.get(select());
    if(next===group)return;
    if(running)stop();
    group=next;solo="";muted.clear();render();
  }
  async function prepare(list){
    const token=++revision;
    rows=list;index=new Map();group=null;node.hidden=true;
    const decoder=new OfflineAudioContext(1,1,RATE);
    let errors=0;
    for(const r of rows){
      if(token!==revision)return;
      if(!r.take||lengths.has(r.take))continue;
      try{
        if(r.take.size>32*1024**2)throw Error();
        const buffer=await decoder.decodeAudioData(await r.take.arrayBuffer());
        lengths.set(r.take,buffer.length);
      }catch{errors++;}
    }
    if(token!==revision)return;
    if(errors)report(l(saidGermanCopy["mix-tracks.unavailable_take_lengths_"],"Unavailable take lengths: ")+errors);
    index=groupClips(rows);
    for(const [i,g] of index){
      const tile=grid.children[i];
      if(g.clips.length>1&&tile){
        tile.classList.add("mix-overlap");
        tile.title+=" · "+l(saidGermanCopy["mix-tracks.overlap"],"Overlap");
      }
    }
    show();
  }
  async function playGroup(){
    stopMix();
    const id=++job, target=group;
    running=true;v.muted=true;
    report(l(saidGermanCopy["mix-tracks.voice_tracks_only_solo_and_mute_apply_to_this_group"],"Voice tracks only · Solo and mute apply to this group"));
    for(const key of grid.closest(".mix-controls").querySelectorAll(".mix-pair button"))key.setAttribute("aria-pressed","false");
    run.textContent=l(saidGermanCopy["mix-tracks.stop"],"Stop");
    try{
      context??=new AudioContext({sampleRate:RATE});
      await context.resume();
      const buffers=[];
      let bytes=0;
      for(const c of target.clips){
        if(job!==id)return;
        if((bytes+=c.r.take.size)>96*1024**2)throw Error();
        buffers.push(await context.decodeAudioData(await c.r.take.arrayBuffer()));
      }
      if(job!==id)return;
      const start=target.start/RATE;
      v.currentTime=start;
      await v.play();
      if(job!==id)return;
      const base=Math.ceil(context.currentTime*RATE)+2400;
      clock=base/RATE;
      for(const [i,c] of target.clips.entries()){
        const name=speaker(c.r);
        if(!gain.has(name)){
          const node=context.createGain();node.connect(context.destination);gain.set(name,node);
        }
        const src=context.createBufferSource();
        src.buffer=buffers[i];src.connect(gain.get(name));
        src.start((base+c.start-target.start)/RATE);sources.push(src);
      }
      levels();
      function tick(){
        if(id!==job)return;
        const t=start+context.currentTime-clock;
        if(sample(t)>=target.end){stop();return;}
        if(!v.seeking&&t>=start&&Math.abs(v.currentTime-t)>.07)v.currentTime=t;
        if(v.paused&&!v.ended){stop();return;}
        paint(t);frame=requestAnimationFrame(tick);
      }
      tick();
    }catch{if(id===job){stop();report(l(saidGermanCopy["mix-tracks.could_not_start_this_group_"],"Could not start this group."));}}
  }
  return {node,show,prepare,paint,stop,get running(){return running;},
    dispose(){revision++;stop();context?.close();context=null;}};
}

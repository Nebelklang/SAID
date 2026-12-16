import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button,el,icon} from "./dom.js";
import {activePlayers} from "./audio.js";

// Only UI sounds go to this context. Never connect them to a project or export.
const labels={
  alert:[saidGermanCopy["feedback.alert"],"Alert"], error:[saidGermanCopy["feedback.error"],"Error"],
  stage:[saidGermanCopy["feedback.stage_complete"],"Stage complete"], done:[saidGermanCopy["feedback.job_complete"],"Job complete"]
};
let ctx, music, cue, controls, musicBox, last=-Infinity;
const sounded=new Map();
const prefs={sounds:true,bgm:false,repeat:false,effects:26,mix:14};
const l=(de,en)=>document.documentElement.lang==="de"?de:en;
const quiet=()=>document.hidden || activePlayers.size>0 ||
  [...document.querySelectorAll("video,audio")].some(m=>!m.paused && !m.ended);
let offset=0,started=0;
function pauseMusic(){
  if(!music) return;
  const elapsed=offset+Math.max(0,ctx.currentTime-started);
  offset=music.loop?elapsed%music.buffer.duration:Math.min(elapsed,music.buffer.duration);
  music.stop();
  music.disconnect();
  music=null;
}
function stop(){
  pauseMusic();
  if(cue){cue.stop();cue.disconnect();cue=null;}
  if(controls && prefs.bgm) controls.textContent=l(saidGermanCopy["feedback.music_paused"],"Music paused");
}
document.addEventListener("said-preview",stop);
document.addEventListener("play",stop,true);
window.addEventListener("pagehide",stop);
document.addEventListener("visibilitychange",()=>document.hidden?stop():update());
document.addEventListener("pause",update,true);
document.addEventListener("ended",update,true);
window.addEventListener("pageshow",update);
document.addEventListener("said-preview-end",update);
function level(key){
  return .34*(prefs[key]/100)**1.4;
}
function play(buffer,key,loop=false){
  const node=ctx.createBufferSource(), gain=ctx.createGain();
  gain.gain.value=level(key);
  node.level=gain;
  node.buffer=buffer;
  node.loop=loop;
  node.connect(gain).connect(ctx.destination);
  node.onended=()=>{
    gain.disconnect();
    if(cue===node) cue=null;
    if(music===node){
      music=null;
      offset=0;
      prefs.bgm=musicBox.checked=false;
      update();
    }
  };
  if(key==="mix"){
    started=ctx.currentTime;
    if(offset){
      gain.gain.setValueAtTime(0,started);
      gain.gain.linearRampToValueAtTime(level(key),started+.065);
    }
    node.start(started,offset);
  } else node.start();
  return {node,gain};
}

// J.S. Bach, BWV 846, Prelude, bars 1–4. Bach-Gesellschaft XIV (1866), p. 1.
// Slower keyboard adaptation, looped with the bass and inner voice held.
function prelude(){
  const sr=ctx.sampleRate, beat=.3, length=Math.round(sr*64*beat);
  const buffer=ctx.createBuffer(1,length,sr), data=buffer.getChannelData(0);
  const first=[60,64,67,72,76];
  [first,[60,62,69,74,77],[59,62,67,74,77],first].forEach((bar,b)=>{
    for(let i=0;i<16;i++){
      const n=i%8, note=bar[n>4?n-3:n], omega=2*Math.PI*440*2**((note-69)/12)/sr;
      const start=Math.round((16*b+i)*beat*sr), duration=Math.round(sr*beat*(n<2?8-n:1.75));
      for(let j=0;j<duration;j++){
        const attack=Math.min(1,j/(sr*.022)),release=Math.min(1,(duration-j)/(sr*.12));
        const x=omega*j;
        if(start+j>=length) break;
        data[start+j]+=.21*attack*release*Math.exp(-3.3*j/sr)*
          (Math.sin(x)+.17*Math.sin(2*x)+.06*Math.sin(3*x));
      }
    }
  });
  // A soft edge both for the one-shot and for a deliberate repeat.
  const tail=Math.round(sr*.36);
  for(let i=0;i<tail;i++) data[length-1-i]*=Math.sin(Math.PI*i/(2*tail))**2;
  return buffer;
}
let score, bed;
function update(){
  if(!prefs.bgm || quiet() || !ctx){
    pauseMusic();
    if(!prefs.bgm) offset=0;
  } else if(!music){
    score??=prelude();
    const source=play(score,"mix",prefs.repeat);
    music=source.node;
    bed=source.gain;
  } else music.loop=prefs.repeat;
  if(controls) controls.textContent=prefs.bgm ?
    (music?l(saidGermanCopy["feedback.music_playing"],"Music playing"):l(saidGermanCopy["feedback.music_paused"],"Music paused")):"";
}
export function audioPage(){
  queueMicrotask(update);
}
// Short physical impacts: ceramic tap, damped double stop, latch, brushed glass.
// Each shape has inharmonic modes with separate decay times, no sampled audio.
const shapes={
  alert:[.14, .0024, .44, [[924,.025,1],[1573,.017,.41],[2937,.009,.15]]],
  error:[.36, .0036, .50, [[316,.033,1],[573,.021,.63],[985,.012,.26],[1743,.006,.09]]],
  stage:[.09, .0013, .34, [[692,.014,1],[1357,.009,.62],[2296,.006,.29]]],
  done:[.39, .0052, .40, [[742,.064,1],[1201,.049,.52],[2081,.032,.24],[3413,.013,.08]]]
};
const effects=new Map();
function effect(kind){
  if(effects.has(kind))return effects.get(kind);
  const [seconds,attack,peak,modes]=shapes[kind],sr=ctx.sampleRate;
  const buffer=ctx.createBuffer(1,Math.round(seconds*sr),sr);
  const samples=buffer.getChannelData(0);
  let max=0;
  for(let i=0;i<samples.length;i++){
    const t=i/sr;
    let value=0;
    for(const [hz,decay,strength] of modes){
      const impact=u=>strength*Math.sin(2*Math.PI*hz*(u+.00026*(1-Math.exp(-u/.004))))*
        Math.exp(-u/decay)*(1-Math.exp(-u/attack))**2;
      value+=impact(t);
      if(kind==="error" && t>.113)value+=.55*impact(t-.113);
    }
    const edge=Math.min(1,(samples.length-1-i)/(.012*sr));
    samples[i]=value*edge*edge*(3-2*edge);
    max=Math.max(max,Math.abs(samples[i]));
  }
  for(let i=0;i<samples.length;i++)samples[i]*=peak/max;
  effects.set(kind,buffer);
  return buffer;
}
function fadeCue(){
  if(!cue)return;
  const now=ctx.currentTime;
  cue.level.gain.setTargetAtTime(0,now,.002);
  cue.stop(now+.014);
}
export function signal(kind,preview=false){
  if(!ctx || ctx.state!=="running" || quiet()) return;
  if(!preview){
    const now=performance.now();
    const priority=kind==="error" || kind==="done";
    if(!prefs.sounds || (!priority && now-last<650) ||
       now-(sounded.get(kind)??-Infinity)<(kind==="stage"?6000:2500)) return;
    sounded.set(kind,now);
    last=now;
  }
  fadeCue();
  cue=play(effect(kind),"effects").node;
}
export function soundOptions(){
  const note=el("small",{role:"status"});
  controls=el("small",{role:"status"});
  async function activate(){
    try {
      ctx??=new AudioContext();
      await ctx.resume();
      note.textContent="";
      update();
      return true;
    } catch {
      note.textContent=l(saidGermanCopy["feedback.audio_unavailable_check_your_output_"],"Audio unavailable. Check your output.");
      return false;
    }
  }
  // Unlock from a real gesture even when the options panel was never opened.
  async function unlock(event){
    if(!event.isTrusted || !prefs.sounds || ctx?.state==="running")return;
    if(await activate()){
      document.removeEventListener("click",unlock,true);
      document.removeEventListener("keydown",unlock,true);
    }
  }
  document.addEventListener("click",unlock,true);
  document.addEventListener("keydown",unlock,true);
  function toggle(key,title){
    const box=el("input",{type:"checkbox",checked:prefs[key],onchange:async()=>{
      prefs[key]=box.checked;
      if(box.checked && !await activate()) box.checked=prefs[key]=false;
      if(!prefs.sounds) fadeCue();
      update();
    }});
    if(key==="bgm") musicBox=box;
    return el("label",{className:"inline"},box,title);
  }
  function volume(key,title){
    const value=el("span",{},prefs[key]+" %");
    const slider=el("input",{type:"range",min:0,max:100,value:prefs[key],"aria-label":title,oninput:()=>{
      prefs[key]=Number(slider.value);
      value.textContent=slider.value+" %";
      if(key==="mix" && music) bed.gain.setTargetAtTime(level(key),ctx.currentTime,.025);
    }});
    return el("div",{className:"feedback-level"},slider,value);
  }
  const sounds=l(saidGermanCopy["feedback.notifications"],"Notifications"), bgm=l(saidGermanCopy["feedback.background_music"],"Background music");
  const section=el("details",{className:"ui-audio"},
    el("summary",{},icon("takes"),l(saidGermanCopy["feedback.sounds_and_music"],"Sounds and music")),
    el("div",{className:"stack"},
      el("small",{},l(saidGermanCopy["feedback.this_tab_only_until_reload_silent_during_previews_"],
        "This tab only until reload. Silent during previews.")),
      toggle("sounds",sounds),volume("effects",sounds),
      el("div",{className:"cue-list"},Object.entries(labels).map(([kind,title])=>
        button([icon("play"),l(...title)],async()=>{
          if(await activate()){
            if(quiet()) note.textContent=l(saidGermanCopy["feedback.stop_playback_first_"],"Stop playback first.");
            else signal(kind,true);
          }
        },{title:l(saidGermanCopy["feedback.preview"],"Preview")}))),
      toggle("bgm",bgm),volume("mix",bgm),
      el("label",{className:"inline"},el("input",{type:"checkbox",checked:prefs.repeat,
        onchange:e=>{prefs.repeat=e.target.checked;update();}}),l(saidGermanCopy["feedback.repeat_music"],"Repeat music")),
      el("small",{},l(saidGermanCopy["feedback.j_s_bach_prelude_bwv_846_bars_1_4_19_s"],
        "J. S. Bach · Prelude BWV 846 · Bars 1–4 · 19 s")), controls,note));
  update();
  return section;
}

import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
// Only effect IDs, times and seeds go to the local generator. Analyze source tracks in this tab.
import {peakFrame} from "./take-draft.js";
import {el,field} from "./dom.js";
import {videoCues} from "./visual-foley.js";

const endpoint="/api/sound-studio";
const engine="sa3-sm-sfx";
const labels={
  "table-hit":[saidGermanCopy["smart-foley.table_hit"],"Table hit"],
  "door-close":[saidGermanCopy["smart-foley.door_closing"],"Door closing"],
  "footstep":[saidGermanCopy["smart-foley.footstep"],"Footstep"]
};
const lengths={"table-hit":1500,"door-close":2000,"footstep":1250};
const l=(de,en)=>document.documentElement.lang==="de"?de:en;
const ensure=ok=>{if(!ok) throw Error("evidence");};

// Only a whole, positive stage direction can authorize an effect. A mention
// in speech, a negation, several actions or a plural are not an event.
function action(value) {
  const s=value.trim().toLowerCase().replace(/^sfx:\s*/,"").replace(/[.!]$/,"").trim();
  if(new RegExp(saidGermanCopy["smart-foley.action_pattern"], "").test(s)) return "table-hit";
  if(new RegExp(saidGermanCopy["smart-foley.action_pattern_2"], "").test(s)) return "door-close";
  if(new RegExp(saidGermanCopy["smart-foley.action_pattern_3"], "").test(s)) return "footstep";
}

function directions(text) {
  const result=[];
  const clock=stamp=>stamp.replace(",",".").split(":").reduce((n,v)=>n*60+Number(v),0);
  for(const block of text.replace(/\r/g,"").split(/\n[ \t]*\n/)) {
    const lines=block.trim().split("\n");
    if(lines.length===3 && !lines[0].includes("-->")) lines.shift();
    if(lines.length!==2) continue;
    const time=lines[0].match(/^((?:\d\d:)?[0-5]\d:[0-5]\d[.,]\d{3})\s+-->\s+((?:\d\d:)?[0-5]\d:[0-5]\d[.,]\d{3})$/);
    const label=lines[1].trim().match(/^(?:\[([^\]]+)\]|<([^>]+)>)$/);
    if(time && label && clock(time[1])<clock(time[2]))
      result.push({ms:Math.round(clock(time[1])*1000),effect:action(label[1]||label[2])});
  }
  return result;
}

// RIFF cue sample offsets and LIST/adtl labels are bound inside the selected WAV.
function markers(raw) {
  const view=new DataView(raw), times=new Map(), names=new Map();
  const u=i=>view.getUint32(i,true);
  const end=u(4)+8;
  let rate;
  function chunks(offset,stop,visit) {
    for(let i=offset;i+8<=stop;) {
      const n=u(i+4),start=i+8;
      ensure(start+n<=stop);
      visit(view.getUint32(i),start,n);
      i=start+n+(n&1);
    }
  }
  chunks(12,end,(tag,p,n)=>{
    if(tag===0x666d7420) rate=u(p+4);
    if(tag===0x63756520) { // cue
      ensure(n>=4 && u(p)<=512 && n===4+24*u(p));
      for(let j=p+4;j<p+n;j+=24) {
        ensure(!times.has(u(j)) && view.getUint32(j+8)===0x64617461 && !u(j+12) && !u(j+16));
        times.set(u(j),u(j+20));
      }
    }
    if(tag===0x4c495354 && n>=4 && view.getUint32(p)===0x6164746c)
      chunks(p+4,p+n,(sub,q,size)=>{
        if(sub!==0x6c61626c) return;
        ensure(size>=5 && size<=512 && names.size<512 && !names.has(u(q)));
        names.set(u(q),new TextDecoder().decode(new Uint8Array(raw,q+4,size-4)).replace(/\0+$/,""));
      });
  });
  return [...times].map(([id,t])=>({ms:Math.round(t*1000/rate),effect:action(names.get(id)||"")}));
}

export function foleyInputs(sandbox) {
  const mode=el("select",{autocomplete:"off"},
    el("option",{value:"auto"},l(saidGermanCopy["smart-foley.automatic_check_for_gaps"],"Automatic · check for gaps")),
    el("option",{value:"off"},l(saidGermanCopy["smart-foley.off"],"Off")),
    el("option",{value:"new"},l(saidGermanCopy["smart-foley.new_without_original_check_game_fx"],"New without original · check game FX")),
    el("option",{value:"empty"},l(saidGermanCopy["smart-foley.new_without_original_or_game_fx"],"New without original or game FX")));
  const scene=el("input",{type:"file",accept:".srt,.vtt"});
  const bed=el("input",{type:"file",accept:".wav"});
  const voiceOnly=el("input",{type:"checkbox",autocomplete:"off"});
  const noFx=el("input",{type:"checkbox",autocomplete:"off"});
  noFx.checked=sandbox.noGameFx===true;
  noFx.addEventListener("change",()=>{sandbox.noGameFx=noFx.checked;});
  const noFxField=el("label",{className:"inline"},noFx,
    l(saidGermanCopy["smart-foley.no_game_effects_for_any_new_takes_in_this_project_se"],
      "No game effects for any new takes in this project selection (this session only)"));
  const bedField=field(l(saidGermanCopy["smart-foley.game_effects_aligned_wav"],"Game effects · aligned WAV"),bed);
  const guidance=el("small",{});
  const settings=el("div",{className:"stack",hidden:true},guidance,bedField,noFxField,
    field(l(saidGermanCopy["smart-foley.stage_directions_srt_or_vtt_optional_"],"Stage directions · SRT or VTT (optional)"),scene),
    el("label",{className:"inline"},voiceOnly,l(saidGermanCopy["smart-foley.dub_contains_voice_only"],"Dub contains voice only")),
    el("small",{},l(saidGermanCopy["smart-foley.without_directions_or_wav_cues_said_checks_videos_up"],
      "Without directions or WAV cues, SAID checks videos up to 60 seconds locally for table hits, closing doors and footsteps. You can undo up to 16 additions.")));
  const panel=el("details",{className:"smart-foley"},
    el("summary",{},l(saidGermanCopy["smart-foley.ai_effects_for_missing_sounds"],"AI effects for missing sounds")),
    el("div",{className:"stack"},field(l(saidGermanCopy["smart-foley.add_sound_effects"],"Add sound effects"),mode),settings));
  function update(){
    settings.hidden=mode.value==="off";
    noFxField.hidden=mode.value!=="auto";
    bedField.hidden=mode.value!=="auto" && mode.value!=="new";
    if(bedField.hidden) bed.value="";
    if(settings.hidden){scene.value="";voiceOnly.checked=false;}
    guidance.textContent=mode.value==="auto"
      ? l(saidGermanCopy["smart-foley.for_new_takes_without_original_audio_said_checks_gam"],
          "For new takes without original audio, SAID checks game effects at the cue. For separated audio, only effects trapped in the voice are eligible.")
      : mode.value==="new" ? l(saidGermanCopy["smart-foley.select_the_matching_game_effects_track_for_compariso"],
          "Select the matching game effects track for comparison.")
      : l(saidGermanCopy["smart-foley.choose_only_when_there_is_no_original_audio_or_game_"],
          "Choose only when there is no original audio or game effects track.");
  }
  mode.addEventListener("change",update);
  update();
  function reset(){
    const changed=mode.value==="new" || mode.value==="empty" || scene.files.length || bed.files.length || voiceOnly.checked;
    if(mode.value!=="off") mode.value="auto";
    scene.value="";
    bed.value="";
    voiceOnly.checked=false;
    update();
    return changed;
  }
  return {panel,reset,read:()=>({mode:mode.value,scene:scene.files[0],bed:bed.files[0],
    noGameFx:mode.value==="auto" && noFx.checked,voiceOnly:voiceOnly.checked})};
}

function peak(buffer,from,to) {
  let value=0;
  const first=Math.max(0,Math.floor(from*buffer.sampleRate/1000));
  const stop=Math.min(buffer.length,Math.ceil(to*buffer.sampleRate/1000));
  for(let ch=0;ch<buffer.numberOfChannels;ch++){
    const data=buffer.getChannelData(ch);
    for(let i=first;i<stop;i++) value=Math.max(value,Math.abs(data[i]));
  }
  return value;
}

async function separation({request,ref,original,hashes,readTrack}) {
  const id=ref?.url?.match(/^\/api\/sound-studio\/([a-f0-9]{32})\/1\.wav$/)?.[1];
  ensure(id && original && hashes[0]===ref.sha);
  const job=await request(endpoint+"?id="+id);
  ensure(job.id===id && job.state==="ready" && job.full_mix_split===true &&
    job.comparison?.route==="separate" && job.comparison.root===id &&
    job.tracks[1].reference_sha256===ref.sha && [3,5].includes(job.tracks.length));
  const tracks=[];
  for(const [i,t] of job.tracks.entries()){
    if(i===1) continue;
    ensure(t.url===endpoint+"/"+id+"/"+i+".wav");
    const buffer=await readTrack(t.url);
    ensure(buffer.length===original.length && buffer.numberOfChannels===original.numberOfChannels);
    tracks.push(buffer);
  }
  return {mix:tracks[0],residual:tracks.slice(1)};
}

// Require an actual shared transient in the original and the removed voice,
// speech energy nearby, and no retained copy in ANY non-voice stem.
function trapped(split,voice,ms) {
  const a=ms-50,b=ms+100, impact=peak(split.mix,a,b);
  if(impact<0.03 || peak(voice,a,b)<impact*.7 ||
     split.residual.some(track=>peak(track,a,b)>impact*.06)) return false;
  const around=Math.max(peak(voice,ms-300,a),peak(voice,b,ms+350));
  if(around<.004 || around>impact*.65) return false;
  let dot=0,xx=0,yy=0;
  for(let ch=0;ch<voice.numberOfChannels;ch++){
    const x=split.mix.getChannelData(ch),y=voice.getChannelData(ch);
    for(let i=Math.floor(a*voice.sampleRate/1000);i<b*voice.sampleRate/1000;i++){
      dot+=x[i]*y[i];xx+=x[i]*x[i];yy+=y[i]*y[i];
    }
  }
  return dot>.92*Math.sqrt(xx*yy);
}

async function generate(opts,event) {
  const {request,current,readTrack,hashes}=opts;
  const seed=(parseInt(hashes[1].slice(0,8),16)^event.ms)&0x7fffffff;
  ensure(current());
  let job=await request(endpoint,{action:"effect",effect:event.effect,model:engine,prompt:"",seed,at_ms:event.ms});
  const id=job.id;
  ensure(/^[a-f0-9]{32}$/.test(id));
  for(let n=0;job.state==="running" && n<1200;n++){
    await new Promise(resolve=>setTimeout(resolve,750));
    ensure(current());
    job=await request(endpoint+"?id="+id);
    ensure(job.id===id);
  }
  ensure(current() && job.state==="ready" && job.cue?.id===id && job.cue.at_ms===event.ms &&
    /^[a-f0-9]{64}$/.test(job.cue.sha256) && job.tracks[0].url===endpoint+"/"+id+"/0.wav");
  return readTrack(job.tracks[0].url,job.cue.sha256);
}

export async function smartFoley(opts) {
  const {input,raw,dub,original,request,current,notice,decode}=opts;
  if(input.mode==="off") return [];
  ensure(["auto","new","empty"].includes(input.mode));
  if(input.scene) ensure(input.scene.size<=256*1024);
  let events=input.scene ? directions(await input.scene.text()) : markers(raw);
  const baked=!!(original || opts.ref || opts.hashes[0]);
  if(!input.scene && !events.length && opts.video){
    if(baked && (input.mode!=="auto" || !original || !opts.ref)) throw Error("context");
    notice(l(saidGermanCopy["smart-foley.checking_video_frames_locally_"],"Checking video frames locally …"));
    events=await videoCues(opts.video,current,baked);
  }
  ensure(events.length<=512);
  const end=Math.floor(dub.duration*1000);
  const eligible=events.filter(e=>e.effect && e.ms>=100 && e.ms+lengths[e.effect]<=end);
  if(!eligible.length) return [];
  // Only fresh takes reach this point. A pending source or a source hash must
  // never fall through into the no-original branch.
  if(baked && (input.mode!=="auto" || !original || !opts.ref)) throw Error("context");
  if(!baked && input.mode!=="empty" && !input.bed && !input.noGameFx) throw Error("bed");
  if(input.mode==="empty" && input.bed) throw Error("context");
  const bed=input.bed && await decode(input.bed);
  if(bed && (bed.length!==dub.length || bed.sampleRate!==dub.sampleRate)) throw Error("context");
  const split=baked && await separation(opts);
  const planned=[];
  for(const event of eligible.sort((a,b)=>a.ms-b.ms)){
    const {ms,effect}=event;
    // Do not infer absence from an unselected file. Check both channels independently.
    if(bed && peak(bed,ms-120,ms+lengths[effect])>.0003) continue;
    if(split && !trapped(split,original,ms)) continue;
    const present=peak(dub,ms-100,ms+250);
    // During declared dry speech, still protect a conspicuous coincident attack.
    if(present>.001 && (!input.voiceOnly || present>3*Math.max(
      peak(dub,ms-350,ms-100),peak(dub,ms+250,ms+500)))) continue;
    if(eligible.some(e=>e.effect!==effect && Math.abs(e.ms-ms)<150)) continue;
    if(planned.some(e=>ms-e.ms<lengths[e.effect]+100)) continue;
    planned.push({...event,overSpeech:present>.001});
  }
  if(!planned.length) return [];
  ensure(current() && planned.length<=16);
  const catalog=await request(endpoint);
  const model=catalog.models.find(m=>m.id===engine && m.available);
  if(!model) throw Error("model");
  const result=[];
  for(const event of planned){
    if(!model.effect_ids.includes(event.effect)) continue;
    notice(l(saidGermanCopy["smart-foley.local_ai_is_creating_"],"Local AI is creating ")+l(...labels[event.effect])+" …");
    const buffer=await generate(opts,event);
    ensure(current());
    ensure(buffer.sampleRate===dub.sampleRate && buffer.numberOfChannels===dub.numberOfChannels &&
      Math.abs(buffer.duration*1000-lengths[event.effect])<1);
    const frame=peakFrame(buffer);
    const ms=event.ms;
    const start=Math.round(ms*dub.sampleRate/1000)-frame;
    const amplitude=peak(buffer,0,buffer.duration*1000);
    const center=frame*1000/buffer.sampleRate;
    // Keep only isolated impacts. Reject sustained artifacts and secondary hits.
    if(amplitude<.005 || start<0 || start+buffer.length>dub.length ||
       peak(buffer,0,center-150)>amplitude*.1 ||
       peak(buffer,center+450,buffer.duration*1000)>amplitude*.1) continue;
    const local=peak(dub,ms-800,ms+800);
    const target=split ? Math.min(.5,peak(original,ms-50,ms+100)) : Math.max(.08,Math.min(.32,local*.6));
    const level=Math.floor(100*Math.min(1,target*(event.overSpeech ? .6 : 1)/amplitude,
      (.97-peak(dub,start*1000/dub.sampleRate,(start+buffer.length)*1000/dub.sampleRate))/amplitude));
    if(level>0) result.push({buffer,name:l(saidGermanCopy["smart-foley.ai_"],"AI · ")+l(...labels[event.effect]),ms,level,anchor:0,trim:0,peak:frame});
  }
  return result;
}

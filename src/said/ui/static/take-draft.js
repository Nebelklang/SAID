// Portable local take edits. Never store paths, source names, voices or video here.
// Header length (u32 LE), SHA-256 of header, UTF-8 manifest, then unique effect WAVs.
const maxHeader=65536, maxPayload=128*1024*1024;
const ensure=value=>{if(!value) throw Error("draft");};
const integer=(n,max)=>Number.isSafeInteger(n) && n>=0 && n<=max;
const exact=(obj,keys)=>obj && typeof obj==="object" && !Array.isArray(obj) &&
  Object.keys(obj).length===keys.length && keys.every(k=>Object.hasOwn(obj,k));
const hash=value=>typeof value==="string" && /^[a-f0-9]{64}$/.test(value);

export async function fingerprint(bytes) {
  const digest=new Uint8Array(await crypto.subtle.digest("SHA-256",bytes));
  return Array.from(digest,n=>n.toString(16).padStart(2,"0")).join("");
}

// Work on the actual mix raster, after channel conversion and resampling.
// For equal absolute amplitudes the earliest frame wins, across all channels.
const peaks=new WeakMap();
export function peakFrame(buffer) {
  if(peaks.has(buffer)) return peaks.get(buffer);
  let frame=0, amplitude=0;
  for(let ch=0;ch<buffer.numberOfChannels;ch++){
    const data=buffer.getChannelData(ch);
    for(let i=0;i<data.length;i++){
      const value=Math.abs(data[i]);
      if(value>amplitude || (value===amplitude && i<frame)){amplitude=value;frame=i;}
    }
  }
  peaks.set(buffer,frame);
  return frame;
}

export const cueFrame=(cue,ms=cue.ms)=>Math.round(ms*cue.buffer.sampleRate/1000)-(cue.peak||cue.trim);

function validate(data,inputs,duration) {
  const recipe=data?.format==="said.take.3", aligned=recipe || data?.format==="said.take.2";
  if(recipe){
    const v=data.voice;
    ensure(exact(v,["active","automatic","match","room","texture","adaptive","model","reference"]) &&
      [v.active,v.automatic,v.match,v.room,v.texture,v.adaptive].every(x=>typeof x==="boolean") &&
      ["off","lava","moss"].includes(v.model) && (v.reference===null || (v.match && hash(v.reference))));
  }
  ensure(exact(data,["format","inputs","mix","state","assets",...(recipe?["voice"]:[])]) && (aligned || data.format==="said.take.1") &&
    hash(data.mix) && Array.isArray(data.inputs) && data.inputs.length===3);
  if(!data.inputs.every((v,i)=>v===inputs[i]) || !hash(inputs[1])) throw Error("sources");
  const s=data.state;
  const region=e=>Number.isFinite(e.start) && Number.isFinite(e.end) &&
    e.start>=0 && e.end<=duration && e.end-e.start>=.05-1e-10 &&
    Number.isFinite(e.pitch) && Math.abs(e.pitch)<=6 && Number.isInteger(e.pitch*2) &&
    typeof e.infill==="boolean" && (!e.infill || !!inputs[2]);
  ensure(exact(s,["start","end","pitch","infill","dry","edits","cues"]) && region(s) &&
    typeof s.dry==="boolean" && Array.isArray(s.edits) && s.edits.length<=24 &&
    Array.isArray(s.cues) && s.cues.length<=16 && Array.isArray(data.assets) && data.assets.length<=16);
  const enabled=[];
  for(const e of s.edits) {
    ensure(exact(e,["start","end","pitch","infill","enabled"]) && region(e) && typeof e.enabled==="boolean");
    if(e.enabled) {
      ensure(!enabled.some(other=>other.start<e.end && other.end>e.start));
      enabled.push(e);
    }
  }
  const used=new Set();
  for(const c of s.cues) {
    const keys=["id","ms","level","anchor","trim","folded"];
    if(aligned) keys.push("peak");
    ensure(exact(c,keys) && (!aligned || (integer(c.peak,60*192000) && !(c.peak && c.trim))) &&
      integer(c.id,data.assets.length-1) &&
      integer(c.ms,Math.floor(duration*1000)-1) && integer(c.level,200) &&
      integer(c.anchor,1920) && (c.trim===0 || c.trim===c.anchor) && typeof c.folded==="boolean");
    used.add(c.id);
  }
  ensure(used.size===data.assets.length);
  let total=0;
  for(const asset of data.assets) {
    ensure(exact(asset,["size","sha"]) && hash(asset.sha) && integer(asset.size,maxPayload) && asset.size>58);
    total+=asset.size;
  }
  if(total>maxPayload) throw Error("size");
  return total;
}

export async function packDraft(inputs,edit,duration,rendered,encode,folded,voice=null) {
  const assets=[],payload=[],ids=new Map(),buffers=new Map(),cues=[];
  let total=0;
  const aligned=!!voice || edit.cues.some(c=>c.peak);
  for(const {buffer,ms,level,anchor,trim,peak=0} of edit.cues) {
    if(!buffers.has(buffer)) {
      const bytes=encode(buffer);
      const sha=await fingerprint(bytes);
      if(!ids.has(sha)) {
        total+=bytes.byteLength;
        if(total>maxPayload) throw Error("size");
        ids.set(sha,assets.length);
        assets.push({size:bytes.byteLength,sha});
        payload.push(bytes);
      }
      buffers.set(buffer,ids.get(sha));
    }
    cues.push({id:buffers.get(buffer),ms,level,anchor,trim,folded:folded.has(buffer),...(aligned?{peak}:{})});
  }
  const state={...edit,pitch:Number(edit.pitch),cues};
  const data={format:aligned?"said.take.2":"said.take.1",inputs,mix:await fingerprint(encode(rendered)),state,assets};
  if(voice)Object.assign(data,{format:"said.take.3",voice});
  validate(data,inputs,duration);
  return packContainer(data,payload,maxHeader);
}

// Shared binary framing. Each caller validates its own manifest and payload.
export async function packContainer(data,payload,headerLimit) {
  const header=new TextEncoder().encode(JSON.stringify(data));
  ensure(header.length<=headerLimit);
  const size=new DataView(new ArrayBuffer(4));
  size.setUint32(0,header.length,true);
  return new Blob([size.buffer,await fingerprint(header),header,...payload],{type:"application/octet-stream"});
}

export async function readContainer(file,headerLimit) {
  ensure(file.size>68);
  const prefix=await file.slice(0,68).arrayBuffer(),length=new DataView(prefix).getUint32(0,true);
  ensure(length>0 && length<=headerLimit && 68+length<=file.size);
  const decoder=new TextDecoder("utf-8",{fatal:true});
  const header=await file.slice(68,68+length).arrayBuffer();
  ensure(await fingerprint(header)===decoder.decode(prefix.slice(4)));
  const data=JSON.parse(decoder.decode(header));
  return {data,offset:68+length};
}

async function manifest(file) {
  ensure(file.size<=68+maxHeader+maxPayload);
  const {data,offset}=await readContainer(file,maxHeader);
  ensure(["said.take.1","said.take.2","said.take.3"].includes(data?.format) && Array.isArray(data.inputs) && data.inputs.length===3 &&
    hash(data.inputs[1]) && data.inputs.every(v=>v===null || hash(v)));
  return {data,offset};
}

// Only role fingerprints leave this first pass. Opening still checks every
// WAV, edit, effect and the final mix before changing the current take.
export async function draftRoles(file) {
  const {data,offset}=await manifest(file);
  ensure(offset+validate(data,data.inputs,60)===file.size);
  return data.voice?.reference?[...data.inputs,data.voice.reference]:data.inputs;
}

export async function unpackDraft(file,inputs,duration,decode,render,encode) {
  let {data,offset}=await manifest(file);
  ensure(offset+validate(data,inputs,duration)===file.size);
  const buffers=[];
  for(const {size,sha} of data.assets) {
    const bytes=await file.slice(offset,offset+size).arrayBuffer();
    ensure(await fingerprint(bytes)===sha);
    buffers.push(decode(bytes));
    offset+=size;
  }
  const edit=data.state;
  edit.cues=edit.cues.map(({id,ms,level,anchor,trim,folded,peak=0})=>{
    const buffer=buffers[id];
    ensure(anchor<buffer.length && (!anchor || anchor===Math.round(buffer.sampleRate/100)));
    const cue={buffer,name:"FX "+(id+1),ms,level,anchor,trim,folded,peak};
    if(peak) ensure(peak===peakFrame(buffer) && cueFrame(cue)>=0);
    return cue;
  });
  if(await fingerprint(encode(render(edit)))!==data.mix) throw Error("mix");
  if(data.voice)edit.voice=data.voice;
  return edit;
}

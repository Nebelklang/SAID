import {button,el,field,downloadBlob} from "./dom.js";
import {voiceReference} from "./game-dialogues.js";
import {fingerprint} from "./take-draft.js";

export async function takeBytes(encoded,l,expected){
  const {referenceFormat}=await import("./studio.js");
  try{
    const raw=encoded instanceof Uint8Array?encoded:Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
    const {rate,frames}=referenceFormat(raw.buffer);
    if(new DataView(raw.buffer).getUint32(4,true)+8!==raw.byteLength||
       expected&&(expected.samples!==frames||expected.rate!==rate))throw Error();
    return raw;
  }catch{
    throw Error(l("Ungültige WAV-Aufnahme. Länge und Abtastrate prüfen.","Invalid WAV take. Check length and sample rate."));
  }
}

function validField(value,limit){
  return typeof value==="string"&&value.trim()&&value.length<=limit&&!/[<>\[\]\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/.test(value);
}
export const voiceFormat="SAID-voice-1",voiceFileLimit=5500000;
const voiceDigest=({role,words,audio})=>fingerprint(new TextEncoder().encode(JSON.stringify([role,words,audio])));

function wavBase64(source){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(",")[1]);
    reader.onerror=reject;reader.readAsDataURL(source);
  });
}
async function downloadVoice(control,role,words,audio,key=""){
  const data={format:voiceFormat,role,words,audio};
  data.sha256=await voiceDigest(data);
  const file=new Blob([JSON.stringify(data)],{type:"application/json"});
  if(file.size>voiceFileLimit)throw Error();
  if(!control.isConnected)return;
  const suffix=key?"-"+key.slice(0,8):"";
  downloadBlob("SAID-"+role.replace(/[^\p{L}\p{N}_-]/gu,"_")+suffix+".voice.json",file);
}
export function saveVoice(l,spoken,audio){
  const name=el("input",{type:"text",maxLength:64});
  const hint=el("small",{"aria-live":"polite"});
  const save=button(l("Stimmdatei speichern","Save voice file"),async()=>{
      const role=name.value.trim();
      if(!validField(role,64)){
        hint.textContent=l("Rollenname ohne spitze oder eckige Klammern und Steuerzeichen eingeben.","Enter a name without brackets or control characters.");
        name.focus();return;
      }
      if(!validField(spoken.trim(),400)){
        hint.textContent=l("Wortlaut prüfen.","Check the transcript.");return;
      }
      save.disabled=name.disabled=true;
      try{
        const raw=await takeBytes(audio,l);
        if(raw.length>4000000)throw Error();
        await downloadVoice(save,role,spoken.trim(),audio);
        hint.textContent=l("Download angefordert.","Download requested.");
      }catch{hint.textContent=l("Stimme konnte nicht gespeichert werden.","Could not save voice.");}
      finally{save.disabled=name.disabled=false;}
    });
  return el("details",{},el("summary",{},l("Rollenstimme speichern","Save role voice")),
    field(l("Rollenname","Role name"),name),save,hint);
}

// Keep preview audio local to the lifetime of a verified voice, outside its serializable data.
const previews=new WeakMap();
export function saveConnectedVoice(l,cast){
  const hint=el("small",{"aria-live":"polite"});
  const save=button(l("Stimmdatei separat speichern","Save voice file separately"),async()=>{
    save.disabled=true;
    try{
      const wav=previews.get(cast);
      if(!wav||wav.size>4000000)throw Error();
      await downloadVoice(save,cast.role,cast.reference.words,await wavBase64(wav),cast.key);
      hint.textContent=l("Download angefordert.","Download requested.");
    }catch{hint.textContent=l("Stimme konnte nicht gespeichert werden.","Could not save voice.");}
    finally{save.disabled=false;}
  });
  return el("div",{className:"stack"},save,hint);
}
export function setVoicePreview(audio,cast=null){
  audio.pause();
  if(audio.hasAttribute("src")){
    URL.revokeObjectURL(audio.src);
    audio.removeAttribute("src");
    audio.load();
  }
  if(cast)audio.src=URL.createObjectURL(previews.get(cast));
  audio.hidden=!cast;
}
export async function readRoleFile(source,l,transcript){
  let changed=false;
  try{
    if(source.size>voiceFileLimit)throw Error();
    let data;
    if(transcript!==undefined){
      if(source.size>4000000)throw Error();
      const wav=await wavBase64(source);
      data={format:voiceFormat,role:source.name.slice(0,-4),words:transcript.trim(),audio:wav};
    }else data=JSON.parse(await source.text());
    const {format,role,words,audio:wav}=data;
    if(format!==voiceFormat||!validField(role,64)||!validField(words,400)||typeof wav!=="string")throw Error();
    if(data.sha256!==undefined&&data.sha256!==await voiceDigest(data)){
      changed=true;throw Error();
    }
    const blob=new Blob([await takeBytes(wav,l)],{type:"audio/wav"});
    const {reference}=await voiceReference(blob,words,false);
    const key=await fingerprint(new TextEncoder().encode(JSON.stringify([role,reference.words,reference.pcm])));
    const cast={role,reference,key};
    previews.set(cast,blob);
    return {cast,words,wav};
  }catch{
    throw Error(changed?l("Stimme oder Wortlaut verändert. Originaldatei wählen.","Voice or transcript changed. Choose the original file."):
      l("Ungültige Stimmdatei. Neu wählen oder entfernen.","Invalid voice file. Choose again or remove."));
  }
}

export function roleVoice(l,change){
  const file=el("input",{type:"file",accept:".voice.json,.json,.wav"});
  const transcript=el("input",{type:"text",maxLength:400});
  const external=el("div",{className:"stack"},field(l("Wortlaut der WAV","WAV transcript"),transcript));
  external.hidden=true;
  const save=el("div",{});
  const title=l("Gespeicherte Rollenstimme","Saved role voice");
  const summary=el("summary",{},title);
  const label=el("p",{className:"muted"}),audio=el("audio",{controls:true,hidden:true});
  let current=null,serial=0;
  function dispose(){
    serial++;current=null;setVoicePreview(audio);
  }
  function reset(reason){
    dispose();
    label.textContent="";summary.textContent=file.files.length?l("Stimmdatei prüfen","Check voice file"):title;
    save.replaceChildren();change(reason);
  }
  async function load(){
    reset();
    const id=serial,source=file.files[0];
    const externalWav=/\.wav$/i.test(source?.name||"");
    external.hidden=!externalWav;
    if(!source)return;
    if(externalWav&&!transcript.value.trim()){
      label.textContent=l("Wortlaut eingeben und bestätigen.","Enter and confirm the transcript.");
      return;
    }
    label.textContent=l("Prüfe Stimme …","Checking voice …");
    try{
      const {cast,words,wav}=await readRoleFile(source,l,externalWav?transcript.value:undefined);
      if(id!==serial)return;
      if(externalWav)save.append(saveVoice(l,words,wav));
      present(cast);
    }catch(error){
      if(id===serial)label.textContent=error.message;
    }
  }
  function present(cast){
    setVoicePreview(audio,cast);
    current=cast;
    summary.textContent=title+" · "+cast.role;
    label.textContent=cast.role+" · "+cast.reference.words;
    change();
  }
  function useConnected(cast){
    if(!previews.has(cast))throw Error(l("Stimme erneut laden.","Reload the voice."));
    if(current?.key===cast.key)return true;
    if(file.files.length&&!confirm(l(
      "Stimmdatei in der Stapelauswahl ersetzen? Ungespeicherte Eingaben zur WAV gehen verloren.",
      "Replace the batch voice file? Unsaved WAV inputs will be lost.")))return false;
    clear();present(cast);
    return true;
  }
  file.onchange=()=>{transcript.value="";load();};
  transcript.oninput=()=>{reset();label.textContent=l("Wortlaut bestätigen.","Confirm transcript.");};
  external.append(button(l("Wortlaut bestätigen","Confirm transcript"),load));
  function clear(){file.value="";transcript.value="";external.hidden=true;reset("clear");}
  const panel=el("details",{className:"role-voice stack"},summary,
    field(l("Stimmdatei oder freigegebene WAV (1–5 s)","Voice file or authorized WAV (1–5 s)"),file),
    el("small",{},l("Auch für lokale WAV-Exporte aus VoxCPM2. Neue Sätze erzeugt Drama 3.","Accepts local VoxCPM2 WAV exports. Drama 3 renders new lines.")),
    external,label,audio,save,
    button(l("Stimme entfernen","Remove voice"),clear));
  return {panel,clear,dispose,useConnected,get value(){
    if(file.files.length&&!current)throw Error(l("Stimmdatei prüfen.","Check voice file."));
    return current;
  }};
}

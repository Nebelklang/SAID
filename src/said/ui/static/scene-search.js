import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {shareClip} from "./share-clip.js";
import {button,el} from "./dom.js";

const rate=8000, hop=80, cache=new WeakMap();

async function analyse(file,limit){
  if(cache.has(file)){
    const track=cache.get(file);
    if(track.duration>limit)throw Error(file.name);
    return track;
  }
  const buffer=await new OfflineAudioContext(1,1,rate).decodeAudioData(await file.arrayBuffer());
  if(buffer.duration>limit||buffer.duration<.12)throw Error(file.name);
  const pcm=buffer.getChannelData(0);
  const energy=new Float32Array(Math.floor(pcm.length/hop));
  for(let i=0;i<energy.length;i++){
    let sum=0;
    for(let k=i*hop+1;k<(i+1)*hop;k++)sum+=(pcm[k]-pcm[k-1])**2;
    energy[i]=Math.log(1e-6+sum);
  }
  const track={file,pcm,energy,duration:buffer.duration};
  cache.set(file,track);
  return track;
}

// Rank by energy shape, then verify the waveform independently in two halves.
// A 10-minute source and a 15-second take fit in 65536 bins. Cache only
// the source spectrum, never a take-sized result for every pair.
const spectra=new WeakMap();
function fft(real,imag,inverse){
  const n=real.length;
  for(let i=1,j=0;i<n;i++){
    let bit=n>>1;
    while(j&bit){j^=bit;bit>>=1;}
    j^=bit;
    if(i<j){
      const a=real[j],b=imag[j];
      real[j]=real[i];imag[j]=imag[i];real[i]=a;imag[i]=b;
    }
  }
  for(let size=2;size<=n;size*=2){
    const angle=(inverse?2:-2)*Math.PI/size,c=Math.cos(angle),s=Math.sin(angle);
    for(let start=0;start<n;start+=size){
      let u=1,v=0;
      for(let j=start;j<start+size/2;j++){
        const k=j+size/2,a=real[k]*u-imag[k]*v,b=real[k]*v+imag[k]*u;
        real[k]=real[j]-a;imag[k]=imag[j]-b;
        real[j]+=a;imag[j]+=b;
        const next=u*c-v*s;
        v=u*s+v*c;u=next;
      }
    }
  }
}

function slidingDots(center,y){
  const count=y.length-center.length+1;
  if(count*center.length<4000000)return null;
  let size=1;
  // Circular cross-correlation is linear over the valid, fully covered offsets.
  while(size<y.length)size*=2;
  let cached=spectra.get(y);
  if(!cached){
    const real=new Float64Array(size),imag=new Float64Array(size);
    real.set(y);fft(real,imag,false);
    cached={real,imag};spectra.set(y,cached);
  }
  const re=new Float64Array(size),im=new Float64Array(size);
  re.set(center);fft(re,im,false);
  for(let i=0;i<size;i++){
    const a=re[i],b=im[i];
    re[i]=a*cached.real[i]+b*cached.imag[i];
    im[i]=a*cached.imag[i]-b*cached.real[i];
  }
  fft(re,im,true);
  for(let i=0;i<count;i++)re[i]/=size;
  return re;
}

function peaks(voice,video){
  const x=voice.energy,y=video.energy,n=x.length;
  if(n>y.length)return [];
  const mean=x.reduce((s,v)=>s+v,0)/n,center=x.map(v=>v-mean);
  const norm=center.reduce((s,v)=>s+v*v,0);
  if(norm<1)return [];
  const scores=new Float32Array(y.length-n+1),dots=slidingDots(center,y);
  let a=0,b=0;
  for(let j=0;j<n;j++){a+=y[j];b+=y[j]*y[j];}
  for(let i=0;i<scores.length;i++){
    let dot=dots?dots[i]:0;
    if(!dots)for(let j=0;j<n;j++)dot+=center[j]*y[i+j];
    scores[i]=dot/Math.sqrt(norm*Math.max(1e-7,b-a*a/n));
    if(i+1<scores.length){
      a+=y[i+n]-y[i];b+=y[i+n]**2-y[i]**2;
    }
  }
  const hits=[];
  for(let k=0;k<10;k++){
    let best=0;
    for(let j=1;j<scores.length;j++)if(scores[j]>scores[best])best=j;
    if(scores[best]<.2)break;
    hits.push(refine(voice,video,best*hop,hop*2));
    scores.fill(-1,Math.max(0,best-10),best+11);
  }
  return hits.filter(Boolean);
}

function refine(voice,video,at,radius){
  const x=voice.pcm,y=video.pcm,n=x.length;
  function corr(pos,start,end,step){
    let dot=0,a=0,b=0;
    for(let i=start;i<end;i+=step){
      dot+=x[i]*y[pos+i];a+=x[i]**2;b+=y[pos+i]**2;
    }
    return dot/Math.sqrt(Math.max(1e-12,a*b));
  }
  let pos=-1,rough=0;
  const step=Math.max(1,Math.floor(n/640));
  for(let j=Math.max(0,at-radius);j<=Math.min(y.length-n,at+radius);j++){
    const score=Math.abs(corr(j,0,n,step));
    if(score>rough){rough=score;pos=j;}
  }
  if(pos<0||rough<.2)return null;
  let energy=0,mid=0;
  for(let i=0;i<n;i++)energy+=x[i]*x[i];
  for(let sum=0;mid<n-1&&sum<energy*.5;mid++)sum+=x[mid]*x[mid];
  mid=Math.min(n-1,Math.max(1,mid));
  const full=corr(pos,0,n,1),sign=Math.sign(full);
  if(Math.min(sign*corr(pos,0,mid,1),sign*corr(pos,mid,n,1))<.2)return null;
  return {video,time:pos/rate,score:Math.abs(full)};
}

function neighbours(rows,r){
  const {scene,branch,index}=r.cue;
  if(!scene||!branch||!Number.isSafeInteger(index))return [];
  const group=rows.filter(v=>v.cue.scene===scene&&v.cue.branch===branch);
  const pair=[index-1,index+1].map(i=>group.find(v=>v.cue.index===i));
  if(!pair.every(v=>v?.direct)||pair[0].hit.video!==pair[1].hit.video)return [];
  return pair;
}

// Only direct matches are anchors. Never propagate a prediction to another take.
function viaClock(rows,r){
  const c=r.cue;
  if(!Number.isFinite(c.offset))return;
  const group=rows.filter(v=>v.cue.scene===c.scene&&v.cue.branch===c.branch);
  const side=direction=>{
    const anchors=[];
    let prev=c;
    for(let d=1;d<=6;d++){
      const v=group.find(item=>item.cue.index===c.index+d*direction);
      if(!v||!Number.isFinite(v.cue.offset)||(v.cue.offset-prev.offset)*direction<=0||
         Math.abs(v.cue.offset-c.offset)>15)break;
      if(v.direct)anchors.push(v);
      if(anchors.length===2)break;
      prev=v.cue;
    }
    return anchors;
  };
  const left=side(-1),right=side(1),bracket=left.length&&right.length;
  const [a,b]=bracket?[left[0],right[0]]:[...left,...right];
  if(!b||a.hit.video!==b.hit.video)return;
  const x=a.hit.time-a.cue.offset,y=b.hit.time-b.cue.offset;
  if(Math.abs(x-y)>(bracket ? 0.08:.025))return;
  const at=c.offset+(x+y)/2;
  let hit=refine(r.voice,a.hit.video,Math.round(at*rate),480);
  // A low-frequency bed can mask speech. Check the same local window after
  // first differencing, still requiring both halves and both timing anchors.
  if(!hit||hit.score<(bracket ? 0.48:.65)){
    const video=a.hit.video, first=Math.max(0,Math.round(at*rate)-481);
    const diff=x=>x.map((v,i)=>i?v-x[i-1]:0);
    const local=video.pcm.subarray(first,Math.round(at*rate)+r.voice.pcm.length+481);
    const candidate=refine({pcm:diff(r.voice.pcm)},{pcm:diff(local)},Math.round(at*rate)-first,480);
    if(candidate&&candidate.score>(hit?.score||0))hit={...candidate,video,time:candidate.time+first/rate};
  }
  if(!hit||hit.score<(bracket ? 0.48:.65))return;
  if(left.length&&hit.time<left[0].hit.time+left[0].voice.duration-.04)return;
  if(right.length&&hit.time+r.voice.duration>right[0].hit.time+.04)return;
  if(!bracket&&r.hits.some(h=>h.score>=hit.score-.1&&
     (h.video!==hit.video||Math.abs(h.time-hit.time)>.1)))return;
  r.hit=hit;
}

export function resolveScenes(rows){
  for(const r of rows)if(!r.direct)viaClock(rows,r);
  for(const r of rows){
    const [a,b]=neighbours(rows,r);
    if(!a||!b)continue;
    const low=a.hit.time+a.voice.duration,high=b.hit.time-r.voice.duration;
    if(low>high+.04||high-low>12)continue;
    if(!r.hit){
      const possible=r.hits.filter(h=>h.video===a.hit.video&&h.time>=low-.04&&h.time<=high+.04&&h.score>=.4);
      if(possible.length===1&&possible[0].score>=.55)r.hit=possible[0];
      else r.context={video:a.hit.video,time:low,end:b.hit.time};
    }
    if(!r.hit||r.hit.video!==a.hit.video||r.hit.time<low-.04||r.hit.time>high+.04)continue;
    const name=a.cue.speaker?.trim();
    // A group, offscreen narration or contradictory script evidence must
    // never become a single listener through turn-taking alone.
    if(r.cue.addressedTo!==undefined&&r.cue.addressedTo!==name)continue;
    if(r.cue.group||r.cue.narration||!name||/^(unknown|n\/a|\?|-)$/i.test(name))continue;
    if([a,r,b].some(p=>!p.cue.speaker?.trim()||p.cue.speaker.trim()!==p.cue.speaker))continue;
    if(name===b.cue.speaker&&r.cue.speaker&&name.toLowerCase()!==r.cue.speaker.toLowerCase()&&
       r.hit.time-low<=1.5&&high-r.hit.time<=1.5&&
       !rows.some(v=>v!==r&&v!==a&&v!==b&&v.hit?.video===r.hit.video&&
         v.hit.time<b.hit.time+b.voice.duration&&v.hit.time+v.voice.duration>a.hit.time))r.partner=name;
  }
}

async function metadata(file,voices){
  if(!file)return new Map();
  if(file.size>512*1024)throw Error();
  const data=JSON.parse(await file.text()),map=new Map(),seen=new Set();
  if(!Array.isArray(data)||data.length>4096||new Set(voices.map(v=>v.name)).size!==voices.length)throw Error();
  for(const item of data){
    const id=JSON.stringify([item.scene,item.branch,item.index]);
    if(typeof item.file!=="string"||!Number.isSafeInteger(item.index)||item.index<0||
       ![item.scene,item.branch].every(v=>typeof v==="string"&&v.trim())||
       (item.speaker!=null&&typeof item.speaker!=="string")||
       (item.offset!=null&&(!Number.isFinite(item.offset)||item.offset<0))||
       seen.has(id)||map.has(item.file))throw Error();
    map.set(item.file,item);seen.add(id);
  }
  if(!voices.some(v=>map.has(v.name)))throw Error();
  return map;
}

export function scenePanel(take,l,permissions,provider,title,request,compare){
  const files=(accept,multiple=false)=>el("input",{type:"file",accept,multiple});
  const movie=files("video/mp4,video/webm",true),sample=take?null:files("audio/wav,audio/mpeg",true);
  const cues=files(".json"),dub=files("audio/wav,audio/mpeg");
  const player=el("video",{controls:true,preload:"metadata"});
  player.muted=true;player.style.maxWidth="100%";
  const status=el("small",{role:"status"}),info=el("p",{}),list=el("select",{"aria-label":l(saidGermanCopy["scene-search.results"],"Results")});
  const link=el("input",{type:"url",placeholder:"https://…"});
  const jump=el("a",{target:"_blank",rel:"noreferrer noopener"});
  let observer,rows=[],mark=null,url,active,voiceURL,boundary=null;
  const audio=new Audio();
  function stop(){
    cancelAnimationFrame(frame);observer?.disconnect();boundary=null;audio.pause();player.pause();
    if(voiceURL)URL.revokeObjectURL(voiceURL);
    voiceURL=null;audio.removeAttribute("src");
  }
  function sync(){
    if(boundary===null||player.paused)return;
    if(!player.isConnected||player.currentTime>=boundary){stop();return;}
    if(voiceURL&&!audio.paused){
      const offset=player.currentTime-mark;
      if(offset>=0&&Math.abs(audio.currentTime-offset)>.045)audio.currentTime=offset;
    }
    cancelAnimationFrame(frame);frame=requestAnimationFrame(sync);
  }
  let frame;
  player.ontimeupdate=sync;
  player.onpause=()=>audio.pause();
  player.onseeking=()=>audio.pause();
  player.onwaiting=()=>audio.pause();
  player.onplaying=()=>{
    sync();
    if(boundary===null||!voiceURL)return;
    const delta=player.currentTime-mark;
    if(delta<0||delta>=boundary-mark){stop();return;}
    audio.currentTime=delta;audio.playbackRate=player.playbackRate;
    audio.play().catch(()=>{if(voiceURL){stop();info.textContent=l(saidGermanCopy["scene-search.audio_could_not_start_"],"Audio could not start.");}});
  };
  function cleanup(){
    stop();if(url)URL.revokeObjectURL(url);
    url=null;player.removeAttribute("src");player.load();
  }
  const observe=()=>{
    observer=new MutationObserver(()=>{if(!panel.isConnected)stop();});
    observer.observe(document.body,{childList:true,subtree:true});
  };
  const original=button(l(saidGermanCopy["scene-search.a_original_audio"],"A · Original audio"),async()=>{
    if(!active?.hit)return;
    stop();observe();player.muted=false;player.playbackRate=1;player.currentTime=mark;
    boundary=mark+active.voice.duration;
    try{await player.play();}catch{stop();}
  });
  const listen=button(l(saidGermanCopy["scene-search.b_german"],"B · German"),async()=>{
    if(!active?.hit||!dub.files.length)return;
    stop();player.muted=true;player.playbackRate=1;
    player.currentTime=mark;
    voiceURL=URL.createObjectURL(dub.files[0]);audio.src=voiceURL;
    observe();
    boundary=mark+active.voice.duration;
    try{await player.play();}catch{stop();}
  });
  let exporter;
  const result=el("section",{className:"stack"},list,info,player,
    compare&&button(l(saidGermanCopy["scene-search.compare_matches_in_game_mixes"],"Compare matches in game mixes"),()=>{
      stop();compare({rows,active});
    }),
    el("label",{},l(saidGermanCopy["scene-search.german_voice_for_this_match"],"German voice for this match"),dub),original,listen,
    el("label",{},"YouTube / Dailymotion",link),jump);
  result.hidden=true;
  function show(){
    exporter?.remove();cleanup();active=rows[Number(list.value)];dub.value="";listen.disabled=true;
    const h=active.hit||active.context;
    mark=active.hit?.time??null;update();
    player.muted=true;original.disabled=!active.hit;player.hidden=!h;dub.disabled=link.disabled=!active.hit;
    if(!h){info.textContent=l(saidGermanCopy["scene-search.no_clear_match_"],"No clear match.");return;}
    exporter=shareClip(request,l,h.video.file,active.hit?{start:h.time,end:h.time+active.voice.duration,voice:active.voice.file,dub}:null);
    result.append(exporter);
    player.src=url=URL.createObjectURL(h.video.file);player.currentTime=h.time;
    info.textContent=h.video.file.name+" · "+h.time.toFixed(3)+" s · "+(active.hit?
      (active.direct?l(saidGermanCopy["scene-search.acoustic_match"],"Acoustic match"):l(saidGermanCopy["scene-search.narrowed_by_neighbours_and_audio"],"Narrowed by neighbours and audio"))+
      " · "+(active.partner?l(saidGermanCopy["scene-search.possibly_addressing_"],"Possibly addressing ")+active.partner+
      l(saidGermanCopy["scene-search._turn_taking_please_check_"]," (turn-taking, please check)"):l(saidGermanCopy["scene-search.addressee_unknown"],"Addressee unknown")):
      l(saidGermanCopy["scene-search.context_only_until_"],"Context only until ")+h.end.toFixed(3)+" s");
  }
  list.onchange=show;
  dub.onchange=()=>{stop();listen.disabled=!active?.hit||!dub.files.length;};
  function update(){
    jump.removeAttribute("href");jump.textContent="";
    if((!downloaded&&movie.files.length!==1)||mark===null||!link.value)return;
    try{
      const site=new URL(link.value);
      if(site.protocol!=="https:"||site.username||site.password||site.port)return;
      const seconds=Math.floor(mark);
      if(["youtube.com","www.youtube.com","youtu.be"].includes(site.hostname)){
        const id=site.hostname==="youtu.be"?site.pathname.slice(1):site.searchParams.get("v");
        if(!/^[A-Za-z0-9_-]{11}$/.test(id||""))return;
        jump.href="https://www.youtube.com/watch?v="+id+"&t="+seconds+"s";
      }else if(["dailymotion.com","www.dailymotion.com"].includes(site.hostname)&&/^\/video\/[a-z0-9]+$/i.test(site.pathname)){
        jump.href=site.origin+site.pathname+"?start="+seconds;
      }else return;
      jump.textContent=l(saidGermanCopy["scene-search.open_match"],"Open match");
    }catch{}
  }
  link.oninput=update;
  function clear(){
    cleanup();mark=null;active=null;rows=[];update();result.hidden=true;status.textContent="";
  }
  movie.onchange=()=>{finish();remote.dataset.download="idle";downloaded=null;note.textContent="";link.value="";clear();};if(sample)sample.onchange=clear;cues.onchange=clear;
  const find=button(l(saidGermanCopy["scene-search.find_scene"],"Find scene"),async()=>{
    clear();
    if(worker){status.textContent=l(saidGermanCopy["scene-search.wait_for_the_download_or_cancel_it_"],"Wait for the download or cancel it.");return;}
    const videos=downloaded?[downloaded]:[...movie.files],voices=take?[take]:[...sample.files];
    if(!videos.length||!voices.length||videos.length>4||voices.length>128||
       videos.some(v=>v.size>96*1024**2)||voices.some(v=>v.size>8*1024**2)){
      status.textContent=l(saidGermanCopy["scene-search.choose_1_4_videos_96_mib_each_and_1_128_takes_8_mib_"],"Choose 1–4 videos (96 MiB each) and 1–128 takes (8 MiB each).");return;
    }
    const controls=[find,movie,cues,sample,fetchVideo,lookup].filter(Boolean);
    controls.forEach(c=>c.disabled=true);
    let error=l(saidGermanCopy["scene-search.check_scene_list_and_filenames_"],"Check scene list and filenames.");
    try{
      const meta=await metadata(cues.files[0],voices),tracks=[],start=performance.now();
      status.textContent=l(saidGermanCopy["scene-search.indexing_videos_"],"Indexing videos…");
      for(const file of videos){
        error=file.name+l(saidGermanCopy["scene-search._could_not_be_read_up_to_10_minutes_"]," could not be read. Up to 10 minutes.");
        tracks.push(await analyse(file,600));
      }
      const ready=performance.now();
      for(const file of voices){
        if(!panel.isConnected)return;
        error=(file.name||"Take")+l(saidGermanCopy["scene-search._check_length_0_12_to_15_s_"]," check length (0.12 to 15 s).");
        const voice=await analyse(file,15);
        const hits=tracks.flatMap(video=>peaks(voice,video)).sort((a,b)=>b.score-a.score);
        const direct=voice.duration>=.6&&hits.length>0&&hits[0].score>=.48&&hits[0].score-(hits[1]?.score||0)>=.1;
        rows.push({cue:meta.get(file.name)||{},voice,hits,direct,hit:direct?hits[0]:null});
        status.textContent=rows.length+" / "+voices.length;
        await new Promise(resolve=>setTimeout(resolve,0));
      }
      resolveScenes(rows);
      const end=performance.now();
      status.textContent=rows.filter(v=>v.hit).length+" / "+rows.length+l(saidGermanCopy["scene-search._matches_video_"]," matches · video ")+
        Math.round(ready-start)+l(saidGermanCopy["scene-search._ms_search_"]," ms · search ")+Math.round(end-ready)+" ms";
      list.replaceChildren(...rows.map((r,i)=>{
        const opt=el("option",{value:String(i)},(r.voice.file.name||"Take")+" · "+
          (r.hit?r.hit.time.toFixed(3)+" s":r.context?l(saidGermanCopy["scene-search.context"],"Context"):l(saidGermanCopy["scene-search.unknown"],"Unknown")));
        opt.dataset.kind=r.direct?"direct":r.hit?"neighbours":r.context?"context":"unknown";
        if(r.hit)opt.dataset.time=r.hit.time;
        if(r.partner)opt.dataset.partner=r.partner;
        return opt;
      }));
      result.hidden=false;show();
    }catch{status.textContent=error;}
    finally{controls.forEach(c=>c.disabled=false);}
  });
  const remote=el("details",{},el("summary",{},l(saidGermanCopy["scene-search.find_or_download_video"],"Find or download video")));
  const query=el("input",{type:"search",value:title||"",maxLength:96,placeholder:l(saidGermanCopy["scene-search.public_game_title"],"Public game title")});
  const direct=el("input",{type:"url",placeholder:"https://…"});
  const allowed=el("input",{type:"checkbox",disabled:true});
  const note=el("small",{role:"status"}),links=el("div",{className:"stack"});
  let worker,downloaded,revision=0;
  remote.dataset.download="idle";
  const receipt=el("small",{"aria-live":"polite"});
  function permissionState(value){
    remote.dataset.permission=value;
    receipt.textContent={
      granted:l(saidGermanCopy["scene-search.saved_for_this_project_uncheck_to_revoke_"],"Saved for this project. Uncheck to revoke."),
      required:l(saidGermanCopy["scene-search.confirm_once_per_project_before_the_first_download_"],"Confirm once per project before the first download."),
      checking:l(saidGermanCopy["scene-search.checking_project_permission_"],"Checking project permission…"),
      unavailable:l(saidGermanCopy["scene-search.project_permission_unavailable_"],"Project permission unavailable.")
    }[value];
  }
  permissionState("checking");
  const cancel=button(l(saidGermanCopy["scene-search.cancel"],"Cancel"),()=>{finish();note.textContent=l(saidGermanCopy["scene-search.cancelled"],"Cancelled");});
  cancel.hidden=true;
  function finish(){
    if(remote.dataset.download==="loading")remote.dataset.download="cancelled";
    worker?.terminate();worker=null;cancel.hidden=true;
    direct.disabled=false;fetchVideo.disabled=lookup.disabled=false;
  }
  async function rights(action){
    const current=++revision;
    allowed.disabled=true;
    permissionState("checking");
    try{
      const data=await permissions({action,enabled:allowed.checked});
      if(current!==revision)return false;
      allowed.checked=data.enabled===true;
      permissionState(allowed.checked?"granted":"required");
      allowed.disabled=false;
      return allowed.checked;
    }catch{
      if(current===revision){allowed.checked=false;permissionState("unavailable");}
      return false;
    }
  }
  remote.ontoggle=()=>{if(remote.open)rights("status");};
  allowed.onchange=()=>{finish();note.textContent="";rights("set");};
  function accept(blob,height,origin=""){
    clear();movie.value="";link.value=origin;
    remote.dataset.download="ready";
    downloaded=new File([blob],blob.type==="video/mp4"?"Preview.mp4":"Preview.webm",{type:blob.type});
    note.textContent=l(saidGermanCopy["scene-search.preview_ready_"],"Preview ready · ")+(height?height+"p · ":"")+(downloaded.size/1048576).toFixed(1)+" MiB";
    if(take||sample.files.length)find.click();
  }
  function platform(url){
    return /^(?:(?:www\.|m\.)?youtube\.com|youtu\.be|(?:www\.)?dailymotion\.com|dai\.ly)$/.test(url.hostname);
  }
  function begin(){
    finish();
    const controller=new AbortController();
    worker={terminate:()=>controller.abort()};
    direct.disabled=true;fetchVideo.disabled=lookup.disabled=true;cancel.hidden=false;
    const watch=new MutationObserver(()=>{if(!panel.isConnected)finish();});
    watch.observe(document.body,{childList:true,subtree:true});
    controller.signal.addEventListener("abort",()=>watch.disconnect());
    return controller.signal;
  }
  function background(message,signal){
    return new Promise((resolve,reject)=>{
      const job=new Worker("/scene-fetch.js");
      signal.addEventListener("abort",()=>{job.terminate();reject(Error());},{once:true});
      job.onerror=()=>reject(Error());
      job.onmessage=({data})=>{
        if(data.error)return reject(Error());
        if(data.size){
          note.textContent=(data.size/1048576).toFixed(1)+(data.total?" / "+(data.total/1048576).toFixed(1):"")+" MiB";
        }else resolve(data);
      };
      job.postMessage(message);
    });
  }
  const year=el("input",{type:"text",inputMode:"numeric",maxLength:4,placeholder:l(saidGermanCopy["scene-search.year"],"Year")});
  const system=el("input",{type:"text",maxLength:32,placeholder:l(saidGermanCopy["scene-search.platform"],"Platform")});
  const mission=el("input",{type:"text",maxLength:48,placeholder:l(saidGermanCopy["scene-search.mission_or_scene"],"Mission or scene")});
  function rank(hit,terms){
    const text=hit.title.toLowerCase().normalize("NFD").replace(/\p{M}/gu,"");
    const tokens=new Set(text.split(/[^\p{L}\p{N}]+/u));
    const phrase=l(saidGermanCopy["scene-search.no_commentary"],"no commentary");
    let score=/no commentary|without commentary/.test(text)||text.includes(phrase)?4:0;
    for(const term of terms)if(term&&text.includes(term))score+=5;
    const words=terms[0].normalize("NFD").replace(/\p{M}/gu,"").split(/[^\p{L}\p{N}]+/u);
    for(const word of new Set(words))if(word.length>=3&&tokens.has(word))score+=6;
    if(terms[0]&&text.includes(terms[0]))score+=20;
    if(/gameplay|walkthrough|cutscene|mission|scene/.test(text))score+=3;
    if(terms[1]&&!text.includes(terms[1])&&/xbox|ps[345]|playstation|nintendo/.test(text))score-=8;
    if(/trailer|reaction|fan made|concept|parody|with commentary|livestream|news|reveal/.test(text))score-=25;
    if(hit.duration>600)score-=100;
    return score;
  }
  const lookup=button(l(saidGermanCopy["scene-search.find_videos"],"Find videos"),async()=>{
    if(!query.value.trim()){query.focus();return;}
    const terms=[mission.value,system.value,year.value].map(v=>v.trim().toLowerCase());
    if(/^[a-z0-9]+(?:_[a-z0-9]+){2,}$/i.test(mission.value.trim())){
      note.textContent=l(saidGermanCopy["scene-search.that_looks_like_an_internal_id_describe_the_scene_or"],"That looks like an internal ID. Describe the scene or leave it blank.");return;
    }
    const words=[query.value.trim(),year.value,system.value,mission.value,"walkthrough no commentary"].filter(Boolean).join(" ");
    links.replaceChildren();note.textContent=l(saidGermanCopy["scene-search.searching_"],"Searching…");
    const signal=begin();
    const [yt,dm]=await Promise.allSettled([provider({action:"search",query:words},signal),background({query:words},signal)]);
    if(signal.aborted)return;
    finish();
    const hits=[...(yt.value?.hits||[]),...(dm.value?.hits||[]).map(v=>({...v,url:"https://www.dailymotion.com/video/"+v.id}))];
    hits.sort((a,b)=>rank(b,terms)-rank(a,terms));
    const pick=el("select",{"aria-label":l(saidGermanCopy["scene-search.suggested_videos"],"Suggested videos")});
    const open=el("a",{target:"_blank",rel:"noreferrer noopener"},l(saidGermanCopy["scene-search.review_at_source"],"Review at source"));
    pick.append(el("option",{value:""},l(saidGermanCopy["scene-search.choose_video"],"Choose video")));
    for(const v of hits)pick.append(el("option",{value:v.url},(v.id?"Dailymotion":"YouTube")+" · "+v.title+
      (v.duration>600?l(saidGermanCopy["scene-search._over_10_min"]," · over 10 min"):"")));
    pick.onchange=()=>{remote.dataset.download="idle";direct.value=pick.value;open.hidden=!pick.value;open.href=pick.value;};
    open.hidden=true;
    if(hits.length)links.append(pick,open);
    const long=new Set(hits.filter(v=>v.duration>600).map(v=>v.url));
    pick.addEventListener("change",()=>{
      if(long.has(pick.value)){
        direct.value="";
        note.textContent=l(saidGermanCopy["scene-search.too_long_to_download_review_at_source_or_choose_a_sh"],"Too long to download. Review at source or choose a shorter recording.");
      }else note.textContent="";
    });
    if(terms[0]&&hits.length&&!hits.some(v=>v.title.toLowerCase().includes(terms[0])))
      links.append(el("small",{},l(saidGermanCopy["scene-search.no_title_names_the_requested_scene_review_suggestion"],"No title names the requested scene. Review suggestions manually.")));
    note.textContent=hits.length+l(saidGermanCopy["scene-search._suggestions_check_recording_and_permission_"]," suggestions. Check recording and permission.")+
      (yt.status==="rejected"?" YouTube: "+(yt.reason?.message==="scene_downloader_missing"?l(saidGermanCopy["scene-search.yt_dlp_missing_"],"yt-dlp missing."):l(saidGermanCopy["scene-search.unavailable_"],"unavailable.")):"")+
      (dm.status==="rejected"?l(saidGermanCopy["scene-search._dailymotion_unavailable_"]," Dailymotion unavailable."):"");
  });
  direct.oninput=()=>{if(!worker)remote.dataset.download="idle";};
  const fetchVideo=button(l(saidGermanCopy["scene-search.load_preview"],"Load preview"),async()=>{
    if(allowed.disabled||worker)return;
    if(!await rights("status")){
      note.textContent=l(saidGermanCopy["scene-search.confirm_permissions_first_"],"Confirm permissions first.");return;
    }
    const value=direct.value.trim();
    if(!/^https:\/\//i.test(value)||!direct.checkValidity()){note.textContent=l(saidGermanCopy["scene-search.enter_an_https_link_"],"Enter an HTTPS link.");return;}
    if(worker||!panel.isConnected)return;
    const signal=begin();
    remote.dataset.download="loading";
    try{
      note.textContent=l(saidGermanCopy["scene-search.downloading_in_background_"],"Downloading in background…");
      const hosted=platform(new URL(value));
      const data=hosted?{blob:await provider({action:"download",url:value},signal)}:await background({url:value},signal);
      if(signal.aborted)return;
      finish();accept(data.blob,data.height,hosted?value:"");
    }catch(error){
      if(signal.aborted)return;
      finish();
      remote.dataset.download="failed";
      note.textContent=error.message==="scene_downloader_missing"?l(saidGermanCopy["scene-search.install_yt_dlp_and_restart_said_"],"Install yt-dlp and restart SAID."):
        l(saidGermanCopy["scene-search.preview_unavailable_check_permissions_duration_and_f"],"Preview unavailable. Check permissions, duration and format or choose a local file.");
    }
  });
  remote.append(el("div",{className:"stack"},query,year,system,mission,
    el("small",{},l(saidGermanCopy["scene-search.use_characters_or_an_event_if_the_public_mission_tit"],"Use characters or an event if the public mission title is unknown. Only these search fields go to YouTube and Dailymotion.")),
    lookup,links,el("hr",{}),el("label",{},l(saidGermanCopy["scene-search.video_link_or_direct_file"],"Video link or direct file"),direct),
    el("small",{},l(saidGermanCopy["scene-search.youtube_and_dailymotion_via_yt_dlp_up_to_480p_direct"],"YouTube and Dailymotion via yt-dlp up to 480p. Direct files at original size. Up to 10 minutes and 96 MiB.")),
    el("label",{},allowed,l(saidGermanCopy["scene-search.i_have_all_rights_needed_for_downloads_images_voices"],"I have all rights needed for downloads, images, voices, music and editing for this project. Remember locally.")),
    receipt,fetchVideo,cancel,note));
  const panel=el("details",{className:"scene-match"},el("summary",{},l(saidGermanCopy["scene-search.match_scene"],"Match scene")),
    el("small",{},l(saidGermanCopy["scene-search.authorized_videos_up_to_10_minutes_only_link_the_sam"],"Authorized videos up to 10 minutes. Only link the same video with identical timing.")),
    sample&&el("label",{},l(saidGermanCopy["scene-search.original_takes"],"Original takes"),sample),
    el("label",{},l(saidGermanCopy["scene-search.local_videos"],"Local videos"),movie),
    sample&&el("details",{},el("summary",{},l(saidGermanCopy["scene-search.scene_order_for_short_takes"],"Scene order for short takes")),cues,
      el("code",{style:"overflow-wrap:anywhere"},'[{"file":"01.wav","scene":"A","branch":"1","index":1,"offset":2.5,"speaker":"A"}]'),
      el("small",{},l(saidGermanCopy["scene-search.offset_in_seconds_from_scene_start_use_consecutive_d"],"Offset in seconds from scene start. Use consecutive dialogue within one branch."))),
    find,status,result,remote);
  panel.ontoggle=()=>{if(!panel.open)stop();};
  return panel;
}

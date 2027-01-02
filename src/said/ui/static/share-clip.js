import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button,downloadBlob,el,field} from "./dom.js";

export function shareClip(request,l,source=null,hit=null,t=null){
  const file=el("input",{type:"file",accept:"video/mp4,video/webm,audio/*,.mkv,.mov"});
  const choice=(v,text)=>el("option",{value:v},text);
  const mode=el("select",{},
    choice("video",l(saidGermanCopy["share-clip.video_with_original_audio"],"Video with original audio")),
    choice("audio",l(saidGermanCopy["share-clip.audio_only"],"Audio only")),
    choice("silent",l(saidGermanCopy["share-clip.muted_video"],"Muted video")),
    choice("dub",l(saidGermanCopy["share-clip.video_with_separate_voice"],"Video with separate voice")),
    t&&choice("full_mix",t("mixCopyMode")),
    hit&&choice("take",l(saidGermanCopy["share-clip.original_take_only"],"Original take only")),
    hit&&choice("voice",l(saidGermanCopy["share-clip.german_voice_only"],"German voice only")));
  const size=el("select",{},[8,10,20,25,50].map(n=>choice(String(n),"< "+n+" MB")));
  size.value="20";
  const track=el("input",{type:"number",min:1,step:1,value:1});
  const replacement=el("input",{type:"file",accept:"audio/*"});
  const range=el("select",{},hit&&choice("take",l(saidGermanCopy["share-clip.this_take"],"This take")),
    choice("full",l(saidGermanCopy["share-clip.entire_file"],"Entire file")),choice("range",l(saidGermanCopy["share-clip.time_range"],"Time range")));
  const seconds=value=>el("input",{type:"number",min:0,step:"any",value});
  const a=seconds(hit?.start??0),b=seconds(hit?.end??"");
  const times=el("div",{className:"stack"},field(l(saidGermanCopy["share-clip.start_in_seconds"],"Start in seconds"),a),
    field(l(saidGermanCopy["share-clip.end_in_seconds_blank_for_file_end"],"End in seconds, blank for file end"),b));
  const audio=field(l(saidGermanCopy["share-clip.audio_track_from_1"],"Audio track from 1"),track);
  const voice=field(l(saidGermanCopy["share-clip.voice_starts_at_clip_start_and_replaces_all_audio"],"Voice starts at clip start and replaces all audio"),replacement);
  const master=el("input",{type:"file",accept:".wav,audio/wav"});
  const mix=t&&field(t("mixCopyFile"),master),info=t&&el("small",{},t("mixCopyHelp"));
  const status=el("small",{role:"status"}),save=button(l(saidGermanCopy["share-clip.save_file"],"Save file"),()=>downloadBlob(filename,output));
  let output,filename,version=0;
  function update(){
    version++;save.hidden=true;output=null;status.textContent="";
    const full=mode.value==="full_mix";
    if(t){mix.hidden=info.hidden=!full;size.parentElement.hidden=note.hidden=full;}
    range.parentElement.hidden=["take","voice","full_mix"].includes(mode.value);
    times.hidden=range.parentElement.hidden||range.value!=="range";
    audio.hidden=!["video","audio"].includes(mode.value);
    voice.hidden=mode.value!=="dub"||!!hit?.dub.files.length;
  }
  file.onchange=()=>{
    if(mode.value!=="full_mix")mode.value=file.files[0]?.type.startsWith("audio/")?"audio":"video";
    update();
  };
  const make=button(l(saidGermanCopy["share-clip.create_clip"],"Create clip"),async()=>{
    update();
    const id=version,selection=mode.value,only=["take","voice"].includes(selection);
    const original=selection==="take"?hit.voice:selection==="voice"?hit.dub.files[0]:source||file.files[0];
    const full=selection==="full_mix";
    const other=full?master.files[0]:selection==="dub"?(hit?.dub.files[0]||replacement.files[0]):null;
    const start=only||full?0:range.value==="take"?hit.start:range.value==="range"?Number(a.value):0;
    const end=only||full?null:range.value==="take"?hit.end:range.value==="range"&&b.value?Number(b.value):null;
    if(!original||(selection==="dub"||full)&&!other){
      status.textContent=l(saidGermanCopy["share-clip.choose_the_corresponding_recording_first_"],"Choose the corresponding recording first.");return;
    }
    const blob=new Blob(other?[original,other]:[original]);
    if(blob.size>1024**3||!blob.size||start<0||end!==null&&end<=start||!times.hidden&&(!a.validity.valid||!b.validity.valid)){
      status.textContent=l(saidGermanCopy["share-clip.check_range_maximum_1_gib_input_"],"Check range. Maximum 1 GiB input.");return;
    }
    const options={bytes:original.size,mode:only?"audio":selection,mb:Number(size.value),start,end,track:audio.hidden?0:Number(track.value)-1};
    make.disabled=true;status.textContent=full?t("mixCopyBusy"):l(saidGermanCopy["share-clip.compressing_and_verifying_size_"],"Compressing and verifying size…");
    try{
      const data=await request("/api/share-clip",{blob,options});
      if(version!==id||!panel.isConnected)return;
      if(!data.size||(full?data.size>=1024**3||data.type!=="video/mp4":data.size>=options.mb*1000000)||!["video/mp4","audio/mp4"].includes(data.type))throw Error();
      output=data;filename="SAID-"+selection+"-"+Math.round(start*1000)+(data.type==="video/mp4"?".mp4":".m4a");
      status.textContent=filename+" · "+(data.size/1e6).toFixed(3)+" MB";save.hidden=false;
    }catch(error){
      if(version!==id)return;
      status.textContent=full&&["share_layout","share_sync","share_picture","share_voice"].includes(error.message)?t(error.message==="share_picture"?"mixCopyPicture":"mixCopyInvalid"):({
        share_range:l(saidGermanCopy["share-clip.choose_0_1_seconds_to_60_minutes_"],"Choose 0.1 seconds to 60 minutes."),
        share_budget:l(saidGermanCopy["share-clip.shorten_the_clip_or_raise_the_limit_"],"Shorten the clip or raise the limit."),
        share_voice:l(saidGermanCopy["share-clip.voice_too_long_extend_the_range_"],"Voice too long. Extend the range."),
        share_audio:l(saidGermanCopy["share-clip.no_such_track_select_another_track_or_muted_video_"],"No such track. Select another track or muted video."),
        share_video:l(saidGermanCopy["share-clip.no_picture_choose_audio_only_"],"No picture. Choose audio only."),
        share_busy:l(saidGermanCopy["share-clip.export_in_progress_try_again_later_"],"Export in progress. Try again later.")
      })[error.message]||l(saidGermanCopy["share-clip.check_file_and_ffmpeg_and_ffprobe_installation_"],"Check file and FFmpeg and FFprobe installation.");
    }finally{make.disabled=false;}
  });
  const note=el("small",{},l(saidGermanCopy["share-clip.mp4_or_m4a_up_to_60_minutes_nothing_is_posted_"],"MP4 or M4A · up to 60 minutes. Nothing is posted."));
  const panel=el("details",{className:"share-clip"},el("summary",{},l(saidGermanCopy["share-clip.export_a_clip_to_share"],"Export a clip to share")),
    el("div",{className:"stack"},source?el("small",{},source.name):field(l(saidGermanCopy["share-clip.video_or_audio_file"],"Video or audio file"),file),
    field(l(saidGermanCopy["share-clip.output"],"Output"),mode),field(l(saidGermanCopy["share-clip.clip"],"Clip"),range),times,audio,voice,
    field(l(saidGermanCopy["share-clip.size_limit"],"Size limit"),size),note,mix,info,make,status,save));
  panel.oninput=update;panel.onchange=update;
  if(hit)hit.dub.oninput=update;
  update();return panel;
}

export function deviceLink(request,l){
  const host=el("select",{}),status=el("div",{role:"status",className:"stack"});
  const start=button(l(saidGermanCopy["share-clip.pair_one_device"],"Pair one device"),()=>action("start"));
  const stop=button(l(saidGermanCopy["share-clip.stop_access"],"Stop access"),()=>action("stop"));
  const panel=el("details",{className:"device-link"},el("summary",{},l(saidGermanCopy["share-clip.remote_access_on_home_network"],"Remote access on home network")),
    el("div",{className:"stack"},el("small",{},l(saidGermanCopy["share-clip.trusted_networks_only_this_grants_full_webui_access_"],"Trusted networks only. This grants full WebUI access for up to two hours.")),
    host,start,stop,status));
  let timer;
  async function action(action){
    clearTimeout(timer);
    start.disabled=stop.disabled=true;
    try{
      const r=await request("/api/device-link",{action,host:host.value});
      if(!panel.isConnected)return;
      const selected=host.value;
      host.replaceChildren(...r.hosts.map(ip=>el("option",{value:ip},ip)));
      if(r.hosts.includes(selected))host.value=selected;
      stop.hidden=!r.url;host.hidden=start.hidden=!!r.url;
      status.replaceChildren();
      if(r.url){
        status.append(el("strong",{},r.url),el("small",{},l(saidGermanCopy["share-clip.compare_the_certificate_on_the_second_device_before_"],"Compare the certificate on the second device before entering the code (SHA-256)")),
          el("code",{style:"overflow-wrap:anywhere"},r.fingerprint),
          el("strong",{},r.code?"Code · "+r.code:l(saidGermanCopy["share-clip.paired"],"Paired")),el("small",{},l(saidGermanCopy["share-clip.remaining_approx_"],"Remaining approx. ")+Math.ceil(r.remaining/60)+" min"));
      }else if(!host.value)status.textContent=l(saidGermanCopy["share-clip.no_private_network_address_found_"],"No private network address found.");
      start.disabled=!host.value;stop.disabled=false;
      if(r.url&&panel.open)timer=setTimeout(()=>action("status"),r.code?5000:Math.min(60000,(r.remaining+1)*1000));
    }catch{status.textContent=l(saidGermanCopy["share-clip.unavailable_check_networking_and_cryptography_"],"Unavailable. Check networking and cryptography.");stop.disabled=false;}
  }
  stop.hidden=true;start.disabled=true;
  panel.ontoggle=()=>{if(panel.open)action("status");else {clearTimeout(timer);status.replaceChildren();}};
  return panel;
}

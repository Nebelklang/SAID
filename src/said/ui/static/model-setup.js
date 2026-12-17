import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {signal} from "./feedback.js";
import {button, el, field, formatBytes, icon, languageName, downloadBlob} from "./dom.js";

import {taskName,textureTools} from "./texture-models.js";

const endpoint = "/api/model-setup";
const modelIds = ["drama3", "asr"];
export const speechIds = models => models?.parakeet ? ["drama3","parakeet","asr"] : modelIds;
export function speechName(t,id,models) {
  if (id==="parakeet") return "Parakeet v3";
  if (id==="asr" && models?.parakeet) return "Faster Whisper";
  return t("modelSetup."+id);
}
export function speechStatus(t,id,row) {
  if (id==="parakeet" && row.state==="asr_ready") return document.documentElement.lang==="de" ?
    saidGermanCopy["model-setup.local_parakeet_v3_model_files_found"] : "Local Parakeet v3 model files found";
  return t("modelSetup.state."+row.state);
}

// Describe the configured paths, without implying a verified runtime.
export function speechRoute(models,locale="") {
  const de=document.documentElement.lang==="de";
  const first=models?.parakeet;
  if(!first) return "";
  const whisper=models.asr?.state==="asr_ready";
  if(first.state!=="asr_ready") return whisper ?
    (de?saidGermanCopy["model-setup.faster_whisper_handles_dialogue_import_without_parak"]:"Faster Whisper handles dialogue import without Parakeet.") :
    (de?saidGermanCopy["model-setup.set_up_a_local_asr_model_before_importing_dialogue_a"]:"Set up a local ASR model before importing dialogue audio.");
  const code=locale.trim().toLowerCase().split(/[-_]/)[0];
  const known=code && Array.isArray(first.languages) && first.languages.length;
  if(known && !first.languages.includes(code)) return whisper ?
    (de?saidGermanCopy["model-setup.faster_whisper_is_selected_for_this_source_language_"]:"Faster Whisper is selected for this source language.") :
    (de?saidGermanCopy["model-setup.parakeet_does_not_support_this_source_language_set_u"]:
      "Parakeet does not support this source language. Set up Faster Whisper.");
  if(known) return whisper ?
    (de?saidGermanCopy["model-setup.parakeet_v3_first_faster_whisper_checks_unclear_pass"]:
      "Parakeet v3 first. Faster Whisper checks unclear passages. Compare differences with the original.") :
    (de?saidGermanCopy["model-setup.parakeet_v3_only_check_unclear_passages_against_the_"]:"Parakeet v3 only. Check unclear passages against the original.");
  return whisper ?
    (de?saidGermanCopy["model-setup.parakeet_v3_first_for_supported_source_languages_oth"]:
      "Parakeet v3 first for supported source languages. Otherwise Faster Whisper takes over.") :
    (de?saidGermanCopy["model-setup.parakeet_v3_only_other_source_languages_require_fast"]:
      "Parakeet v3 only. Other source languages require Faster Whisper.");
}

// Benchmarking is independent of model installation and never submits the path form.
function benchmarkPanel({request,l,demo,identify}) {
  const endpoint="/api/models/benchmark";
  let data,waiting=false,locked=true,timer,selected="",menu="",checking=false,refreshAfterCheck=false;
  const picker=el("select",{"aria-label":l(saidGermanCopy["model-setup.benchmark_model"],"Benchmark model"),
    onchange:()=>{selected=picker.value;read();}});
  const message=el("p",{role:"status"});
  const info=el("div",{className:"bench-facts"});
  const progress=el("progress",{"aria-label":l(saidGermanCopy["model-setup.benchmark_running"],"Benchmark running"),hidden:true});
  const follow=button("",()=>{
    if(waiting||!data?.running_model)return;
    selected=data.running_model;
    picker.value=selected;
    read();
  },{hidden:true,className:"benchmark-follow"});
  const refresh=button([icon("rerender"),l(saidGermanCopy["model-setup.check_status"],"Check status")],()=>read());
  const start=button([icon("play"),l(saidGermanCopy["model-setup.start_benchmark"],"Start benchmark")],()=>read("start"),{className:"primary"});
  const balance=button(l(saidGermanCopy["model-setup.compare_cpu_and_gpu"],"Compare CPU and GPU"),()=>read("balance"),{hidden:true});
  const prepare=el("p",{className:"agent-warning"},l(
    saidGermanCopy["model-setup.close_other_programs_before_starting_background_acti"],
    "Close other programs before starting. Background activity can skew results. A confirmed improvement applies to all projects on this device with the same model and runtime."));
  const localFile=el("input",{type:"text",autocomplete:"off",spellcheck:false,placeholder:"… .gguf"});
  const localNote=el("small",{role:"status"});
  const setFile=button(l(saidGermanCopy["model-setup.check_gguf_for_benchmark"],"Check GGUF for benchmark"),()=>{
    if(!localFile.value.trim().toLowerCase().endsWith(".gguf")){
      localNote.textContent=l(saidGermanCopy["model-setup.enter_the_full_path_to_a_gguf_file_"],"Enter the full path to a GGUF file.");
      localFile.focus();
      return;
    }
    identify(localFile.value.trim(),localNote);
  });
  const fileBox=el("div",{className:"stack",hidden:true},
    el("label",{},l(saidGermanCopy["model-setup.other_local_drama_3_variant"],"Other local Drama 3 variant"),localFile),
    el("small",{},l(saidGermanCopy["model-setup.only_use_trusted_models_the_checksum_identifies_the_"],
      "Only use trusted models. The selected file will be used for the next preview.")),setFile,localNote);
  const toggle=button([],()=>read(data.enabled?"disable":"enable"));
  const lockNote=el("small",{},l(saidGermanCopy["model-setup.view_only_changes_are_currently_locked_"],
    "View only. Changes are currently locked."));
  const note=el("small",{});
  const panel=el("details",{className:"model-benchmark",ontoggle:()=>{
    clearTimeout(timer);
    if(panel.open && !waiting) read();
  }},el("summary",{},icon("inventory"),l(saidGermanCopy["model-setup.benchmark_and_auto_tuning"],"Benchmark and auto-tuning")),
    el("div",{className:"stack"},picker,fileBox,message,follow,progress,info,note,prepare,
      el("div",{className:"row"},start,balance,toggle,refresh),lockNote));
  function controls(){
    const running=data?.state==="running";
    const available=data?.available && data.state!=="unavailable" &&
      data.models.some(item=>item.id===selected && item.available);
    fileBox.hidden=selected!=="drama3" || !data?.variant_check;
    setFile.disabled=localFile.disabled=locked || waiting || running;
    picker.hidden=!picker.options.length;
    picker.disabled=waiting;
    const active=data?.models?.find(item=>item.id===data.running_model);
    follow.hidden=!active||active.id===selected;
    follow.disabled=waiting;
    if(active)follow.textContent=l(saidGermanCopy["model-setup.view_running_benchmark"],"View running benchmark")+" · "+active.label;
    progress.hidden=!running;
    refresh.disabled=waiting;
    refresh.hidden=!!demo;
    start.hidden=!available || running;
    balance.hidden=start.hidden || !data?.balance_available;
    prepare.hidden=start.hidden || locked;
    toggle.hidden=!data?.enabled && !(available && data?.profile && data.profile.improved!==false);
    start.disabled=balance.disabled=toggle.disabled=waiting || running || locked;
    toggle.replaceChildren(icon("levelmatch"),data?.enabled?
      l(saidGermanCopy["model-setup.disable_auto_tuning"],"Disable auto-tuning"):l(saidGermanCopy["model-setup.enable_auto_tuning"],"Enable auto-tuning"));
    note.hidden=!available || locked;
    lockNote.hidden=!locked || !!demo || !available;
  }
  function explain(reason){
    if(!reason || document.documentElement.lang==="de")return reason;
    const reserve=new RegExp(saidGermanCopy["model-setup.explain_pattern"], "").exec(reason);
    if(reserve)return "This local benchmark adapter requires "+reserve[1]+" MiB VRAM.";
    const messages=new Map([
      [saidGermanCopy["model-setup.local_benchmark_adapter_missing_"],"Local benchmark adapter missing."],
      [saidGermanCopy["model-setup.cpu_load_stayed_high_close_demanding_programs_and_re"],"CPU load stayed high. Close demanding programs and restart the benchmark."],
      [saidGermanCopy["model-setup.another_benchmark_is_running_try_again_when_it_finis"],"Another benchmark is running. Try again when it finishes."],
      [saidGermanCopy["model-setup.not_enough_space_for_the_benchmark_check_the_free_sp"],"Not enough space for the benchmark. Check the free space on the drive."],
      [saidGermanCopy["model-setup.the_local_adapter_cannot_compare_other_variants_"],"The local adapter cannot compare other variants."],
      [saidGermanCopy["model-setup.benchmark_components_changed_check_the_installation_"],"Benchmark components changed. Check the installation."],
      [saidGermanCopy["model-setup.no_verified_improvement_the_previous_profile_was_ret"],"No verified improvement. The previous profile was retained."],
      [saidGermanCopy["model-setup.no_benchmark_is_configured_for_this_model_"],"No benchmark is configured for this model."],
      [saidGermanCopy["model-setup.no_comparable_settings_for_this_hardware_"],"No comparable settings for this hardware."],
      [saidGermanCopy["model-setup.check_the_local_model_and_runtime_"],"Check the local model and runtime."],
      [saidGermanCopy["model-setup.another_model_benchmark_is_running_"],"Another model benchmark is running."],
      [saidGermanCopy["model-setup.no_valid_comparison_the_current_setting_is_unchanged"],"No valid comparison. The current setting is unchanged."],
      [saidGermanCopy["model-setup.no_improvement_confirmed_in_both_test_orders_"],"No improvement confirmed in both test orders."]
    ]);
    return messages.get(reason) || reason;
  }
  function show(result){
    if(!result || !Array.isArray(result.models) || !result.model || (selected && result.model!==selected) ||
       !["idle","running","failed","ready","unavailable"].includes(result.state) ||
       !result.models.some(item=>item.id===result.model)) throw Error("model");
    data=result;
    selected=result.model;
    const signature=JSON.stringify([checking,result.models]);
    if(signature!==menu){
      picker.replaceChildren(...result.models.map(item=>el("option",{value:item.id},
        item.label+" · "+(checking && item.id==="drama3" && !item.available?l(saidGermanCopy["model-setup.checking"],"Checking"):item.available?l(saidGermanCopy["model-setup.available"],"Available"):l(saidGermanCopy["model-setup.unavailable"],"Unavailable")))));
      menu=signature;
    }
    picker.value=selected;
    const current=result.models.find(item=>item.id===selected);
    const reason=explain(result.reason || current.reason) || (result.state==="failed" ? l(saidGermanCopy["model-setup.no_details_check_the_model_path_and_benchmark_adapte"],"No details. Check the model path and benchmark adapter."):"");
    const missing=l(saidGermanCopy["model-setup.local_benchmark_adapter_missing_or_unavailable_"],"Local benchmark adapter missing or unavailable.");
    const state=result.running_model && result.running_model!==selected ?
      l(saidGermanCopy["model-setup.a_benchmark_is_running_in_the_background_wait_for_it"],"A benchmark is running in the background. Wait for it to finish before starting another."):
      (!current.available || !result.available || result.state==="unavailable")?missing:
      result.state==="running"?l(saidGermanCopy["model-setup.benchmark_running_closing_this_panel_will_not_stop_i"],"Benchmark running. Closing this panel will not stop it."):
      result.state==="failed"?l(saidGermanCopy["model-setup.benchmark_failed_"],"Benchmark failed."):
      result.state==="ready"?l(saidGermanCopy["model-setup.benchmark_complete_"],"Benchmark complete."):
      l(saidGermanCopy["model-setup.ready_to_benchmark_"],"Ready to benchmark.");
    message.textContent=result.running_model && result.running_model!==selected ? state :
      state===missing && reason ? reason : state+(reason && reason!==state?" · "+reason:"");
    if(checking && selected==="drama3" && !current.available && !result.running_model)
      message.textContent=l(saidGermanCopy["model-setup.said_is_checking_the_model_file_this_panel_updates_a"],"SAID is checking the model file. This panel updates automatically.");
    note.textContent=
      l(saidGermanCopy["model-setup.compares_thread_counts_using_saved_settings_starting"],
        "Compares thread counts using saved settings. Starting uses CPU and may use GPU. No downloads or variant changes.");
    info.replaceChildren();
    if(result.state==="running" && Number.isInteger(result.elapsed)) {
      message.textContent+=" · "+Math.floor(result.elapsed/60)+":"+String(result.elapsed%60).padStart(2,"0");
    }
    if(result.balance_available) note.textContent+=" "+l(
      saidGermanCopy["model-setup.the_cpu_gpu_comparison_also_moves_one_expert_layer_t"],
      "The CPU/GPU comparison also moves one expert layer to the CPU. No new pass starts after ten minutes. The final pass and validation may take longer.");
    function fact(name,value){
      info.append(el("div",{},el("small",{},name),el("strong",{},value)));
    }
    const hw=result.hardware??{};
    const format=value=>value.toLocaleString(document.documentElement.lang,{maximumFractionDigits:3});
    const memory=mib=>format(mib/1024)+" GiB";
    if(hw.gpu_name) fact("GPU",hw.gpu_name+(hw.gpu_mib>0?" · "+memory(hw.gpu_mib):""));
    if(hw.ram_mib>0) fact("RAM",memory(hw.ram_mib));
    if(hw.physical_cores>0) fact(l(saidGermanCopy["model-setup.physical_cores"],"Physical cores"),hw.physical_cores);
    if(result.candidates?.length) fact(l(saidGermanCopy["model-setup.threads_to_compare"],"Threads to compare"),result.candidates.join(" · "));
    if(result.profile){
      fact(l(saidGermanCopy["model-setup.measured_profile"],"Measured profile"),result.profile.threads+" Threads");
      fact(l(saidGermanCopy["model-setup.seconds_per_task"],"Seconds per task"),format(result.profile.seconds_per_take)+" s");
      if(result.profile.cpu_layers!=null) fact(l(saidGermanCopy["model-setup.expert_layers_on_cpu"],"Expert layers on CPU"),result.profile.cpu_layers);
      if(result.profile.baseline_seconds_per_take>0) fact(l(saidGermanCopy["model-setup.time_saved"],"Time saved"),
        format(100*(1-result.profile.seconds_per_take/result.profile.baseline_seconds_per_take))+" %");
    }
    if(result.available || result.profile || result.enabled) fact(l(saidGermanCopy["model-setup.auto_tuning"],"Auto-tuning"),
      result.enabled?l(saidGermanCopy["model-setup.enabled"],"Enabled"):l(saidGermanCopy["model-setup.off"],"Off"));
  }
  async function read(action){
    if(waiting || !panel.open || !panel.isConnected) return;
    if(demo){
      message.textContent=l(saidGermanCopy["model-setup.demo_no_benchmark_on_this_device_"],"Demo · No benchmark on this device.");
      controls();
      return;
    }
    if(action && (locked || !data || data.state==="running" || (action==="start"?start.hidden:action==="balance"?balance.hidden:toggle.hidden))) return;
    clearTimeout(timer);
    waiting=true;
    if(!action && selected!==data?.model){data=null;info.replaceChildren();}
    // A delayed hardware response can move the next summary below the phone's
    // fixed Save row. Only follow a keyboard target that was actually visible.
    let anchor;
    const visible=node=>{
      const r=node.getBoundingClientRect();
      return node.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    };
    if(action || !data) message.textContent=l(saidGermanCopy["model-setup.checking_status_"],"Checking status …");
    controls();
    try{
      const result=action?await request(endpoint,{action,model:selected}):
        await request(endpoint+(selected?"?model="+encodeURIComponent(selected):""));
      if(!panel.isConnected) return;
      const focused=document.activeElement;
      if(focused.closest(".model-setup") && focused.matches(":focus-visible") && visible(focused))anchor=focused;
      show(result);
    }catch{
      data=null;
      info.replaceChildren();
      message.textContent=action?
        l(saidGermanCopy["model-setup.action_not_confirmed_check_the_current_status_before"],
          "Action not confirmed. Check the current status before trying again."):
        l(saidGermanCopy["model-setup.benchmark_status_unavailable_check_the_local_adapter"],
        "Benchmark status unavailable. Check the local adapter and refresh the status.");
    }finally{
      waiting=false;
      controls();
      if(anchor===document.activeElement && !visible(anchor))anchor.scrollIntoView({block:"center"});
      if(refreshAfterCheck && panel.isConnected && panel.open){refreshAfterCheck=false;timer=setTimeout(()=>read(),0);}
      else if(panel.isConnected && panel.open && (data?.state==="running"||data?.running_model)) timer=setTimeout(()=>read(),1500);
    }
  }
  controls();
  return {panel,modelCheck(active){
    if(active===checking)return;
    checking=active;
    if(!panel.open)return;
    if(waiting){refreshAfterCheck=!active;return;}
    if(active && data)show(data);
    else if(!active)read();
  },lock(value){locked=value;controls();},finished(job){
    if(job.variant==="local") localNote.textContent=fileCheckMessage(job,l);
    if(panel.open && !waiting && selected==="drama3") read();
  }};
}

const pathDrafts=new WeakMap();

function demoSetup(presets) {
  const suggested_folder="demo/SAID";
  const sample=(state,path,extra)=>({state,existing:path,resolved:path,...extra});
  return {...presets,suggested_folder,revision:0,hardware:{summary:"Demo"},models:{
    drama3:sample("installed","demo/voices/Drama-3.gguf",{preset:"Drama 3 Q4",install_dir:suggested_folder}),
    parakeet:sample("asr_ready","demo/asr/parakeet-v3"),
    asr:sample("asr_ready","demo/asr/faster-whisper-small",{install_dir:suggested_folder})
  },installation_supported:modelIds};
}

function fileCheckMessage(job,l) {
  const note=({
    installing:l(saidGermanCopy["model-setup.checking_local_files_"],"Checking local files …"),
    identified:l(saidGermanCopy["model-setup.benchmark_file_identified_compatibility_requires_a_s"],
      "File identified. Render a short preview to check compatibility."),
    checked:l(saidGermanCopy["model-setup.all_expected_files_match_sha_256_starting_and_select"],
      "All expected files match SHA-256. Starting and selecting the model are separate steps."),
    check_missing:l(saidGermanCopy["model-setup.file_missing_or_unreadable_check_the_folder_"],"File missing or unreadable. Check the folder."),
    check_size:l(saidGermanCopy["model-setup.file_size_differs_check_the_version_or_download_into"],
      "File size differs. Check the version or download into a new folder."),
    check_mismatch:l(saidGermanCopy["model-setup.checksum_differs_check_the_version_or_download_into_"],
      "Checksum differs. Check the version or download into a new folder."),
    check_stale:l(saidGermanCopy["model-setup.check_out_of_date_files_changed_or_became_inaccessib"],
      "Check out of date. Files changed or became inaccessible. Check them again."),
    check_failed:l(saidGermanCopy["model-setup.check_incomplete_check_files_and_access_"],"Check incomplete. Check files and access.")
  })[job.state];
  return [note,job.variant,job.file||job.path].filter(Boolean).join(" · ");
}

function reverbMessage(job,l,t) {
  if(!job || job.state==="idle") return "";
  if(job.checking || job.state.startsWith("check")) return fileCheckMessage(job,l);
  const variant=job.variant?.toUpperCase();
  let note;
  switch(job.state) {
    case "installed":
      note=l(saidGermanCopy["model-setup.model_files_verified_and_stored_a_separate_host_and_"],
        "Model files verified and stored. A separate host and decoder are required.");
      break;
    case "installing":
      note=job.done===job.total?l(saidGermanCopy["model-setup.verifying_files_"],"Verifying files …"):
        formatBytes(job.done)+" / "+formatBytes(job.total);
      break;
    case "paused":
      note=l(saidGermanCopy["model-setup.paused_select_the_same_version_and_folder_to_resume_"],
        "Paused. Select the same version and folder to resume.");
      break;
    case "resume":
      note=l(saidGermanCopy["model-setup.resume_unavailable_choose_a_new_folder_"],
        "Resume unavailable. Choose a new folder.");
      break;
    default:
      note=t("modelSetup.asr."+job.state);
  }
  return [variant,note,job.path||job.parent].filter(Boolean).join(" · ");
}

let playingPreview=null;
async function voiceReference(file,transcript,scene,anchor){
    const invalid=()=>new Error("invalid_reference");
    if(!file||!transcript||file.size>4000000)throw invalid();
    const ctx=new OfflineAudioContext(1,1,16000);
    const audio=await ctx.decodeAudioData(await file.arrayBuffer()).catch(()=>{throw invalid();});
    if(audio.duration<1||audio.duration>(scene?15:5))throw invalid();
    const samples=new Float32Array(audio.length);
    for(let i=0;i<audio.numberOfChannels;i++){
      const channel=audio.getChannelData(i);
      for(let j=0;j<samples.length;j++)samples[j]+=channel[j]/audio.numberOfChannels;
    }
    const pcm=new DataView(new ArrayBuffer(samples.length*2));
    samples.forEach((v,i)=>pcm.setInt16(i*2,Math.round(Math.max(-1,Math.min(1,v))*32767),true));
    let bytes="";
    for(const n of new Uint8Array(pcm.buffer))bytes+=String.fromCharCode(n);
    return {reference:{pcm:btoa(bytes),words:transcript,scene,...(anchor?{anchor}:{})}};
}

function mouthPreview(audio,l){
  const meter=el("progress",{max:1,value:0,className:"mouth-meter"});
  const panel=el("label",{className:"stack",hidden:true},l("Mundöffnung · Vorschau (Animation noch prüfen)","Mouth opening · preview (animation needs review)"),meter);
  let curve=null,cursor=0;
  function refresh(){
    if(!curve)return;
    const frame=Math.floor(audio.currentTime*curve.sample_rate);
    if(cursor>=curve.windows.length||frame<curve.windows[cursor].start)cursor=0;
    while(cursor+1<curve.windows.length&&frame>=curve.windows[cursor].end)cursor++;
    const window=curve.windows[cursor];
    meter.value=window&&frame<window.end?window.open:0;
  }
  let frame=0;
  function tick(){
    refresh();
    if(audio.isConnected&&!audio.paused&&curve)frame=requestAnimationFrame(tick);
  }
  audio.addEventListener("play",()=>{cancelAnimationFrame(frame);tick();});
  audio.addEventListener("pause",()=>cancelAnimationFrame(frame));
  audio.addEventListener("timeupdate",refresh);
  audio.addEventListener("ended",()=>{cancelAnimationFrame(frame);meter.value=0;});
  return {panel,show(value){curve=value?.windows?.length?value:null;cursor=0;meter.value=0;panel.hidden=!curve;
    cancelAnimationFrame(frame);if(curve&&!audio.paused)tick();}};
}

function editionRestore(request,revision,l){
  let token=null,offset=0,rows=[],busy=false;
  const status=el("small",{role:"status"});
  const list=el("select",{"aria-label":l("Dialog in der Zielfassung","Dialogue in destination")});
  const targetLanguage=el("select",{"aria-label":l("Sprachordner der Zielfassung","Destination language folder")});
  const donorLanguage=el("select",{"aria-label":l("Sprache der alten Aufnahmen","Language of older recordings")});
  const languageRow=el("div",{className:"row",hidden:true},targetLanguage,donorLanguage);
  const targetAnimation=el("select",{"aria-label":l("Animationssprache der Zielfassung","Destination animation language")});
  const donorAnimation=el("select",{"aria-label":l("Sprache der Originalanimation","Original animation language")});
  const animationRow=el("div",{className:"stack",hidden:true},el("small",{},l("Originalanimation zuordnen (optional)","Match original animation (optional)")),
    el("div",{className:"row"},field(l("Zielfassung","Destination"),targetAnimation),field(l("Alte Fassung","Earlier edition"),donorAnimation)));
  const referenceStatus=el("small",{className:"muted",hidden:true});
  const languagePick=l("Sprache wählen","Choose language");
  const languageLabel=code=>code?languageName(code):l("Nicht angegeben","Unspecified");
  function languageOptions(select,options,chosen){
    select.hidden=options.length<2;
    select.replaceChildren(el("option",{value:"null",disabled:true},languagePick),
      ...options.map(code=>el("option",{value:JSON.stringify(code)},languageLabel(code))));
    select.value=JSON.stringify(chosen);
  }
  function animationOptions(select,options,chosen){
    select.replaceChildren(el("option",{value:"null"},l("Offen","Pending")),
      ...options.map(code=>el("option",{value:JSON.stringify(code)},languageLabel(code))));
    select.value=JSON.stringify(chosen);
    select.disabled=!options.length;
  }
  const match=el("p",{className:"muted"});
  const audio=el("audio",{controls:true,preload:"none",hidden:true});
  const mouth=mouthPreview(audio,l);
  const search=el("input",{type:"search",maxLength:120,placeholder:l("Alte Aufnahme suchen","Find older recording")});
  const alternatives=el("select",{"aria-label":l("Vorhandene Aufnahme","Existing recording")});
  const panel=el("details",{className:"edition-restore"});
  const body=el("fieldset",{className:"stack",hidden:true});
  const api=(edition,extra={})=>request("/api/disc",{revision,edition,...(edition==="pick"?{}:{token}),...extra});
  function selected(){return rows.find(r=>String(r.id)===list.value);}
  function choose(){
    if(audio.src){audio.pause();URL.revokeObjectURL(audio.src);audio.removeAttribute("src");}
    audio.hidden=true;
    mouth.show(null);
    const row=selected();
    const reasons={missing:l("Keine Zuordnung gefunden","No match found"),
      ambiguous:l("Mehrere mögliche Aufnahmen","Multiple possible recordings"),
      changed_text:l("Originaltext hat sich geändert","Reference wording changed"),
      manual:l("Manuell zugeordnet","Manually assigned"),
      path:l("Gleicher Dateipfad","Same file path"),voice_path:l("Gleicher Sprachpfad","Same speech path"),
      resource_id:l("Gleiche Dialog-ID und Textreferenz","Same dialogue ID and text reference")};
    match.textContent=row?[reasons[row.basis],row.donor].filter(Boolean).join(" · "):l("Keine Sprach-WAVs gefunden","No speech WAVs found");
    const targetRef=row?.target_reference?.[JSON.parse(targetAnimation.value||"null")];
    const donorRef=row?.donor_reference?.[JSON.parse(donorAnimation.value||"null")];
    referenceStatus.textContent=[targetRef,donorRef].filter(Boolean).join(" / ");
    referenceStatus.hidden=!referenceStatus.textContent;
    listen.disabled=!row?.donor;
    listenTarget.disabled=!row;
    single.disabled=!row?.donor;
    assign.disabled=!row||!alternatives.options.length;
  }
  function show(data){
    token=data.token;offset=data.offset;rows=data.rows;
    body.hidden=false;
    languageOptions(targetLanguage,data.target_languages,data.target_language);
    languageOptions(donorLanguage,data.donor_languages,data.donor_language);
    languageRow.hidden=targetLanguage.hidden&&donorLanguage.hidden;
    animationOptions(targetAnimation,data.target_animation_languages,data.target_animation_language);
    animationOptions(donorAnimation,data.donor_animation_languages,data.donor_animation_language);
    animationRow.hidden=!data.target_animation_languages.length&&!data.donor_animation_languages.length;
    list.replaceChildren(...rows.map(r=>el("option",{value:String(r.id)},r.target)));
    prev.disabled=!offset;next.disabled=offset+rows.length>=data.total;
    all.disabled=!data.matched;
    status.textContent=(data.target_language===null&&data.target_languages.length||data.donor_language===null&&data.donor_languages.length)
      ?l("Wähle die Sprachordner für den Vergleich.","Choose the language folders to compare.")
      :data.matched+" / "+data.total+l(" Zuordnungen · "," matches · ")+data.donors+l(" alte Aufnahmen"," older recordings");
    if(data.archives_unread)status.textContent+=l(" · Archive noch nicht lesbar: "," · Unreadable archives: ")+data.archives_unread;
    choose();
  }
  async function run(task){
    if(busy)return;
    busy=true;picker.disabled=body.disabled=true;
    try{await task();}
    catch(error){
      status.textContent=l("Zuordnung konnte nicht vorbereitet werden. Prüfe die Ordner, Dateien und den freien Speicher.","Could not prepare mapping. Check the folders, files and free space.");
    }finally{busy=false;picker.disabled=body.disabled=false;}
  }
  const picker=button(l("Ältere Spielfassung auswählen","Choose earlier edition"),()=>run(async()=>{
    const result=await api("pick");
    if(!result.cancelled){alternatives.replaceChildren();search.value="";open.hidden=buildArchives.hidden=true;show(result);}
  }));
  const prev=button("‹",()=>run(async()=>show(await api("rows",{offset:offset-50}))),{title:l("Zurück","Previous")});
  const next=button("›",()=>run(async()=>show(await api("rows",{offset:offset+50}))),{title:l("Weiter","Next")});
  async function play(data){
    if(audio.src)URL.revokeObjectURL(audio.src);
    audio.src=URL.createObjectURL(new Blob([Uint8Array.from(atob(data.wav),c=>c.charCodeAt(0))],{type:"audio/wav"}));
    audio.hidden=false;
    mouth.show(data.lip_curve);
    await audio.play().catch(()=>{});
  }
  const listenTarget=button(l("Zielfassung hören","Play destination"),()=>run(async()=>{
    await play(await request("/api/disc",{revision,voice:selected().id}));
  }));
  const listen=button(l("Alte Stimme hören","Play older recording"),()=>run(async()=>{
    const data=await api("listen",{target:selected().id});
    await play(data);
  }));
  const find=button(l("Suchen","Search"),()=>run(async()=>{
    const data=await api("find",{query:search.value});
    alternatives.replaceChildren(...data.rows.map(r=>el("option",{value:String(r.id)},r.name)));
    assign.disabled=!selected()||!data.rows.length;
  }));
  const assign=button(l("Aufnahme zuordnen","Assign recording"),()=>run(async()=>{
    const id=selected().id;
    const data=await api("match",{target:id,donor:Number(alternatives.value),offset});
    show(data);list.value=String(id);choose();buildArchives.hidden=true;
  }));
  const exportFiles=targets=>run(async()=>{
    if(!confirm(l("Stimmenzuordnungen geprüft? SAID speichert neue Dateien in einem separaten Ordner. Längere oder ungeeignete Takes werden zur Prüfung abgelegt.","Reviewed the matches? SAID saves new files in a separate folder. Longer or incompatible takes go to review.")))return;
    status.textContent=l("Bereite Aufnahmen vor …","Preparing recordings …");
    const result=await api("export",{targets,confirmed:true});
    status.textContent=result.prepared+l(" vorbereitet · "," prepared · ")+result.review+l(" prüfen · "," review · ")+result.identical+l(" bereits identisch · "," already identical · ")+result.pending+l(" offen"," pending");
    if(result.lip_curves)status.textContent+=l(" · Mundbewegung zur Prüfung: "," · Mouth curves to review: ")+result.lip_curves;
    if(result.native_animations)status.textContent+=l(" · Originalanimationen: "," · Original animations: ")+result.native_animations;
    archiveBytes=result.archive_bytes;
    open.hidden=false;
    buildArchives.hidden=!result.archive_candidates;
  });
  let archiveBytes=0;
  const buildArchives=button(l("Archivkopien erstellen","Build archive copies"),()=>run(async()=>{
    if(!confirm(l("Neue vollständige Archivkopien erstellen? Benötigter Platz ungefähr ","Build new complete archive copies? Approximate space needed ")+formatBytes(archiveBytes)))return;
    status.textContent=l("Archive werden erstellt …","Building archives …");
    const result=await api("build_archives",{confirmed:true});
    status.textContent=result.archives+l(" Archivkopien · "," archive copies · ")+result.members+l(" Einträge ersetzt · im Spiel prüfen"," members replaced · review in game");
    buildArchives.hidden=true;
  }),{hidden:true});
  const single=button(l("Diesen Dialog übernehmen","Restore this line"),()=>exportFiles([selected().id]));
  const all=button(l("Alle zugeordneten Stimmen übernehmen","Restore all matched voices"),()=>exportFiles("all"));
  const open=button(l("Ergebnisordner öffnen","Open result folder"),()=>run(()=>api("open")),{hidden:true});
  list.onchange=choose;
  async function selectLanguages(){
    await run(async()=>{
      alternatives.replaceChildren();search.value="";open.hidden=buildArchives.hidden=true;
      show(await api("languages",{target_language:JSON.parse(targetLanguage.value),donor_language:JSON.parse(donorLanguage.value)}));
    });
  }
  targetLanguage.onchange=donorLanguage.onchange=selectLanguages;
  targetAnimation.onchange=donorAnimation.onchange=()=>run(async()=>{
    const active=selected()?.id;
    show(await api("animations",{target_language:JSON.parse(targetAnimation.value),donor_language:JSON.parse(donorAnimation.value),offset}));
    buildArchives.hidden=true;
    if(active!==undefined)list.value=String(active);
    choose();
  });
  body.append(languageRow,animationRow,el("div",{className:"row"},prev,list,next),match,referenceStatus,el("div",{className:"row"},listenTarget,listen),audio,mouth.panel,
    el("details",{},el("summary",{},l("Aufnahme anders zuordnen","Change recording assignment")),
      el("div",{className:"row"},search,find),alternatives,assign),
    single,all,buildArchives,open);
  panel.append(el("summary",{},l("Vorhandene Vertonung übernehmen","Restore existing dubbing")),
    el("small",{},l("Vergleiche vorhandene Sprachaufnahmen aus zwei Fassungen. Prüfe die Zuordnungen vor der Übernahme.","Compare existing speech recordings from two editions. Review the matches before restoring.")),picker,status,body);
  return panel;
}


export function gameDialogues(request,revision,l,modelSetup=true){
  const root=el("section",{className:"game-dialogues stack"});
  const hint=el("small",{role:"status"},l("Suche Dialoge …","Finding dialogue …"));
  root.append(editionRestore(request,revision,l));
  root.prepend(hint);
  const api=data=>request("/api/disc",{revision,...data});
  const edits=new Map(),issues=new Map();
  const reviewNext=button(l("Nächste offene Zeile","Next pending line"),async()=>{
    const ids=[...issues.keys()];
    if(!ids.length)return;
    const id=ids[(ids.indexOf(active.id)+1)%ids.length];
    const issue=issues.get(id);
    await load(issue.offset);
    if(![...list.options].some(o=>o.value===String(id)))return;
    list.value=String(id);choose();
  },{hidden:true});
  let active,sequence=0,offset=0,total=0;
  const list=el("select",{"aria-label":l("Dialog","Dialogue")});
  const src=el("input",{maxLength:400,placeholder:l("Originaltext fehlt","Missing original")});
  const dst=el("input",{maxLength:400,placeholder:l("Übersetzung fehlt","Missing translation")});
  const player=el("audio",{controls:true,preload:"none",hidden:true});
  const mouth=mouthPreview(player,l);
  const referenceLanguage=el("select",{"aria-label":l("Sprache der Spieltextreferenz","Game text reference language")});
  const referenceText=el("p",{className:"muted"});
  const useReference=button(l("Als Dialogtext übernehmen","Use as dialogue text"),()=>{
    const value=active?.references?.[referenceLanguage.value];
    if(!value)return;
    src.value=value;
    if([...locale.options].some(option=>option.value===referenceLanguage.value))locale.value=referenceLanguage.value;
    src.oninput();
  },{hidden:!modelSetup});
  const referencePanel=el("details",{hidden:true},el("summary",{},l("Textreferenzen aus dem Spiel","Game text references")),
    referenceLanguage,referenceText,useReference);
  function showReference(){
    const value=active?.references?.[referenceLanguage.value];
    referenceText.textContent=value||l("Keine eindeutige Textreferenz gefunden","No unambiguous text reference");
    useReference.disabled=!value;
  }
  referenceLanguage.onchange=showReference;
  const result=el("audio",{controls:true,hidden:true});
  const note=el("small",{role:"status"});
  const wav=encoded=>new Blob([Uint8Array.from(atob(encoded),c=>c.charCodeAt(0))],{type:"audio/wav"});
  let saved=null;
  function listen(node,blob){
    if(node.src)URL.revokeObjectURL(node.src);
    node.src=URL.createObjectURL(blob);node.hidden=false;
    const url=node.src;
    node.onloadeddata=node.onerror=()=>URL.revokeObjectURL(url);
  }
  const preview=button(l("Original hören","Play original"),async()=>{
    const row=active,id=++sequence;
    try{
      const data=await api({voice:row.id});
      if(id!==sequence||!root.isConnected)return;
      result.pause();listen(player,wav(data.wav));
      player.hidden=false;mouth.show(data.lip_curve);await player.play();
    }catch{if(id===sequence)note.textContent=l("Aufnahme nicht lesbar. Spiel erneut auswählen.","Cannot read recording. Select the game again.");}
  });
  const render=button(l("Vertonen","Render"),async()=>{
    const id=++sequence,row=active;
    render.disabled=true;
    note.textContent=l("Stimme wird erzeugt …","Rendering voice …");
    try{
      const data=await api({voice:row.id});
      if(id!==sequence||!root.isConnected)return;
      const voice=await voiceReference(new Blob([Uint8Array.from(atob(data.wav),c=>c.charCodeAt(0))]),src.value.trim(),true,null);
      if(id!==sequence||!root.isConnected)return;
      voice.reference.target_locale="de";
      const take=await request("/api/drama-preview",{...voice,text:dst.value.trim(),backend:"cpu"});
      if(id!==sequence||!root.isConnected)return;
      player.pause();saved=wav(take.audio);listen(result,saved);
      note.textContent=take.reached_limit||take.samples*1000>take.rate*take.window_ms?
        l("Satzende und Länge prüfen","Check ending and duration"):l("Probe anhören","Listen to the result");
      render.textContent=l("Neu vertonen","Render again");
      save.hidden=false;
    }catch(e){if(id===sequence)note.textContent=e.message==="invalid_reference"?l("Die Probe braucht 1 bis 15 Sekunden Sprache.","Use 1 to 15 seconds of speech."):l("Modell und Aufnahme prüfen.","Check model and recording.");}
    finally{sync();}
  });
  const save=button(l("WAV speichern","Save WAV"),()=>downloadBlob("SAID-"+active.name.replace(/\.[^.]+$/,".wav"),saved),{hidden:true});
  const sync=()=>{render.disabled=!active||!src.value.trim()||!dst.value.trim();};
  function reset(){
    sequence++;player.pause();result.pause();player.hidden=result.hidden=save.hidden=true;
    for(const node of [player,result]){if(node.src)URL.revokeObjectURL(node.src);node.removeAttribute("src");}
    saved=null;note.textContent="";mouth.show(null);
    render.textContent=l("Vertonen","Render");sync();
    all.disabled=edits.size===total&&![...edits.values()].some(r=>r.source?.trim()&&r.target?.trim());
  }
  function choose(){
    active=edits.get(Number(list.value));
    src.value=active.source||"";dst.value=active.target||"";reset();
    const references=Object.keys(active.references||{});
    const previousReference=referenceLanguage.value;
    referenceLanguage.replaceChildren(...references.map(code=>el("option",{value:code},languageName(code))));
    if(references.includes(previousReference))referenceLanguage.value=previousReference;
    else if(references.includes(document.documentElement.lang))referenceLanguage.value=document.documentElement.lang;
    referencePanel.hidden=!references.length;
    showReference();
    if(issues.has(active.id))note.textContent=issues.get(active.id).message;
  }
  const locale=el("select",{"aria-label":l("Originalsprache","Source language")},
    ...Object.entries({en:"English",de:"Deutsch",fr:"Français",it:"Italiano",ja:"日本語",ko:"한국어",zh:"中文"}).map(([value,label])=>el("option",{value},label)));
  let pending=Promise.resolve(),failed=false;
  async function persist(row,prepare=""){
    const saved=await api({line:row.id,version:row.version||0,source:row.source||"",target:row.target||"",prepare});
    if(prepare)Object.assign(row,saved);
    row.version=saved.version;
    edits.set(row.id,row);
  }
  src.oninput=dst.oninput=()=>{
    const row=active;
    row.source=src.value;row.target=dst.value;reset();
    note.textContent=l("Speichere …","Saving …");
    pending=pending.then(async()=>{
      if(failed)return;
      await persist(row);
      if(row.source&&row.target)issues.delete(row.id);
      reviewNext.hidden=!issues.size;
      if(active===row)note.textContent=l("Gespeichert","Saved");
    }).catch(()=>{
      failed=true;controls.disabled=true;
      note.textContent=l("Konflikt. Text kopieren und Spiel erneut öffnen.","Conflict. Copy your text and reopen the game.");
    });
  };
  list.onchange=choose;
  const prev=button("‹",()=>load(offset-50),{title:l("Zurück","Previous")});
  const next=button("›",()=>load(offset+50),{title:l("Weiter","Next")});
  const prepare=button(l("Dialoge erkennen und übersetzen","Transcribe and translate"),async()=>{
    controls.disabled=true;cancel.hidden=false;cancel.disabled=false;
    let ready=0,review=0;
    reviewNext.hidden=true;
    try{
      await pending;
      if(failed)return;
      for(let i=0;i<total && !cancel.disabled && root.isConnected;i+=50){
        const {rows}=await api({voices:i});
        for(const candidate of rows){
          if(cancel.disabled||!root.isConnected)break;
          const row=edits.get(candidate.id)||candidate;
          note.textContent=(ready+review+1)+" / "+total+" · "+row.name;
          if(!row.source?.trim()||!row.target?.trim()){
            try{await persist(row,locale.value);}
            catch(e){
              const message={
                voice_length:l("Die Aufnahme muss 1 bis 15 Sekunden lang sein.","Use a 1 to 15 second reference."),
                no_speech:l("Keine klare Sprache erkannt.","No clear speech detected."),
                voice_language:l("Originalsprache prüfen und erneut versuchen.","Check the source language and retry.")
              }[e.body?.error];
              if(message){issues.set(row.id,{offset:i,message});review++;continue;}
              throw e;
            }
          }
          if(row===active){src.value=row.source||"";dst.value=row.target||"";sync();}
          if(row.source&&row.target){issues.delete(row.id);ready++;}
          else{
            issues.set(row.id,{offset:i,message:l("Übersetzung fehlt. NLLB prüfen oder Text ergänzen.","Check NLLB or enter a translation.")});
            review++;
          }
        }
      }
      all.disabled=!ready&&ready+review===total;
      note.textContent=ready+" / "+total+l(" bereit. Bitte prüfen: "," ready. Check: ")+review;
    }catch(e){note.textContent=l("Gestoppt. Sprachmodell, Übersetzungsmodell und Spielordner prüfen.","Stopped. Check speech and translation models and game folder.");}
    finally{
      await api({voices:"release"}).catch(()=>{});
      controls.disabled=failed;cancel.hidden=true;reviewNext.hidden=!issues.size;
    }
  });
  const all=button(l("Alle fertigen Texte vertonen","Render all ready lines"),async()=>{
    let done=0,review=0,timing=0;
    reviewNext.hidden=true;
    try{
      controls.disabled=true;cancel.hidden=false;cancel.disabled=false;
      await pending;
      if(failed)return;
      const chosen=[];
      for(let i=0;i<total && !cancel.disabled;i+=50){
        const {rows}=await api({voices:i});
        for(const row of rows){
          const line=edits.get(row.id)||row;
          if((line.version||0)!==(row.version||0))throw Error("line_conflict");
          if(line.source?.trim()&&line.target?.trim())chosen.push({line,offset:i});
        }
      }
      if(cancel.disabled){note.textContent=l("Gestoppt","Stopped");return;}
      if(!chosen.length){note.textContent=l("Es fehlen Originaltexte oder Übersetzungen.","Originals or translations are missing.");return;}
      for(const {line:row,offset:page} of chosen){
        if(!root.isConnected||cancel.disabled)break;
        note.textContent=(done+review+1)+" / "+chosen.length+" · "+row.name;
        const data=await api({voice:row.id});
        let voice;
        try{voice=await voiceReference(wav(data.wav),row.source.trim(),true,null);}
        catch{issues.set(row.id,{offset:page,message:l("Sprachprobe prüfen.","Check voice sample.")});review++;continue;}
        voice.reference.target_locale="de";
        const take=await request("/api/drama-preview",{...voice,text:row.target.trim(),backend:"cpu",batch:String(row.id)});
        if(take.reached_limit){issues.set(row.id,{offset:page,message:l("Satzende prüfen.","Check ending.")});review++;continue;}
        if(!take.audio||!take.saved_take)throw Error();
        const duration=take.samples/take.rate,windowSeconds=take.window_ms/1000;
        if(Math.abs(duration-windowSeconds)>.08){
          timing++;
          issues.set(row.id,{offset:page,message:l("Timing prüfen: ","Check timing: ")+
            duration.toFixed(2)+" s / "+windowSeconds.toFixed(2)+" s"});
        }else issues.delete(row.id);
        if(active===row){saved=wav(take.audio);listen(result,saved);save.hidden=false;}
        done++;
      }
      note.textContent=done+" / "+total+l(" gespeichert in disc-imports/Takes · Prüfen: "," saved in disc-imports/Takes · Review: ")+(total-done+timing)+
        (timing?l(" · Timing: "," · Timing: ")+timing:"");
    }catch(e){note.textContent=e.message==="line_conflict"?l("Texte geändert. Spiel erneut öffnen.","Text changed. Reopen the game."):done+l(" gespeichert. Aufnahme, Speicher und Modell prüfen."," saved. Check audio, storage and model.");}
    finally{controls.disabled=failed;cancel.hidden=true;reviewNext.hidden=!issues.size;}
  });
  const cancel=button(l("Nach dieser Zeile stoppen","Stop after line"),()=>{cancel.disabled=true;},{hidden:true});
  const controls=el("fieldset",{className:"stack"},
    ...(modelSetup?[el("div",{className:"row"},locale,prepare)]:[]),
    el("div",{className:"row"},prev,list,next),preview,player,mouth.panel,referencePanel,
    ...(modelSetup?[field(l("Original","Original"),src),field(l("Deutsch","German"),dst),
      el("div",{className:"row"},render,save),result,all]:[]));
  async function load(start){
    const id=++sequence;
    try{
      const data=await api({voices:start});
      if(id!==sequence||!root.isConnected)return;
      total=data.total;offset=start;
      if(!total){
        hint.textContent=data.archives_unread?l("Archive noch nicht lesbar. Prüfe Dateiformat und Adapter.","Archives not readable yet. Check their format and adapter."):l("Keine Sprachaufnahmen erkannt.","No speech recordings identified.");
        return;
      }
      hint.textContent=(total===1?l("1 möglicher Dialog","1 possible line"):total+l(" mögliche Dialoge"," possible lines"))+
        (modelSetup?l(" · Änderungen werden lokal gespeichert"," · edits saved locally"):"");
      for(const row of data.rows)if(!edits.has(row.id))edits.set(row.id,row);
      list.replaceChildren(...data.rows.map(r=>el("option",{value:String(r.id)},[r.speaker,r.name].filter(Boolean).join(" · "))));
      prev.disabled=!start;next.disabled=start+data.rows.length>=total;
      root.append(controls,cancel,note,reviewNext,more);choose();
    }catch{hint.textContent=l("Spiel erneut auswählen","Select the game again");}
  }
  const more=button(l("Weitere Projektoptionen","More project options"),()=>{
    const expanded=root.classList.toggle("expanded");
    more.setAttribute("aria-expanded",String(expanded));
    more.textContent=expanded?l("Nur Dialoge anzeigen","Show dialogue only"):l("Weitere Projektoptionen","More project options");
  },{"aria-expanded":"false",className:"voice-more"});
  load(0);
  return root;
}

export function gameVoiceBatch(request, l){
  const files=el("input",{type:"file",multiple:true,accept:".wav"});
  const table=el("input",{type:"file",accept:".tsv,.txt"});
  const status=el("p",{role:"status"});
  const progress=el("progress",{hidden:true});
  const issue=el("ul",{hidden:true});
  const pick=el("select",{}), sourceText=el("input",{type:"text",maxLength:400}),targetText=el("input",{type:"text",maxLength:400});
  const inline=el("fieldset",{hidden:true,className:"stack"},
    el("legend",{},l("2 · Texte direkt eingeben","2 · Enter lines here")),
    el("label",{},l("Aufnahme","Recording"),pick),
    el("label",{},l("Genauer Wortlaut","Exact transcript"),sourceText),
    el("label",{},l("Übersetzung","Translation"),targetText));
  const drafts=new Map();
  function showLine(){
    const pair=drafts.get(files.files[pick.selectedIndex]?.name)||["",""];
    [sourceText.value,targetText.value]=pair;
  }
  pick.onchange=showLine;
  sourceText.oninput=targetText.oninput=()=>{
    drafts.set(files.files[pick.selectedIndex].name,[sourceText.value,targetText.value]);
  };
  files.onchange=()=>{
    drafts.clear();table.value="";
    pick.replaceChildren(...Array.from(files.files,(f,i)=>el("option",{value:String(i)},f.name)));
    inline.hidden=!files.files.length;showLine();status.textContent="";progress.hidden=issue.hidden=true;
  };
  table.onchange=()=>{inline.hidden=!!table.files.length||!files.files.length;};
  let stop=false,running=false;
  const pause=button(l("Nach dieser Zeile stoppen","Stop after this line"),()=>{stop=true;pause.disabled=true;},{hidden:true});
  const example=button(l("Textvorlage speichern","Save template"),()=>{
    const names=Array.from(files.files,f=>f.name);
    if(!names.length){status.textContent=l("Wähle zuerst WAV-Dateien.","Choose WAV files first.");return;}
    if(names.some(n=>/^[=+@-]|[\t\r\n]/.test(n))){status.textContent=l("Bitte Sonderzeichen am Dateianfang entfernen.","Remove special filename prefixes.");return;}
    downloadBlob("SAID.tsv",new Blob(["\ufeffDatei\tOriginal\tZiel\n"+names.map(n=>n+"\t\t").join("\n")],{type:"text/tab-separated-values"}));
  });
  const start=button(l("Prüfen und Ausgabeordner wählen","Check and choose output folder"),async()=>{
    if(running)return;
    const sheet=table.files[0], list=Array.from(files.files);
    if(!list.length||sheet?.size>8*1024*1024){status.textContent=l("Wähle WAVs und eine ausgefüllte TSV-Datei bis 8 MB.","Choose WAVs and a completed TSV file up to 8 MB.");return;}
    stop=false;running=true;
    inline.disabled=files.disabled=table.disabled=start.disabled=example.disabled=true;
    issue.hidden=true;issue.replaceChildren();
    let done=0,folder="",current="";
    try{
      const data=sheet?await sheet.text():"Datei\tOriginal\tZiel\n"+list.map(f=>[f.name,...(drafts.get(f.name)||[])].join("\t")).join("\n");
      const lines=data.replace(/^\uFEFF/,"").split(/\r?\n/).filter(v=>v.trim());
      const jobs=new Map();
      const invalid=l("Prüfe Dateinamen, Original und Ziel in Zeile ","Check filename, original and target on row ");
      if(lines.shift()!=="Datei\tOriginal\tZiel")throw Error(l("Bitte die Kopfzeile der Vorlage beibehalten.","Keep the template header."));
      const byName=new Map(list.map(f=>[f.name,f]));
      const seen=new Set();
      for(const [i,line] of lines.entries()){
        const [name,source,target,...extra]=line.split("\t");
        const file=byName.get(name);
        if(!file||!source?.trim()||!target?.trim()||source.length>400||target.length>400||extra.length||
           /[<>\[\]\0]/.test(source+target)||!/^([^\\/:*?"<>|]+)\.wav$/i.test(name)||seen.has(name.toLowerCase()))throw Error(invalid+(i+2));
        jobs.set(name,{file,source,target});seen.add(name.toLowerCase());
      }
      if(jobs.size!==list.length)throw Error(l("Für jede WAV wird genau eine Zeile benötigt.","Provide exactly one row per WAV."));
      if(!window.showDirectoryPicker)throw Error(l("Öffne SAID lokal in Edge oder Chrome.","Open SAID locally in Edge or Chrome."));
      const parent=await window.showDirectoryPicker({mode:"readwrite"});
      folder="SAID-"+crypto.randomUUID();
      const dest=await parent.getDirectoryHandle(folder,{create:true});
      progress.hidden=pause.hidden=pause.disabled=false;
      progress.max=jobs.size;progress.value=0;
      for(const [name,{file,source,target}] of jobs){
        if(stop||!panel.isConnected)break;
        current=name;
        status.textContent=(done+1)+" / "+jobs.size+" · "+name;
        const voice=await voiceReference(file,source.trim(),true,null);
        const result=await request("/api/drama-preview",{...voice,text:target.trim(),backend:"cpu"});
        if(!result.audio||!result.samples||result.reached_limit)throw Error(l("Satzende prüfen.","Check line ending."));
        const raw=Uint8Array.from(atob(result.audio),c=>c.charCodeAt(0));
        const stream=await (await dest.getFileHandle(name,{create:true})).createWritable();
        try{await stream.write(raw);await stream.close();}catch(e){await stream.abort().catch(()=>{});throw e;}
        if(result.samples*1000>result.rate*result.window_ms){
          issue.hidden=false;issue.append(el("li",{},name+" · "+l("Tempo und Länge prüfen","Review timing")));
        }
        progress.value=++done;
      }
      status.textContent=done+" / "+jobs.size+l(" gespeichert in "," saved in ")+folder;
    }catch(e){
      const reason=e.name==="AbortError"?l("Abgebrochen","Cancelled"):e.message==="invalid_reference"?l("WAV mit 1 bis 5 Sekunden Sprache wählen.","Choose a 1 to 5 second WAV."):e.message==="model_not_ready"?l("Drama 3 unter Modelle einrichten prüfen.","Check Drama 3 under Models."):e.message;
      status.textContent=[current,reason,folder&&done+" / "+list.length+" · "+folder].filter(Boolean).join(" · ");
    }finally{
      running=false;pause.hidden=true;inline.disabled=files.disabled=table.disabled=start.disabled=example.disabled=false;
    }
  });
  const panel=el("details",{className:"game-voice-batch stack"},
    el("summary",{},l("Weitere Optionen · eigene WAVs","More options · separate WAVs")),
    el("small",{},l("Kein Video nötig. Verwende freigegebene Stimmen und bereits übersetzte Texte. Drama 3 läuft lokal auf der CPU. Lass diesen Tab offen.","No video needed. Use authorized voices and translated lines. Drama 3 runs locally on CPU. Keep this tab open.")),
    el("label",{},l("1 · Originalaufnahmen (je 1 bis 5 Sekunden, bis 4 MB)","1 · Original recordings (1 to 5 seconds each, up to 4 MB)"),files),
    inline,el("details",{},el("summary",{},l("Alternativ eine Tabelle verwenden","Or use a spreadsheet")),example,el("small",{},l("Öffne die Vorlage in einer Tabelle. Trage Original und Übersetzung pro Datei ein. Als UTF-8 mit Tabulatoren speichern.","Fill in the original and translation for each file. Save as UTF-8 tab-separated text.")),
    el("label",{},l("2 · Ausgefüllte Vorlage","2 · Completed template"),table),el("small",{},l("Die Tabelle hat Vorrang. Leere die Auswahl für direkte Eingabe.","The table takes priority. Clear the file selection for manual entry."))),
    el("small",{},l("3 · SAID legt einen neuen Unterordner an. Jede fertige WAV bleibt erhalten. Prüfe alle Takes vor dem Einbau.","3 · SAID creates a new subfolder. Each completed WAV is saved. Review takes before installing.")),
    start,pause,progress,status,issue);
  return panel;
}

export function speechPanel(l,render,input=null){
  const text=input||el("textarea",{rows:2,maxLength:400,placeholder:l(saidGermanCopy["model-setup.enter_spoken_words_only"],"Enter spoken words only")});
  const note=el("p",{role:"status"});
  const audio=el("audio",{controls:true,hidden:true});
  const backend=el("select",{id:input?null:"drama-backend"},
    el("option",{value:"cpu"},"CPU"),
    el("option",{value:"vulkan"},"GPU · Vulkan"));
  const handoff=el("div",{className:"row",hidden:true});
  let generation=0,url=null,observer=null;
  audio.onplay=()=>{
    if(playingPreview && playingPreview!==audio)playingPreview.pause();
    playingPreview=audio;
  };
  audio.onpause=()=>{if(playingPreview===audio)playingPreview=null;};
  function invalidate(){
    generation++;
    observer?.disconnect();
    observer=null;
    handoff.replaceChildren();
    handoff.hidden=true;
    audio.pause();
    audio.hidden=true;
    audio.removeAttribute("src");
    if(url){URL.revokeObjectURL(url);url=null;audio.load();}
    note.replaceChildren();
  }
  text.addEventListener("input",invalidate);
  backend.onchange=invalidate;
  const ref=el("input",{type:"file",accept:".wav"});
  const words=el("input",{type:"text",maxLength:400});
  const scene=el("input",{type:"checkbox",checked:true,onchange:invalidate});
  const original=el("input",{type:"text",maxLength:100,oninput:invalidate});
  const translated=el("input",{type:"text",maxLength:100,oninput:invalidate});
  ref.onchange=words.oninput=invalidate;
  async function reference(){
    const file=ref.files[0];
    if(!file&&!words.value.trim())return {};
    const anchor=scene.checked&&(original.value.trim()||translated.value.trim())?[original.value.trim(),translated.value.trim()]:null;
    return voiceReference(file,words.value.trim(),scene.checked,anchor);
  }
  const play=button(l(saidGermanCopy["model-setup.render_speech"],"Render speech"),async()=>{
    if(!text.value.trim())return text.focus();
    invalidate();
    const stamp=generation, spoken=text.value;
    play.disabled=true;
    if(!input)text.disabled=true;
    backend.disabled=true;
    note.textContent=backend.selectedOptions[0].textContent+" · "+l("Modell prüfen und Sprache erzeugen …","Checking model and rendering speech …");
    try{
      const voice=await reference();
      if(stamp!==generation)return;
      const result=await render({text:spoken,backend:backend.value,...voice});
      if(!panel.isConnected || stamp!==generation || text.value!==spoken)return;
      if(!result.audio || !result.samples)throw Error("preview_unavailable");
      const blob=new Blob([Uint8Array.from(atob(result.audio),c=>c.charCodeAt(0))],{type:"audio/wav"});
      url=URL.createObjectURL(blob);
      if(result.openTake){
        const open=button(l("Im Take-Editor bearbeiten","Edit in take editor"),async()=>{
          if(result.reached_limit && !confirm(l("Zeitlimit erreicht. Hast du das Satzende abgehört und möchtest die Probe bearbeiten?",
            "Time limit reached. Have you checked the ending and want to edit this preview?")))return;
          const active=()=>panel.isConnected && generation===stamp && text.value===spoken;
          audio.pause();
          open.disabled=true;
          try{
            await result.openTake(open,blob,active);
          }catch(error){
            if(active()){
              if(error.message==="stale")invalidate();
              note.textContent=error.message==="stale"?l("Zeile geändert. Text erneut öffnen und neu vertonen.",
                "Line changed. Reopen the text and render again."):l("Verbindung prüfen und erneut versuchen.","Check your connection and try again.");
            }
          }finally{if(open.isConnected && !document.querySelector("dialog.local-take-editor[open]"))open.disabled=false;}
        });
        handoff.append(open);
        handoff.hidden=false;
      }
      if(result.dry_audio){
        const dry=new Blob([Uint8Array.from(atob(result.dry_audio),c=>c.charCodeAt(0))],{type:"audio/wav"});
        handoff.append(button(l("Unbearbeitete Probe speichern","Save dry sample"),()=>downloadBlob("SAID-Dry.wav",dry)));
      }
      handoff.append(button(l("Probe als WAV speichern","Save sample as WAV"),()=>{
        if(stamp===generation)downloadBlob("SAID-Take.wav",blob);
      }));
      handoff.hidden=false;
      const current=url;
      audio.onloadeddata=audio.onerror=()=>URL.revokeObjectURL(current);
      observer=new MutationObserver(()=>{if(!panel.isConnected)invalidate();});
      observer.observe(document.body,{childList:true,subtree:true});
      audio.src=url;
      audio.hidden=false;
      note.textContent=result.variant+" · "+result.engine+" · "+result.backend.toUpperCase()+" · "+(result.samples/result.rate).toFixed(2)+" s · "+
        (result.reached_limit?l(saidGermanCopy["model-setup.frame_limit_reached_check_the_ending_"],"Frame limit reached. Check the ending."):
          l(saidGermanCopy["model-setup.check_the_words_and_ending_"],"Check the words and ending."));
      if(result.automatic_anchor)note.append(" · "+result.automatic_anchor.join(" → "));
      if(result.attempts)note.append(" · "+result.attempts+l(" Versuche"," attempts")+(result.tempo?" · "+result.tempo.toFixed(2)+"×":""));
      if(result.delivery==="ambiguous")note.append(l(" · Wortgruppe prüfen"," · Check phrase pair"));
      if(result.delivery)note.append(" · ",result.delivery==="possible_whisper"?
        l("Mögliches Flüsterende · letztes Wort prüfen","Possible whispered ending · check the last word"):
        result.delivery==="unmeasured"?l("Betonungsanalyse nicht verfügbar","Delivery analysis unavailable"):
        l("Kein eindeutiges Flüsterende","No clear whispered ending"));
      if(result.contour)note.append(" · ",result.contour==="line"?
        l("Tonhöhe und Pegel an Satzverlauf angepasst","Pitch and level guided by original line"):
        l("Tonhöhe und Pegel unverändert","Pitch and level unchanged"));
      if(result.window_ms && result.samples*1000>result.rate*result.window_ms){
        note.append(el("strong",{role:"alert"},l(" Aufnahme länger als das Zeitfenster. Kürze den Text oder passe das Timing an. Die Aufnahme bleibt vollständig.",
          " Recording exceeds its time window. Shorten the line or adjust the timing. Audio remains intact.")));
      }
    }catch(error){
      if(stamp!==generation || !panel.isConnected)return;
      const why={
        stale:l("Gespeicherte Zeile geändert. Öffne den Text erneut.","Saved line changed. Reopen the text."),
        invalid_reference:l("Prüfe Aufnahme und Wortlaut. Verwende 1 bis 5 Sekunden Sprache mit der nativen Runtime.","Check reference audio and transcript. Use 1 to 5 seconds with the native runtime."),
        invalid_preview:l("Bitte eine gespeicherte Zeile mit höchstens 400 Zeichen wählen.","Choose a saved line of up to 400 characters."),
        cmake_required:l(saidGermanCopy["model-setup.cmake_is_missing_"],"CMake is missing."),
        native_build_failed:l(saidGermanCopy["model-setup.build_failed_check_the_c_compiler_and_build_log_"],"Build failed. Check the C++ compiler and build.log."),
        model_not_ready:l(saidGermanCopy["model-setup.check_a_local_drama_3_file_first_"],"Check a local Drama 3 file first."),
        invalid_spoken_text:l(saidGermanCopy["model-setup.enter_speech_without_markup_or_role_tags_"],"Enter speech without markup or role tags."),
        vulkan_unavailable:l("Keine Vulkan-GPU verfügbar. Prüfe den Treiber oder wähle CPU.","No Vulkan GPU available. Check the driver or choose CPU."),
        unsupported_speech_backend:l(saidGermanCopy["model-setup.no_supported_speech_cpp_runtime_for_this_platform_"],"No supported speech.cpp runtime for this platform."),
        upstream_hash_mismatch:l(saidGermanCopy["model-setup.runtime_archive_checksum_mismatch_"],"Runtime archive checksum mismatch."),
        speech_runtime_changed:l(saidGermanCopy["model-setup.the_runtime_archive_has_changed_"],"The runtime archive has changed."),
        drama_model_pin_mismatch:l(saidGermanCopy["model-setup.the_model_does_not_match_the_verified_version_"],"The model does not match the verified version."),
        unknown_drama_model:l(saidGermanCopy["model-setup.unknown_gguf_version_choose_a_catalogue_version_"],"This file has no recognized Drama 3 layout."),
        native_model_or_codec_error:l(saidGermanCopy["model-setup.could_not_run_the_model_or_codec_"],"Could not run the model or codec.")
      };
      note.textContent=why[error.message]||l(saidGermanCopy["model-setup.no_audio_generated_"],"No audio generated.");
      if(input && error.message==="model_not_ready")note.append(" ",el("a",{href:"/#/models",target:"_blank",rel:"noopener noreferrer"},l("Modelle öffnen","Open models")));
    }finally{play.disabled=false;if(!input)text.disabled=false;backend.disabled=false;}
  });
  const panel=el("details",{className:"stack drama-sample"},el("summary",{},l(saidGermanCopy["model-setup.render_speech_drama_3"],"Render speech · Drama 3")),
    el("p",{},l(saidGermanCopy["model-setup.last_checked_file_or_saved_model_the_first_run_needs"],
      "Last checked file or saved model. The first run needs CMake and C++17 and can take several minutes.")),
    input?el("small",{},l("Nur diese gespeicherte Zeile mit einer Modellstimme vorhören. Keine Aufnahme wird ersetzt.",
      "Preview this saved line with a model voice. No recording is replaced.")):el("label",{},l(saidGermanCopy["model-setup.speech"],"Speech"),text),
    el("details",{className:"voice-reference"},el("summary",{},l("Stimme aus Aufnahme übernehmen","Clone a recorded voice")),
      el("small",{},l("Eigene oder freigegebene Stimme. 1 bis 5 Sekunden klare Sprache, maximal 4 MB. Zum Zurücksetzen die Datei und den Wortlaut leeren.","Use an authorized voice. 1 to 5 seconds of clear speech, up to 4 MB. Clear both fields to reset.")),
      el("label",{},l("Aufnahme (WAV)","Recording (WAV)"),ref),
      el("label",{},l("Genauer Wortlaut der Aufnahme","Exact transcript"),words),
      el("label",{className:"inline"},scene,l("Original derselben Zeile · Timing und Satzende prüfen. Bei anderer Stimmprobe abwählen.","Same line · check timing and ending. Clear for an unrelated voice sample.")),
      el("details",{className:"meaning-pair"},el("summary",{},l("Flüsterende zuordnen (optional)","Match whispered ending (optional)")),
        el("label",{},l("Letzte Wortgruppe im Original","Final source phrase"),original),
        el("label",{},l("Entsprechende Wortgruppe im Zieltext","Equivalent target phrase"),translated)),
      button(l("Stimme zurücksetzen","Clear voice"),()=>{ref.value=words.value=original.value=translated.value="";invalidate();})),
    el("details",{},el("summary",{},l("Rechenleistung","Processing device")),
      el("label",{},l("Gerät","Device"),backend),
      el("small",{},l("Vulkan benötigt das Vulkan SDK und einen passenden Grafiktreiber.","Vulkan requires the Vulkan SDK and a compatible graphics driver."))),
    play,note,audio,handoff);
  panel.invalidate=invalidate;
  panel.ontoggle=()=>{if(!panel.open)audio.pause();};
  return panel;
}

export function modelSetupView({t, request, session, demo}) {
  const l=(de,en)=>document.documentElement.lang==="de"?de:en;
  const size=bytes=>bytes<1e6?Math.ceil(bytes/1000)+" KB":bytes>=1e9?(bytes/1e9).toFixed(2)+" GB":(bytes/1e6).toFixed(1)+" MB";
  const benchmark=benchmarkPanel({request,l,demo,identify:(existing,note)=>{
    note.textContent=l(saidGermanCopy["model-setup.computing_checksum_"],"Computing checksum …");
    submit(null,{inspect:"drama3",existing,parent:null,verify:true,variant:"local"},note);
  }});
  const hardware=el("small",{className:"muted",hidden:!!demo});
  const suggestion=el("p",{});
  const auto=button(l(saidGermanCopy["model-setup.set_up_recommendation"],"Set up recommendation"),()=>{
    if(recommended==="drama3") {
      variant.value="q4";
      describe();
      inspect("drama3",pick(),inputs.drama3.installDir.value.trim()||suggested,inputs.drama3.outcome);
      inputs.drama3.start.scrollIntoView({block:"center"});
    } else {
      reverb.open=true;
      precision.value=recommended;
      reverbStart.click();
      reverb.scrollIntoView({block:"center"});
    }
  },{className:"primary"});
  const advice=el("div",{className:"model-advice stack",hidden:true},suggestion,auto);
  let reverbPins=[],recommended;
  const precision=el("select",{"aria-label":"Reverb TTS"});
  const destination=el("input",{type:"text",autocomplete:"off",spellcheck:false});
  const feedback=el("div",{role:"status",className:"model-outcome"});
  const reverbStart=button(l(saidGermanCopy["model-setup.review_installation"],"Review installation"),()=>{
    const pin=reverbPins.find(p=>p.id===precision.value);
    inspect("reverb",pin,destination.value.trim()||suggested,feedback,null,
      el("details",{},el("summary",{},l(saidGermanCopy["model-setup.files_and_checksums"],"Files and checksums")),
        pin.files.map(f=>el("code",{},f.filename+" · "+f.sha256))));
  });
  const reverb=el("details",{className:"model-reverb",hidden:true},el("summary",{},"Reverb TTS"),
    el("div",{className:"download-options stack"},
      el("p",{},l(saidGermanCopy["model-setup.cc_by_nc_4_0_model_files_only_speech_generation_requ"],
        "CC BY-NC 4.0 · Model files only. Speech generation requires a compatible host with a decoder.")),
      precision,el("label",{},t("modelSetup.destination"),destination),reverbStart,feedback));
  const status=el("p",{role:"status","aria-live":"polite"});
  const fields=el("fieldset",{disabled:true});
  const save=el("button",{type:"submit",className:"primary"},el("span",{},demo?l(saidGermanCopy["model-setup.simulate_saving"],"Simulate saving"):t("modelSetup.save")),el("small",{}," · Drama 3 + ASR"));
  const form=el("form",{},fields);
  const inputs={};
  const extra=textureTools({l,t,size,inputs,demo,inspect,checkMessage,send:(payload,feedback)=>submit(null,payload,feedback)});
  let canCheck=false;
  let scanning=false,serial=0;
  let suggested,revision,readOnly=false,busy=false,running=false,timer,pins=[],asr,stale=false;
  const retry=button(t("bibleReload"),()=>load(true),{hidden:true});
  const pause=button(l(saidGermanCopy["model-setup.pause_download"],"Pause download"),async()=>{
    pause.disabled=true;
    try {
      await request(endpoint,{pause:pause.job,revision});
      if(root.isConnected) status.textContent=l(saidGermanCopy["model-setup.pausing_after_the_next_block_"],"Pausing after the next block …");
    } catch { status.textContent=t("modelSetup.loadError"); }
    clearTimeout(timer);
    load(false);
  },{hidden:true,className:"pause-model"});
  const queue=el("section",{className:"model-queue stack",hidden:true});
  let queueKey;
  function showQueue(data){
    const jobs=data.download_queue||[];
    queue.hidden=!jobs.length || !!demo;
    if(queue.hidden){queueKey=null;return;}
    const key=JSON.stringify([data.queue_version,jobs.map(job=>[job.id,job.state,job.current])]);
    if(key===queueKey)return;
    queueKey=key;
    const pending=jobs.filter(row=>row.state==="queued");
    const words={queued:l(saidGermanCopy["model-setup.queued"],"Queued"),installing:l(saidGermanCopy["model-setup.downloading"],"Downloading"),
      paused:l(saidGermanCopy["model-setup.paused"],"Paused"),installed:l(saidGermanCopy["model-setup.installed"],"Installed"),
      blocked:l(saidGermanCopy["model-setup.check_location_or_version"],"Check location or version"),
      occupied:l(saidGermanCopy["model-setup.destination_occupied"],"Destination occupied"),space:l(saidGermanCopy["model-setup.not_enough_space"],"Not enough space"),
      checksum:l(saidGermanCopy["model-setup.checksum_mismatch"],"Checksum mismatch")};
    const nodes=[el("h2",{},l(saidGermanCopy["model-setup.downloads_and_installed_models"],"Downloads and installed models")),
      el("small",{},l(saidGermanCopy["model-setup.approved_downloads_run_in_the_background_interrupted"],
        "Approved downloads run in the background. Interrupted transfers resume at the next start. Paused downloads stay paused."))];
    for(const job of [...jobs].sort((a,b)=>Number(a.state==="installed")-Number(b.state==="installed"))){
      const name=[{drama3:"Drama 3",asr:"Faster Whisper",texture:l(saidGermanCopy["model-setup.image"],"Image"),reverb:"Reverb TTS",tiger:"TIGER DnR"}[job.kind],job.kind==="tiger"?"":job.variant].filter(Boolean).join(" · ");
      const index=pending.indexOf(job);
      const action=(op,title)=>button(title,()=>{
        if(["cancel","uninstall"].includes(op) && !window.confirm(name+"\n"+job.parent+"/"+job.folder+"\n"+
          (op==="uninstall"?l(saidGermanCopy["model-setup.delete_verified_model_files_"],"Delete verified model files?"):
            l(saidGermanCopy["model-setup.cancel_this_download_and_discard_its_partial_files_"],"Cancel this download and discard its partial files?"))))return;
        submit(null,{download:op,job:job.id,generation:data.queue_version});
      },{disabled:!!data.read_only || !!job.pausing && job.state==="installing"});
      nodes.push(el("div",{className:"stack queue-item"},
        el("strong",{},name+" · "+(words[job.state]||l(saidGermanCopy["model-setup.interrupted"],"Interrupted"))+" · "+formatBytes(job.total)),
        el("details",{},el("summary",{},l("Version ","Version ")+job.release.slice(0,12)+" · "+
          (job.current?l(saidGermanCopy["model-setup.catalogue_version"],"Catalogue version"):l(saidGermanCopy["model-setup.catalogue_changed"],"Catalogue changed"))),
          el("code",{},job.release),el("code",{},job.parent+"/"+job.folder)),
        el("div",{className:"row"},index>0 && action("up",l(saidGermanCopy["model-setup.move_up"],"Move up")),
          index>=0 && index<pending.length-1 && action("down",l(saidGermanCopy["model-setup.move_down"],"Move down")),
          job.state==="installed"?action("uninstall",l(saidGermanCopy["model-setup.uninstall"],"Uninstall")):[
            index<0 && job.state!=="installing" && action("retry",l(saidGermanCopy["model-setup.resume"],"Resume")),
            (job.state!=="installing" || job.done<job.total) && action("cancel",l(saidGermanCopy["model-setup.cancel"],"Cancel"))])));
    }
    queue.replaceChildren(...nodes);
  }
  const restored=el("div",{className:"path-restore stack",hidden:true});
  const message=el("div",{className:"setup-loading",role:"status"},t("modelSetup.loading"));
  const root=el("section",{className:"model-setup stack"},
    el("div",{className:"section-head"},el("h1",{},t("models")),el("a",{href:"#/inventory"},icon("inventory"),t("modelCheck"))),
    demo?el("p",{className:"agent-warning"},l(saidGermanCopy["model-setup.demo_no_download_or_changes_to_your_device_"],
      "Demo · No download or changes to your device.")):el("p",{},t("modelSetup.instructions")),
    !demo && session?.toolset && el("details",{open:session.toolset!=="studio"},
      el("summary",{},l("Installierte Werkzeuge","Installed tools")+" · "+({text:"1 Text",speech:l("2 Spracherkennung","2 Speech"),studio:"3 Studio"})[session.toolset]),
      el("p",{},l("Spiel vertonen? Studio enthält die Werkzeuge. Für Text brauchst du kein Sprachmodell. Für Aufnahmen wähle eine Spracherkennung und für neue KI-Stimmen ein Sprachmodell. Vorhandene Modelle kannst du direkt auswählen.",
        "Dubbing a game? Studio includes the tools. Text editing needs no voice model. Choose one recognizer for recordings and one voice model for generated speech. You can select existing models.")),
      el("p",{},l("Für lokale Übersetzungsvorschläge wähle Sprache oder Studio. Zum Wechseln SAID schließen und Choose-SAID.cmd im entpackten Ordner öffnen. Projekte bleiben erhalten.",
        "For local translation suggestions choose Speech or Studio. To switch, close SAID and open Choose-SAID.cmd in the extracted folder. Projects are kept."))),
    message,restored,queue,pause,hardware,advice,benchmark.panel,extra.panel,form,reverb,status,retry);
  if(!demo && !session?.model_setup?.read_only){
    root.insertBefore(speechPanel(l, data=>request("/api/drama-preview",data)),queue);
  }
  if(!demo){
    const source=el("input",{name:"profile-source",value:"folder"});
    const key=el("input",{name:"profile-key",maxLength:64});
    const pin=el("input",{name:"profile-pin",maxLength:64});
    const ids=el("input",{name:"profile-ids",value:"register:de-DE:dub:address"});
    const auto=el("input",{type:"checkbox",name:"profile-auto"});
    const feedback=el("p",{role:"status"});
    const fields=el("fieldset",{className:"stack"});
    const undo=button(l(saidGermanCopy["model-setup.roll_back"],"Roll back"),()=>run("rollback"));
    const panel=el("details",{className:"profile-sync"},el("summary",{},"SAID Profiles"),feedback,fields);
    let loaded=false,configured=false;
    const update=button(l("Jetzt aktualisieren","Update now"),()=>run("update"),{disabled:true});
    auto.onchange=()=>{
      if(configured)run("set_auto");
    };
    async function run(action){
      fields.disabled=true;
      feedback.textContent=l(saidGermanCopy["model-setup.checking_profiles_"],"Checking profiles …");
      try{
        const result=await request("/api/profile-sync",{action,source:source.value,key:key.value,pin:pin.value,ids:ids.value,auto:auto.checked});
        if(result.cancelled){
          feedback.textContent=l("Abgebrochen. Deine Eingaben bleiben erhalten.","Cancelled. Your entries are unchanged.");
          return;
        }
        auto.checked=result.enabled;key.value=result.key||"";
        configured=result.configured===true;
        update.disabled=!configured;
        if(result.source?.startsWith("https://"))source.value=result.source;
        undo.disabled=!result.rollback;
        if(result.items.length)ids.value=result.items.join(" ");
        if(result.enabled)pin.value="";
        feedback.textContent=result.items.length+" "+l(saidGermanCopy["model-setup.installed_2"],"installed")+" · "+(result.enabled?l(saidGermanCopy["model-setup.automatic"],"Automatic"):l(saidGermanCopy["model-setup.manual"],"Manual"))+" · "+result.release.slice(0,12)+(result.result==="failed"?l(saidGermanCopy["model-setup._last_check_failed"]," · Last check failed"):"");
        loaded=true;
      }catch{
        if(action==="set_auto")auto.checked=!auto.checked;
        feedback.textContent=l(saidGermanCopy["model-setup.check_source_signature_or_checksum_and_installed_pro"],"Check source, signature or checksum and installed profiles.");}
      finally{fields.disabled=false;}
    }
    panel.ontoggle=()=>{if(panel.open&&!loaded)run("status");};
    fields.append(el("label",{className:"inline"},auto,l(saidGermanCopy["model-setup.check_and_install_signed_updates_at_startup"],"Check and install signed updates at startup")),
      el("small",{},l(saidGermanCopy["model-setup.enter_a_local_path_or_keep_folder_to_choose_a_direct"],"Enter a local path or keep folder to choose a directory. Online enter the raw.githubusercontent.com URL through the branch. Verify the key separately.")),
      el("label",{},l(saidGermanCopy["model-setup.source"],"Source"),source),el("label",{},l(saidGermanCopy["model-setup.profile_ids"],"Profile IDs"),ids),
      el("label",{},"SHA-256 · SHA256SUMS",pin),el("label",{},l(saidGermanCopy["model-setup.ed25519_public_key"],"Ed25519 public key"),key),
      button(l(saidGermanCopy["model-setup.install_profiles"],"Install profiles"),()=>run("install")),update,undo);
    root.prepend(panel);
  }
  const variant=el("select",{"aria-label":l(saidGermanCopy["model-setup.drama_3_variant"],"Drama 3 variant"),onchange:describe});
  const detail=el("div",{className:"model-pin stack"});
  const names={q4:l(saidGermanCopy["model-setup.q4_standard_preview"],"Q4 · Standard preview"),q3:"Q3",q2:"Q2",
    "q4-compact":"Q4 · 4-bit Backbone","q4-f32":"Q4 · F32 Router","q4-bf16":"Q4 · F32 Router + BF16"};
  const pick=()=>pins.find(row=>row.id===variant.value);
  const description=el("p",{});
  const asrInfo=el("small",{className:"asr-preset"});
  function describe() {
    const pin=pick();
    if(!pin) return;
    description.textContent=pin.standard ?
      l(saidGermanCopy["model-setup.recommended_by_default_local_preview_builds_the_runt"],
        "Recommended. First local build requires CMake and a C++17 compiler.") :
      (["q4-speech","q5","q6","q8","f16"].includes(pin.id)?l("CPU und Vulkan verwenden die eigene C++-Laufzeit. Der erste Start braucht CMake und einen C++17-Compiler. ",
        "On CPU and Vulkan, SAID uses its own C++ runtime. First use requires CMake and a C++17 compiler. "):
        pin.label?l(saidGermanCopy["model-setup.for_speech_cpp_with_integrated_codec_"],"For speech.cpp with integrated codec. "):"")+
      l(saidGermanCopy["model-setup.preview_checks_the_selected_file_an_incompatible_cod"],
        "Preview checks the selected file. An incompatible codec stops the render.");
    detail.replaceChildren(el("strong",{},size(pin.size)+" · Hugging Face · "+pin.repository),description,
      el("details",{},el("summary",{},l(saidGermanCopy["model-setup.file_and_checksum"],"File and checksum")),
        el("code",{},pin.filename),el("code",{},"SHA-256 · "+pin.sha256),el("code",{},"Revision · "+pin.revision)));
    inputs.drama3.start.textContent=l(saidGermanCopy["model-setup.download_drama_3"],"Download Drama 3")+" · "+size(pin.size);
  }
  const speech=el("div",{className:"speech-models stack"});
  const parakeet=el("input",{type:"text",autocomplete:"off",spellcheck:false,placeholder:l(saidGermanCopy["model-setup.local_model_folder"],"Local model folder")});
  const parakeetState=el("small",{className:"muted"});
  const pathHelp=el("small");
  const languageList=el("details",{hidden:true});
  const primary=el("fieldset",{className:"parakeet-card",hidden:true},
    el("legend",{},icon("takes"),"Parakeet v3"),
    el("p",{className:"parakeet-route"}),languageList,
    el("label",{},l(saidGermanCopy["model-setup.model_folder_or_nemo_file"],"Model folder or .nemo file"),parakeet),parakeetState,
    el("p",{},pathHelp));
  const whisperTitle=el("span");
  const whisperHint=el("p");
  const parakeetNote=el("small",{role:"status"});
  primary.append(parakeetNote);
  let parakeetDir;
  function showState(input) {
    input.modelState.textContent=input.existing.value.trim()!==input.saved ?
      l(saidGermanCopy["model-setup.path_changed_not_saved_or_checked_yet_"],"Path changed. Not saved or checked yet.") : input.state;
  }
  function bindState(id,input,row) {
    input.saved=row.existing??"";
    input.state=(demo?"Demo · ":"")+speechStatus(t,id,row);
    input.existing.oninput=()=>showState(input);
    showState(input);
  }
  for(const id of modelIds) {
    const drama=id==="drama3";
    const existing=el("input",{type:"text",autocomplete:"off",spellcheck:false});
    const installDir=el("input",{type:"text",autocomplete:"off",spellcheck:false,
      placeholder:l(saidGermanCopy["model-setup.local_folder"],"Local folder")});
    const modelState=el("small",{className:"muted"});
    const progress=el("progress",{hidden:true,"aria-label":t("modelSetup."+id)});
    const outcome=el("div",{role:"status",className:"model-outcome"});
    const choose=button(drama?l(saidGermanCopy["model-setup.use_q4_path"],"Use Q4 path"):t("modelSetup.asrChoose"),()=>{
      existing.value=inputs[id].path;
      showState(inputs[id]);
      existing.focus();
      status.textContent=l(saidGermanCopy["model-setup.path_copied_save_below_to_activate_"],"Path copied. Save below to activate.");
    },{hidden:true});
    const start=button(t(drama?"modelSetup.install":"modelSetup.asrInstall"),()=>review(id),{hidden:true,className:"get-model"});
    const check=button(l(saidGermanCopy["model-setup.check_model_files"],"Check model files"),()=>{
      const source=existing.value.trim();
      if(drama && source.toLowerCase().endsWith(".gguf")){
        submit(null,{inspect:"drama3",existing:source,parent:null,verify:true,variant:"local"},outcome);
        return;
      }
      inspect(id,drama?pick():asr,installDir.value.trim()||suggested,outcome,source||null);
    },{hidden:true,className:"check-model"});
    const useDefault=button([icon("projects"),l(saidGermanCopy["model-setup.use_said_folder"],"Use SAID folder")],()=>{
      installDir.value=suggested;
      installDir.focus();
      outcome.textContent=l(saidGermanCopy["model-setup.suggested_folder_download_has_not_started_"],"Suggested folder. Download has not started.");
    },{hidden:true,className:"default-folder"});
    const card=el("fieldset",{className:"setup-card"},
      el("legend",{},icon(drama?"brand":"takes"),drama?t("modelSetup."+id):whisperTitle),
      drama ? el("p",{},l(saidGermanCopy["model-setup.creates_spoken_dialogue_from_text_"],"Creates spoken dialogue from text.")) : whisperHint,
      el("label",{},t("modelSetup.existing"),existing),modelState,
      el("div",{className:"download-options stack"},drama?[variant,detail]:asrInfo,
        el("label",{},t("modelSetup.destination"),installDir),useDefault,check,start,progress,outcome,choose));
    if(drama) fields.append(card);
    else {speech.append(primary,card);fields.append(speech);}
    inputs[id]={existing,installDir,modelState,start,progress,outcome,choose,useDefault,check};
  }
  fields.append(el("small",{},l(saidGermanCopy["model-setup.saving_affects_all_projects_downloads_leave_active_m"],
    "Saving affects all projects. Downloads leave active models unchanged.")),save);
  form.onsubmit=event=>{event.preventDefault();submit(null);};
  function controls() {
    fields.disabled=busy || revision===undefined || readOnly || stale;
    save.disabled=running;
    auto.disabled=precision.disabled=destination.disabled=reverbStart.disabled=fields.disabled || scanning;
    extra.lock(fields.disabled);
    benchmark.lock(fields.disabled || running || scanning || !!demo);
    save.hidden=readOnly;
    retry.hidden=!stale && revision!==undefined;
  }
  function checkMessage(job) {
    return fileCheckMessage(job,l);
  }
  async function inspect(id,pin,parent,feedback,existing=null,details=null) {
    const texture=id==="texture", variant=id==="asr"?null:pin.id;
    const action={inspect:id,variant,parent:existing?null:parent,existing};
    const label=texture?pin.name:id==="reverb"?"Reverb TTS · "+variant.toUpperCase():id==="drama3"?"Drama 3 · "+(pin.label||names[pin.id]||pin.id):speechName(t,id,inputs);
    const target=el("code",{},existing||parent);
    const message=el("p",{role:"status"},l(saidGermanCopy["model-setup.checking_destination_"],"Checking destination …"));
    const accept=button(l(saidGermanCopy["model-setup.please_wait"],"Please wait"),()=>{}, {className:"primary",disabled:true});
    const dialog=el("dialog",{className:"download-review","aria-label":label,onclose:()=>dialog.remove()},
      el("div",{className:"stack"},el("h2",{},label),
        el("strong",{},pin.repository+" · "+formatBytes(pin.size??pin.bytes??pin.files.reduce((sum,f)=>sum+f.size,0))),
        el("code",{},pin.filename||pin.revision),target,details,
        id==="reverb" && el("small",{},l(saidGermanCopy["model-setup.cc_by_nc_4_0_model_files_only_no_runtime_or_decoder_"],
          "CC BY-NC 4.0 · Model files only, no runtime or decoder.")),message,
        el("div",{className:"row"},button(l(saidGermanCopy["model-setup.cancel"],"Cancel"),()=>dialog.close()),accept)));
    document.body.append(dialog);
    dialog.showModal();
    const version=revision;
    try {
      const plan=existing?null:await request(endpoint,{revision,...action,verify:false});
      if(!dialog.open || !root.isConnected) return;
      if(plan) target.textContent=plan.target;
      const verify=!!existing || plan.occupied;
      const space=plan?formatBytes(plan.free)+l(saidGermanCopy["model-setup._free_"]," free. "):"";
      if(!verify && !plan.partial && plan.free<plan.bytes) {
        message.textContent=space+l(saidGermanCopy["model-setup.choose_a_folder_with_more_free_space_"],"Choose a folder with more free space.");
        return;
      }
      message.textContent=space+(verify?
        l(saidGermanCopy["model-setup.compare_local_files_with_this_version_no_downloads_o"],
          "Compare local files with this version. No downloads or changes."):
        (plan.partial?l(saidGermanCopy["model-setup.partial_download_found_said_will_check_whether_it_ca"],
          "Partial download found. SAID will check whether it can resume. "):"")+
        l(saidGermanCopy["model-setup.said_downloads_from_the_provider_and_verifies_files_"],
          "SAID downloads from the provider and verifies files. The active selection stays unchanged."));
      accept.textContent=verify?l(saidGermanCopy["model-setup.compare_checksums"],"Compare checksums"):running?
        l(saidGermanCopy["model-setup.add_to_queue"],"Add to queue"):l(saidGermanCopy["model-setup.download_now"],"Download now");
      accept.disabled=false;
      accept.onclick=()=>{
        dialog.close();
        if(!root.isConnected || version!==revision) {feedback.textContent=t("modelSetup.changed");return;}
        if(verify) submit(null,{...action,verify:true},feedback);
        else if(texture || id==="reverb") submit(null,{install:id,variant,parent},feedback);
        else {
          if(id==="drama3" && pick()?.id!==variant) return;
          inputs[id].installDir.value=parent;
          submit(id);
        }
      };
    } catch(error) {
      message.textContent=error.message==="model_setup_changed"?t("modelSetup.changed"):
        error.message==="model_install_running"?l(saidGermanCopy["model-setup.an_installation_or_benchmark_is_running_"],"An installation or benchmark is running."):
        l(saidGermanCopy["model-setup.folder_unavailable_check_your_local_path_and_permiss"],
          "Folder unavailable. Check your local path and permissions.");
    }
  }
  function review(id) {
    const input=inputs[id];
    const parent=input.installDir.value.trim();
    if(!parent) {
      input.outcome.textContent=t("modelSetup.destinationRequired");
      input.installDir.focus();
      return;
    }
    const pin=id==="drama3"?pick():asr;
    if(canCheck) return inspect(id,pin,parent,input.outcome);
    const dialog=el("dialog",{className:"download-review","aria-label":t("modelSetup."+id),onclose:()=>dialog.remove()},
      el("div",{className:"stack"},el("h2",{},t("modelSetup."+id)),
        el("strong",{},size(pin.size??pin.bytes)+" · Hugging Face · "+pin.repository),
        el("code",{},pin.filename || pin.folder),
        el("small",{},l(saidGermanCopy["model-setup.new_subfolder"],"New subfolder")),el("code",{},parent.replace(/[\\/]+$/,"")+"/"+pin.folder),
        el("p",{},demo?l(saidGermanCopy["model-setup.simulation_only_nothing_will_download_"],"Simulation only. Nothing will download."):
          l(saidGermanCopy["model-setup.said_downloads_from_hugging_face_and_verifies_checks"],
            "SAID downloads from Hugging Face and verifies checksums. Existing models are kept.")),
        el("div",{className:"row"},button(l(saidGermanCopy["model-setup.cancel"],"Cancel"),()=>dialog.close()),
          button(demo?l(saidGermanCopy["model-setup.simulate_download"],"Simulate download"):l(saidGermanCopy["model-setup.download_now"],"Download now"),()=>{
            dialog.close();
            if(demo) {
              input.outcome.textContent=l(saidGermanCopy["model-setup.demo_no_files_written_"],"Demo · No files written.");
              return;
            }
            submit(id);
          },{className:"primary"}))));
    document.body.append(dialog);
    dialog.showModal();
  }
  function showJob(id,job,populate) {
    const input=inputs[id];
    const drama=id==="drama3";
    const active=job?.state==="installing";
    input.progress.hidden=!active;
    input.choose.hidden=readOnly || !["installed","checked"].includes(job?.state) || (drama && job.variant!=="q4");
    if(!job || job.state==="idle"){
      if(input.path){input.path=null;input.outcome.textContent="";}
      return;
    }
    if(populate && job.parent) input.installDir.value=job.parent;
    input.path=job.path;
    if(drama && job.state!=="installing"){
      const fingerprint=[job.state,job.path,job.variant,job.model_sha256].join("|");
      if(input.lastBenchmark!==fingerprint) benchmark.finished(job);
      input.lastBenchmark=fingerprint;
    }
    if(active) input.lastBenchmark=null;
    if(job.checking || job.state==="identified" || job.state==="check_stale") {
      input.progress.removeAttribute("value");
      input.outcome.textContent=checkMessage(job);
      if(drama && job.state==="identified" && !input.selectionSaved)
        input.outcome.append(el("p",{},l("Nur für diese Sitzung geprüft. Für den nächsten Start den Dateipfad eintragen und „Modellpfade speichern“ wählen.",
          "Checked for this session. To use it after restarting, enter the file path and save model paths.")));
      return;
    }
    if(active) {
      input.progress.max=job.total;
      input.progress.value=job.done;
      input.outcome.textContent=job.done===job.total ? l(saidGermanCopy["model-setup.verifying_files_"],"Verifying files …") :
        Math.floor(job.done/job.total*100)+" % · "+size(job.done)+" / "+size(job.total);
    } else if(job.state==="installed") {
      input.outcome.textContent=(drama?l(saidGermanCopy["model-setup.verified_and_stored"],"Verified and stored"):t("modelSetup.asr.installed"))+" · "+job.path;
    } else if(job.state==="paused") {
      status.textContent="";
      input.progress.hidden=false;
      input.progress.max=job.total;
      input.progress.value=job.done;
      input.outcome.textContent=l(saidGermanCopy["model-setup.paused_download_the_same_variant_into_the_same_folde"],
        "Paused. Download the same variant into the same folder to resume.");
    } else if(job.state==="resume") {
      input.outcome.textContent=l(saidGermanCopy["model-setup.resume_unavailable_choose_a_new_folder_"],
        "Resume unavailable. Choose a new folder.");
    } else {
      input.outcome.textContent=t("modelSetup.asr."+job.state)+(drama && job.state==="failed"?
        l(saidGermanCopy["model-setup._retry_in_this_folder_to_resume_"]," Retry in this folder to resume."):"");
    }
  }
  // Keep only changed path strings in memory for this UI session. Never replay a write.
  const paths=new Map(), conflicts=new Map();
  function trackPaths(data) {
    paths.clear();
    function add(group,id,saved,existing,dir,name) {
      for(const [key,input] of [["existing",existing],["install_dir",dir]]) {
        if(input) paths.set(JSON.stringify([group,id,key]),{input,base:saved?.[key]??"",name});
      }
    }
    for(const id of speechIds(data.models)){
      const row=inputs[id];
      add("speech",id,data.models[id],row.existing,row.installDir,speechName(t,id,data.models));
    }
    for(const [id,existing,dir,name] of extra.paths()) add("texture",id,data.texture_paths?.[id],existing,dir,name);
  }
  root.keepPaths=()=>{
    if(!session || demo || readOnly || !paths.size) return;
    const changes=new Map(conflicts);
    for(const [key,{input,base,name}] of paths){
      if(input.value.trim()!==base) changes.set(key,{base,name,value:input.value});
    }
    if(changes.size) pathDrafts.set(session,changes);
    else pathDrafts.delete(session);
  };
  function recoverPaths(){
    const saved=pathDrafts.get(session);
    if(!saved || readOnly || demo) return;
    const rows=[];
    for(const [key,{base,value,name}] of saved) {
      const current=paths.get(key);
      if(!current || current.base===value.trim()) continue;
      const {input}=current;
      const conflict=current.base!==base;
      const show=()=>{
        for(let node=input.parentElement;node;node=node.parentElement)
          if(node.tagName==="DETAILS") node.open=true;
        input.focus();
        input.scrollIntoView({block:"center"});
      };
      if(conflict) {
        conflicts.set(key,{base,value,name});
        input.addEventListener("input",()=>conflicts.delete(key),{once:true});
      } else {
        input.value=value;
        input.dispatchEvent(new Event("input"));
      }
      const label=JSON.parse(key)[2]==="existing"?t("modelSetup.existing"):t("modelSetup.destination");
      rows.push(el("div",{className:"stack"},
        button([icon("projects"),name+" · "+label],show),
        conflict && el("small",{},l(saidGermanCopy["model-setup.changed_elsewhere_the_current_path_is_kept_previous_"],
          "Changed elsewhere. The current path is kept. Previous draft · "),el("code",{},value||l(saidGermanCopy["model-setup.empty"],"empty")))));
    }
    restored.hidden=!rows.length;
    restored.replaceChildren(el("strong",{},l(saidGermanCopy["model-setup.unsaved_paths_from_this_tab"],"Unsaved paths from this tab")),...rows);
  }
  const observedJobs=new Map();
  function show(data,populate) {
    clearTimeout(timer);
    readOnly=data.read_only;
    if(!populate && revision!==data.revision && !busy) {
      stale=true;
      status.textContent=t("modelSetup.changed");
      controls();
      return;
    }
    revision=data.revision;
    benchmark.modelCheck(data.models.drama3.state==="checking");
    showQueue(data);
    if(populate && session?.reviewSpeechDownload){
      delete session.reviewSpeechDownload;
      if(!demo && !readOnly && data.installation_supported.includes("asr") && data.asr_preset){
        queueMicrotask(()=>{
          if(!root.isConnected)return;
          if(data.download_queue?.some(job=>job.kind==="asr")){
            queue.scrollIntoView({block:"center"});
          }else{
            if(!inputs.asr.installDir.value)inputs.asr.installDir.value=suggested;
            review("asr");
          }
        });
      }
    }
    canCheck=!!data.model_check && !demo && !readOnly;
    for(const key of ["drama_install","asr_install","texture_install","reverb_install"]){
      const state=data[key]?.state;
      if(observedJobs.get(key)==="installing" && root.isConnected){
        if(state==="installed") signal("done");
        else if(state==="failed") signal("error");
      }
      observedJobs.set(key,state);
    }
    const first=data.models.parakeet;
    primary.hidden=!first;
    primary.querySelector(".parakeet-route").textContent=first?.adapter_available===false ?
      l(saidGermanCopy["model-setup.the_parakeet_adapter_is_missing_choose_faster_whispe"],
        "The Parakeet adapter is missing. Choose Faster Whisper. A model path alone is insufficient.") :
      l(saidGermanCopy["model-setup.said_uses_parakeet_v3_first_for_25_supported_source_"],
        "SAID uses Parakeet v3 first for 25 supported source languages.");
    parakeet.disabled=!first || first.adapter_available===false;
    if(first) {
      pathHelp.textContent=readOnly ? l(saidGermanCopy["model-setup.read_only_model_paths_are_locked_in_this_session_"],
        "Read only. Model paths are locked in this session.") :
        l(saidGermanCopy["model-setup.want_just_one_model_clear_the_other_asr_path_and_sav"],
          "Want just one model? Clear the other ASR path and save. Files stay in place.");
      languageList.hidden=!Array.isArray(first.languages) || !first.languages.length;
      if(!languageList.hidden) languageList.replaceChildren(el("summary",{},l(saidGermanCopy["model-setup.supported_languages"],"Supported languages")),
        el("small",{},first.languages.map(code=>languageName(code)).sort((a,b)=>a.localeCompare(b)).join(", ")));
      inputs.parakeet={existing:parakeet,outcome:parakeetNote,modelState:parakeetState};
      if(populate) {
        parakeet.value=first.existing??"";
        parakeetDir=first.install_dir??null;
        parakeetNote.textContent="";
      }
      bindState("parakeet",inputs.parakeet,first);
    } else delete inputs.parakeet;
    whisperTitle.textContent=first ? "Faster Whisper" : t("modelSetup.asr");
    whisperHint.textContent=first ? l(saidGermanCopy["model-setup.with_a_local_path_faster_whisper_handles_other_langu"],
      "With a local path, Faster Whisper handles other languages and double-checks unclear passages. It runs alone without Parakeet. We recommend large-v3 for checks. Small also works. Review differences against the original.") :
      l(saidGermanCopy["model-setup.transcribes_a_dialogue_track_optional_if_you_already"],
        "Transcribes a dialogue track. Optional if you already have text.");
    const hw=data.hardware;
    hardware.textContent=[hw.summary,hw.physical_cores && hw.physical_cores+l(saidGermanCopy["model-setup._cpu_cores"]," CPU cores"),
      hw.ram_mib && formatBytes(hw.ram_mib*1048576)+" RAM",
      hw.vram_mib && formatBytes(hw.vram_mib*1048576)+" VRAM"].filter(Boolean).join(" · ");
    const rev=data.reverb_install;
    advice.hidden=reverb.hidden=!canCheck || !data.reverb_presets?.length || !data.installation_supported.length;
    if(!advice.hidden) {
      reverbPins=data.reverb_presets;
      if(populate) {
        precision.replaceChildren(...reverbPins.map(p=>el("option",{value:p.id},p.id.toUpperCase()+" · "+formatBytes(p.bytes))));
        precision.value=rev?.variant||hw.precision;
        destination.value=rev?.parent||data.suggested_folder||"";
        if(rev && rev.state!=="idle") reverb.open=true;
      }
      const drama=hw.suggestion==="drama3";
      recommended=drama?"drama3":hw.precision;
      const ready=data.speech_runtime?.[drama?"standard":"fast"];
      auto.hidden=hw.suggestion==="unknown" || ready;
      suggestion.textContent=hw.suggestion==="unknown"?l(saidGermanCopy["model-setup.ram_unknown_select_manually_"],"RAM unknown. Select manually."):
        (drama?l(saidGermanCopy["model-setup.drama_3_q4_fits_in_ram_with_estimated_headroom_the_g"],
          "Drama 3 Q4 fits in RAM with estimated headroom. The GPU can handle part of the work."):
          "Reverb TTS "+hw.precision.toUpperCase()+l(saidGermanCopy["model-setup._needs_less_memory_"]," needs less memory. ")+
          (!hw.vram_mib?l(saidGermanCopy["model-setup.no_cuda_gpu_confirmed_"],"No CUDA GPU confirmed."):
          l(saidGermanCopy["model-setup.limited_ram_headroom_for_drama_3_q4_"],"Limited RAM headroom for Drama 3 Q4.")))+
        (ready?l(saidGermanCopy["model-setup._runtime_available_"]," Runtime available."):
          l(saidGermanCopy["model-setup._runtime_unconfirmed_this_is_a_hardware_estimate_"],
            " Runtime unconfirmed. This is a hardware estimate."));
      feedback.textContent=reverbMessage(rev,l,t);
    }
    if(populate) {
      suggested=data.suggested_folder;
      pins=data.drama_presets || [];
      asr=data.asr_preset;
      if(asr) inputs.asr.start.textContent=/small$/i.test(asr.repository) ? t("modelSetup.asrInstall") :
        asr.repository.split("/").pop()+" · "+l(saidGermanCopy["model-setup.download_and_install"],"Download and install");
      variant.replaceChildren(...pins.map(row=>el("option",{value:row.id},(row.label||names[row.id]||row.id.toUpperCase())+" · "+size(row.size))));
      variant.value=pins.some(p=>p.id===data.drama_install?.variant)?data.drama_install.variant:"q4";
      describe();
      if(asr) asrInfo.replaceChildren(el("strong",{},size(asr.bytes)+" · Hugging Face · "+asr.repository),
        el("p",{},t("modelSetup.asrHint")),
        el("details",{},el("summary",{},l(saidGermanCopy["model-setup.files_and_checksums"],"Files and checksums")),
          el("code",{},"Revision · "+asr.revision),el("code",{},asr.folder),
          asr.files.map(file=>el("code",{},file.filename+" · "+file.sha256))));
    }
    for(const id of modelIds) {
      const row=data.models[id], input=inputs[id];
      if(populate) {
        input.existing.value=row.existing??"";
        input.installDir.value=row.install_dir??"";
      }
      input.useDefault.hidden=readOnly || !suggested;
      input.check.hidden=!canCheck || !(id==="drama3"?pins.length:asr);
      bindState(id,input,row);
      input.start.hidden=readOnly || !data.installation_supported.includes(id) || !(id==="drama3"?pins.length:asr);
      input.selectionSaved=data.drama_selection_saved;
      showJob(id,id==="drama3"?data.drama_install:data.asr_install,populate);
    }
    extra.show(data,populate);
    trackPaths(data);
    const current=[data.drama_install,data.asr_install,data.texture_install,rev].find(job=>job?.state==="installing");
    pause.hidden=readOnly || !current?.id || current.done>=current.total;
    pause.job=current?.id;
    pause.disabled=!!current?.pausing;
    scanning=data.model_scan?.state==="scanning";
    for(const id of modelIds) inputs[id].start.disabled=scanning;
    running=[data.asr_install,data.drama_install,data.texture_install,rev].some(job=>job?.state==="installing");
    if(running || scanning || data.models.drama3.state==="checking") timer=setTimeout(()=>load(false),1000);
    controls();
  }
  async function load(populate) {
    if(!root.isConnected) return;
    const token=++serial;
    try {
      const data=demo?demoSetup(demo):await request(endpoint);
      if(token!==serial || !root.isConnected || busy || (revision!==undefined && data.revision<revision)) return;
      stale=false;
      show(data,populate);
      if(populate) {
        message.hidden=true;
        status.textContent="";
        recoverPaths();
      }
    } catch {
      if(token===serial && root.isConnected) {
        message.hidden=true;
        status.textContent=t("modelSetup.loadError");
        retry.hidden=false;
        if(running || scanning) timer=setTimeout(()=>load(false),2000);
      }
    }
  }
  async function submit(which,payload,feedback) {
    if(fields.disabled || (which && inputs[which].start.hidden)) return;
    if(demo) {status.textContent=l(saidGermanCopy["model-setup.demo_nothing_saved_"],"Demo · Nothing saved.");return;}
    busy=true;
    serial++;
    if(feedback && payload?.variant!=="local") feedback.textContent="";
    controls();
    clearTimeout(timer);
    status.textContent=t("modelSetup.saving");
    const models=Object.fromEntries(modelIds.map(id=>[id,{
      existing:inputs[id].existing.value.trim()||null,install_dir:inputs[id].installDir.value.trim()||null
    }]));
    if(!primary.hidden) models.parakeet={existing:parakeet.value.trim()||null,install_dir:parakeetDir};
    try {
      const data=await request(endpoint,payload?{revision,...payload}:{models,install:which,revision,...(which==="drama3"?{variant:variant.value}:{})});
      if(!root.isConnected) return;
      show(data,false);
      if(!which && !payload) signal("stage");
      status.textContent=which||payload?"":t("modelSetup.saved");
      if(!which && !payload) parakeetNote.textContent="";
      if(!which && (!payload || payload.texture)) {
        root.keepPaths();
        restored.hidden=true;
        recoverPaths();
      }
      if(payload?.texture) feedback.textContent=t("modelSetup.saved")+" · "+(data.texture_presets?.find(pin=>pin.id===payload.texture)?.name || payload.texture);
    } catch(error) {
      if(root.isConnected) signal("error");
      stale=error.message==="model_setup_changed";
      const message=["model_install_occupied","model_install_running"].includes(error.message)?t("modelSetup.asr.occupied"):
        t(stale?"modelSetup.changed":error.message==="model_install_location_required"?"modelSetup.destinationRequired":"modelSetup.saveError");
      status.textContent=payload?.download && !stale?l(saidGermanCopy["model-setup.action_unavailable_check_whether_the_model_is_select"],
        "Action unavailable. Check whether the model is selected, modified or in use."):message;
      if(payload?.download){queueKey=null;setTimeout(()=>load(false),500);}
      if(which) inputs[which].outcome.textContent=message;
      if(feedback) feedback.textContent=payload.scan && !stale ?
        l(saidGermanCopy["model-setup.search_unavailable_check_local_folders_and_permissio"],"Search unavailable. Check local folders and permissions.") : message;
      if(scanning && !stale) timer=setTimeout(()=>load(false),1500);
    } finally {
      busy=false;
      controls();
      if(!which && !payload && root.isConnected && getComputedStyle(save).position==="fixed")
        status.scrollIntoView({block:"nearest"});
    }
  }
  if(!demo && !session.paired_device){
    const panel=el("section",{className:"media-dependencies stack",hidden:true},
      el("h3",{},l(saidGermanCopy["model-setup.voice_and_media"],"Voice and media")));
    const rows={};
    const labels={lava:"LavaSR v2 · "+l(saidGermanCopy["model-setup.default"],"Default")+" · 56 MB",
      media:"FFmpeg + FFprobe · 119 MB",moss:"MOSS · "+l(saidGermanCopy["model-setup.optional_439_mb_plus_runtime"],"Optional · 439 MB plus runtime")};
    const states={ready:l(saidGermanCopy["model-setup.ready"],"Ready"),queued:l(saidGermanCopy["model-setup.queued"],"Queued"),installing:l(saidGermanCopy["model-setup.installing_"],"Installing …"),
      failed:l(saidGermanCopy["model-setup.setup_failed_check_connection_and_disk_space_"],"Setup failed. Check connection and disk space."),
      missing:l(saidGermanCopy["model-setup.not_installed"],"Not installed")};
    let timer,sequence=0;
    async function refresh(action){
      clearTimeout(timer);
      const n=++sequence;
      try{
        const {dependencies,offline,progress}=await request("/api/lifecycle",{action});
        if(n!==sequence || !root.isConnected)return;
        panel.hidden=false;
        for(const [key,row] of Object.entries(rows)){
          const value=dependencies[key];
          const percent=progress?.[key];
          row.status.textContent=value!=="installing"?states[value]:
            percent==="runtime"?l(saidGermanCopy["model-setup.installing_cpu_runtime_"],"Installing CPU runtime …"):
            Number.isInteger(percent)?states[value]+" "+percent+" %":states[value];
          row.install.hidden=offline || !["missing","failed"].includes(value);
          row.install.disabled=false;
        }
        if(Object.values(dependencies).some(v=>v==="queued"||v==="installing"))
          timer=setTimeout(()=>{if(root.isConnected)refresh("dependencies");},1600);
      }catch{
        if(rows[action]){
          rows[action].install.disabled=false;
          rows[action].status.textContent=states.failed;
        }
      }
    }
    for(const [key,label] of Object.entries(labels)){
      const status=el("small",{role:"status",id:"dependency-"+key});
      const install=button(l(saidGermanCopy["model-setup.install"],"Install"),()=>{
        install.disabled=true;
        refresh(key);
      },{id:"install-"+key});
      rows[key]={status,install};
      panel.append(el("div",{className:"inline"},el("strong",{},label),status,install));
    }
    root.insertBefore(panel,message);
    queueMicrotask(()=>refresh("dependencies"));
  }
  queueMicrotask(()=>load(true));
  return root;
}

export function modelInventory({t, request, session, sandbox, openBenchmark}) {
  const l = (de, en) => document.documentElement.lang === "de" ? de : en;
  const refresh = button([icon("rerender"), t("bibleReload")], load);
  const items = el("div", {className:"model-cards"});
  const status = el("p", {role:"status"});
  const root = el("section", {className:"stack model-inventory"},
    el("div", {className:"section-head"}, el("h1", {}, t("modelCheck")),
      el("div", {className:"row"}, refresh,
        openBenchmark && (session.demo_models || (!sandbox && session.model_setup)) &&
        button([icon("levelmatch"),"Benchmark"],openBenchmark),
        (session.demo_models || (!sandbox && session.model_setup)) &&
        el("a", {href:"#/models"}, icon("models"), t("models")))),
    el("p", {className:sandbox ? "agent-warning" : "muted"}, sandbox ?
      l(saidGermanCopy["model-setup.sandbox_mock_examples_no_local_files_inspected_"], "Sandbox · Mock examples. No local files inspected.") :
      l(saidGermanCopy["model-setup.only_sources_registered_with_said_a_stored_path_does"],
        "Only sources registered with SAID. A stored path does not verify the runtime.")), status, items);
  const line = (label, value) => value && el("div", {className:"model-line"}, el("small", {}, label),
    el("code", {}, String(value)));
  const resultLine = job => {
    if(job?.state==="installed") return line(l(saidGermanCopy["model-setup.new_installation"],"New installation"),job.path);
    if(job?.checking || job?.state?.startsWith("check"))
      return line(l(saidGermanCopy["model-setup.file_check"],"File check"),fileCheckMessage(job,l));
  };
  const card = (name, symbol, ...nodes) => el("article", {className:"stack"},
    el("h2", {}, icon(symbol), name), nodes);
  async function load() {
    refresh.disabled = true;
    items.replaceChildren();
    status.textContent = t("modelSetup.loading");
    try {
      const data = sandbox ? {setup:demoSetup(session.demo_models), voices:[{root:"demo/voices", total:2, names:["Hafen A","Hafen B"]}]} : await request("/api/model-inventory");
      if (!root.isConnected) return;
      const setup = data.setup;
      status.textContent = sandbox ? "" : setup?.hardware?.summary || "";
      for (const id of speechIds(setup?.models)) {
        const row = setup?.models[id];
        const drama = id === "drama3";
        if (id==="parakeet") {
          items.append(card(speechName(t,id,setup.models),"takes",el("strong",{},(sandbox?"Demo · ":"")+speechStatus(t,id,row)),
            line(l(saidGermanCopy["model-setup.use"],"Use"),speechRoute(setup.models)),
            line(l(saidGermanCopy["model-setup.detected"],"Detected"),row.resolved),line("Runtime",row.runtime),
            row.existing!==row.resolved && line(t("modelSetup.existing"),row.existing)));
          continue;
        }
        const preset = drama ? row?.preset : setup?.asr_preset?.repository;
        items.append(card(speechName(t,id,setup?.models), drama ? "brand" : "takes",
          el("strong", {}, row ? (sandbox?"Demo · ":"")+t("modelSetup.state." + row.state) : t("alphaUnmeasured")),
          line(l(saidGermanCopy["model-setup.use"], "Use"), drama ? l(saidGermanCopy["model-setup.speech_synthesis_standard"], "Speech synthesis · Standard") :
            setup?.models.parakeet ? l(saidGermanCopy["model-setup.other_languages_and_second_pass_cpu_review_differenc"],"Other languages and second pass · CPU · Review differences manually") :
            l(saidGermanCopy["model-setup.dialogue_import_faster_whisper_cpu_int8"], "Dialogue import · Faster-Whisper · CPU · int8")),
          line(l(saidGermanCopy["model-setup.detected"], "Detected"), row?.resolved), line("Runtime", row?.runtime),
          row?.existing !== row?.resolved && line(t("modelSetup.existing"), row?.existing),
          line(t("modelSetup.destination"), row?.install_dir),
          line(l(saidGermanCopy["model-setup.install_preset"], "Install preset"), preset),
          drama && data.presets && ["standard", "fast"].map(key =>
            line(t(key === "standard" ? "alphaStandard" : "alphaFast"),
              t(({available:"alphaAvailable",unavailable:"alphaUnavailable"})[data.presets[key]] || "alphaUnmeasured"))),
          resultLine(drama?setup?.drama_install:setup?.asr_install)));
      }
      if(setup?.reverb_presets?.length) {
        const job=setup.reverb_install;
        items.append(card("Reverb TTS","brand",
          el("strong",{},setup.speech_runtime?.fast?l(saidGermanCopy["model-setup.runtime_available"],"Runtime available"):
            l(saidGermanCopy["model-setup.host_with_decoder_unconfirmed"],"Host with decoder unconfirmed")),
          line(l(saidGermanCopy["model-setup.license"],"License"),setup.reverb_presets[0].license),
          line(l(saidGermanCopy["model-setup.model_files"],"Model files"),reverbMessage(job,l,t) ||
            l(saidGermanCopy["model-setup.not_checked_in_this_session_"],"Not checked in this session."))));
      }
      for(const pin of setup?.texture_presets??[]) {
        const paths=setup.texture_paths?.[pin.id];
        items.append(card(pin.name,"texture",el("strong",{},taskName(pin.task,l)),
          line(t("modelSetup.existing"),paths?.existing||l(saidGermanCopy["model-setup.no_path_saved"],"No path saved")),
          line(t("modelSetup.destination"),paths?.install_dir),
          setup.texture_install?.variant===pin.id && resultLine(setup.texture_install)));
      }
      items.append(card(l(saidGermanCopy["model-setup.voice_models"], "Voice models"), "people", !data.voices.length && t("gamesCastHint"),
        data.voices.map(row => el("details", {}, el("summary", {}, row.root),
          row.error ? t("modelSetup.loadError") : [
            el("small", {}, row.total + l(saidGermanCopy["model-setup._candidates_up_to_100_names_with_weights"], " candidates · up to 100 names with weights")),
            el("div", {className:"tool-names"}, row.names.map(name => el("code", {}, name)))]))));
      items.append(card(t("assistantTitle"), "assistant",
        session.assistant?.providers?.map(row => el("p", {}, row.label)) || t("assistantUnavailable"),
        el("small", {}, l(saidGermanCopy["model-setup.chat_is_project_bound_external_mcp_clients_are_confi"],
          "Chat is project-bound. External MCP clients are configured separately."))));
    } catch { status.textContent = t("modelSetup.loadError"); }
    finally { refresh.disabled = false; }
  }
  queueMicrotask(load);
  return root;
}

import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button,el,field} from "./dom.js";

export function dash2Panel(ws,request,l) {
  const box=el("details",{className:"xa-panel"},
    el("summary",{},l(saidGermanCopy["dash2.dash_2_voice_patch_and_game_launch"],"DASH 2 · Voice patch and game launch")));
  const form=el("fieldset",{className:"io-controls stack"});
  const status=el("p",{role:"status"});
  box.append(form,status);
  let disc, selection=[], ticket;
  const call=(action,args={})=>request("/api/disc/dash2",{action,workspace:ws.id,
    ...(action==="list"?{}:{revision:disc.revision}),...args});
  const messages={
    play_runtime:l(saidGermanCopy["dash2.local_pcsx_redux_installation_missing_or_different_f"],"Local PCSX-Redux installation missing or different from the verified version."),
    play_patch:l(saidGermanCopy["dash2.patch_or_test_files_changed_check_the_voice_patch_ag"],"Patch or test files changed. Check the voice patch again."),
    play_failed:l(saidGermanCopy["dash2.could_not_launch_pcsx_redux_check_your_installation_"],"Could not launch PCSX-Redux. Check your installation."),
    play_running:l(saidGermanCopy["dash2.the_emulator_is_already_running_"],"The emulator is already running."),
    disc_changed:l(saidGermanCopy["dash2.reselect_the_project_s_original_cue_"],"Reselect the project's original CUE."),
    disc_busy:l(saidGermanCopy["dash2.disc_busy_retry_shortly_"],"Disc busy. Retry shortly."),
    xa_wav:l(saidGermanCopy["dash2.select_stereo_37_800_hz_pcm16_wav_with_whole_sectors"],
      "Select stereo 37,800 Hz PCM16 WAV with whole sectors of 2,016 frames."),
    xa_format:l(saidGermanCopy["dash2.choose_mono_or_stereo_wav_at_a_standard_sample_rate_"],"Choose mono or stereo WAV at a standard sample rate."),
    xa_peak:l(saidGermanCopy["dash2.peak_too_high_choose_a_wav_with_more_headroom_"],"Peak too high. Choose a WAV with more headroom."),
    xa_duration:l(saidGermanCopy["dash2.wav_too_long_no_audio_was_trimmed_"],"WAV too long. No audio was trimmed."),
    xa_silent:l(saidGermanCopy["dash2.the_converted_wav_is_silent_"],"The converted WAV is silent."),
    xa_converter:l(saidGermanCopy["dash2.conversion_requires_numpy_and_scipy_"],"Conversion requires NumPy and SciPy."),
    xa_selection:l(saidGermanCopy["dash2.check_channel_start_and_length_"],"Check channel, start and length."),
    xa_stale:l(saidGermanCopy["dash2.review_expired_review_again_"],"Review expired. Review again."),
    xa_destination:l(saidGermanCopy["dash2.check_the_project_destination_existing_files_are_pre"],"Check the project destination. Existing files are preserved."),
    "Master hash changed":l(saidGermanCopy["dash2.wav_changed_select_it_again_"],"WAV changed. Select it again."),
    "Overlapping XA edits":l(saidGermanCopy["dash2.two_replacements_overlap_"],"Two replacements overlap."),
    "Unrecognized DASH2-Studio codec":l(saidGermanCopy["dash2.local_codec_version_mismatch_"],"Local codec version mismatch."),
    "Edit changes decoded audio outside its allocation":l(saidGermanCopy["dash2.the_edit_would_alter_subsequent_audio_choose_another"],
      "The edit would alter subsequent audio. Choose another interval.")
  };
  async function busy(fn){
    if(form.disabled)return;
    form.disabled=true;
    status.textContent=l(saidGermanCopy["dash2.please_wait_"],"Please wait…");
    try{const msg=await fn();status.textContent=msg||"";}
    catch(e){
      const code=e.body?.error;
      status.textContent=messages[code]||l(saidGermanCopy["dash2.check_failed_verify_disc_and_wav_"],"Check failed. Verify disc and WAV.");
      if(code==="Unrecognized DASH2-Studio codec" && disc?.can_select_codec){
        disc.can_pick=false;
        setup.hidden=false;
        review.disabled=add.disabled=true;
        setup.scrollIntoView({block:"center"});
      }
    }
    finally{form.disabled=false;}
  }
  const time=n=>(n*disc.frames_per_sector/disc.sample_rate).toFixed(3)+" s";
  const inputs=el("div",{className:"stack"});
  const list=el("div",{className:"stack"});
  const report=el("div",{className:"stack"});
  const stream=el("select",{},el("option",{value:""},l(saidGermanCopy["dash2.select_channel"],"Select channel")));
  const first=el("input",{type:"number",min:"0",step:"1",required:true});
  const regions=el("select",{"aria-label":l(saidGermanCopy["dash2.region_by_pause"],"Region by pause")});
  const manual=el("div",{className:"stack"});
  const regionHelp=el("small",{},l(saidGermanCopy["dash2.pauses_are_hints_not_verified_dialogue_boundaries_ch"],
    "Pauses are hints, not verified dialogue boundaries. Check the region before using it."));
  const checked=el("input",{type:"checkbox",onchange:()=>update()});
  const confirmRegion=el("label",{},checked," ",l(saidGermanCopy["dash2.i_checked_this_region_against_the_intended_voice_lin"],
    "I checked this region against the intended voice line."));
  let hint=null;
  function resetRegion(){
    hint=null;checked.checked=false;confirmRegion.hidden=true;regions.value="";manual.hidden=false;
  }
  function populate(){
    regions.replaceChildren(el("option",{value:""},l(saidGermanCopy["dash2.set_manually"],"Set manually")));
    for(const row of disc.streams){
      const group=el("optgroup",{label:row.stream});
      for(const range of row.activity_candidates||[]){
        const value=JSON.stringify([row.stream,range.first,range.count]);
        group.append(el("option",{value},row.stream+" · "+time(range.first)+" – "+time(range.first+range.count)));
      }
      if(group.children.length)regions.append(group);
    }
    resetRegion();
  }
  regions.onchange=()=>{
    if(!regions.value){resetRegion();stream.value="";first.value="";update();return;}
    const [key,start,count]=JSON.parse(regions.value);
    hint={key,start,count};manual.hidden=true;
    stream.value=key;first.value=String(start);checked.checked=false;confirmRegion.hidden=false;update();
  };
  const help=el("small");
  const adapt=el("input",{type:"checkbox"});
  const option=el("label",{},adapt," ",l(saidGermanCopy["dash2.adapt_wav_for_xa_e_g_drama_3_"],"Adapt WAV for XA (e.g. Drama 3)"));
  const formatHint=el("small",{},messages.xa_wav);
  adapt.onchange=()=>{formatHint.textContent=adapt.checked?
    l(saidGermanCopy["dash2.mono_or_stereo_convert_to_37_800_hz_stereo_and_pad_r"],
      "Mono or stereo. Convert to 37,800 Hz stereo and pad remaining space with silence. Never trim."):messages.xa_wav;};
  function conversion(row){
    const src=row.adapt;
    if(!src)return null;
    const pad=row.count*disc.frames_per_sector-src.converted;
    const prefix=src.rate+" Hz "+(src.channels===1?"Mono":"Stereo")+" → 37800 Hz Stereo";
    return el("div",{},el("small",{},prefix),pad>0?el("div",{className:"warning"},
      l(saidGermanCopy["dash2.silence_at_end"],"Silence at end")+" · "+(pad/disc.sample_rate).toFixed(3)+" s · "+pad+" Frames"):null);
  }
  const add=button(l(saidGermanCopy["dash2.select_wav"],"Select WAV"),()=>busy(async()=>{
    const row=await call("pick",{adapt:adapt.checked});
    if(row.cancelled)return;
    if(hint && row.count>hint.count)return messages.xa_duration;
    if(hint && row.adapt)row.count=hint.count;
    if(hint && row.count!==hint.count)return l(saidGermanCopy["dash2.label"]+hint.count*disc.frames_per_sector+saidGermanCopy["dash2.label_2"],
      "The WAV needs exactly "+hint.count*disc.frames_per_sector+" frames. Nothing changed.");
    if(Number(first.value)+row.count>current().sectors)return messages.xa_selection;
    selection.push({...row,first:Number(first.value),stream:stream.value,
      ...(hint?{region:hint.count}:{})});
    first.value="";resetRegion();update();draw();
  }));
  function current(){return disc.streams.find(row=>row.stream===stream.value);}
  function update(){
    const row=current();
    add.disabled=!disc.can_pick || (hint!==null && !checked.checked) || !row || first.value==='' || !Number.isSafeInteger(Number(first.value)) || Number(first.value)<0 || !first.checkValidity() || Number(first.value)>=row.sectors || selection.length>=256;
    help.textContent=hint?l(saidGermanCopy["dash2.sectors"],"Sectors")+" "+hint.start+"–"+(hint.start+hint.count-1)+" · "+time(hint.count)+" · "+hint.count*disc.frames_per_sector+" Frames":row?l(saidGermanCopy["dash2.channel_position"],"Channel position")+" · 0–"+(row.sectors-1)+
      (add.disabled?"":" · "+time(Number(first.value))):"";
  }
  first.oninput=()=>{resetRegion();update();};
  stream.onchange=()=>{first.value="";resetRegion();update();};
  const review=button(l(saidGermanCopy["dash2.review_patch"],"Review patch"),()=>busy(async()=>{
    report.replaceChildren();
    ticket=await call("preview",{rows:selection.map(({id,stream,first,region})=>({id,stream,first,region}))});
    inputs.hidden=true;
    report.replaceChildren(el("strong",{},l(saidGermanCopy["dash2.changed_sectors"],"Changed sectors")+" · "+ticket.sectors+" · "+ticket.bytes+" B"),
      ...ticket.changes.map(row=>el("div",{},row.name+" · "+row.stream+" · "+row.first+"–"+(row.first+row.count-1)+
        " · "+time(row.first)+" – "+time(row.first+row.count),
        conversion(row),el("details",{},el("summary",{},l(saidGermanCopy["dash2.details"],"Details")),el("code",{},"LBA "+row.first_lba+" … "+row.last_lba+" · SHA-256 "+row.sha256)))),
      el("small",{},l(saidGermanCopy["dash2.saves_only_the_patch_in_the_project_original_disc_un"],
        "Saves only the patch in the project. Original disc unchanged. Game test pending.")),
      button(l(saidGermanCopy["dash2.edit_selection"],"Edit selection"),()=>{inputs.hidden=false;draw();review.focus();}),
      button(l(saidGermanCopy["dash2.save_d2xp"],"Save D2XP"),()=>busy(async()=>{
        report.replaceChildren();
        let result;
        try{result=await call("save",{review:ticket.review});}
        finally{inputs.hidden=false;}
        report.replaceChildren(el("strong",{},result.reused?l(saidGermanCopy["dash2.patch_rechecked"],"Patch rechecked"):l(saidGermanCopy["dash2.patch_saved"],"Patch saved")),
          el("details",{},el("summary",{},l(saidGermanCopy["dash2.file_path"],"File path")),el("code",{},result.file)),
          playControl(result.sha256));
      }),{className:"primary"}));
    report.scrollIntoView({block:"center"});
  }));
  function draw(){
    report.replaceChildren();ticket=null;
    review.disabled=!disc.can_pick || !selection.length;
    list.replaceChildren(...selection.map((row,i)=>el("div",{className:"row"},
      el("span",{},row.name+" · "+row.stream+" · "+row.first+"–"+(row.first+row.count-1)+" · "+time(row.count)),conversion(row),
      button(l(saidGermanCopy["dash2.remove"],"Remove"),()=>{selection.splice(i,1);draw();update();}))));
  }
  let clearLaunch;
  function playControl(patch=null){
    const area=el("div",{className:"stack"});
    const check=button(patch?l(saidGermanCopy["dash2.check_patched_launch"],"Check patched launch"):l(saidGermanCopy["dash2.check_unpatched_original"],"Check unpatched original"),()=>busy(async()=>{
      clearLaunch?.();
      clearLaunch=()=>area.replaceChildren(check);
      area.replaceChildren(check);
      const verified=await call(patch?"play_patch_check":"play_check",patch?{patch}:{});
      if(verified.patch!==(patch||false))throw Error();
      const launch=button(patch?l(saidGermanCopy["dash2.launch_with_patch"],"Launch with patch"):l(saidGermanCopy["dash2.launch_original_now"],"Launch original now"),()=>busy(async()=>{
        area.replaceChildren(check);
        const result=await call(patch?"play_patch":"play_original",{ticket:verified.ticket});
        if(!result.requested)throw Error();
        return l(saidGermanCopy["dash2.launch_requested_check_the_emulator_window_"],"Launch requested. Check the emulator window.");
      }));
      area.replaceChildren(el("strong",{},verified.serial+" · "+verified.emulator),
        patch?el("p",{},l(saidGermanCopy["dash2.experimental_cold_boot_with_a_separate_ppf_patch_ori"],"Experimental cold boot with a separate PPF patch. Original tracks are preserved. Check the voice in game.")+" · "+patch.slice(0,16)):el("p",{},l(saidGermanCopy["dash2.start_from_the_beginning_with_a_fresh_save_folder_th"],
                    "Start from the beginning with a fresh save folder. The voice patch is not applied. No room checkpoint has been verified for this disc.")),
        launch,button(l(saidGermanCopy["dash2.cancel"],"Cancel"),async()=>{
          await busy(async()=>{area.replaceChildren(check);await call("play_cancel",{ticket:verified.ticket});});
          check.focus();
        }));
      area.scrollIntoView({block:"center"});
    }));
    area.append(check);
    return area;
  }
  const codec=button(l(saidGermanCopy["dash2.choose_studio_zip"],"Choose studio ZIP"),()=>busy(async()=>{
    const response=await call("select_codec");
    if(response.cancelled)return l(saidGermanCopy["dash2.selection_cancelled_"],"Selection cancelled.");
    if(!response.verified)return messages["Unrecognized DASH2-Studio codec"];
    disc.can_pick=true;
    setup.hidden=true;
    if(!inputs.contains(review)) inputs.append(option,formatHint,add,list,review);
    review.disabled=!selection.length;
    update();
    return l(saidGermanCopy["dash2.codec_verified_for_this_session_"],"Codec verified for this session.");
  }),{className:"xa-codec"});
  const setup=el("div",{className:"stack"});
  function load(){
    return busy(async()=>{
      disc=await call("list");
      setup.replaceChildren(el("small",{},l(saidGermanCopy["dash2.export_needs_a_dash2_studio_zip_up_to_8_mib_only_the"],
        "Export needs a DASH2-Studio ZIP (up to 8 MiB). Only the verified codec is used. No installation.")));
      if(disc.can_select_codec)setup.append(codec);
      stream.replaceChildren(stream.firstChild,...disc.streams.map(row=>el("option",{value:row.stream},row.stream+" · "+row.sectors)));
      selection=[];first.value="";populate();draw();update();
      manual.replaceChildren(field(l(saidGermanCopy["dash2.xa_channel"],"XA channel"),stream),field(l(saidGermanCopy["dash2.first_sector_in_channel"],"First sector in channel"),first));
      inputs.replaceChildren(el("small",{},l(saidGermanCopy["dash2.time_from_channel_start_no_automatic_speech_detectio"],
        "Time from channel start. No automatic speech detection.")),
        field(l(saidGermanCopy["dash2.region_by_pause"],"Region by pause"),regions),regionHelp,
        manual,help,confirmRegion,
        setup,...(disc.can_pick?[option,formatHint,add,list,review]:[]));
      setup.hidden=disc.can_pick;
      form.replaceChildren(inputs,report,...(disc.can_select_codec?[playControl()]:[]));
      box.scrollIntoView({block:"center"});
    });
  }
  box.ontoggle=()=>{if(box.open && !disc)load();};
  return box;
}

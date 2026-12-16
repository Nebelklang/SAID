import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, el, field, downloadBlob, downloadJSON, formatBytes, voicePreference} from "./dom.js";

export function modPort(config, request, tr, initial="",take=null,session={}){
  const root=el("section",{className:"mod-port stack"});
  const stack=(...nodes)=>el("div",{className:"stack"},...nodes);
  const title=text=>el("h3",{},text);
  const help=text=>el("small",{},text);
  const option=(value,text)=>el("option",{value},text);
  const catalog=config.platforms;
  const devices=Object.fromEntries(catalog.map(([id,,name])=>[id,name]));
  const families=[...new Set(catalog.map(row=>row[1]))];
  const grouped=()=>families.map(family=>el("optgroup",{label:family},
    catalog.filter(row=>row[1]===family).map(([id,,name])=>option(id,name))));
  const labels={mod:tr(saidGermanCopy["mod-port.your_mod_or_recording"],"Your mod or recording"),
    base:tr(saidGermanCopy["mod-port.unmodified_original_of_your_mod"],"Unmodified original of your mod"),...devices};
  const notes={
    event:tr(saidGermanCopy["mod-port.enter_the_exact_audio_event_using_letters_numbers_an"],"Enter the exact audio event using letters, numbers and underscores."),
    stage:tr(saidGermanCopy["mod-port.choose_a_stage_v2_package_with_a_numeric_wav_or_wem_"],"Choose a stage v2 package with a numeric WAV or WEM entry and matching replacement. Specify the address for multiple entries."),
    source_wav:tr(saidGermanCopy["mod-port.goldsrc_needs_mono_at_11025_or_22050_hz_here_vpk_als"],"GoldSrc needs mono at 11025 or 22050 Hz here. VPK also accepts stereo and 44100 Hz."),
    sound_path:tr(saidGermanCopy["mod-port.the_relative_game_path_must_start_with_sound_and_end"],"The relative game path must start with sound/ and end in .wav."),
    wav:tr(saidGermanCopy["mod-port.choose_a_16_bit_pcm_wav_file_"],"Choose a 16-bit PCM WAV file."),
    decoder:tr(saidGermanCopy["mod-port.flac_needs_the_local_soundfile_decoder_you_can_also_"],"FLAC needs the local SoundFile decoder. You can also use PCM16 WAV."),
    input_only:tr(saidGermanCopy["mod-port.flac_and_said_audition_files_are_input_only_choose_a"],"FLAC and SAID audition files are input only. Choose a target game file."),
    files:tr(saidGermanCopy["mod-port.choose_your_mod_or_recording_first_"],"Choose your mod or recording first."),
    targets:tr(saidGermanCopy["mod-port.choose_at_least_one_other_destination_"],"Choose at least one other destination."),
    size:tr(saidGermanCopy["mod-port.choose_only_the_voice_assets_you_need_the_combined_l"],"Choose only the voice assets you need. The combined limit is 64 MiB."),
    unsupported:tr(saidGermanCopy["mod-port.this_variant_cannot_be_written_yet_use_identify_file"],"This variant cannot be written yet. Use Identify files to see what SAID could read."),
    source_format:tr(saidGermanCopy["mod-port.at_least_one_change_is_not_supported_audio_use_ident"],"At least one change is not supported audio. Use Identify files to inspect the mod."),
    filename:tr(saidGermanCopy["mod-port.use_a_short_filename_with_an_extension_letters_a_to_"],"Use a short filename with an extension, letters A to Z, digits or underscores."),
    suffix:tr(saidGermanCopy["mod-port.the_file_extension_conflicts_with_the_detected_forma"],"The file extension conflicts with the detected format. Choose the original target file."),
    table:tr(saidGermanCopy["mod-port.snd_dat_needs_its_matching_json_table_with_names_byt"],"Snd.dat needs its matching JSON table with names, byte offsets and sizes. Choose it below the DAT file."),
    afs:tr(saidGermanCopy["mod-port.said_cannot_read_this_afs_table_reliably_choose_the_"],"SAID cannot read this AFS table reliably. Choose the original voice bank."),
    base:tr(saidGermanCopy["mod-port.choose_the_original_bank_from_before_your_edit_under"],"Choose the original bank from before your edit under Unmodified original."),
    pair:tr(saidGermanCopy["mod-port.the_source_pair_does_not_match_or_contains_moved_ent"],"The source pair does not match or contains moved entries. Check the game and edition."),
    edits:tr(saidGermanCopy["mod-port.this_mod_has_over_64_edits_use_smaller_voice_banks_"],"This mod has over 64 edits. Use smaller voice banks."),
    unchanged:tr(saidGermanCopy["mod-port.the_files_already_match_check_that_you_selected_the_"],"The files already match. Check that you selected the edited version."),
    entries:tr(saidGermanCopy["mod-port.choose_a_bank_with_at_most_2_048_entries_"],"Choose a bank with at most 2,048 entries."),
    length:tr(saidGermanCopy["mod-port.this_individual_clip_exceeds_the_limit_of_three_mill"],"This individual clip exceeds the limit of three million samples."),
    duration:tr(saidGermanCopy["mod-port.the_new_clip_is_too_long_for_the_game_use_a_shorter_"],"The new clip is too long for the game. Use a shorter version. SAID never trims it."),
    peak:tr(saidGermanCopy["mod-port.conversion_would_clip_lower_the_level_of_your_record"],"Conversion would clip. Lower the level of your recording."),
    silent:tr(saidGermanCopy["mod-port.this_recording_is_silent_choose_an_audible_version_"],"This recording is silent. Choose an audible version."),
    stereo:tr(saidGermanCopy["mod-port.this_destination_is_mono_review_the_combine_stereo_o"],"This destination is mono. Review the Combine stereo option."),
    phase:tr(saidGermanCopy["mod-port.combining_channels_nearly_cancels_the_signal_prepare"],"Combining channels nearly cancels the signal. Prepare a mono file separately."),
    converter:tr(saidGermanCopy["mod-port.local_conversion_needs_numpy_and_scipy_alternatively"],"Local conversion needs NumPy and SciPy. Alternatively, use the same sample rate and channel count."),
    rates:tr(saidGermanCopy["mod-port.these_sample_rates_cannot_be_safely_converted_here_"],"These sample rates cannot be safely converted here."),
    review:tr(saidGermanCopy["mod-port.something_changed_check_the_mapping_again_"],"Something changed. Check the mapping again."),
    choose:tr(saidGermanCopy["mod-port.which_entry_should_be_replaced_choose_one_below_"],"Which entry should be replaced? Choose one below."),
    duplicate:tr(saidGermanCopy["mod-port.this_entry_is_already_taken_choose_a_different_one_"],"This entry is already taken. Choose a different one."),
    mapping:tr(saidGermanCopy["mod-port.check_the_destination_entry_numbers_"],"Check the destination entry numbers."),
    count:tr(saidGermanCopy["mod-port.multiple_edits_require_a_destination_bank_"],"Multiple edits require a destination bank."),
    budget:tr(saidGermanCopy["mod-port.too_much_audio_for_one_pass_try_one_destination_firs"],"Too much audio for one pass. Try one destination first."),
    speech_only:tr(saidGermanCopy["mod-port.choose_a_file_containing_speech_or_effects_without_m"],"Choose a file containing speech or effects without music."),
    profile:tr(saidGermanCopy["mod-port.the_saved_mapping_does_not_match_these_originals_rem"],"The saved mapping does not match these originals. Remove it and review again."),
    busy:tr(saidGermanCopy["mod-port.another_check_is_in_progress_try_again_shortly_"],"Another check is in progress. Try again shortly."),
    no_model:tr(saidGermanCopy["mod-port.no_local_ai_connected_select_the_platforms_below_"],"No local AI connected. Select the platforms below."),
    model:tr(saidGermanCopy["mod-port.the_model_could_not_provide_a_valid_proposal_select_"],"The model could not provide a valid proposal. Select platforms manually."),
    verify:tr(saidGermanCopy["mod-port.verification_failed_no_files_were_delivered_"],"Verification failed. No files were delivered.")
  };
  const problem=key=>notes[key]||notes.unsupported;
  const local=(session.games||[]).map(row=>({title:row.name,origin:tr(saidGermanCopy["mod-port.library"],"Library"),id:row.id}));
  for(const ws of session.workspaces||[]){
    if(ws.start?.medium==="game")local.push({title:ws.start.work||ws.label,edition:ws.start.edition,
      origin:tr(saidGermanCopy["mod-port.project"],"Project"),id:ws.start.game});
  }
  const selection=session.portSelection;
  const game=el("input",{type:"search",name:"port-game",maxLength:160,autocomplete:"off",
    value:selection?.title||local.find(row=>row.id && row.id===selection?.id)?.title||"",
    placeholder:tr(saidGermanCopy["mod-port.type_a_title_or_search_your_library"],"Type a title or search your library")});
  const matches=el("div",{className:"row port-matches"});
  const context=el("small",{role:"status"});
  let lookup=0,debounce;
  function showContext(row){
    context.textContent=[row?.title,row?.edition,row?.origin].filter(Boolean).join(" · ");
    session.portSelection={id:row?.id,title:game.value.trim()};
  }
  function searchGame(){
    clearTimeout(debounce);
    const token=++lookup,q=game.value.trim().toLowerCase();
    const rows=local.filter(row=>row.title.toLowerCase().includes(q));
    const show=items=>{
      matches.replaceChildren(...items.slice(0,8).map(row=>button(
        [row.title,row.year,row.edition,row.origin].filter(Boolean).join(" · "),()=>{
          ++lookup;
          clear();
          game.value=row.title;
          showContext(row);
          matches.replaceChildren();
          source.focus();
        })));
    };
    show(rows);
    if(q.length<2)return;
    debounce=setTimeout(async()=>{
      try{
        const answer=await request("/api/works?q="+encodeURIComponent(q));
        if(!root.isConnected || token!==lookup)return;
        const hits=answer.works.filter(row=>row.medium==="game").map(row=>({
          title:row.title,year:row.year,origin:tr(saidGermanCopy["mod-port.catalogue"],"Catalogue")}));
        if(hits.length)show([...rows.slice(0,4),...hits]);
      }catch{if(token===lookup)context.textContent=tr(saidGermanCopy["mod-port.catalogue_unavailable_type_the_title_manually_"],"Catalogue unavailable. Type the title manually.");}
    },220);
  }
  game.onfocus=searchGame;
  game.oninput=()=>{clear();showContext(null);searchGame();};
  game.onkeydown=e=>{if(e.key==="Escape"){++lookup;matches.replaceChildren();}};
  if(game.value)showContext(selection);
  const source=el("select",{name:"port-source"},option("take",tr(saidGermanCopy["mod-port.new_recording"],"New recording")),
    grouped());
  const prompt=el("input",{value:initial,maxLength:480,name:"port-request",placeholder:tr(saidGermanCopy["mod-port.from_pc_to_ps2_and_gamecube"],"From PC to PS2 and GameCube")});
  const explain=el("div",{role:"status"}), status=el("div",{role:"status",tabIndex:-1,className:"port-status"});
  const results=stack(), found=stack(), guide=stack();
  const inputs={},tables={},boxes={},areas={};
  let mapping={}, current=null, working=false, version=0;
  const listener=el("audio",{controls:true,preload:"metadata",hidden:true});
  let audioUrl=null;
  function release(){
    listener.pause();
    listener.removeAttribute("src");
    listener.hidden=true;
    if(audioUrl)URL.revokeObjectURL(audioUrl);
    audioUrl=null;
  }
  // One local encoder serves this view. A quick open can overlap the automatic
  // inspection. Share only identical in-flight scans, never a completed result.
  let pendingPort=Promise.resolve();
  const scans=new Set();
  const voiceCache=new WeakMap(), imported=new WeakMap();
  function portRequest(data,files){
    if(data.action==="scan"){
      for(const row of scans){
        if(row.files.length===files.length && files.every(([key,file],i)=>
          key===row.files[i][0] && file===row.files[i][1]))return row.promise;
      }
    }
    const promise=pendingPort.then(async()=>{
      if(!root.isConnected)throw Error("cancelled");
      const ready=[];
      for(const [role,file] of files){
        if(role==="mod" && voicePreference() && file instanceof File && /\.wav$/i.test(file.name)){
          if(!voiceCache.has(file)){
            const {finalVoiceFile}=await import("./studio.js");
            const info=imported.get(file);
            voiceCache.set(file,await finalVoiceFile(file,request,info?.declared,info?.original));
          }
          ready.push([role,voiceCache.get(file)]);
        }else ready.push([role,file]);
      }
      if(!root.isConnected)throw Error("cancelled");
      return request("/api/mod-port",payload(data,ready));
    });
    const row={files,promise};
    if(data.action==="scan")scans.add(row);
    const finish=()=>{scans.delete(row);};
    pendingPort=promise.then(finish,finish);
    return promise;
  }
  let editorDialog;
  root.dispose=()=>{release();editorDialog?.close();};
  function audioFiles(role,edit){
    if(edit && role==="mod")return [["mod",edit.clip]];
    const key=edit?"mod":role;
    const files=[[role,inputs[key].files[0]]];
    if(tables[key].files.length)files.push(["table-"+role,tables[key].files[0]]);
    return files;
  }
  function listen(role,index,label,edit){
    return button(label,()=>{
      const files=audioFiles(role,edit);
      if(!files[0][1])return;
      send({action:"audition",role,index},files,status,({audio})=>{
        release();
        listener.src=audioUrl=URL.createObjectURL(audio);
        listener.hidden=false;
        status.textContent=label+" · "+labels[role]+" #"+(index+1);
        listener.focus();
      });
    });
  }
  const clear=()=>{
    release();
    ++version;
    current=null;
    status.textContent="";
    results.replaceChildren();
    found.replaceChildren();
    mapping={};
  };
  const fold=el("input",{type:"checkbox",name:"port-fold",onchange:clear});
  function pick(key,label){
    const file=el("input",{type:"file",name:"port-"+key});
    const table=el("input",{type:"file",name:"table-"+key,accept:".json",onchange:clear});
    const more=field(tr(saidGermanCopy["mod-port.matching_file_table_if_available"],"Matching file table, if available"),table);
    more.hidden=true;
    const reset=button(tr(saidGermanCopy["mod-port.remove"],"Remove"),()=>{file.value="";file.dispatchEvent(new Event("change"));file.focus();},{hidden:true});
    const detected=el("small",{className:"port-detected",role:"status",hidden:true});
    let reading=0;
    async function identifyFile(){
      const ticket=++reading, selected=file.files[0];
      detected.hidden=true;
      detected.textContent="";
      if(!selected || key==="profile")return;
      detected.hidden=false;
      detected.textContent=tr(saidGermanCopy["mod-port.checking_file_"],"Checking file …");
      try{
        const reply=await portRequest({action:"scan"},audioFiles(key));
        if(ticket!==reading)return;
        const row=reply.found[key];
        const issue=row.issue||row.hint||(!row.bank && row.samples?.[0]?.issue);
        detected.textContent=issue ? problem(issue) :
          tr(saidGermanCopy["mod-port.detected_"],"Detected · ")+(row.bank?row.format.toUpperCase()+" · "+
             Object.entries(row.counts).map(([k,v])=>v+" × "+k.toUpperCase()).join(", "):slotLabel(row.samples[0]));
        if(key==="mod") original.hidden=!row.bank && !inputs.base.files.length;
      }catch(err){
        if(ticket===reading)detected.textContent=problem(err.message);
      }
    }
    table.addEventListener("change",identifyFile);
    file.onchange=()=>{
      clear(); table.value=""; reset.hidden=!file.files.length;
      more.hidden=key==="profile" || !/\.dat$/i.test(file.files[0]?.name||"");
      if(key==="mod")original.hidden=!inputs.base.files.length;
      identifyFile();
    };
    inputs[key]=file;tables[key]=table;
    return stack(field(label,file),detected,more,reset);
  }
  const mainFile=pick("mod",labels.mod);
  const original=pick("base",labels.base);
  original.hidden=true;
  const saved=pick("profile",tr(saidGermanCopy["mod-port.saved_mapping_port_profile_json_"],"Saved mapping (port-profile.json)"));
  const grid=el("div",{className:"port-grid"});
  const cards={};
  const selectedFiles=stack();
  const query=el("input",{type:"search",name:"port-search",placeholder:"PS5, Switch, Quest …"});
  const vendor=el("select",{name:"port-family"},option("",tr(saidGermanCopy["mod-port.all"],"All")),families.map(f=>option(f,f)));
  const summary=el("small",{"aria-live":"polite"});
  const compact=s=>s.toLowerCase().replace(/[^a-z0-9]/g,"");
  function filter(){
    const term=compact(query.value);
    let count=0, selected=0;
    for(const row of catalog){
      const [id,family]=row;
      const match=(!vendor.value||family===vendor.value)&&row.some(x=>compact(x).includes(term));
      if(boxes[id].checked)selected++;
      if(match&&!boxes[id].disabled)count++;
      cards[id].hidden=!boxes[id].checked&&(!match||boxes[id].disabled);
    }
    summary.textContent=count+tr(saidGermanCopy["mod-port._matches_"]," matches · ")+selected+tr(saidGermanCopy["mod-port._selected"]," selected");
  }
  query.oninput=filter;
  vendor.onchange=filter;
  for(const [id,name] of Object.entries(devices)){
    const check=boxes[id]=el("input",{type:"checkbox",name:"to-"+id,onchange:()=>{clear();update();}});
    const area=areas[id]=pick(id,tr(saidGermanCopy["mod-port.original_for_"],"Original for ")+name);
    cards[id]=stack(el("label",{className:"port-choice"},check,name));
    grid.append(cards[id]);
    selectedFiles.append(area);
  }
  function update(){
    for(const id in devices){
      const disabled=id===source.value;
      boxes[id].disabled=disabled;
      if(disabled)boxes[id].checked=false;
      areas[id].hidden=!boxes[id].checked;
    }
    filter();
    guide.replaceChildren(help(tr(saidGermanCopy["mod-port.the_title_is_for_reference_said_checks_your_files_fo"],
      "The title is for reference. SAID checks your files for each destination. A catalogue entry does not confirm game compatibility.")));
  }
  source.onchange=()=>{clear();update();};
  update();
  function payload(data,files=[]){
    const meta={...data,files:files.map(([role,f])=>({role,name:f.name,bytes:f.size}))};
    if(files.reduce((a,[,f])=>a+f.size,0)>config.limit)throw new Error("size");
    const bytes=new TextEncoder().encode(JSON.stringify(meta));
    const header=new DataView(new ArrayBuffer(4));
    header.setUint32(0,bytes.length,true);
    return new Blob([header,bytes,...files.map(([,f])=>f)],{type:"application/octet-stream"});
  }
  const options=el("fieldset",{className:"stack port-options"});
  async function send(data,files,area,done){
    if(working)return;
    const before=version;
    working=true;options.disabled=true;
    results.querySelectorAll("button,input,select").forEach(n=>n.disabled=true);
    area.textContent=tr(saidGermanCopy["mod-port.said_is_checking_locally_"],"SAID is checking locally …");
    try{
      const answer=await portRequest(data,files);
      if(root.isConnected && before===version){
        area.textContent="";await done(answer);
      }
    }catch(error){
      if(root.isConnected && before===version){
        area.textContent=problem(error.message);
        area.focus();
      }
    }finally{
      options.disabled=false;
      working=false;
      results.querySelectorAll("button,input,select").forEach(n=>n.disabled=false);
      if(results.querySelector(".pc-consent"))results.querySelector(".pc-consent").onchange();
      if(exportButton)exportButton.disabled=!agree.checked||!current;
    }
  }
  function suggest(ai){
    if(!prompt.value.trim()){prompt.focus();return;}
    const sentence=prompt.value.trim();
    send({action:"intent",text:sentence,ai},[],explain,answer=>{
      explain.replaceChildren(answer.mode==="model"?tr(saidGermanCopy["mod-port.local_ai_proposal"],"Local AI proposal"):tr(saidGermanCopy["mod-port.request_interpreted_locally"],"Request interpreted locally"));
      if(answer.ambiguous || !answer.targets.length){
        explain.append(" · ",tr(saidGermanCopy["mod-port.choose_where_the_mod_comes_from_and_where_you_want_i"],"Choose where the mod comes from and where you want it to work below."));
        return;
      }
      const label=[answer.source?devices[answer.source]:tr(saidGermanCopy["mod-port.source_undecided"],"Source undecided")," → ",answer.targets.map(id=>devices[id]).join(" + ")].join("");
      explain.append(el("p",{},label),button(tr(saidGermanCopy["mod-port.use_selection"],"Use selection"),()=>{
        clear();
        source.value=answer.source||"take";
        for(const id in boxes)boxes[id].checked=answer.targets.includes(id);
        update();explain.replaceChildren(label);inputs.mod.focus();
      }));
    });
  }
  prompt.oninput=()=>explain.replaceChildren();
  prompt.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();suggest(false);}};
  const assistant=stack(title(tr(saidGermanCopy["mod-port.what_would_you_like_to_do_"],"What would you like to do?")),
    field(tr(saidGermanCopy["mod-port.describe_your_goal_in_one_sentence"],"Describe your goal in one sentence"),prompt),
    el("div",{className:"port-actions"},button(tr(saidGermanCopy["mod-port.find_platforms"],"Find platforms"),()=>suggest(false)),
      config.ai?button(tr(saidGermanCopy["mod-port.ask_local_ai"],"Ask local AI"),()=>suggest(true)):null),
    help(config.ai?tr(saidGermanCopy["mod-port.the_model_only_sees_your_sentence_when_you_ask_revie"],"The model only sees your sentence when you ask. Review the selection yourself."):
      tr(saidGermanCopy["mod-port.you_can_select_directly_without_ai_example_from_pc_t"],"You can select directly without AI. Example “From PC to PS2 and GameCube”.")),explain);
  function collect(action){
    const files=[];
    for(const [id,f] of Object.entries(inputs)){
      if(id in devices && !boxes[id].checked)continue;
      if(!f.files.length){
        if(action!=="scan" && (id==="mod"||id in devices)){
          status.textContent=tr(saidGermanCopy["mod-port.choose_the_file_for_"],"Choose the file for ")+labels[id];
          f.focus();return;
        }
        continue;
      }
      files.push([id,f.files[0]]);
      if(tables[id].files.length)files.push(["table-"+id,tables[id].files[0]]);
    }
    if(!files.some(([k])=>k!=="profile")){status.textContent=notes.files;inputs.mod.focus();return;}
    if(action!=="scan" && !files.some(([k])=>k in devices)){status.textContent=notes.targets;status.focus();return;}
    return files;
  }
  function details(r){
    if(!r)return "";
    return [r.format.toUpperCase(),r.rate?r.rate+" Hz":null,r.channels===2?"Stereo":r.channels===1?"Mono":null,
      r.frames?(r.frames/r.rate).toFixed(3)+" s":null,formatBytes(r.bytes)].filter(Boolean).join(" · ");
  }
  function slotLabel(r){
    return "#"+(r.index+1)+" "+(r.name||"")+" · "+details(r);
  }
  function remaster(original){
    const rows=original.editable;
    const slot=el("select",{name:"remaster-slot"},rows.map(s=>option(s.index,slotLabel(s))));
    const platform=el("select",{name:"remaster-platform"},grouped());
    if(source.value in devices)platform.value=source.value;
    const replacement=el("input",{type:"file",name:"remaster-file",accept:".wav,.flac"});
    const hear=stack();
    const invalidate=()=>{
      ++version;release();current=null;agree.checked=false;results.replaceChildren();status.textContent="";
    };
    const choice=()=>{
      invalidate();
      replacement.value="";
      const index=Number(slot.value),row=rows.find(s=>s.index===index);
      const duration=row.frames/row.rate;
      const edit=button(tr(saidGermanCopy["mod-port.edit_in_take_editor"],"Edit in take editor"),()=>{
        invalidate();
        const ticket=version,code=platform.value;
        send({action:"audition",role:"mod",index},audioFiles("mod"),status,async({audio})=>{
          const [{studio},strings]=await Promise.all([import("./studio.js"),request("/i18n/"+document.documentElement.lang+".json")]);
          if(!edit.isConnected || version!==ticket)return;
          const file=inputs.mod.files[0],info=imported.get(file);
          const raw=info || (file && /\.wav$/i.test(file.name) && file.size<=24*1024**2 && !tables.mod.files.length && rows.length===1);
          const sandbox={index:{},...info,recording:raw?file:new File([audio],"mod.wav",{type:"audio/wav"}),reviewMod(clip){
            if(!dialog.open || version!==ticket)return;
            dialog.close();
            run("review",{index,code,clip,original});
          }};
          const editor=studio({standalone:true,sandbox,key:"local",ordinal:"0",request,t:key=>strings[key]||key});
          const title=tr(saidGermanCopy["mod-port.edit_mod"],"Edit mod")+" · #"+(index+1);
          const dialog=editorDialog=el("dialog",{className:"local-take-editor","aria-label":title},
            el("div",{className:"section-head"},el("h2",{},title),button(tr(saidGermanCopy["mod-port.close"],"Close"),()=>dialog.close())),
            help(tr(saidGermanCopy["mod-port.working_copy_only_save_edits_before_closing_"],"Working copy only. Save edits before closing.")),editor.panel);
          dialog.onclose=()=>{editor.dispose();dialog.remove();if(editorDialog===dialog)editorDialog=null;};
          document.body.append(dialog);
          dialog.showModal();
        });
      });
      hear.replaceChildren(listen("mod",index,tr(saidGermanCopy["mod-port.hear_current_version"],"Hear current version")),
        duration>=.1 && duration<=60 ? edit : help(tr(saidGermanCopy["mod-port.take_editor_supports_0_1_to_60_seconds_choose_a_repl"],"Take editor supports 0.1 to 60 seconds. Choose a replacement here.")));
    };
    slot.onchange=choice;
    platform.onchange=replacement.onchange=invalidate;
    choice();
    return stack(title(tr(saidGermanCopy["mod-port.remaster_mod"],"Remaster mod")),
      help(tr(saidGermanCopy["mod-port.replace_just_this_entry_in_a_copy_no_unmodified_game"],
        "Replace just this entry in a copy. No unmodified game bank is required.")),
      field(tr(saidGermanCopy["mod-port.mod_entry"],"Mod entry"),slot),field(tr(saidGermanCopy["mod-port.platform_for_the_copy"],"Platform for the copy"),platform),hear,
      field(tr(saidGermanCopy["mod-port.or_choose_a_replacement_wav_flac_"],"Or choose a replacement (WAV, FLAC)"),replacement),
      button(tr(saidGermanCopy["mod-port.review_replacement"],"Review replacement"),()=>{
        const clip=replacement.files[0];
        if(!clip){replacement.focus();return;}
        run("review",{index:Number(slot.value),code:platform.value,clip,original});
      }));
  }
  function scan(withAdvisor=false,editOnly=false){
    if(editOnly && !inputs.mod.files.length){status.textContent=notes.files;inputs.mod.focus();return;}
    const files=editOnly?audioFiles("mod"):collect("scan");
    if(!files)return;
    send({action:withAdvisor?"advice":"scan"},files,status,answer=>{
      found.replaceChildren(title(tr(saidGermanCopy["mod-port.identified_files"],"Identified files")));
      if(answer.next){
        const label=answer.next.mode==="model"?tr(saidGermanCopy["mod-port.local_ai_recommendation"],"Local AI recommendation"):tr(saidGermanCopy["mod-port.one_clear_next_step"],"One clear next step");
        found.append(el("strong",{},label),el("p",{},answer.next.action==="check"?tr(saidGermanCopy["mod-port.select_check_mapping_"],"Select Check mapping."):problem(answer.next.action)));
      }
      for(const [role,r] of Object.entries(answer.found)){
        const box=stack(el("strong",{},labels[role]));
        if(r.issue)box.append(problem(r.issue));
        else{
          box.append(el("p",{},r.name+" · "+r.format.toUpperCase()+" · "+formatBytes(r.bytes)),
            ...r.samples.map(s=>help(slotLabel(s)+(s.issue?" · "+problem(r.hint||s.issue):""))),
            el("details",{},el("summary",{},tr(saidGermanCopy["mod-port.checksum_and_formats"],"Checksum and formats")),
              el("code",{},r.sha256),el("p",{},Object.entries(r.counts).map(([k,v])=>v+" × "+k.toUpperCase()).join(", "))));
          if(r.markers?.length)box.append(el("details",{},el("summary",{},tr(saidGermanCopy["mod-port.possible_embedded_formats"],"Possible embedded formats")),
            help(tr(saidGermanCopy["mod-port.offsets_only_file_boundaries_are_unverified_"],"Offsets only. File boundaries are unverified.")),
            el("ul",{},r.markers.map(m=>el("li",{},m.signature.toUpperCase()+" · Byte "+m.offset)))));
          if(r.readonly)box.append(help(tr(saidGermanCopy["mod-port.gamecube_effects_bank_read_only_"],"GameCube effects bank · read only · ")+r.readonly.members+" × "+r.readonly.rates.join(", ")+" Hz"));
          if(role==="mod" && r.editable?.length)box.append(remaster(r));
          if(role==="mod" && r.bank && !editOnly && !inputs.base.files.length)
            box.append(help(tr(saidGermanCopy["mod-port.only_for_cross_platform_porting_"],"Only for cross-platform porting: ")+notes.base));
        }
        found.append(box);
      }
      found.append(button(tr(saidGermanCopy["mod-port.save_file_report"],"Save file report"),()=>downloadJSON("port-scan.json",JSON.stringify(answer,null,2))));
      const chooser=editOnly && found.querySelector("[name=remaster-slot]");
      status.textContent=chooser?tr(saidGermanCopy["mod-port.choose_the_entry_to_replace_"],"Choose the entry to replace."):editOnly?
        problem(answer.found.mod?.issue||answer.found.mod?.hint||answer.found.mod?.samples?.[0]?.issue||
          (answer.found.mod?.samples?.[0]?.input_only?"input_only":"unsupported")):
        tr(saidGermanCopy["mod-port.files_read_review_the_mapping_below_"],"Files read. Review the mapping below.");
      (chooser||status).focus();
    });
  }
  const reasons={
    direct:tr(saidGermanCopy["mod-port.single_file"],"Single file"),exact:tr(saidGermanCopy["mod-port.identical_original"],"Identical original"),
    manual:tr(saidGermanCopy["mod-port.your_choice"],"Your choice"),name:tr(saidGermanCopy["mod-port.name_match_please_check"],"Name match, please check"),
    profile:tr(saidGermanCopy["mod-port.saved_mapping"],"Saved mapping"),choose:tr(saidGermanCopy["mod-port.selection_needed"],"Selection needed"),
    conflict:tr(saidGermanCopy["mod-port.name_and_audio_point_to_different_entries_choose_man"],"Name and audio point to different entries. Choose manually."),
    sound:tr(saidGermanCopy["mod-port.similar_audio_listen_before_confirming"],"Similar audio, listen before confirming")
  };
  const agree=el("input",{type:"checkbox",name:"port-confirm"});
  let exportButton;
  agree.onchange=()=>{if(exportButton)exportButton.disabled=!agree.checked||!current;};
  function show(report,edit){
    results.replaceChildren();current=report.ready?report:null;agree.checked=false;
    if(game.value.trim()) results.append(el("strong",{},game.value.trim()));
    if(edit){
      results.append(title(tr(saidGermanCopy["mod-port.working_copy"],"Working copy")+" · "+devices[edit.code]+" #"+(edit.index+1)));
      const output=report.outputs[edit.code];
      if(current && (output.sha256!==edit.original.sha256 || output.metadata!==edit.original.metadata ||
          output.steps.length!==1 || output.steps[0].to!==edit.index)){
        current=null;
        status.textContent=notes.review;
        status.focus();
        return;
      }
    }
    for(const [code,row] of Object.entries(report.outputs)){
      const panel=stack(title(devices[code]),row.name?help(row.name+" · "+row.format.toUpperCase()):null);
      if(row.issue && row.issue!=="steps")panel.append(el("p",{},problem(row.issue)));
      for(const step of row.steps||[]){
        const slot=row.slots[step.to];
        const src=report.edits.find(r=>r.index===step.from);
        const box=stack(el("strong",{},tr(saidGermanCopy["mod-port.from_"],"From ")+slotLabel(src)),help(reasons[step.method]));
        const playTarget=slot&&!slot.issue?listen(code,slot.index,edit?tr(saidGermanCopy["mod-port.before"],"Before"):tr(saidGermanCopy["mod-port.hear_target"],"Hear target"),edit):null;
        box.append(el("div",{className:"port-actions"},
          listen("mod",src.index,edit?tr(saidGermanCopy["mod-port.hear_replacement"],"Hear replacement"):tr(saidGermanCopy["mod-port.hear_mod"],"Hear mod"),edit),
          report.base?listen("base",src.index,tr(saidGermanCopy["mod-port.hear_original"],"Hear original")):null,playTarget));
        if(step.waveform)box.append(help(tr(saidGermanCopy["mod-port.original_audio_resembles_"],"Original audio resembles #")+(step.waveform.index+1)+" · "+step.waveform.similarity));
        if(row.bank && !edit){
          const number=el("input",{type:"number",inputMode:"numeric",min:1,max:row.slots.length,step:1,
            value:slot?String(slot.index+1):"",name:"slot-"+code+"-"+step.from});
          const chosen=help(slot?slotLabel(slot):notes.choose);
          const revise=()=>{
            current=null;agree.checked=false;
            playTarget?.remove();release();
            if(exportButton)exportButton.disabled=true;
            const idx=number.valueAsNumber-1;
            const item=row.slots[idx];
            (mapping[code]??={})[step.from]=Number.isInteger(idx)&&item?idx:-1;
            chosen.textContent=item?slotLabel(item):notes.mapping;
            status.textContent=tr(saidGermanCopy["mod-port.selection_changed_check_again_"],"Selection changed. Check again.");
            box.querySelector(".port-warning")?.remove();
          };
          number.oninput=revise;
          const list=el("details",{},el("summary",{},tr(saidGermanCopy["mod-port.find_an_entry"],"Find an entry")));
          const search=el("input",{type:"search",placeholder:tr(saidGermanCopy["mod-port.number_or_name"],"Number or name")});
          const hits=stack();
          function match(){
            const needle=search.value.trim().toLowerCase();
            const rows=row.slots.filter(s=>!s.issue && !s.input_only && (!needle || String(s.index+1)===needle || s.name?.toLowerCase().includes(needle)));
            hits.replaceChildren(help(rows.length>12?tr(saidGermanCopy["mod-port.first_12_results_refine_your_search_"],"First 12 results. Refine your search."):String(rows.length)),
              ...rows.slice(0,12).map(s=>button(slotLabel(s),()=>{
                number.value=String(s.index+1);revise();list.open=false;number.focus();
              })));
          }
          search.oninput=match;
          list.ontoggle=()=>{if(list.open)match();};
          list.append(field(tr(saidGermanCopy["mod-port.supported_entries"],"Supported entries"),search),hits);
          box.append(field(devices[code]+tr(saidGermanCopy["mod-port._destination_number_for_"]," · Destination number for #")+(step.from+1),number),chosen,list);
        }else if(slot)box.append(help(tr(saidGermanCopy["mod-port.destination_"],"Destination · ")+details(slot)));
        if(step.issue)box.append(el("p",{className:"port-warning"},problem(step.issue)));
        else{
          const padding=step.padding_frames/slot.rate;
          box.append(help((step.lossy?tr(saidGermanCopy["mod-port.recompressed"],"Recompressed"):"PCM16")+
            (padding?" · "+Math.round(padding*1000)+tr(saidGermanCopy["mod-port._ms_trailing_silence"]," ms trailing silence"):"")));
        }
        panel.append(box);
      }
      if(row.path)panel.append(el("code",{},row.path));
      results.append(panel);
    }
    results.append(button(tr(saidGermanCopy["mod-port.check_again"],"Check again"),()=>run("review",edit)));
    if(report.ready){
      exportButton=button(edit?tr(saidGermanCopy["mod-port.download_mod_copy"],"Download mod copy"):tr(saidGermanCopy["mod-port.download_mod_for_all_destinations"],"Download mod for all destinations"),()=>run("export",edit),{disabled:true,className:"primary"});
      results.append(help(tr(saidGermanCopy["mod-port.keep_the_zip_with_its_report_and_mapping_game_encodi"],"Keep the ZIP with its report and mapping. Game encoding can remove a WAV watermark. SAID can match exported files to the package by checksum. Test copies in the game.")),
        el("label",{className:"port-choice"},agree,tr(saidGermanCopy["mod-port.i_checked_the_entries_my_files_contain_only_speech_o"],"I checked the entries. My files contain only speech or sound effects that I may edit.")),
        exportButton,button(tr(saidGermanCopy["mod-port.save_mapping_only"],"Save mapping only"),()=>{
          if(current)downloadJSON("port-profile.json",JSON.stringify(current.profile,null,2));
          else status.textContent=notes.review;
        }));
    }
    status.textContent=report.ready?tr(saidGermanCopy["mod-port.all_destinations_checked_confirm_the_mapping_below_"],"All destinations checked. Confirm the mapping below."):
      tr(saidGermanCopy["mod-port.export_is_pending_check_each_destination_below_"],"Export is pending. Check each destination below.");
    if(edit && !report.ready){
      const output=report.outputs[edit.code];
      status.textContent=problem(output.steps?.[0]?.issue||output.issue);
    }
    status.focus();
  }
  function run(action,edit){
    if(working)return;
    if(action==="export" && (!current||!agree.checked))return;
    const files=edit?[...audioFiles("mod",edit),...audioFiles(edit.code,edit)]:collect(action);
    if(!files)return;
    const data={action,game:"general",source:source.value,mapping,fold:fold.checked};
    if(edit)Object.assign(data,{source:"take",mapping:{[edit.code]:{"0":edit.index}}});
    if(action==="export")Object.assign(data,{confirmed:true,review:current.review});
    else{current=null;agree.checked=false;results.replaceChildren();}
    send(data,files,status,response=>{
      if(action==="review"){show(response,edit);return;}
      downloadBlob(edit?"SAID-Remaster.zip":"SAID-Mod.zip",response.blob);
      status.textContent=tr(saidGermanCopy["mod-port.zip_verified_and_sent_to_the_browser_original_files_"],"ZIP verified and sent to the browser. Original files are unchanged.");
      status.focus();
    });
  }
  const format=el("select",{name:"port-format"},
    option("",tr(saidGermanCopy["mod-port.adapt_files_for_other_platforms"],"Adapt files for other platforms")),
    option("goldsrc","GoldSrc · WAV"),option("vpk","Source · custom"),
    option("redmod","REDmod · WAV"),option("stage","Insomniac · Overstrike"));
  const locationField=el("input",{name:"port-address",maxLength:180,autocomplete:"off",oninput:clear});
  const address=el("span");
  const kind=el("select",{name:"port-event",onchange:clear},
    ["ui","room","city","radio","street","low_occlusion","occlusion","2d"].map(k=>option(k,k)));
  const eventField=field(tr(saidGermanCopy["mod-port.sound_type"],"Sound type"),kind);
  const hint=help("");
  const stageFile=el("input",{name:"port-stage",type:"file",accept:".stage",onchange:clear});
  const template=field(tr(saidGermanCopy["mod-port.existing_stage_file"],"Existing .stage file"),stageFile);
  function pcExport(review){
    if(working)return;
    const take=inputs.mod.files[0];
    const stage=format.value==="stage";
    if(!take || (stage && !stageFile.files.length)){
      const missing=take?stageFile:inputs.mod;
      status.textContent=tr(saidGermanCopy["mod-port.choose_the_missing_file_"],"Choose the missing file.");
      missing.focus();return;
    }
    const files=[["mod",take]];
    if(stage)files.push(["base",stageFile.files[0]]);
    const payload={action:review?"pc_export":"pc_review",kind:format.value,
      target:locationField.value.trim(),mode:format.value==="redmod"?kind.value:""};
    if(review)Object.assign(payload,{review,confirmed:true});
    send(payload,files,status,response=>{
      if(review){
        downloadBlob("SAID-PC.zip",response.blob);
        status.textContent=tr(saidGermanCopy["mod-port.package_verified_nothing_was_installed_in_the_game_"],"Package verified. Nothing was installed in the game.");
        return;
      }
      const accepted=el("input",{type:"checkbox",autocomplete:"off",className:"pc-consent"});
      const download=button(tr(saidGermanCopy["mod-port.download_pc_package"],"Download PC package"),()=>{
        if(accepted.checked)pcExport(response.review);
      },{className:"primary"});
      download.disabled=true;
      accepted.onchange=()=>{download.disabled=!accepted.checked;};
      results.replaceChildren(title(tr(saidGermanCopy["mod-port.review_package"],"Review package")),
        el("strong",{},[game.value.trim(),response.game,response.target].filter(Boolean).join(" · ")),
        ...Object.keys(response.outputs).map(path=>el("code",{},path)),
        el("label",{className:"port-choice"},accepted,tr(saidGermanCopy["mod-port.i_have_permission_to_use_this_recording_and_checked_"],
          "I have permission to use this recording and checked the destination.")),download);
      status.textContent=tr(saidGermanCopy["mod-port.file_checked_in_game_behavior_is_unverified_"],"File checked. In-game behavior is unverified.");
      accepted.focus();
    });
  }
  const pc=stack(hint,template,field(address,locationField),eventField,
    button(tr(saidGermanCopy["mod-port.check_pc_package"],"Check PC package"),()=>pcExport(),{className:"primary"}));
  pc.hidden=true;
  const transfer=stack(button(tr(saidGermanCopy["mod-port.open_mod_as_working_copy"],"Open mod as working copy"),()=>scan(false,true)),
    original,
    el("h3",{className:"port-grid-heading"},tr(saidGermanCopy["mod-port.2_where_should_it_run_"],"2 · Where should it run?")),
    help(tr(saidGermanCopy["mod-port.choose_one_or_more_destinations_each_needs_its_match"],
      "Choose one or more destinations. Each needs its matching original file. SAID checks the audio format. Listing a platform does not guarantee game support.")),
    el("div",{className:"port-grid"},field(tr(saidGermanCopy["mod-port.search_platforms"],"Search platforms"),query),field(tr(saidGermanCopy["mod-port.manufacturer_or_group"],"Manufacturer or group"),vendor)),
    summary,el("div",{className:"port-catalog"},grid),selectedFiles,
    el("details",{},el("summary",{},tr(saidGermanCopy["mod-port.saved_mapping_and_stereo"],"Saved mapping and stereo")),saved,
      el("label",{className:"port-choice"},fold,tr(saidGermanCopy["mod-port.combine_stereo_when_the_destination_is_mono"],"Combine stereo when the destination is mono"))),
    ...(config.ai?[help(tr(saidGermanCopy["mod-port.for_multiple_choices_the_local_model_can_see_only_fo"],"For multiple choices, the local model can see only format indicators and missing inputs. No names or files."))]:[]),
    title(tr(saidGermanCopy["mod-port.3_check_and_export"],"3 · Check and export")),
    help(tr(saidGermanCopy["mod-port.up_to_64_mib_combined_selected_wav_adx_vag_and_dsp_v"],"Up to 64 MiB combined. Selected WAV, ADX, VAG and DSP variants are supported. No music or full games.")),
    el("div",{className:"port-actions"},button(tr(saidGermanCopy["mod-port.identify_files"],"Identify files"),()=>scan()),
      config.ai?button(tr(saidGermanCopy["mod-port.suggest_next_step"],"Suggest next step"),()=>scan(true)):null,
      button(tr(saidGermanCopy["mod-port.check_mapping"],"Check mapping"),()=>run("review"),{className:"primary"})));
  const originField=field(tr(saidGermanCopy["mod-port.the_mod_comes_from"],"The mod comes from"),source);
  const destination=el("summary",{},tr(saidGermanCopy["mod-port.special_pc_packages"],"Special PC packages"));
  options.append(title(tr(saidGermanCopy["mod-port.1_choose_a_file"],"1 · Choose a file")),mainFile,
    field(tr(saidGermanCopy["mod-port.game_optional_"],"Game (optional)"),game),matches,context,guide,
    el("details",{className:"port-package"},destination,
      help(tr(saidGermanCopy["mod-port.one_recording_can_suit_several_games_choose_a_packag"],"One recording can suit several games. Choose a package only for a specific PC game.")),
      field(tr(saidGermanCopy["mod-port.game_destination"],"Game destination"),format)),
    pc,assistant,originField,transfer);
  format.onchange=()=>{
    clear();
    const id=format.value,stage=id==="stage",red=id==="redmod";
    transfer.hidden=originField.hidden=assistant.hidden=!!id;
    pc.hidden=!id;
    destination.textContent=id?format.selectedOptions[0].textContent:tr(saidGermanCopy["mod-port.special_pc_packages"],"Special PC packages");
    eventField.hidden=!red;
    template.hidden=!stage;
    locationField.value="";
    address.textContent=red?tr(saidGermanCopy["mod-port.audio_event"],"Audio event"):stage?tr(saidGermanCopy["mod-port.span_asset_id_optional_"],"Span/asset ID (optional)"):tr(saidGermanCopy["mod-port.relative_game_path"],"Relative game path");
    locationField.placeholder=red?"event_name":stage?"0/0123456789ABCDEF":"sound/voice/line.wav";
    hint.textContent=tr(saidGermanCopy["mod-port.experimental_package_export_no_game_version_has_been"],"Experimental package export. No game version has been certified. ")+
      (red?tr(saidGermanCopy["mod-port.the_target_installation_must_support_redmod_a_wav_re"],"The target installation must support REDmod. A WAV replaces the chosen audio event. Check its name before deploying."):
      stage?tr(saidGermanCopy["mod-port.for_compatible_insomniac_pc_ports_one_native_audio_f"],"For compatible Insomniac PC ports. One native audio file from an existing mod, without conversion."):
      id==="vpk"?tr(saidGermanCopy["mod-port.use_the_sound_path_from_a_source_game_with_a_custom_"],"Use the sound path from a Source game with a custom folder. 16-bit PCM WAV."):
      tr(saidGermanCopy["mod-port.for_goldsrc_with_add_on_content_enabled_16_bit_mono_"],"For GoldSrc with add-on content enabled. 16-bit mono WAV at 11025 or 22050 Hz."));
  };
  root.append(el("h2",{},tr(saidGermanCopy["mod-port.port_a_mod"],"Port a mod")),el("p",{},tr(saidGermanCopy["mod-port.move_speech_and_effects_to_multiple_platforms_your_o"],"Move speech and effects to multiple platforms. Your originals stay unchanged.")),options,status,listener,found,results);
  if(take){
    const files=new DataTransfer();
    files.items.add(new File([take.clip],take.section?"section.wav":"recording.wav",{type:"audio/wav"}));
    inputs.mod.files=files.files;
    if(take.voice)imported.set(inputs.mod.files[0],take.voice);
    inputs.mod.dispatchEvent(new Event("change"));
    const origin=el("p",{},take.label," · ",take.section?tr(saidGermanCopy["mod-port.used_section_without_effects"],"Used section without effects"):tr(saidGermanCopy["mod-port.raw_recording"],"Raw recording"));
    mainFile.prepend(origin);
    mainFile.append(el("a",{href:take.back},tr(saidGermanCopy["mod-port.back_to_dialogue"],"Back to dialogue")));
    inputs.mod.addEventListener("change",()=>origin.remove(),{once:true});
    update();
  }
  if(initial)queueMicrotask(()=>{if(root.isConnected)suggest(false);});
  return root;
}

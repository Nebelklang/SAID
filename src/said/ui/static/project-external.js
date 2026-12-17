import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, el, field, icon, formatBytes, downloadJSON} from "./dom.js";

export function modIssueLabel(code,l) {
  return ({
    missing_translation:l(saidGermanCopy["project-external.missing_translation"],"Missing translation"),
    unchanged_text:l(saidGermanCopy["project-external.same_wording_as_the_original"],"Same wording as the original"),
    placeholder_mismatch:l(saidGermanCopy["project-external.check_placeholders"],"Check placeholders"),
    numbers_changed:l(saidGermanCopy["project-external.check_numbers"],"Check numbers"),
    markup_changed:l(saidGermanCopy["project-external.check_markup"],"Check markup"),
    line_breaks_changed:l(saidGermanCopy["project-external.line_breaks_differ"],"Line breaks differ"),
    replacement_character:l(saidGermanCopy["project-external.possible_encoding_issue"],"Possible encoding issue"),
    quiet:l(saidGermanCopy["project-external.low_peak_level"],"Low peak level"),
    silent:l(saidGermanCopy["project-external.digital_silence"],"Digital silence"),
    full_scale:l(saidGermanCopy["project-external.full_scale_reached_listen_for_distortion_"],"Full scale reached. Listen for distortion."),
    unchecked:l(saidGermanCopy["project-external.audio_unchecked_use_a_short_wav_file_"],"Audio unchecked. Use a short WAV file.")
  })[code] || l(saidGermanCopy["project-external.review_manually"],"Review manually");
}

export function externalImport(request, {busy, lock, accept, release, projectTarget}) {
  const de=()=>document.documentElement.lang==="de";
  const l=(a,b)=>()=>de()?a:b;
  const tr=(a,b)=>l(a,b)();
  const option=(value,label)=>el("option",{value},label);
  const none=()=>option("",l(saidGermanCopy["project-external.no_association"],"No association"));
  const message=el("small",{role:"status",tabIndex:-1});
  const sample=el("div",{className:"stack"});
  const form=el("div",{className:"stack",hidden:true});
  const items=el("div",{className:"stack"});
  const selected=el("strong");
  const clear=button(l(saidGermanCopy["project-external.use_another_source"],"Use another source"),release);
  const active=el("div",{className:"stack",hidden:true},selected,clear);
  const pickButton=button([icon("projects"),l(saidGermanCopy["project-external.choose_project_folder"],"Choose project folder")],pick,{className:"external-pick"});
  const pasted=el("input",{className:"external-folder-path",maxLength:400,autocomplete:"off",spellcheck:false});
  const direct=el("details",{className:"external-direct"},
    el("summary",{},l(saidGermanCopy["project-external.paste_a_folder_path"],"Paste a folder path")),
    field(l(saidGermanCopy["project-external.local_project_folder"],"Local project folder"),pasted),
    button(l(saidGermanCopy["project-external.confirm_on_this_pc"],"Confirm on this PC"),()=>pick(pasted.value.trim().replace(/^"(.+)"$/,"$1")),{className:"external-confirm"}));
  const draft=el("div",{className:"stack"},pickButton,direct,
    el("small",{},l(saidGermanCopy["project-external.revising_a_game_mod_choose_its_extracted_folder_pair"],
      "Revising a game mod? Choose its extracted folder, pair the original and translation and check the preview. The mod stays unchanged.")),
    el("small",{},l(saidGermanCopy["project-external.combine_dialogue_files_or_image_pages_large_media_st"],
      "Combine dialogue files or image pages. Large media stay where they are.")),form);
  const panel=el("details",{className:"external-import"},el("summary",{},
    l(saidGermanCopy["project-external.import_existing_project"],"Import existing project")),draft,active,message);
  draft.append(el("small",{},l(saidGermanCopy["project-external.including_dubforge_projects_fcproj_with_existing_voi"],
    "Including DubForge projects (.fcproj) with existing voice recordings.")));
  const additions=el("select",{className:"external-add-file"});
  const extra=el("details",{className:"extra-sources"},el("summary",{},l(saidGermanCopy["project-external.more_files"],"More files")),
    field(l(saidGermanCopy["project-external.additional_source"],"Additional source"),additions),button(l(saidGermanCopy["project-external.add"],"Add"),()=>add([additions.value]),{className:"external-add"}));
  const preview=button("",inspect,{className:"external-preview"});
  const supported=el("details",{},el("summary",{},l(saidGermanCopy["project-external.supported_files"],"Supported files")),
    el("p",{},l(saidGermanCopy["project-external.text_json_srt_vtt_ass_csv_tsv_po_xliff_or_resx_table"],
      "Text, JSON, SRT, VTT, ASS, CSV, TSV, PO, XLIFF or RESX. Tables need a column such as source or text. PP-OCRv6 reads PNG and JPEG locally.")),
    el("p",{},l(saidGermanCopy["project-external.up_to_16_files_for_one_work_suggestions_use_names_an"],
      "Up to 16 files for one work. Suggestions use names and an optional local language check. The result is a JSON project. Original files stay unchanged.")));
  form.append(items,extra,preview,sample);
  draft.insertBefore(supported,form);
  let result,files,media,parts=[];
  const file=id=>result.items.find(i=>i.id===id);
  const warn=text=>{message.textContent=text;message.focus();};
  const pages=el("div",{className:"row game-files",hidden:true});
  form.before(pages);
  function reset(){
    pages.hidden=true;
    form.hidden=true;
    items.replaceChildren();
    sample.replaceChildren();
    message.textContent="";
    parts=[];
    result=null;
  }
  function show(binding){
    reset();
    active.hidden=!binding;
    draft.hidden=!!binding;
    selected.textContent=binding?.name || "";
    panel.open=!!binding;
  }
  async function send(data,status){
    lock(true);
    message.textContent=status||tr(saidGermanCopy["project-external.checking_local_selection_"],"Checking local selection…");
    try {
      const response=await request("/api/project-external",data);
      message.textContent="";
      return panel.isConnected?response:null;
    } catch (reason) {
      const issue=reason.body?.error;
      if(issue==="externalInline" && reason.body.reason){
        const {line,reason:flag}=reason.body;
        const where=Number.isSafeInteger(line) && line>0?tr(saidGermanCopy["project-external.line_"],"Line ")+line+" · ":"";
        let action=tr(saidGermanCopy["project-external.check_placeholder_ids_and_order_in_source_and_transl"],"Check placeholder IDs and order in source and translation.");
        if(flag==="pair")action=tr(saidGermanCopy["project-external.this_section_is_missing_a_text_pair_export_a_copy_wi"],"This section is missing a text pair. Export a copy with source and target fields for every entry.");
        if(flag==="unknown_state")action=tr(saidGermanCopy["project-external.the_workflow_status_is_unknown_check_it_in_the_sourc"],"The workflow status is unknown. Check it in the source tool and export a compatible copy.");
        if(["approved","locked","protected_state","cannot_copy","copy_only"].includes(flag))
          action=tr(saidGermanCopy["project-external.this_section_is_protected_export_editable_sections_a"],"This section is protected. Export editable sections as a separate file. Keep the original lock.");
        if(flag==="language")action=tr(saidGermanCopy["project-external.check_this_section_s_target_language_"],"Check this section’s target language.");
        warn("XLIFF · "+where+action);
        return;
      }
      warn(({
        externalWorkspace:tr(saidGermanCopy["project-external.cannot_read_this_project_safely_check_version_timeli"],"Cannot read this project safely. Check version, timelines and project file."),
        externalModel:tr(saidGermanCopy["project-external.configure_local_pp_ocrv6_under_models_first_"],"Configure local PP-OCRv6 under Models first."),
        externalInline:tr(saidGermanCopy["project-external.check_the_xliff_target_language_and_matching_placeho"],
          "Check the XLIFF target language and matching placeholder IDs and order."),
        externalCueIdentity:tr(saidGermanCopy["project-external.conflicting_subtitles_compare_timebases_speakers_and"],
          "Conflicting subtitles. Compare timebases, speakers and cue IDs or remove the second file."),
        externalPair:tr(saidGermanCopy["project-external.no_matching_translations_check_ids_intervals_or_targ"],"No matching translations. Check IDs, intervals or target column, or clear the selection."),
        externalLimit:tr(saidGermanCopy["project-external.split_the_selection_up_to_20_000_entries_and_8_mib_p"],"Split the selection. Up to 20,000 entries and 8 MiB project text.")
      })[issue]||tr(saidGermanCopy["project-external.check_encoding_format_and_size_up_to_4_mib_utf_8_tex"],
        "Check encoding, format and size. Up to 4 MiB UTF-8 text or 16 MiB per image."));
    } finally {lock(false);}
  }
  let gameSelection=null, gameAction=null;
  async function pick(path,selection=null,action=null,offset=0,query=""){
    if(busy())return;
    const next=await send(selection?{action,revision:selection.revision,offset,query}:typeof path==="string"?{action:"path",path}:{action:"pick"});
    if(!next || next.cancelled)return;
    reset();
    pasted.value="";direct.open=false;
    gameSelection=selection;gameAction=action;
    result=next;
    files=result.items.filter(r=>r.kind!=="media");
    media=result.items.filter(r=>r.kind==="media");
    form.hidden=!files.length;
    if(files.length)add([files[0].id]);
    const nativeFiles=files.filter(i=>i.kind==="workspace");
    message.textContent=(files.length?tr(saidGermanCopy["project-external.sources_found_"],"Sources found · ")+files.length:
      tr(saidGermanCopy["project-external.no_source_found_use_track_selection_below_for_mkv_or"],"No source found. Choose the video file separately and select its track."))+
      (result.partial || result.skipped ? tr(saidGermanCopy["project-external._partial_scan_choose_a_subfolder_if_needed_"]," · Partial scan. Choose a subfolder if needed."):"");
    if(nativeFiles.length)message.textContent=nativeFiles.length+tr(saidGermanCopy["project-external._project_files_newest_first"]," project files · newest first")+
      (result.partial?tr(saidGermanCopy["project-external._more_files_in_folder"]," · more files in folder"):"");
    if(selection && (next.total>512 || query)){
      const term=el("input",{type:"search",value:query,maxLength:200,
        "aria-label":tr("Dateinamen filtern","Filter filenames"),placeholder:tr("Dateiname oder Unterordner","Filename or subfolder")});
      const move=(start,filter)=>{
        if((parts.length>1 || sample.childElementCount) && !confirm(tr(
          "Importauswahl ersetzen? Die Originaldateien bleiben erhalten.","Replace the import selection? Original files are unchanged.")))return;
        pick(null,selection,action,start,filter);
      };
      term.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();move(0,term.value.trim());}};
      pages.hidden=false;
      pages.replaceChildren(term,button(l("Suchen","Search"),()=>move(0,term.value.trim())),
        el("span",{},next.total?(offset+1)+" – "+(offset+files.length)+" / "+next.total:tr("Keine Treffer","No matches")),
        button(l("Zurück","Previous"),()=>move(offset-512,query),{disabled:!offset}),
        button(l("Weiter","Next"),()=>move(offset+512,query),{disabled:offset+files.length>=next.total}));
      message.textContent="";
      term.focus();
    }else if(!files.length)message.focus();
    if(selection && files.length===1)await inspect();
  }
  const opts=rows=>rows.map(r=>option(r.id,r.name));
  const matches=item=>media.filter(r=>r.stem===item.stem);
  function fresh(item){
    const assets=matches(item);
    return {item,media:assets.length===1?assets[0].id:"",reference:""};
  }
  function add(ids){
    if(busy())return;
    const seen=new Set(parts.map(p=>p.item.id));
    const extra=ids.filter(id=>id && !seen.has(id));
    if(parts.length+extra.length>16)return warn(tr(saidGermanCopy["project-external.up_to_16_sources_select_files_individually_"],"Up to 16 sources. Select files individually."));
    parts.push(...extra.map(id=>fresh(file(id))));
    render(parts.length-1);
  }
  function render(focus){
    sample.replaceChildren();
    message.textContent="";
    const taken=new Set(parts.map(p=>p.item.id));
    const native=parts[0]?.item.kind==="workspace";
    const remaining=files.filter(i=>!taken.has(i.id)&&i.kind!=="workspace");
    extra.hidden=native||!remaining.length || parts.length>=16;
    additions.replaceChildren(...opts(remaining));
    const multi=parts.length>1;
    preview.textContent=native?tr(saidGermanCopy["project-external.check_project_and_recordings"],"Check project and recordings"):multi?tr(saidGermanCopy["project-external.preview_selection"],"Preview selection")+" · "+parts.length:
      parts[0].item.kind==="ocr"?tr(saidGermanCopy["project-external.read_image_locally_with_pp_ocrv6"],"Read image locally with PP-OCRv6"):tr(saidGermanCopy["project-external.create_preview"],"Create preview");
    items.replaceChildren(...parts.map((p,i)=>{
      const item=p.item;
      const src=el("select",{className:"external-source"},...opts(files.filter(r=>(!multi||r.kind!=="workspace")&&(r===item||!taken.has(r.id)))));
      src.value=item.id;
      src.onchange=()=>{parts[i]=fresh(file(src.value));render(i);};
      const title=[item.work,item.language,item.episode && "S"+item.season+"E"+item.episode].filter(Boolean).join(" · ");
      const section=el("section",{className:"stack"},
        field((multi?(i+1)+". ":"")+tr(saidGermanCopy["project-external.folder_source"],"Folder source"),src),
        el("small",{},title));
      if(native){
        section.append(el("small",{},tr(saidGermanCopy["project-external.dubforge_last_modified_"],"DubForge · last modified ")+new Date(item.modified).toLocaleString()),
          el("small",{},l(saidGermanCopy["project-external.only_local_voice_takes_in_recordings_will_be_linked_"],
            "Only local voice takes in Recordings will be linked. Files stay in the original folder.")));
        return section;
      }
      const change=step=>{parts.splice(i,1);parts.splice(i+step,0,p);render(i+step);};
      if(multi)section.append(el("div",{className:"row"},
        button("↑",()=>change(-1),{disabled:i===0,"aria-label":tr(saidGermanCopy["project-external.move_file_up"],"Move file up")}),
        button("↓",()=>change(1),{disabled:i===parts.length-1,"aria-label":tr(saidGermanCopy["project-external.move_file_down"],"Move file down")}),
        button(l(saidGermanCopy["project-external.remove"],"Remove"),()=>{parts.splice(i,1);render(Math.min(i,parts.length-1));})));
      const suggestions=el("div",{className:"stack"});
      const group=button(l(saidGermanCopy["project-external.find_related_files"],"Find related files"),async()=>{
        if(busy())return;
        const found=await send({action:"group",scan:result.scan,source:item.id});
        if(!found || !section.isConnected)return;
        suggestions.replaceChildren();
        const seq=found.sequence.map(file).filter(row=>sameEpisode(item,row));
        if(!multi && seq.length>1){
          suggestions.append(el("small",{},seq.length+" · "+seq[0].name+" … "+seq.at(-1).name),
            button(l(saidGermanCopy["project-external.select_sequence"],"Select sequence"),()=>{
              if(seq.length>16)return warn(tr(saidGermanCopy["project-external.more_than_16_files_add_files_individually_"],"More than 16 files. Add files individually."));
              parts=seq.map(r=>r===item?p:fresh(r));render(0);
            },{className:"external-sequence"}));
        }
        for(const id of found.translations.filter(id=>candidates.includes(file(id)))){
          suggestions.append(button(tr(saidGermanCopy["project-external.use_as_translation_"],"Use as translation · ")+file(id).name,
            ()=>{p.reference=id;render(i);},{className:"external-match"}));
        }
        if(!suggestions.childElementCount)suggestions.append(el("small",{},l(saidGermanCopy["project-external.no_clear_match_you_can_add_files_individually_"],"No clear match. You can add files individually.")));
        if(found.uncertain.length)suggestions.append(el("small",{},tr(saidGermanCopy["project-external.ambiguous_omitted_"],"Ambiguous, omitted · ")+found.uncertain.length));
        (suggestions.querySelector("button")||group).focus();
      },{className:"external-group"});
      if(files.length>1)section.append(group,suggestions);
      const cues=r=>["srt","vtt","webvtt","ass"].includes(r.format);
      const candidates=remaining.filter(r=>cues(item)?cues(r):["json","resx"].includes(item.format)&&item.format===r.format);
      if(!candidates.includes(file(p.reference)))p.reference="";
      if(["csv","tsv","po","xlf","xliff"].includes(item.format)){
        const inline=el("input",{type:"checkbox",checked:!!p.inline,className:"external-inline"});
        inline.onchange=()=>{p.inline=inline.checked;sample.replaceChildren();};
        section.append(el("label",{className:"row"},inline,l(saidGermanCopy["project-external.check_translations_in_this_file_too"],"Check translations in this file too")));
      }
      if(candidates.length){
        const ref=el("select",{className:"external-translation"},none(),...opts(candidates));
        ref.value=p.reference;
        ref.onchange=()=>{p.reference=ref.value;sample.replaceChildren();};
        section.append(field(l(saidGermanCopy["project-external.previous_translation_optional_"],"Previous translation (optional)"),ref));
      }
      if(media.length){
        const select=el("select",{className:"external-media"},none(),...opts(media));
        select.value=p.media;
        select.onchange=()=>{p.media=select.value;sample.replaceChildren();};
        section.append(field(l(saidGermanCopy["project-external.media_file_reference_only_"],"Media file (reference only)"),select));
        if(p.media)section.append(el("small",{},l(saidGermanCopy["project-external.check_association_no_track_will_be_copied_"],"Check association. No track will be copied.")));
      }
      return section;
    }));
    items.children[focus]?.querySelector("select").focus();
  }
  function sameEpisode(a,b){
    return (!a.episode && !b.episode) || (!!a.episode && !!b.episode &&
      Number(a.episode)===Number(b.episode)&&Number(a.season)===Number(b.season)&&a.work===b.work);
  }
  const resetReviews=()=>sample.querySelectorAll(".catalog-review").forEach(row=>row.replaceChildren());
  projectTarget?.addEventListener("input",resetReviews);
  projectTarget?.addEventListener("change",resetReviews);
  function templateCheck(section,p,target){
    const fmt=p.item.format;
    const pair=["json","resx"].includes(fmt) && file(p.reference)?.format===fmt;
    if(!pair && !["csv","tsv","po"].includes(fmt))return;
    const review=el("div",{className:"catalog-review stack",role:"status"});
    const choose=pair||p.inline?target:projectTarget;
    const preview=button(tr(saidGermanCopy["project-external.check_return_format"],"Check return format")+" · "+fmt.toUpperCase(),async()=>{
      if(busy())return;
      const locale=choose?.value.trim();
      if(!locale){
        review.textContent=choose===target?tr(saidGermanCopy["project-external.enter_the_existing_translation_language_first_"],"Enter the existing translation language first."):
          tr(saidGermanCopy["project-external.enter_the_project_target_language_first_"],"Enter the project target language first.");
        choose?.focus();
        return;
      }
      review.textContent=tr(saidGermanCopy["project-external.checking_template_"],"Checking template…");
      const data=await send({action:"catalog",ticket:p.view.ticket,locale});
      if(!review.isConnected||choose.value.trim()!==locale)return;
      if(!data){
        review.textContent=tr(saidGermanCopy["project-external.cannot_check_this_template_check_the_language_and_re"],
          "Cannot check this template. Check the language and refresh the preview.");
        return;
      }
      const labels={
        status:tr(saidGermanCopy["project-external.target_text_protected_by_status"],"Target text protected by status"),
        formula:tr(saidGermanCopy["project-external.possible_formula_in_the_translation_cell"],"Possible formula in the translation cell"),
        keys:tr(saidGermanCopy["project-external.different_keys_in_the_two_files"],"Different keys in the two files"),
        unsafe_key:tr(saidGermanCopy["project-external.ambiguous_spelling_of_a_key"],"Ambiguous spelling of a key"),
        unsafe_text:tr(saidGermanCopy["project-external.empty_text_or_control_characters"],"Empty text or control characters"),
        duplicate:tr(saidGermanCopy["project-external.duplicate_key"],"Duplicate key"),
        language:tr(saidGermanCopy["project-external.different_target_language_in_template"],"Different target language in template"),
        markup:tr(saidGermanCopy["project-external.inline_formatting"],"Inline formatting"),
        columns:tr(saidGermanCopy["project-external.ambiguous_translation_column"],"Ambiguous translation column"),
        width:tr(saidGermanCopy["project-external.no_room_for_another_column"],"No room for another column"),
        encoding:tr(saidGermanCopy["project-external.check_the_po_encoding"],"Check the PO encoding"),
        plural:tr(saidGermanCopy["project-external.plural_forms_cannot_be_mapped_safely"],"Plural forms cannot be mapped safely"),
        fuzzy:tr(saidGermanCopy["project-external.fuzzy_po_entry"],"Fuzzy PO entry")
      };
      review.replaceChildren(el("strong",{},(data.reference?tr(saidGermanCopy["project-external.translation_template"],"Translation template"):tr(saidGermanCopy["project-external.source_template"],"Source template"))+" · "+data.locale));
      if(!data.issues.length)review.append(el("small",{},tr(saidGermanCopy["project-external.no_known_template_conflicts_check_the_translations_a"],
        "No known template conflicts. Check the translations again at export.")));
      for(const row of data.issues){
        const places=row.positions.map(([a,b])=>a===b?a:a+"–"+b);
        const suffix=places.length?tr(saidGermanCopy["project-external._entry_"]," · Entry ")+places.join(", ")+(row.hits>places.length?" …":""):"";
        review.append(el("small",{className:"agent-warning"},(labels[row.code]||tr(saidGermanCopy["project-external.review_file_structure"],"Review file structure"))+
          (row.copy_only?tr(saidGermanCopy["project-external._keep_unchanged"]," · Keep unchanged"):"")+" · "+row.hits+suffix));
      }
      if(data.issues.some(entry=>!entry.copy_only))review.append(el("small",{},tr(
        saidGermanCopy["project-external.return_using_this_layout_is_blocked_check_the_origin"],
        "Return using this layout is blocked. Check the original template or work with the text as JSON.")));
      if(preview.isConnected)preview.focus({preventScroll:true});
    },{className:"catalog-check"});
    section.append(preview,review);
  }
  function directionDetails(lang){
    const why={
      language:tr(saidGermanCopy["project-external.different_languages"],"different languages"),
      script:tr(saidGermanCopy["project-external.different_scripts"],"different scripts"),
      region:tr(saidGermanCopy["project-external.different_regions"],"different regions"),
      unpaired_script_region:tr(saidGermanCopy["project-external.script_and_region_are_specified_separately"],"script and region are specified separately"),
      primary_alias:tr(saidGermanCopy["project-external.different_codes_for_the_same_language"],"different codes for the same language"),
      branch_label:tr(saidGermanCopy["project-external.ambiguous_asset_label"],"ambiguous asset label"),
      identical:tr(saidGermanCopy["project-external.identical_language_codes"],"identical language codes"),
      shared_primary:tr(saidGermanCopy["project-external.language_variants_overlap"],"language variants overlap"),
      mixed:tr(saidGermanCopy["project-external.mixed_languages_in_text_samples"],"mixed languages in text samples"),
      missing:tr(saidGermanCopy["project-external.missing_language_declaration"],"missing language declaration"),
      invalid:tr(saidGermanCopy["project-external.unknown_language_code"],"unknown language code"),
      invalid_content_tag:tr(saidGermanCopy["project-external.unclear_model_suggestion"],"unclear model suggestion")
    };
    return (lang.details||[]).map(d=>{
      const role=d.issue==="overlapping_locales"?tr(saidGermanCopy["project-external.both_sides"],"Both sides"):
        d.issue.startsWith("source_")?tr(saidGermanCopy["project-external.source"],"Source"):tr(saidGermanCopy["project-external.translation"],"Translation");
      const labels=d.reasons.map(code=>why[code]).filter(Boolean);
      if(d.issue.endsWith("_content_conflict")){
        const model=d.evidence_indices.map(i=>lang.evidence[i]).find(e=>e.origin==="content");
        if(model?.language)labels.unshift(tr(saidGermanCopy["project-external.model_suggests_"],"Model suggests ")+model.language);
      }
      return el("small",{className:"direction-reason"},role+" · "+(labels.join(", ")||tr(saidGermanCopy["project-external.check_declaration"],"Check declaration")));
    });
  }
  function hint(item,result,direction,role){
    const declared=direction?.[role];
    const labels=[declared,item.language,item.folder_language,result.language].filter(Boolean);
    const normalized=labels.map(x=>x.replaceAll("_","-").toLowerCase()).sort((a,b)=>b.length-a.length);
    const conflict=direction?.status==="review" || result.status==="mixed" ||
      normalized.some(x=>x!==normalized[0] && !normalized[0].startsWith(x+"-"));
    const notes=[declared && "XLIFF "+declared,item.language && tr(saidGermanCopy["project-external.file_"],"File ")+item.language,
      item.folder_language && tr(saidGermanCopy["project-external.folder_"],"Folder ")+item.folder_language,
      result.language && tr(saidGermanCopy["project-external.language_model_"],"Language model ")+result.language,
      result.status==="mixed" && tr(saidGermanCopy["project-external.mixed_text"],"Mixed text")];
    return {code:conflict?"":labels[0]||"",conflict,
      label:[...notes,conflict && tr(saidGermanCopy["project-external.choose_language_manually"],"Choose language manually")].filter(Boolean).join(" · ")||
        tr(saidGermanCopy["project-external.language_unknown"],"Language unknown")};
  }
  function modReview(section,p) {
    const report=el("div",{className:"mod-report stack",role:"status",tabIndex:-1});
    const check=button(l(saidGermanCopy["project-external.check_mod_for_issues"],"Check mod for issues"),async()=>{
      if(busy())return;
      report.replaceChildren();
      const data=await send({action:"mod_review",ticket:p.view.ticket},tr(saidGermanCopy["project-external.checking_paired_text_and_linked_recordings_"],
        "Checking paired text and linked recordings…"));
      if(!data || !report.isConnected)return;
      if(data.paired){
        report.append(el("strong",{},data.compared+" / "+data.lines+tr(saidGermanCopy["project-external._text_pairs_"]," text pairs · ")+
          data.flagged+tr(saidGermanCopy["project-external._lines_to_review"]," lines to review")));
        for(const row of data.issues){
          report.append(el("div",{className:"agent-warning"},el("strong",{},modIssueLabel(row.code,l)," · "+row.count),
            el("div",{},tr(saidGermanCopy["project-external.lines_"],"Lines ")+row.lines.slice(0,8).join(", ")+(row.count>8?" …":""))));
        }
        if(data.extra_targets)report.append(el("small",{},data.extra_targets+tr(saidGermanCopy["project-external._additional_targets_without_a_match"],
          " additional targets without a match")));
      } else {
        report.append(el("p",{},l(saidGermanCopy["project-external.for_a_comparison_select_the_original_as_source_and_t"],
          "For a comparison, select the original as source and the mod as translation.")));
      }
      const audio=data.recordings;
      if(audio.length){
        report.append(el("strong",{},audio.length+" / "+data.available_recordings+
          tr(saidGermanCopy["project-external._recordings_included"]," recordings included")));
        for(const take of audio){
          const facts=[take.line?tr(saidGermanCopy["project-external.line_"],"Line ")+take.line:tr(saidGermanCopy["project-external.linked_file"],"Linked file")];
          if(take.rate)facts.push(take.rate+" Hz",take.channels+tr(saidGermanCopy["project-external._channels"]," channels"));
          if(Number.isFinite(take.peak_dbfs))facts.push(take.peak_dbfs.toFixed(1)+" dBFS");
          report.append(el("div",{},facts.join(" · "),
            take.flags.map(code=>el("div",{className:"agent-warning"},modIssueLabel(code,l)))));
        }
      } else report.append(el("small",{},l(saidGermanCopy["project-external.no_linked_audio_checked_"],"No linked audio checked.")));
      report.append(el("p",{},l(saidGermanCopy["project-external.after_import_open_dialogue_and_edit_the_existing_tra"],
        "After import, open Dialogue and edit the existing translation as a draft. Compare meaning, address and acting with the original. This check grants no approval.")),
        button(l(saidGermanCopy["project-external.save_review_report"],"Save review report"),()=>downloadJSON("SAID-mod-review.json",JSON.stringify(data,null,2))));
      report.focus();
      report.scrollIntoView({block:"nearest"});
    },{className:"mod-check"});
    section.append(el("div",{className:"stack mod-review"},check,report));
  }
  async function inspect(){
    if(busy())return;
    sample.replaceChildren();
    const group=parts.slice();
    const seen=new Set(), localeHints=[], inputHints=[];
    let bytes=0,total=0,cost=0;
    for(const [i,p] of group.entries()){
      if(!sameEpisode(p.item,group[0].item) || (p.reference && !sameEpisode(file(p.reference),p.item)))
        return warn(tr(saidGermanCopy["project-external.one_episode_per_project_check_season_and_episode_"],"One episode per project. Check season and episode."));
      cost+=p.item.bytes+(file(p.reference)?.bytes||0);
      if(cost>64*1024*1024)return warn(tr(saidGermanCopy["project-external.over_64_mib_of_sources_split_the_selection_"],"Over 64 MiB of sources. Split the selection."));
      const request={action:"preview",scan:result.scan,source:p.item.id,media:p.media,reference:p.inline?"embedded":p.reference};
      const view=await send(request,p.item.kind==="workspace"?tr(saidGermanCopy["project-external.opening_project_and_verifying_recording_checksums_"],"Opening project and verifying recording checksums…"):tr(saidGermanCopy["project-external.checking_"],"Checking ")+(i+1)+" / "+group.length+" · "+p.item.name);
      if(!view){
        if(panel.isConnected)warn(p.item.name+" · "+message.textContent);
        return;
      }
      if(p!==parts[i])return;
      if(seen.has(view.origin.sha256))return warn(tr(saidGermanCopy["project-external.remove_duplicate_file_"],"Remove duplicate file · ")+p.item.name);
      seen.add(view.origin.sha256);
      bytes+=view.bytes;
      total+=view.count;
      if(total>20000 || bytes>8*1024*1024)return warn(tr(saidGermanCopy["project-external.split_selection_up_to_20_000_entries_and_8_mib_"],"Split selection. Up to 20,000 entries and 8 MiB."));
      if(!p.view || p.view.origin.sha256!==view.origin.sha256)
        p.rows=view.sample.map((text,index)=>({text,index,use:true}));
      p.view=view;
      inputHints.push(hint(p.item,view.language,view.direction,"source"));
      if(view.direction && inputHints[i].conflict){
        view.direction={...view.direction,status:"review"};
      }
      if(view.workspace)localeHints.push(hint({language:view.workspace.target},view.reference_language));
      if(p.reference||p.inline)localeHints.push(hint(file(p.reference)||{},view.reference_language,view.direction,"target"));
    }
    const common=values=>{
      const codes=new Set(values.map(v=>v.code).filter(Boolean));
      return codes.size===1 && !values.some(v=>v.conflict)?[...codes][0]:"";
    };
    const workspace=group[0].view.workspace;
    const sourceCode=workspace?.source||common(inputHints);
    const refCodes=new Set(localeHints.map(v=>v.code.toLowerCase().split("-")[0]).filter(Boolean));
    if(refCodes.size>1)return warn(tr(saidGermanCopy["project-external.translations_appear_to_use_multiple_languages_choose"],
      "Translations appear to use multiple languages. Choose one reference language per import."));
    const target=el("input",{className:"external-locale",maxLength:40,placeholder:"de",value:workspace?.target||common(localeHints),readOnly:!!workspace});
    const summary=el("strong",{tabIndex:-1});
    const apply=button(l(saidGermanCopy["project-external.use_as_source"],"Use as source"),()=>{
      if(busy()||apply.disabled)return;
      const tickets=group.map(p=>p.item.kind==="ocr"?{
        ticket:p.view.ticket,lines:p.rows.filter(r=>r.use).map(({index,text})=>({index,text:text.trim()}))
      }:p.view.ticket);
      const ticket=tickets.length===1 && !localeHints.length?tickets[0]:
        {parts:tickets,...(localeHints.length?{locale:target.value.trim()}:{})};
      if(new TextEncoder().encode(JSON.stringify(ticket)).length>220*1024)
        return warn(tr(saidGermanCopy["project-external.too_many_corrections_split_selection_"],"Too many corrections. Split selection."));
      const first=group[0];
      const nameStem=first.item.work.replace(/[. _-]*\d+$/,"").trim();
      const work=group.length>1 && nameStem && group.every(p=>p.item.work.startsWith(nameStem)) ? nameStem:first.item.work;
      const name=[first.item.name,group.length>1&&"+"+(group.length-1),file(first.media)?.name,
        localeHints.length&&tr(saidGermanCopy["project-external.reference_"],"Reference ")+target.value.trim()].filter(Boolean).join(" · ");
      accept({ticket,name,gameAction},{...first.item,work,language:sourceCode},gameSelection);
    },{className:"external-apply"});
    function check(){
      const rows=group.filter(p=>p.item.kind==="ocr").map(p=>p.rows.filter(r=>r.use));
      apply.disabled=rows.some(set=>!set.length||set.some(r=>!r.text.trim()||r.text.length>1024))||
        (!!localeHints.length&&!/^[a-z]{2,8}([-_][a-z0-9]{1,8})*$/i.test(target.value.trim()));
      const included=total-group.filter(p=>p.item.kind==="ocr").reduce((n,p)=>n+p.rows.filter(r=>!r.use).length,0);
      summary.textContent=group.length+(group.length===1?tr(saidGermanCopy["project-external._file_"]," file · "):tr(saidGermanCopy["project-external._files_"]," files · "))+included+tr(saidGermanCopy["project-external._entries_"]," entries · ")+Math.ceil(bytes/1024)+" KiB";
    }
    sample.append(summary);
    if(workspace){
      const w=workspace;
      sample.append(el("div",{className:"stack dubforge-summary"},
        el("strong",{},w.source+" → "+w.target+" · "+w.source_cues+" / "+w.target_cues+tr(saidGermanCopy["project-external._subtitles"]," subtitles")),
        el("span",{},w.voiced+" / "+w.activities+tr(saidGermanCopy["project-external._cues_with_recordings_"]," cues with recordings · ")+w.files+tr(saidGermanCopy["project-external._files"]," files")),
        w.files>0&&el("small",{className:"external-volume"},w.linked+tr(saidGermanCopy["project-external._links_"]," links · ")+formatBytes(w.bytes)+
          tr(saidGermanCopy["project-external._in_the_recordings_folder_audio_stays_in_place_keep_"],
             " in the recordings folder. Audio stays in place. Keep the original folder.")),
        el("small",{},w.by_id+tr(saidGermanCopy["project-external._by_id_"]," by ID · ")+w.by_time+tr(saidGermanCopy["project-external._proposed_by_time_only"]," proposed by time only")),
        w.overlap_only>0 && el("small",{className:"time-context"},tr(saidGermanCopy["project-external.of_these_"],"Of these, ")+w.overlap_only+
          tr(saidGermanCopy["project-external._overlap_in_time_only_check_each_source_line_"]," overlap in time only. Check each source line.")),
        w.edge_overlap>0 && el("strong",{className:"agent-warning"},w.edge_overlap+
          tr(saidGermanCopy["project-external._include_a_caption_overlapping_by_less_than_40_ms_"]," include a caption overlapping by less than 40 ms.")),
        el("small",{},tr(saidGermanCopy["project-external.compare_the_working_translation_in_the_editor_all_im"],
          "Compare the working translation in the editor. All imported text remains unapproved.")),
        w.time_differences>0 && el("small",{},w.time_differences+tr(saidGermanCopy["project-external._different_edit_windows_compare_both_times_in_the_di"],
          " different edit windows · compare both times in the dialogue editor")),
        w.muted_items>0 && el("small",{},w.muted_items+tr(saidGermanCopy["project-external._muted_in_the_timeline"]," muted in the timeline")),
        w.unresolved>0 && el("small",{},w.unresolved+tr(saidGermanCopy["project-external._without_matching_timeline_item"]," without matching timeline item")),
        (w.unassigned||0)>0 && el("small",{},w.unassigned+tr(saidGermanCopy["project-external._without_source_text_retained_as_evidence_only"]," without source text, retained as evidence only")),
        (w.missing+w.outside)>0 && el("small",{},w.missing+tr(saidGermanCopy["project-external._unavailable_"]," unavailable · ")+w.outside+
          tr(saidGermanCopy["project-external._external_or_unsupported_links_skipped"]," external or unsupported links skipped")),
        w.selected_missing>0 && el("small",{},w.selected_missing+tr(saidGermanCopy["project-external._selected_takes_unavailable"]," selected takes unavailable"))));
    }
    group.forEach((p,i)=>{
      const ocr=p.item.kind==="ocr";
      const section=el("details",{open:group.length===1 || ocr || inputHints[i].conflict || !!p.view.matched},el("summary",{},p.item.name+" · "+p.view.count),
        el("small",{},inputHints[i].label));
      const lang=p.view.direction;
      const stats=p.view.language_samples;
      if(stats){
        const detail=el("details",{className:"language-samples"},el("summary",{},l(
          saidGermanCopy["project-external.local_language_model_samples"],"Local language model · samples")));
        let disagreement=false;
        for(const tag of ["source","target"]){
          const record=stats[tag];
          if(!record || !Number.isInteger(record.samples))continue;
          const expected=p.view.workspace?.[tag] || lang?.[tag];
          const votes=Object.entries(record.counts||{});
          const label=tag==="source"?tr(saidGermanCopy["project-external.source_2"],"Source"):tr(saidGermanCopy["project-external.translation"],"Translation");
          const evidence=votes.map(([code,count])=>code+" × "+count);
          if(record.uncertain)evidence.push(tr(saidGermanCopy["project-external.unclear"],"unclear")+" × "+record.uncertain);
          if(expected)disagreement ||= [...votes.map(v=>v[0]),record.overall].some(code=>code &&
            code.toLowerCase().split("-")[0]!==expected.toLowerCase().split("-")[0]);
          detail.append(el("small",{className:"model-"+tag},label+" · "+
            (record.overall?tr(saidGermanCopy["project-external.combined_sample_"],"Combined sample ")+record.overall:tr(saidGermanCopy["project-external.no_overall_result"],"No overall result"))+
            (evidence.length?" · "+evidence.join(", "):"")));
        }
        detail.append(el("small",{},l(saidGermanCopy["project-external.samples_can_overlap_counts_refer_to_checks_not_dialo"],
          "Samples can overlap. Counts refer to checks, not dialogue lines.")));
        if(disagreement){
          detail.open=true;
          detail.prepend(el("strong",{className:"agent-warning"},l(
            saidGermanCopy["project-external.text_conflicts_with_language_metadata_check_the_trac"],
            "Text conflicts with language metadata. Check the tracks before importing.")));
        }
        section.append(detail);
      }
      if(p.view.placeholders)section.append(el("small",{className:"xliff-codes"},
        tr(saidGermanCopy["project-external.preserve_placeholders_in_the_same_order"],"Preserve placeholders in the same order")+" · "+p.view.placeholders));
      const workflow=p.view.xliff_workflow;
      if(workflow?.issue)section.append(el("small",{className:"xliff-export-warning"},{
        locked:tr(saidGermanCopy["project-external.xliff_return_blocked_check_the_status_in_the_source_"],
          "XLIFF return blocked. Check the status in the source project. You can still edit the text as JSON."),
        comparison:tr(saidGermanCopy["project-external.check_translations_in_this_file_too_for_xliff_return"],
          "Check translations in this file too for XLIFF return. Otherwise use JSON export."),
        language:tr(saidGermanCopy["project-external.conflicting_target_languages_only_json_export_is_ava"],
          "Conflicting target languages. Only JSON export is available."),
        template:tr(saidGermanCopy["project-external.xliff_return_unavailable_check_language_and_file_str"],
          "XLIFF return unavailable. Check language and file structure or use JSON.")
      }[workflow.issue]));
      else if(workflow?.target)section.append(el("small",{className:"xliff-export-locale"},
        tr(saidGermanCopy["project-external.target_language_for_xliff_return"],"Target language for XLIFF return")+" · "+workflow.target));
      if(p.view.preserve_count)section.append(el("small",{className:"xliff-preserve-count"},
        tr(saidGermanCopy["project-external.keep_unchanged_due_to_additional_xliff_status"],"Keep unchanged due to additional XLIFF status")+" · "+p.view.preserve_count));
      if(p.view.note_count)section.append(el("small",{className:"xliff-note-count"},
        tr(saidGermanCopy["project-external.xliff_notes_for_dialogue_review"],"XLIFF notes for dialogue review")+" · "+p.view.note_count));
      if(p.view.notes_unavailable)section.append(el("strong",{className:"agent-warning"},
        tr(saidGermanCopy["project-external.read_the_notes_in_the_original_xliff_file_separately"],"Read the notes in the original XLIFF file separately.")));
      if(lang){
        const tags=role=>{
          const all=[...new Set(lang.evidence.filter(e=>e.role===role && e.origin!=="content").map(e=>e.language||"?"))];
          return (all.slice(0,5).join(", ")||"?")+(all.length>5?" (+"+(all.length-5)+")":"");
        };
        section.append(el("small",{className:"declared-direction"},"XLIFF · "+tags("source")+" → "+tags("target")+
          (lang.status==="review"||inputHints[i].conflict?tr(saidGermanCopy["project-external._check_the_language_declarations_and_choose_both_lan"],
            " · Check the language declarations and choose both languages."):tr(saidGermanCopy["project-external._suggested_by_file_metadata"]," · Suggested by file metadata"))));
        section.append(...directionDetails(lang));
      }
      if(p.view.language.status==="missing"&&!lang)section.append(el("small",{},l(
        saidGermanCopy["project-external.language_model_unavailable_choose_the_language_in_th"],
        "Language model unavailable. Choose the language in the project.")));
      if(p.reference||p.inline||workspace)section.append(el("div",{},p.view.matched+" / "+p.view.count+
        tr(saidGermanCopy["project-external._matched_"]," matched · ")+(file(p.reference)?.name||tr(saidGermanCopy["project-external.embedded"],"Embedded"))+" · "+hint(file(p.reference)||{},p.view.reference_language,p.view.direction,"target").label),
        p.view.reference_count>p.view.matched && el("small",{},(p.view.reference_count-p.view.matched)+
          tr(saidGermanCopy["project-external._additional_unmatched_translations"]," additional unmatched translations")),
        el("p",{},p.view.reference_sample.join(" · ")));
      const listing=el("ol",{className:"stack"});
      if(ocr)review(p.rows,listing,check);
      else listing.append(...p.rows.map((r,j)=>{
        const cue=p.view.cues?.[j];
        const stamp=ms=>(ms/1000).toLocaleString(de()?"de":"en",{minimumFractionDigits:3,maximumFractionDigits:3});
        const timing=cue && [tr(saidGermanCopy["project-external.subtitle_"],"Subtitle ")+stamp(cue.start_ms)+" – "+stamp(cue.end_ms)+" s",cue.speaker].filter(Boolean).join(" · ");
        return el("li",{},timing && el("div",{},el("small",{},timing)),r.text);
      }));
      if(!ocr)modReview(section,p);
      templateCheck(section,p,target);
      section.append(listing);
      sample.append(section);
    });
    if(!sourceCode)sample.append(el("strong",{},l(saidGermanCopy["project-external.check_the_source_language_and_enter_it_in_the_projec"],"Check the source language and enter it in the project.")));
    if(group.some(p=>p.item.kind==="ocr"))sample.append(el("small",{},l(saidGermanCopy["project-external.only_selected_image_text_is_included_select_at_least"],"Only selected image text is included. Select at least one line per image.")));
    if(group.some(p=>p.item.kind!=="ocr"))sample.append(el("small",{},l(saidGermanCopy["project-external.text_files_show_a_sample_of_the_first_five_entries_"],"Text files show a sample of the first five entries.")));
    if(localeHints.length){
      target.oninput=()=>{resetReviews();check();};
      sample.append(field(l(saidGermanCopy["project-external.existing_translation_language"],"Existing translation language"),target),
        el("small",{},l(saidGermanCopy["project-external.available_for_comparison_only_in_this_language_nothi"],"Available for comparison only in this language. Nothing is approved automatically.")));
    }
    sample.append(apply);
    check();
    summary.focus();
    summary.scrollIntoView({block:"center"});
  }
  function review(rows,listing,check){
    function draw(){
      listing.replaceChildren(...rows.map((entry,i)=>{
        const input=el("textarea",{value:entry.text,rows:2,maxLength:1024,disabled:!entry.use,
          "aria-label":tr(saidGermanCopy["project-external.detected_line_"],"Detected line ")+(i+1)});
        input.oninput=()=>{entry.text=input.value;check();};
        const flag=el("input",{type:"checkbox",checked:entry.use});
        flag.onchange=()=>{entry.use=flag.checked;input.disabled=!entry.use;check();};
        const move=step=>{
          const j=i+step;
          [rows[i],rows[j]]=[rows[j],rows[i]];
          draw();
          listing.children[j].querySelector("input").focus();
        };
        return el("li",{className:"external-row"},el("div",{className:"row"},
          el("label",{},flag,l(saidGermanCopy["project-external.include"],"Include")),
          button("↑",()=>move(-1),{disabled:!i,"aria-label":tr(saidGermanCopy["project-external.move_up"],"Move up")}),
          button("↓",()=>move(1),{disabled:i===rows.length-1,"aria-label":tr(saidGermanCopy["project-external.move_down"],"Move down")})),input);
      }));
      check();
    }
    draw();
  }
  function gameCaptions(selection,action="game_captions",automatic=false){
    if(automatic && (!active.hidden || result || pasted.value))return;
    panel.open=true;
    panel.scrollIntoView({block:"start"});
    if(!active.hidden){
      clear.focus();
      return;
    }
    if(result || pasted.value){
      if(gameSelection===selection && gameAction===action && result){
        (sample.querySelector(".external-apply") || (!pages.hidden && pages.querySelector("input")) || preview).focus();
        return;
      }
      if(!confirm(tr("Bisherige Importauswahl durch Dateien aus dem Spielordner ersetzen?",
        "Replace the current import selection with files from the game folder?")))return;
    }
    return pick(null,selection,action);
  }
  return {panel,show,clear,gameCaptions};
}

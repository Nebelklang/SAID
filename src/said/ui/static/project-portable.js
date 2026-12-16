import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, downloadBlob, el, field, languageName} from "./dom.js";

import {textDrafts} from "./text-editor.js";
import {bibleDrafts} from "./bible.js";

const endpoint="/api/project-portable";
const limit=8*1024*1024;

async function digest(bytes){
  const hash=await crypto.subtle.digest("SHA-256",bytes);
  return Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,"0")).join("");
}

function languageFailure(error,tr){
  if(error?.status===409 && error.body?.error==="portable_changed" && error.body?.retryable===true)
    return tr(saidGermanCopy["project-portable.a_version_is_being_saved_or_has_changed_try_again_on"],
      "A version is being saved or has changed. Try again once all versions are saved.");
  const fault=error?.body?.language;
  if(error?.status!==422 || !Number.isInteger(fault?.position) || fault.position<1 || fault.position>32)return "";
  const name=tr(saidGermanCopy["project-portable.version_"],"Version ")+fault.position+(fault.locale?" ("+fault.locale+")":"");
  if(fault.step==="read" && fault.binding==="source_path")
    return name+" · "+tr(saidGermanCopy["project-portable.the_saved_source_path_does_not_match_this_project_fo"],
      "The saved source path does not match this project folder.");
  const reason={
    read:tr(saidGermanCopy["project-portable.could_not_read_the_project_state_"],"Could not read the project state."),
    validate:tr(saidGermanCopy["project-portable.check_data_and_dependencies_"],"Check data and dependencies."),
    restore:tr(saidGermanCopy["project-portable.restore_interrupted_check_storage_"],"Restore interrupted. Check storage."),
    verify:tr(saidGermanCopy["project-portable.final_check_failed_review_text_and_context_"],"Final check failed. Review text and context.")
  }[fault.step];
  return reason ? name+" · "+reason : "";
}

function backupHints(steps,fault,tr){
  if(fault?.step!=="read" || steps[0].code!=="binding" || fault?.binding!=="source_path")return steps.map(step=>step.hint);
  return [
    tr(saidGermanCopy["project-portable.copied_or_moved_the_project_folder_do_not_edit_the_s"],
       "Copied or moved the project folder? Do not edit the stored path. If the unchanged original is unavailable, keep the copy and stop here."),
    tr(saidGermanCopy["project-portable.in_the_unchanged_text_project_at_its_original_locati"],
       "In the unchanged text project at its original location, choose “Project folders” → “Back up text project” → “Download file”. Only saved versions are included. Keep the SHA-256 digest separately.")+" "+(steps.find(step=>step.code==="separate")?.hint || ""),
    tr(saidGermanCopy["project-portable.at_the_destination_choose_open_text_backup_in_the_pr"],
       "At the destination choose “Open text backup” in the project list. Supply the .saidtext file and saved SHA-256 digest. Use “Check preview” to verify the versions before opening."),
  ];
}

function describe(data,tr){
  const info=data.coverage;
  const known=info?.schema==="said.ui.portable.coverage.v1" && Array.isArray(info.languages) &&
    info.languages.length===data.versions.length && info.languages.every((row,i)=>row?.locale===data.versions[i].locale) &&
    Number.isSafeInteger(info.source_units) && info.source_units>0 &&
    Number.isSafeInteger(info.bytes) && info.bytes>0 && info.bytes<=limit;
  const retained=data.retention?.schema==="said.ui.portable.retention.v1" && Array.isArray(data.retention.languages) &&
    data.retention.languages.length===data.versions.length &&
    data.retention.languages.every((row,i)=>row?.locale===data.versions[i].locale);
  const number=n=>n.toLocaleString(document.documentElement.lang || "en");
  const amount=(row,key)=>{
    if(!Object.hasOwn(row,key))return tr(saidGermanCopy["project-portable.not_included"],"not included");
    return Number.isSafeInteger(row[key]) && row[key]>=0 ? number(row[key]) : tr(saidGermanCopy["project-portable.unknown"],"unknown");
  };
  const labels=[
    ["answers",tr(saidGermanCopy["project-portable.saved_answers"],"Saved answers")],
    ["context_queries",tr(saidGermanCopy["project-portable.context_queries"],"Context queries")],
    ["review_entries",tr(saidGermanCopy["project-portable.review_history_entries"],"Review history entries")],
    ["rejected_attempts",tr(saidGermanCopy["project-portable.rejected_attempts"],"Rejected attempts")]
  ];
  const panel=el("section",{className:"stack",tabIndex:-1,"aria-label":tr(saidGermanCopy["project-portable.backup_contents"],"Backup contents")},
    el("strong",{},[data.title,data.edition,data.season && "S"+data.season,
      data.episode && "E"+data.episode].filter(Boolean).join(" · ")),
    el("small",{},tr(saidGermanCopy["project-portable.source_language"],"Source language")+" · "+languageName(data.source)),
    known ? el("small",{},number(info.bytes)+" B · "+tr(saidGermanCopy["project-portable.one_shared_text_source_included_"],
      "One shared text source included.")) :
      el("strong",{},tr(saidGermanCopy["project-portable.only_partial_backup_details_available_"],"Only partial backup details available.")),
    el("small",{},tr(saidGermanCopy["project-portable.for_each_version_save_other_originals_media_previews"],
      "For each version, save other originals, media, previews, exports and unsaved drafts separately if present.")),
    el("small",{},tr(saidGermanCopy["project-portable.counts_reflect_saved_content_export_readiness_is_not"],
      "Counts reflect saved content. Export readiness is not checked here.")));
  panel.append(el("small",{className:"backup-scope"},tr(
    saidGermanCopy["project-portable.inbox_requests_speaker_questions_and_replies_stay_in"],
    "Inbox requests, speaker questions and replies stay in the original project. The file may contain saved notes and names. Keep it private.")));
  const excluded=[
    ["inbox_requests",tr(saidGermanCopy["project-portable.inbox_requests"],"Inbox requests")],
    ["speaker_questions",tr(saidGermanCopy["project-portable.speaker_questions"],"Speaker questions")],
    ["speaker_answers",tr(saidGermanCopy["project-portable.speaker_replies"],"Speaker replies")]
  ];
  data.versions.forEach((row,index)=>{
    const details=known ? info.languages[index] : null;
    const count=Number.isSafeInteger(row.count) && row.count>=0 && (!known || row.count<=info.source_units) ?
      number(row.count) : tr(saidGermanCopy["project-portable.unknown"],"unknown");
    const label=languageName(row.locale)+" ("+row.locale+") · "+tr(saidGermanCopy["project-portable.translations"],"Translations")+" · "+count+
      (known ? tr(saidGermanCopy["project-portable._of_"]," of ")+number(info.source_units) : "");
    if(!details){
      panel.append(el("small",{},label));
      return;
    }
    const headline=tr(saidGermanCopy["project-portable.plan_versions"],"Plan versions")+" · "+amount(details,"plans")+" · "+
      tr(saidGermanCopy["project-portable.bible_revisions"],"Bible revisions")+" · "+amount(details,"bible_revisions");
    const list=el("ul",{},labels.map(([key,title])=>el("li",{},title+" · "+amount(details,key))));
    panel.append(el("details",{},el("summary",{},label,el("br"),el("small",{},headline)),list));
    if(!retained)return;
    const kept=data.retention.languages[index];
    list.append(el("li",{},tr(saidGermanCopy["project-portable.texts_with_context_records"],"Texts with context records")+" · "+amount(kept,"texts_with_context")),
      el("li",{},tr(saidGermanCopy["project-portable.saved_bible_decisions_including_history"],"Saved Bible decisions including history")+" · "+amount(kept,"bible_decision_records")));
    for(const [key,title] of excluded){
      const state=kept.separate_files?.[key];
      if(state)panel.append(el("small",{className:"backup-outside"},
        row.locale+" · "+title+" · "+(state==="nonempty_file"?
          tr(saidGermanCopy["project-portable.separate_file_detected_excluded_from_this_backup_"],"Separate file detected. Excluded from this backup."):
          tr(saidGermanCopy["project-portable.file_could_not_be_checked_back_it_up_separately_"],"File could not be checked. Back it up separately."))));
    }
  });
  return panel;
}

function speakerCheck(locale,workspace,preview,request,tr,active){
  const output=el("div",{role:"status","aria-live":"polite","aria-atomic":"true"});
  const label=languageName(locale)+" ("+locale+")";
  const retry=tr(saidGermanCopy["project-portable.cannot_check_this_version_prepare_the_backup_again_"],
    "Cannot check this version. Prepare the backup again.");
  const check=button(tr(saidGermanCopy["project-portable.check_speaker_questions"],"Check speaker questions")+" · "+label,async()=>{
    const current=()=>check.isConnected && active();
    if(check.disabled || !current())return;
    check.disabled=true;
    output.textContent=tr(saidGermanCopy["project-portable.counting_local_records_"],"Counting local records …");
    try{
      const data=await request(endpoint,{action:"inspect_speakers",workspace,locale,
        stamp:preview.stamp,sha256:preview.sha256});
      if(!current())return;
      if(data?.transferable!==false || !Array.isArray(data.reasons))throw new Error();
      const reasons=new Set(data.reasons);
      const counts=data.counts;
      if(!counts){
        output.textContent=reasons.has("changed") ? tr(saidGermanCopy["project-portable.records_changed_or_busy_check_again_"],
          "Records changed or busy. Check again.") : reasons.has("limit") ?
          tr(saidGermanCopy["project-portable.too_large_to_check_back_up_separately_"],"Too large to check. Back up separately.") : retry;
        return;
      }
      const fields=[["questions",tr(saidGermanCopy["project-portable.questions"],"Questions")],["answers",tr(saidGermanCopy["project-portable.answers"],"Answers")],
        ["holds",tr(saidGermanCopy["project-portable.of_which_on_hold"],"Of which on hold")],
        ["suggestions",tr(saidGermanCopy["project-portable.of_which_suggestions"],"Of which suggestions")]];
      if(data.locale!==locale || fields.some(([key])=>!Number.isSafeInteger(counts[key]) || counts[key]<0))
        throw new Error();
      if(counts.holds+counts.suggestions>counts.answers)throw new Error();
      output.replaceChildren(el("strong",{},label+" · "+tr(saidGermanCopy["project-portable.excluded_from_backup"],"Excluded from backup")),
        el("ul",{},fields.map(([key,title])=>el("li",{},title+" · "+counts[key]))));
      const note=message=>output.append(el("p",{},message));
      if(reasons.has("questions_without_local_answer"))note(tr(saidGermanCopy["project-portable.some_questions_have_no_local_answer_"],
        "Some questions have no local answer."));
      if(reasons.has("answers_without_local_question"))note(tr(saidGermanCopy["project-portable.some_answers_have_no_local_question_"],
        "Some answers have no local question."));
      if(reasons.has("request_log_not_checked"))note(tr(saidGermanCopy["project-portable.inbox_requests_were_not_checked_"],
        "Inbox requests were not checked."));
      if(["duplicate_question","review_missing","review_mismatch","answer_schema_unknown",
          "role_or_confidence_invalid"].some(key=>reasons.has(key)))
        note(tr(saidGermanCopy["project-portable.matching_or_review_is_unclear_check_the_original_rec"],
          "Matching or review is unclear. Check the original records."));
      if(reasons.has("original_binding_unverified") || reasons.has("media_not_checked"))
        note(tr(saidGermanCopy["project-portable.back_up_the_original_and_media_separately_links_have"],
          "Back up the original and media separately. Links have not been verified."));
    }catch{
      if(current())output.textContent=retry;
    }finally{
      check.disabled=false;
    }
  });
  return el("div",{className:"stack"},
    el("small",{},tr(saidGermanCopy["project-portable.optional_for_this_version_count_questions_and_answer"],
      "Optional for this version. Count questions and answers only. No media will be opened.")),
    check,output);
}

// Use on a writable project card. No source path, title or session ID in the filename.
export function portableDownload(ws,request,tr){
  if(!ws || ws.kind!=="project" || ws.read_only || ws.sandbox || ws.media || ws.disc)return null;
  const result=el("div",{className:"stack"});
  const status=el("small",{role:"status"});
  const save=button(tr(saidGermanCopy["project-portable.back_up_text_project"],"Back up text project"),async()=>{
    if(save.disabled)return;
    const id=ws.id;
    save.disabled=true;
    result.replaceChildren();
    status.textContent=tr(saidGermanCopy["project-portable.checking_saved_versions_"],"Checking saved versions …");
    try{
      const [data,session]=await Promise.all([
        request(endpoint,{action:"prepare",workspace:id,guidance:tr(saidGermanCopy["project-portable.en"],"en")}),request("/api/session")
      ]);
      const active=()=>save.isConnected && ws.id===id && !ws.read_only && !ws.sandbox;
      if(!active())return;
      const members=data.members.map(key=>session.workspaces.find(item=>item.id===key));
      if(!session.draft_scope || !data.members.includes(id) || members.length!==data.summary.versions.length ||
         members.some(item=>!item?.start || item.kind!=="project" || item.read_only || item.sandbox))throw new Error();
      const pin=el("input",{readOnly:true,value:data.sha256,dir:"ltr",onfocus:e=>e.target.select()});
      const warning=el("div",{role:"status"});
      const acknowledge=el("input",{type:"checkbox"});
      const consent=el("label",{},acknowledge,tr(saidGermanCopy["project-portable.download_saved_versions_only"],"Download saved versions only"));
      let previous=null;
      function drafts(){
        const counts=members.map(item=>[item.target_locale,
          textDrafts(item,session.draft_scope)?.size || 0,bibleDrafts(item.id).length]);
        const key=JSON.stringify(counts);
        if(previous!==key){
          previous=key;
          acknowledge.checked=false;
          const missing=counts.filter(([,texts,notes])=>texts || notes);
          consent.hidden=!missing.length;
          warning.replaceChildren();
          if(missing.length){
            warning.append(el("strong",{},tr(saidGermanCopy["project-portable.open_drafts_in_this_tab_are_excluded_from_the_backup"],
              "Open drafts in this tab are excluded from the backup.")),
              el("ul",{},missing.map(([locale,texts,notes])=>el("li",{},languageName(locale)+" · "+
                tr(saidGermanCopy["project-portable.texts"],"Texts")+" "+texts+" · "+tr(saidGermanCopy["project-portable.context"],"Context")+" "+notes))));
          }
        }
        return consent.hidden || acknowledge.checked;
      }
      drafts();
      const download=button(tr(saidGermanCopy["project-portable.download_file"],"Download file"),async()=>{
        if(download.disabled || !active() || !download.isConnected)return;
        if(!drafts()){acknowledge.focus();return;}
        download.disabled=save.disabled=true;
        try{
          const current=await request(endpoint,{action:"download",workspace:id,stamp:data.stamp,binary:true});
          if(!active() || !download.isConnected)return;
          const bytes=current.content;
          if(current.sha256!==data.sha256 || !(bytes instanceof Uint8Array) ||
             !bytes.byteLength || bytes.byteLength>limit || await digest(bytes)!==data.sha256)throw new Error();
          if(!active() || !download.isConnected)return;
          if(!drafts()){acknowledge.focus();download.disabled=false;return;}
          downloadBlob("SAID-"+data.sha256.slice(0,12)+".saidtext",new Blob([bytes],{type:"application/octet-stream"}));
          status.textContent=tr(saidGermanCopy["project-portable.download_requested_save_sha_256_separately_"],"Download requested. Save SHA-256 separately.");
        }catch(error){
          result.replaceChildren();
          status.textContent=languageFailure(error,tr) || tr(saidGermanCopy["project-portable.check_the_project_or_session_and_prepare_the_backup_"],
            "Check the project or session and prepare the backup again.");
        }finally{save.disabled=false;}
      });
      const panel=describe(data.summary,tr);
      const selected=members.filter(item=>item.id===id);
      const locale=selected[0]?.target_locale;
      if(selected.length===1 && locale && locale===ws.target_locale &&
         members.filter(item=>item.target_locale===locale).length===1 &&
         data.summary.versions.filter(row=>row.locale===locale).length===1){
        panel.append(speakerCheck(locale,id,data,request,tr,()=>active() && ws.target_locale===locale));
      }
      result.append(panel,field(tr(saidGermanCopy["project-portable.keep_sha_256_separately"],"Keep SHA-256 separately"),pin),
        warning,consent,download);
      if(document.activeElement===document.body || document.activeElement===save)panel.focus();
      status.textContent=tr(saidGermanCopy["project-portable.media_and_unsaved_drafts_are_excluded_check_other_ta"],
        "Media and unsaved drafts are excluded. Check other tabs before backing up.");
    }catch(error){
      const steps=error?.body?.guidance;
      if(error.status===422 && Array.isArray(steps) && steps.length>0 && steps.length<=3 &&
         steps.every((step,i)=>step?.priority===i+1 && typeof step.hint==="string" && step.hint.length<=600)){
        status.textContent=languageFailure(error,tr) || tr(saidGermanCopy["project-portable.text_backup_was_not_created_"],"Text backup was not created.");
        result.append(el("ol",{className:"backup-steps"},backupHints(steps,error.body.language,tr).map(hint=>el("li",{},hint))));
        return;
      }
      status.textContent=languageFailure(error,tr) || (error.status===413 ? tr(saidGermanCopy["project-portable.web_backup_exceeds_8_mib_"],"Web backup exceeds 8 MiB.") :
        tr(saidGermanCopy["project-portable.backup_unavailable_only_local_text_projects_without_"],
           "Backup unavailable. Only local text projects without external bindings are supported."));
    }finally{save.disabled=false;}
  });
  return el("div",{className:"stack"},save,status,result);
}

// Mount on the project list even when the destination has no projects yet.
export function portableRestore(request,tr,onCreated){
  const file=el("input",{type:"file",accept:".saidtext",onchange:reset});
  const pin=el("input",{type:"text",dir:"ltr",maxLength:64,autocomplete:"off",oninput:reset});
  const status=el("small",{role:"status"});
  const summary=el("div",{className:"stack"});
  const mode=el("select",{onchange:()=>{reset();codeField.hidden=mode.value!=="resume";}},
    el("option",{value:"default"},tr(saidGermanCopy["project-portable.open_or_create_the_default_copy"],"Open or create the default copy")),
    el("option",{value:"independent"},tr(saidGermanCopy["project-portable.create_a_separate_copy"],"Create a separate copy")),
    el("option",{value:"resume"},tr(saidGermanCopy["project-portable.open_a_separate_copy_by_code"],"Open a separate copy by code")));
  const code=el("input",{type:"text",dir:"ltr",autocomplete:"off",maxLength:32,oninput:reset});
  const codeField=field(tr(saidGermanCopy["project-portable.recovery_code"],"Recovery code"),code);
  codeField.hidden=true;
  let version=0, pending=null, committing=false;
  const preview=button(tr(saidGermanCopy["project-portable.check_preview"],"Check preview"),check);
  const confirm=button(tr(saidGermanCopy["project-portable.open_as_a_new_project"],"Open as a new project"),restore,{disabled:true});
  function reset(){
    version++;
    pending=null;
    confirm.disabled=true;
    confirm.textContent=tr(saidGermanCopy["project-portable.open_as_a_new_project"],"Open as a new project");
    summary.replaceChildren();
    status.textContent="";
    preview.disabled=committing;
  }
  async function check(){
    if(committing || preview.disabled)return;
    reset();
    const turn=version, selected=file.files[0], sha256=pin.value.trim().toLowerCase();
    const choice=mode.value, resume=code.value.trim().toLowerCase();
    if(choice==="resume" && !/^[0-9a-f]{32}$/.test(resume)){
      status.textContent=tr(saidGermanCopy["project-portable.enter_the_complete_32_character_code_"],"Enter the complete 32-character code.");
      return;
    }
    if(!selected || !selected.size || selected.size>limit || !/^[0-9a-f]{64}$/.test(sha256)){
      status.textContent=tr(saidGermanCopy["project-portable.choose_a_file_up_to_8_mib_and_enter_its_full_sha_256"],
        "Choose a file up to 8 MiB and enter its full SHA-256 digest.");
      return;
    }
    preview.disabled=true;
    status.textContent=tr(saidGermanCopy["project-portable.checking_file_"],"Checking file …");
    try{
      const bytes=new Uint8Array(await selected.arrayBuffer());
      if(bytes.length!==selected.size || await digest(bytes)!==sha256)throw new Error();
      if(turn!==version || !preview.isConnected)return;
      const payload={content:bytes,sha256};
      const options=choice==="independent" ? {independent:true} : choice==="resume" ? {resume_code:resume} : {};
      const data=await request(endpoint,{action:"preview",...payload,...options});
      if(turn!==version || !preview.isConnected)return;
      const panel=describe(data.summary,tr);
      summary.replaceChildren(panel);
      if(choice==="independent"){
        if(typeof data.resume_code!=="string" || !/^[0-9a-f]{32}$/.test(data.resume_code) || data.existing)throw new Error();
        const saved=el("input",{readOnly:true,dir:"ltr",value:data.resume_code,onfocus:e=>e.target.select()});
        summary.append(field(tr(saidGermanCopy["project-portable.save_this_copy_s_code_separately"],"Save this copy’s code separately"),saved));
        payload.resume_code=data.resume_code;
      }else if(choice==="resume"){
        if(!data.existing)throw new Error();
        payload.resume_code=resume;
      }
      pending={...payload,ticket:data.ticket};
      confirm.textContent=data.existing ? tr(saidGermanCopy["project-portable.open_existing_copy"],"Open existing copy") :
        tr(saidGermanCopy["project-portable.open_as_a_new_project"],"Open as a new project");
      status.textContent=choice==="independent" ?
        tr(saidGermanCopy["project-portable.save_the_code_before_opening_each_new_copy_has_its_o"],
          "Save the code before opening. Each new copy has its own code.") : data.existing ?
        tr(saidGermanCopy["project-portable.already_restored_only_an_unchanged_copy_can_be_reope"],
          "Already restored. Only an unchanged copy can be reopened.") :
        tr(saidGermanCopy["project-portable.valid_for_five_minutes_existing_projects_are_preserv"],
        "Valid for five minutes. Existing projects are preserved.");
      confirm.disabled=false;
      if(document.activeElement===document.body || document.activeElement===preview)panel.focus();
    }catch(error){
      if(turn===version)status.textContent=languageFailure(error,tr) || (error.status===409 ?
        tr(saidGermanCopy["project-portable.copy_not_found_check_the_code_and_backup_"],"Copy not found. Check the code and backup.") :
        tr(saidGermanCopy["project-portable.invalid_file_or_checksum_or_unsupported_project_"],
        "Invalid file or checksum, or unsupported project."));
    }finally{if(turn===version)preview.disabled=false;}
  }
  function recoveryHint(){
    return tr(
      saidGermanCopy["project-portable.do_not_create_another_copy_select_open_a_separate_co"],
      "Do not create another copy. Select “Open a separate copy by code” with the same file, the same SHA-256 digest and the code saved separately. Then choose “Check preview”.");
  }
  async function restore(){
    if(!pending || committing)return;
    committing=true;
    const payload=pending;
    pending=null;
    if(payload.resume_code){
      mode.value="resume";
      code.value=payload.resume_code;
      codeField.hidden=false;
    }
    confirm.disabled=mode.disabled=code.disabled=file.disabled=pin.disabled=preview.disabled=true;
    status.textContent=tr(saidGermanCopy["project-portable.checking_project_"],"Checking project …");
    try{
      const data=await request(endpoint,{action:"restore",...payload});
      if(data.restart_required){
        status.textContent=tr(saidGermanCopy["project-portable.copy_saved_restart_said_"],"Copy saved. Restart SAID.");
      }else{
        status.textContent=data.reopened ? tr(saidGermanCopy["project-portable.existing_copy_opened_"],"Existing copy opened.") :
          tr(saidGermanCopy["project-portable.new_copy_saved_"],"New copy saved.");
        try{
          await onCreated(data);
        }catch{
          status.textContent=payload.resume_code ?
            tr(saidGermanCopy["project-portable.copy_exists_reload_the_project_list_"],"Copy exists. Reload the project list. ")+recoveryHint() :
            tr(saidGermanCopy["project-portable.copy_exists_reload_the_project_list_without_creating"],
            "Copy exists. Reload the project list without creating another copy.");
        }
      }
    }catch(error){
      if(payload.resume_code && (!error?.status || error.status>=500)){
        status.textContent=tr(saidGermanCopy["project-portable.no_confirmation_received_check_the_project_list_"],
          "No confirmation received. Check the project list. ")+recoveryHint();
        return;
      }
      status.textContent=languageFailure(error,tr) || (error.status===409 ? tr(saidGermanCopy["project-portable.copy_changed_or_restore_uncertain_restart_said_and_c"],
        "Copy changed or restore uncertain. Restart SAID and check the project list.") :
        tr(saidGermanCopy["project-portable.check_the_project_list_before_retrying_refresh_an_ex"],
        "Check the project list before retrying. Refresh an expired preview."));
    }finally{
      committing=false;
      file.value=pin.value="";
      preview.disabled=mode.disabled=code.disabled=file.disabled=pin.disabled=false;
      if(preview.isConnected && document.activeElement===document.body)preview.focus();
    }
  }
  return el("details",{},el("summary",{},tr(saidGermanCopy["project-portable.open_text_backup"],"Open text backup")),
    el("div",{className:"stack"},el("small",{},tr(saidGermanCopy["project-portable.only_use_your_own_backups_with_a_separately_saved_ch"],
      "Only use your own backups with a separately saved checksum.")),
    field(tr(saidGermanCopy["project-portable.backup"],"Backup"),file),field("SHA-256",pin),field(tr(saidGermanCopy["project-portable.action"],"Action"),mode),codeField,preview,status,summary,confirm));
}

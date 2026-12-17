import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, el, field, downloadJSON} from "./dom.js";

export function diagnosticLog(request,tr,lastFailedJob="",previousScreen="other"){
  const root=el("section",{className:"diagnostic-log stack"});
  const status=el("p",{role:"status"}),list=el("div",{className:"stack"});
  const details=el("article",{className:"stack",hidden:true,tabIndex:-1});
  const kind={
    drama3_benchmark:tr(saidGermanCopy["diagnostic-log.drama_3_benchmark"],"Drama 3 · Benchmark"),drama3:"Drama 3",parakeet:"Parakeet",
    asr_benchmark:"Whisper · Benchmark",parakeet_benchmark:"Parakeet · Benchmark",ocr_benchmark:"PP-OCR · Benchmark",
    whisper:"Whisper",sound_studio:tr(saidGermanCopy["diagnostic-log.sound_studio"],"Sound studio"),project_import:tr(saidGermanCopy["diagnostic-log.project_import"],"Project import"),
    external_import:tr(saidGermanCopy["diagnostic-log.existing_project"],"Existing project"),portable:tr(saidGermanCopy["diagnostic-log.project_backup"],"Project backup"),
    chat:tr(saidGermanCopy["diagnostic-log.model_request"],"Model request"),texture:tr(saidGermanCopy["diagnostic-log.texture_preview"],"Texture preview"),project_plan:tr(saidGermanCopy["diagnostic-log.project_goals"],"Project goals"),
    recordings:tr(saidGermanCopy["diagnostic-log.recordings_folder"],"Recordings folder"),text_export:tr(saidGermanCopy["diagnostic-log.text_export"],"Text export"),
    text_edit:tr(saidGermanCopy["diagnostic-log.dialogue"],"Dialogue"),bible:tr(saidGermanCopy["diagnostic-log.project_bible"],"Project Bible"),
    game_package:tr(saidGermanCopy["diagnostic-log.game_package"],"Game package"),game_scan:tr(saidGermanCopy["diagnostic-log.game_scan"],"Game scan"),
    software_update:tr("SAID-Update","SAID update"),profile_update:tr("Profil-Update","Profile update"),
    mod_port:tr(saidGermanCopy["diagnostic-log.port_a_mod"],"Port a mod"),print:tr(saidGermanCopy["diagnostic-log.comics_and_books"],"Comics and books"),
    translate:tr(saidGermanCopy["diagnostic-log.translation"],"Translation"),ui:tr(saidGermanCopy["diagnostic-log.interface_issues"],"Interface issues")
  };
  const labels={
    start:tr(saidGermanCopy["diagnostic-log.started"],"Started"),end:tr(saidGermanCopy["diagnostic-log.finished"],"Finished"),error:tr(saidGermanCopy["diagnostic-log.error"],"Error"),
    measure:tr(saidGermanCopy["diagnostic-log.measure"],"Measure"),infer:tr(saidGermanCopy["diagnostic-log.model_inference"],"Model inference"),
    validate:tr(saidGermanCopy["diagnostic-log.check_inputs"],"Check inputs"),verify:tr(saidGermanCopy["diagnostic-log.verify_output"],"Verify output"),save:tr(saidGermanCopy["diagnostic-log.save"],"Save"),
    analyze:tr(saidGermanCopy["diagnostic-log.identify_files"],"Identify files"),encode:tr(saidGermanCopy["diagnostic-log.convert"],"Convert"),interpret:tr(saidGermanCopy["diagnostic-log.interpret_request"],"Interpret request"),
    translate:tr(saidGermanCopy["diagnostic-log.translate"],"Translate"),ocr:tr(saidGermanCopy["diagnostic-log.recognize_text"],"Recognize text"),
    export:tr(saidGermanCopy["diagnostic-log.export"],"Export"),import:tr(saidGermanCopy["diagnostic-log.import"],"Import"),prepare:tr(saidGermanCopy["diagnostic-log.prepare"],"Prepare"),
    publish:tr(saidGermanCopy["diagnostic-log.deliver_output"],"Deliver output"),separate:tr(saidGermanCopy["diagnostic-log.separate_audio"],"Separate audio"),
    generate:tr(saidGermanCopy["diagnostic-log.generate_effect"],"Generate effect"),timeout:tr(saidGermanCopy["diagnostic-log.timeout"],"Timeout"),
    missing:tr(saidGermanCopy["diagnostic-log.missing_file"],"Missing file"),space:tr(saidGermanCopy["diagnostic-log.disk_full"],"Disk full"),access:tr(saidGermanCopy["diagnostic-log.access_denied"],"Access denied"),
    invalid:tr(saidGermanCopy["diagnostic-log.invalid_input"],"Invalid input"),transport:tr(saidGermanCopy["diagnostic-log.read_or_transfer_failed"],"Read or transfer failed"),
    runtime:tr(saidGermanCopy["diagnostic-log.runtime_failure"],"Runtime failure"),memory:tr(saidGermanCopy["diagnostic-log.insufficient_memory"],"Insufficient memory"),
    unhandled:tr(saidGermanCopy["diagnostic-log.interface_failure"],"Interface failure"),rejection:tr(saidGermanCopy["diagnostic-log.rejected_browser_action"],"Rejected browser action"),
    conflict:tr(saidGermanCopy["diagnostic-log.concurrent_edit"],"Concurrent edit"),unavailable:tr(saidGermanCopy["diagnostic-log.service_unavailable"],"Service unavailable"),
    service:tr(saidGermanCopy["diagnostic-log.service_error"],"Service error"),mismatch:tr(saidGermanCopy["diagnostic-log.mapping_unresolved"],"Mapping unresolved"),
    timeline:tr(saidGermanCopy["diagnostic-log.check_timing"],"Check timing"),admission:tr(saidGermanCopy["diagnostic-log.resource_busy"],"Resource busy"),
    load:tr(saidGermanCopy["diagnostic-log.load"],"Load"),review:tr(saidGermanCopy["diagnostic-log.review"],"Review"),render:tr(saidGermanCopy["diagnostic-log.preview"],"Preview"),
    select:tr(saidGermanCopy["diagnostic-log.select"],"Select"),busy:tr(saidGermanCopy["diagnostic-log.busy"],"Busy"),unsupported:tr(saidGermanCopy["diagnostic-log.unsupported_format"],"Unsupported format"),
    stuck:tr(saidGermanCopy["diagnostic-log.no_way_forward"],"No way forward"),unclear:tr(saidGermanCopy["diagnostic-log.unclear_interface"],"Unclear interface"),
    slow:tr(saidGermanCopy["diagnostic-log.long_wait"],"Long wait"),unknown:tr(saidGermanCopy["diagnostic-log.cause_unknown"],"Cause unknown")
  };
  const screens={
    projects:tr(saidGermanCopy["diagnostic-log.projects"],"Projects"),library:tr(saidGermanCopy["diagnostic-log.library"],"Library"),progress:tr(saidGermanCopy["diagnostic-log.project"],"Project"),
    games:tr(saidGermanCopy["diagnostic-log.games"],"Games"),models:tr(saidGermanCopy["diagnostic-log.models"],"Models"),inventory:tr(saidGermanCopy["diagnostic-log.model_check"],"Model check"),
    inbox:tr(saidGermanCopy["diagnostic-log.review_2"],"Review"),"mod-port":kind.mod_port,capabilities:tr(saidGermanCopy["diagnostic-log.tools"],"Tools"),
    print:kind.print,bible:kind.bible,texture:kind.texture,other:tr(saidGermanCopy["diagnostic-log.other_view"],"Other view")
  };
  const names=x=>kind[x]||labels[x]||x;
  const time=e=>new Date(e.at).toLocaleString(document.documentElement.lang);
  const closed=e=>["error","end"].includes(e.event);
  const phase=e=>[e.event!=="step"&&names(e.event),e.step&&names(e.step),e.problem&&names(e.problem),screens[e.view]||e.view].filter(Boolean).join(" · ");
  const filters=el("select",{onchange:render},
    el("option",{value:""},tr(saidGermanCopy["diagnostic-log.all_jobs"],"All jobs")),el("option",{value:"error"},tr(saidGermanCopy["diagnostic-log.error"],"Errors")),
    el("option",{value:"open"},tr(saidGermanCopy["diagnostic-log.outcome_unknown"],"Outcome unknown")),
    ...Object.entries(kind).map(([id,name])=>el("option",{value:id},name)));
  let jobs=[],generation=0;
  const ask=data=>request("/api/diagnostics",data);
  const message=tr(saidGermanCopy["diagnostic-log.local_diagnostics_are_unavailable_this_does_not_affe"],"Local diagnostics are unavailable. This does not affect your project.");
  function render(){
    ++generation;
    details.hidden=true;
    list.hidden=false;
    const items=jobs.filter(e=>!filters.value || e.kind===filters.value || e.event===filters.value ||
      (filters.value==="open" && !closed(e)));
    list.replaceChildren(...items.map(e=>{
      const open=button(tr(saidGermanCopy["diagnostic-log.view_events"],"View events")+" · "+e.job_id.slice(0,8),()=>show(e.job_id,open));
      return el("article",{className:"stack"},el("strong",{},names(e.kind)),
        lastFailedJob===e.job_id?el("strong",{},tr(saidGermanCopy["diagnostic-log.latest_error_in_this_tab"],"Latest error in this tab")):null,
        el("small",{},time(e)+" · "+e.elapsed_ms+" ms"),el("span",{},phase(e)),
        closed(e)?null:el("strong",{},tr(saidGermanCopy["diagnostic-log.outcome_unknown"],"Outcome unknown")),open);
    }));
    status.textContent=items.length?items.length+tr(saidGermanCopy["diagnostic-log._jobs"]," jobs"):tr(saidGermanCopy["diagnostic-log.no_matching_jobs_"],"No matching jobs.");
  }
  async function refresh(){
    const ticket=++generation;
    details.hidden=true;list.hidden=false;list.replaceChildren();
    status.textContent=tr(saidGermanCopy["diagnostic-log.loading_local_events_"],"Loading local events …");
    try{
      const data=await ask({action:"overview"});
      if(ticket!==generation || !root.isConnected)return;
      jobs=data.jobs;filters.disabled=!data.available;
      if(data.available)render();
      else status.textContent=data.enabled?message:tr(saidGermanCopy["diagnostic-log.diagnostics_are_disabled_via_said_diagnostics_"],"Diagnostics are disabled via SAID_DIAGNOSTICS.");
    }catch{if(ticket===generation)status.textContent=message;}
  }
  async function show(id,open){
    const ticket=++generation;
    try{
      const data=await ask({action:"detail",job_id:id});
      if(ticket!==generation||!root.isConnected)return;
      const last=data.events.at(-1);
      if(!last){status.textContent=message;return;}
      status.textContent="";
      details.replaceChildren(button(tr(saidGermanCopy["diagnostic-log.back_to_list"],"Back to list"),()=>{
        ++generation;details.hidden=true;list.hidden=false;open.focus();
      }),el("h3",{},names(last.kind)),el("code",{},id),
        el("ol",{},data.events.map(e=>el("li",{},time(e)+" · +"+e.elapsed_ms+" ms · "+phase(e)))));
      if(!closed(last))details.append(el("p",{},tr(saidGermanCopy["diagnostic-log.no_completion_event_was_recorded_the_job_may_still_b"],"No completion event was recorded. The job may still be running or may have stopped.")));
      if(last.kind.startsWith("drama3")){
        const counts=last.experts;
        details.append(el("strong",{},tr(saidGermanCopy["diagnostic-log.model_experts"],"Model experts")),
          el("p",{},counts?counts.active+tr(saidGermanCopy["diagnostic-log._active_layer_and_expert_pairs_across_"]," active layer and expert pairs across ")+counts.selections+tr(saidGermanCopy["diagnostic-log._selections"]," selections"):
            tr(saidGermanCopy["diagnostic-log.totals_were_not_measured_no_inactivity_can_be_inferr"],"Totals were not measured. No inactivity can be inferred.")));
        for(const h of last.routing||[]){
          const bins=h.counts.map((n,i)=>[i,n]).filter(([,n])=>n>0).sort((a,b)=>a[1]-b[1]);
          details.append(el("details",{},el("summary",{},tr(saidGermanCopy["diagnostic-log.layer_"],"Layer ")+h.layer+" · "+(h.source?h.source+" → ":"")+(h.language||"—")),
            el("p",{},tr(saidGermanCopy["diagnostic-log.measured_zero_"],"Measured zero · ")+(h.inactive.join(", ")||"—")),
            el("p",{},tr(saidGermanCopy["diagnostic-log.unknown_"],"Unknown · ")+(h.unknown.join(", ")||"—")),
            el("p",{},tr(saidGermanCopy["diagnostic-log.calls_in_ascending_order_"],"Calls in ascending order · ")+bins.map(([i,n])=>"#"+i+" × "+n).join(", "))));
        }
      }
      const check=el("input",{type:"checkbox",name:"diagnostic-consent"});
      const save=button(tr(saidGermanCopy["diagnostic-log.save_this_job_as_json"],"Save this job as JSON"),async()=>{
        if(!check.checked)return;
        save.disabled=true;
        try{
          const answer=await ask({action:"report",job_id:id,confirmed:true});
          if(ticket!==generation||!root.isConnected||!check.checked)return;
          if(JSON.stringify(data.events)!==JSON.stringify(answer.events)){
            status.textContent=tr(saidGermanCopy["diagnostic-log.events_changed_reopen_this_job_"],"Events changed. Reopen this job.");return;
          }
          downloadJSON("SAID-"+id.slice(0,8)+".json",JSON.stringify(answer,null,2));
        }catch{status.textContent=message;}
        finally{save.disabled=!check.checked;}
      },{disabled:true});
      check.onchange=()=>{save.disabled=!check.checked;};
      details.append(el("label",{className:"port-choice"},check,
        tr(saidGermanCopy["diagnostic-log.save_only_this_job_with_timestamps_and_available_mea"],"Save only this job with timestamps and available measurements locally.")),save);
      list.hidden=true;details.hidden=false;details.focus();
    }catch{if(ticket===generation)status.textContent=message;}
  }
  const report=el("details",{},el("summary",{},tr(saidGermanCopy["diagnostic-log.record_an_issue"],"Record an issue")+" · "+screens[previousScreen]),
    el("p",{},tr(saidGermanCopy["diagnostic-log.only_saves_the_previous_screen_category_issue_type_a"],"Only saves the previous screen category, issue type and time on this device.")));
  const feedback=el("span",{role:"status"});
  report.append(el("div",{className:"tools"},["stuck","unclear","slow"].map(code=>button(names(code),async()=>{
    try{
      const answer=await ask({action:"issue",problem:code,view:previousScreen});
      feedback.textContent=answer.received?tr(saidGermanCopy["diagnostic-log.saved_locally_"],"Saved locally."):tr(saidGermanCopy["diagnostic-log.not_saved_check_diagnostics_or_wait_a_moment_"],"Not saved. Check diagnostics or wait a moment.");
      if(answer.received){filters.value="";await refresh();}
    }catch{feedback.textContent=message;}
  }))),feedback);
  root.append(el("h2",{},tr(saidGermanCopy["diagnostic-log.diagnostics"],"Diagnostics")),report,
    el("p",{},tr(saidGermanCopy["diagnostic-log.last_100_jobs_within_seven_days_local_events_without"],"Last 100 jobs within seven days. Local events without file paths, dialogue or recordings. Nothing is sent.")),
    el("div",{className:"tools"},field(tr(saidGermanCopy["diagnostic-log.show"],"Show"),filters),button(tr(saidGermanCopy["diagnostic-log.refresh"],"Refresh"),refresh)),status,list,details);
  queueMicrotask(refresh);
  return root;
}

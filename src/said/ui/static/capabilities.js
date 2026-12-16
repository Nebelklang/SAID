import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button,downloadBlob,downloadJSON,el,field,icon} from "./dom.js";

const base="/api/v1";
const active=new Map();

export function capabilityView(request,l,managed=null){
  const body=el("section",{className:"capabilities stack"},
    !managed && el("h2",{},icon("layers"),l(saidGermanCopy["capabilities.add_on_tools"],"Add-on tools")));
  const notice=el("small",{role:"status"},l(saidGermanCopy["capabilities.loading_tools_"],"Loading tools …"));
  body.append(notice);
  const errors={
    wasm_source_changed:l(saidGermanCopy["capabilities.file_changed_or_missing_reconnect_source_"],"File changed or missing. Reconnect source."),
    addon_stale:l(saidGermanCopy["capabilities.selection_changed_refresh_"],"Selection changed. Refresh."),
    addon_busy:l(saidGermanCopy["capabilities.a_job_is_already_running_"],"A job is already running."),
    destination_exists:l(saidGermanCopy["capabilities.file_already_exists_choose_a_new_destination_"],"File already exists. Choose a new destination."),
    wasm_output_write:l(saidGermanCopy["capabilities.incomplete_output_check_free_space_"],"Incomplete output. Check free space."),
    wasm_use_file:managed?l(saidGermanCopy["capabilities.over_8_mib_choose_a_new_output_file_and_run_again_"],"Over 8 MiB. Choose a new output file and run again."):l(saidGermanCopy["capabilities.large_output_needs_cli_output_file_"],"Large output needs CLI --output-file."),
    wasm_timeout:l(saidGermanCopy["capabilities.time_limit_reached_worker_stopped_"],"Time limit reached. Worker stopped."),
    wasm_isolation:l(saidGermanCopy["capabilities.isolation_unavailable_module_did_not_run_"],"Isolation unavailable. Module did not run."),
    wasm_memory:l(saidGermanCopy["capabilities.the_module_needs_fixed_32_mib_memory_"],"The module needs fixed 32 MiB memory."),
    wasm_invalid:l(saidGermanCopy["capabilities.invalid_module_or_interface_"],"Invalid module or interface."),
    wasm_import_or_start:l(saidGermanCopy["capabilities.imports_and_start_functions_are_blocked_"],"Imports and start functions are blocked."),
    wasm_runtime:l(saidGermanCopy["capabilities.local_runtime_unavailable_or_stopped_"],"Local runtime unavailable or stopped."),
    wasm_trap:l(saidGermanCopy["capabilities.module_trapped_no_output_accepted_"],"Module trapped. No output accepted."),
    wasm_rejected:l(saidGermanCopy["capabilities.input_rejected_check_file_format_and_operation_"],"Input rejected. Check file format and operation."),
    wasm_output:l(saidGermanCopy["capabilities.output_size_exceeds_the_limit_"],"Output size exceeds the limit."),
    unavailable:l(saidGermanCopy["capabilities.permission_or_binding_missing_"],"Permission or binding missing."),
    invalid_inputs:l(saidGermanCopy["capabilities.invalid_input_"],"Invalid input."),
    busy:l(saidGermanCopy["capabilities.two_checks_already_running_"],"Two checks already running."),
    missing_table:l(saidGermanCopy["capabilities.dataset_table_missing_"],"Dataset table missing."),
    missing_field:l(saidGermanCopy["capabilities.dataset_field_missing_"],"Dataset field missing."),
    job_not_found:l(saidGermanCopy["capabilities.job_expired_run_the_check_again_"],"Job expired. Run the check again."),
    report_limit:l(saidGermanCopy["capabilities.result_too_large_narrow_the_filter_"],"Result too large. Narrow the filter."),
    type_mismatch:l(saidGermanCopy["capabilities.data_types_do_not_match_the_rule_"],"Data types do not match the rule.")
  };
  const problem=key=>errors[key] || l(saidGermanCopy["capabilities.check_unconfirmed_verify_session_and_data_"],"Check unconfirmed. Verify session and data.");
  let stream,timer;
  const checks=new Set();
  body.dispose=()=>{stream?.close();clearInterval(timer);checks.clear();};
  function render(tool){
    const streaming=tool.runtime==="wasm-stream-v1";
    const binary=streaming || tool.runtime==="wasm-v1";
    const size=n=>n<1048576?n+" Bytes":(n/1048576).toLocaleString(document.documentElement.lang||undefined,{maximumFractionDigits:1})+" MiB";
    const inputs=Object.entries(tool.inputSchema.properties).map(([key,schema])=>{
      const select=el("select",{name:key},binary && el("option",{value:""},l(saidGermanCopy["capabilities.select_operation"],"Select operation")),
        schema.enum.map(item=>el("option",{value:item},item)));
      select.value=schema.default??"";
      return {key,select,node:field(schema.title,select)};
    });
    const output=el("div",{className:"stack"});
    const state=el("small",{role:"status"});
    const progress=el("progress",{"aria-label":tool.ui.label,hidden:true});
    const start=button([icon("play"),managed?.output?l(saidGermanCopy["capabilities.run_and_save"],"Run and save"):binary?l(saidGermanCopy["capabilities.run_module"],"Run module"):l(saidGermanCopy["capabilities.run_check"],"Run check")],async()=>{
      active.delete(tool.id);
      lock(true);
      output.replaceChildren();
      state.textContent=l(saidGermanCopy["capabilities.starting_"],"Starting …");
      const values=Object.fromEntries(inputs.map(x=>[x.key,x.select.value]));
      try{
        const job=await request(base+"/capabilities/"+tool.id+"/jobs",managed?{revision:managed.revision,inputs:values}:values);
        active.set(tool.id,{job:job.id,values,revision:managed?.revision});
        if(body.isConnected) show(job);
      }catch(error){state.textContent=problem(error.message);lock(false);}
    },{className:"primary"});
    const cancel=button(l(saidGermanCopy["capabilities.cancel"],"Cancel"),async()=>{
      const item=active.get(tool.id);
      if(!item) return;
      cancel.disabled=true;
      try{await request(base+"/jobs/"+item.job+"/cancel",{});refresh();}
      catch(error){state.textContent=problem(error.message);cancel.disabled=false;}
    },{hidden:true});
    function lock(running){
      start.disabled=running || (binary && !inputs[0].select.value);
      for(const row of inputs) row.select.disabled=running;
      cancel.hidden=progress.hidden=!running;
      cancel.disabled=false;
      if(running) progress.removeAttribute("value");
    }
    function show(job){
      if(job.id!==active.get(tool.id)?.job) return;
      if(["queued","running"].includes(job.state)){
        state.textContent=streaming && job.total
          ? (job.done>0 && job.done*100<job.total?"< 1":Math.floor(100*job.done/job.total))+" % · "+size(job.done)+" / "+size(job.total)
          : l(saidGermanCopy["capabilities.checking_"],"Checking … ")+job.done+" / "+job.total;
        if(job.total){progress.max=job.total;progress.value=job.done;}
        return;
      }
      checks.delete(refresh);
      lock(false);
      if(job.state!=="done"){
        active.delete(tool.id);
        state.textContent=job.state==="cancelled"?l(saidGermanCopy["capabilities.cancelled"],"Cancelled"):problem(job.error);
        return;
      }
      if(binary){
        const {bytes,sha256,base64}=job.result;
        state.textContent=l(saidGermanCopy["capabilities.done_"],"Done · ")+bytes+" Bytes";
        if(managed?.output && !base64){
          state.textContent=l(saidGermanCopy["capabilities.saved_"],"Saved · ")+size(bytes);
          output.replaceChildren(el("strong",{},managed.output),el("code",{},"SHA-256 · "+sha256),
            el("small",{},l(saidGermanCopy["capabilities.choose_a_new_destination_for_another_run_"],"Choose a new destination for another run.")));
          return;
        }
        let report=null;
        if(streaming && bytes<=4096){
          try{
            const data=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(Uint8Array.from(atob(base64),c=>c.charCodeAt(0))));
            const entries=Object.entries(data);
            if(data && !Array.isArray(data) && typeof data==="object" && entries.length && entries.length<=24 &&
                entries.every(([,v])=>["number","boolean","string"].includes(typeof v))){
              report=el("section",{className:"stack wasm-report"},
                el("strong",{},l(saidGermanCopy["capabilities.module_report"],"Module report")),
                el("dl",{className:"report-rows"},entries.map(([key,value])=>el("div",{},el("dt",{},key),el("dd",{},String(value))))),
                button(l(saidGermanCopy["capabilities.save_report"],"Save report"),()=>downloadJSON(tool.id+"-"+job.result.input_sha256.slice(0,12)+".json",new TextDecoder().decode(Uint8Array.from(atob(base64),c=>c.charCodeAt(0))))));
            }
          }catch{/* Non-JSON outputs remain downloadable as bytes. */}
        }
        if(streaming) state.textContent=l(saidGermanCopy["capabilities.done_"],"Done · ")+size(tool.input_bytes)+l(saidGermanCopy["capabilities._read"]," read");
        output.replaceChildren(...(report?[report]:[]),
          ...(streaming?[el("code",{},l(saidGermanCopy["capabilities.input"],"Input")+" · SHA-256 "+job.result.input_sha256)]:[]),
          el("code",{},l(saidGermanCopy["capabilities.output"],"Output")+" · SHA-256 "+sha256),
          ...(report?[]:[el("small",{},l(saidGermanCopy["capabilities.untrusted_binary_data_inspect_before_use_"],"Untrusted binary data. Inspect before use.")),
          button(l(saidGermanCopy["capabilities.save_as_bin"],"Save as .bin"),()=>{
            const raw=Uint8Array.from(atob(base64),c=>c.charCodeAt(0));
            downloadBlob(tool.id+"-"+inputs[0].select.value+".bin",new Blob([raw],{type:"application/octet-stream"}));
          })]));
        return;
      }
      const result=job.result.rows;
      state.textContent=l(saidGermanCopy["capabilities.done_"],"Done · ")+result.length+l(saidGermanCopy["capabilities._result_rows"]," result rows");
      const cols=Object.keys(tool.outputSchema.properties.rows.items.properties);
      let offset=0;
      const rows=el("div",{className:"report-rows"});
      const prev=button(l(saidGermanCopy["capabilities.back"],"Back"),()=>{offset-=20;draw();});
      const next=button(l(saidGermanCopy["capabilities.next"],"Next"),()=>{offset+=20;draw();});
      const where=el("small",{});
      function draw(){
        prev.disabled=!offset;
        next.disabled=offset+20>=result.length;
        where.textContent=(offset+1)+" – "+Math.min(offset+20,result.length);
        rows.replaceChildren(...result.slice(offset,offset+20).map(row=>el("dl",{},
          cols.map(key=>el("div",{},el("dt",{},key),el("dd",{},String(row[key])))))));
      }
      draw();
      output.replaceChildren(el("div",{className:"row"},result.length>20 && [prev,where,next],
        button(l(saidGermanCopy["capabilities.save_result"],"Save result"),()=>downloadJSON(tool.id+".json",JSON.stringify(job.result,null,2)))),rows);
    }
    let pending=false;
    async function refresh(){
      const item=active.get(tool.id);
      if(!item || pending || !body.isConnected) return;
      pending=true;
      try{show(await request(base+"/jobs/"+item.job));}
      catch(error){
        state.textContent=problem(error.message);
        if(error.status===404){active.delete(tool.id);lock(false);checks.delete(refresh);}
      }finally{pending=false;}
    }
    start.addEventListener("click",()=>checks.add(refresh));
    for(const input of inputs) input.select.onchange=()=>{
      active.delete(tool.id);
      output.replaceChildren();
      lock(false);
      state.textContent="";
    };
    if(managed?.last && managed.last.revision===managed.revision)active.set(tool.id,managed.last);
    const previous=active.get(tool.id)?.revision===managed?.revision?active.get(tool.id):null;
    const copy=tool.locales?.[document.documentElement.lang]||tool.ui;
    const card=el("details",{className:"cap-tool",open:!!previous || !tool.id.startsWith("core_")},
      el("summary",{},copy.label),el("div",{className:"stack"},
        el("small",{},copy.description),el("code",{},tool.id+" · "+tool.version),
        binary && el("div",{className:"stack wasm-binding"},
          el("strong",{},l(saidGermanCopy["capabilities.input"],"Input")+" · "+tool.input_name+" · "+size(tool.input_bytes)),
          el("small",{},streaming?l(saidGermanCopy["capabilities.one_file_4_mib_blocks_10_seconds_per_block_up_to_one"],"One file · 4 MiB blocks · 10 seconds per block · up to one hour"):l(saidGermanCopy["capabilities.this_file_only_32_mib_memory_5_seconds_no_game_acces"],
            "This file only · 32 MiB memory · 5 seconds · No game access")),
          el("details",{},el("summary",{},l(saidGermanCopy["capabilities.inspect_approval"],"Inspect approval")),
            el("code",{},"WebAssembly · SHA-256 "+tool.module_sha256),
            streaming?el("small",{},l(saidGermanCopy["capabilities.input_sha_256_available_after_completion_"],"Input SHA-256 available after completion.")):el("code",{},l(saidGermanCopy["capabilities.input"],"Input")+" · SHA-256 "+tool.input_sha256))),
        inputs.map(input=>input.node),el("div",{className:"row"},start,cancel,state),progress,output));
    lock(false);
    if(previous){
      for(const input of inputs) input.select.value=previous.values[input.key];
      lock(true);
      checks.add(refresh);
      queueMicrotask(refresh);
    }
    body.append(card);
  }
  request(base+"/capabilities").then(data=>{
    if(!body.isConnected) return;
    if(managed && managed.revision!==data.revision){notice.textContent=problem("addon_stale");return;}
    notice.textContent=data.title+" · "+data.edition+" · "+(data.capabilities.some(t=>t.runtime?.startsWith("wasm-")) || data.reasons.some(r=>r.startsWith("wasm_"))?l(saidGermanCopy["capabilities.local_tools"],"Local tools"):l(saidGermanCopy["capabilities.local_metadata_read_only"],"Local metadata · Read only"));
    const reasons={
      wasm_denied:l(saidGermanCopy["capabilities.dataset_does_not_allow_binary_transforms_"],"Dataset does not allow binary transforms."),
      wasm_approval:l(saidGermanCopy["capabilities.blocked_missing_or_mismatched_sha_256_approval_"],"Blocked. Missing or mismatched SHA-256 approval."),
      wasm_runtime:errors.wasm_runtime,
      title:l(saidGermanCopy["capabilities.add_on_for_a_different_title_check_the_dataset_"],"Add-on for a different title. Check the dataset."),
      edition:l(saidGermanCopy["capabilities.edition_mismatch_use_an_add_on_for_the_displayed_edi"],"Edition mismatch. Use an add-on for the displayed edition."),
      denied:l(saidGermanCopy["capabilities.no_read_permission_for_this_metadata_"],"No read permission for this metadata.")
    };
    for(const reason of data.reasons) body.append(el("small",{className:"warning"},reasons[reason]));
    data.capabilities.forEach(render);
    if(data.capabilities.length){
      const update=()=>checks.forEach(check=>check());
      stream=new EventSource(base+"/events");
      stream.addEventListener("capability.changed",update);
      stream.addEventListener("reset",update);
      timer=setInterval(update,1500);
    }
  }).catch(error=>{notice.textContent=problem(error.message);});
  return body;
}

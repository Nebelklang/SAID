import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button,downloadBlob,el,field,icon} from "./dom.js";
import {capabilityView} from "./capabilities.js";

const endpoint="/api/v1/addons";
export function addonManager(request,l,project,chat,projectNames){
  // A new route replaces the filter node. Restore only a focus it owned.
  let restoreFilter=document.activeElement?.matches(".addon-scope");
  const panel=el("section",{className:"stack addon-manager"});
  const notice=el("div",{role:"status",tabIndex:-1});
  const content=el("div",{className:"stack"});
  const reload=button([icon("layers"),l(saidGermanCopy["addon-manager.refresh"],"Refresh")],()=>load());
  panel.append(el("div",{className:"section-head"},el("h2",{},icon("layers"),l(saidGermanCopy["addon-manager.add_on_tools"],"Add-on tools")),reload),notice,content);
  let current,view,busy=false,scope=project||"";
  panel.dispose=()=>view?.dispose();
  function error(code){
    return ({
      addon_stale:l(saidGermanCopy["addon-manager.selection_changed_refresh_first_"],"Selection changed. Refresh first."),
      addon_busy:l(saidGermanCopy["addon-manager.finish_or_cancel_the_current_job_or_file_selection_f"],"Finish or cancel the current job or file selection first."),
      addon_limit:l(saidGermanCopy["addon-manager.64_versions_installed_cannot_install_another_"],"64 versions installed. Cannot install another."),
      addon_invalid:l(saidGermanCopy["addon-manager.unreadable_file_or_invalid_add_on_check_the_manifest"],"Unreadable file or invalid add-on. Check the manifest and module."),
      invalid_destination:l(saidGermanCopy["addon-manager.choose_a_new_local_bin_zip_wav_pcm_or_dub1_file_"],"Choose a new local .bin, .zip, .wav, .pcm or .dub1 file."),
      destination_exists:l(saidGermanCopy["addon-manager.destination_exists_choose_a_new_name_"],"Destination exists. Choose a new name."),
      edition:l(saidGermanCopy["addon-manager.title_or_edition_changed_refresh_"],"Title or edition changed. Refresh."),
      wasm_runtime:l(saidGermanCopy["addon-manager.local_node_runtime_missing_cannot_start_module_"],"Local Node runtime missing. Cannot start module."),
      file_too_large:l(saidGermanCopy["addon-manager.file_too_large_for_large_inputs_choose_a_streaming_m"],"File too large. For large inputs choose a streaming module."),
      wasm_source_size:l(saidGermanCopy["addon-manager.input_must_be_between_1_byte_and_1_tib_"],"Input must be between 1 byte and 1 TiB."),
      wasm_import_or_start:l(saidGermanCopy["addon-manager.imports_or_automatic_startup_are_blocked_"],"Imports or automatic startup are blocked."),
      disc_picker_failed:l(saidGermanCopy["addon-manager.local_file_picker_unavailable_"],"Local file picker unavailable."),
      local_file_required:l(saidGermanCopy["addon-manager.choose_a_file_on_a_local_disk_"],"Choose a file on a local disk.")
    })[code]||l(saidGermanCopy["addon-manager.action_failed_check_files_and_approval_"],"Action failed. Check files and approval.");
  }
  async function load(action,extra={}){
    if(busy)return;
    busy=true;
    reload.disabled=true;
    content.inert=true;
    notice.textContent=action?l(saidGermanCopy["addon-manager.complete_selection_on_the_said_computer_"],"Complete selection on the SAID computer …"):l(saidGermanCopy["addon-manager.loading_"],"Loading …");
    try{
      const data=await request(endpoint,action?{action,revision:current.revision,...extra}:undefined);
      if(!panel.isConnected)return;
      if(data.cancelled){notice.textContent=l(saidGermanCopy["addon-manager.cancelled_selection_unchanged_"],"Cancelled. Selection unchanged.");return;}
      if(action==="backup"){
        downloadBlob(data.name,new Blob([data.package],{type:"application/octet-stream"}));
        notice.textContent=l(saidGermanCopy["addon-manager.package_sent_to_the_browser_no_project_files_include"],"Package sent to the browser. No project files included.");
        return;
      }
      current=data;
      notice.textContent=action==="install"?l(saidGermanCopy["addon-manager.installed_locally_choose_an_input_next_"],"Installed locally. Choose an input next."):
        action==="disable"?l(saidGermanCopy["addon-manager.disabled_installed_version_retained_"],"Disabled. Installed version retained."):"";
      draw();
    }catch(e){notice.textContent=error(e.message);}
    finally{
      busy=false;
      reload.disabled=false;
      content.inert=false;
      if(restoreFilter && panel.isConnected && document.activeElement===document.body)
        content.querySelector(".addon-scope")?.focus({preventScroll:true});
      restoreFilter=false;
      if(action && panel.isConnected) (content.querySelector(".addon-confirm input")||notice).focus();
    }
  }
  const action=(key,label,extra={},primary=false)=>button(label,()=>load(key,extra),{className:"addon-"+key+(primary?" primary":"")});
  function describe(row){
    return el("div",{className:"stack"},
      el("strong",{},row.ui.label+" · v"+row.version),
      el("small",{},row.title+" · "+row.edition+" · "+row.id),
      el("span",{},row.ui.description));
  }
  function draw(){
    view?.dispose();
    view=null;
    content.replaceChildren();
    const {pending,active,projects,items,output,revision}=current;
    const switchProject=id=>{location.hash="#/capabilities"+(id?"/"+id:"");};
    if(pending){
      const install=pending.stage==="install";
      const owner=projects.find(row=>row.id===pending.project);
      const standalone=l(saidGermanCopy["addon-manager.standalone"],"Standalone");
      if(!install && pending.project!==scope){
        content.append(el("section",{className:"stack addon-elsewhere"},
          el("h3",{},l(saidGermanCopy["addon-manager.approval_pending_in_another_selection"],"Approval pending in another selection")),
          el("p",{},l(saidGermanCopy["addon-manager.confirm_or_cancel_there_before_continuing_here_"],
            "Confirm or cancel there before continuing here.")),
          button([icon("arrow"),l(saidGermanCopy["addon-manager.return_to_pending_approval"],"Return to pending approval"),
            " · "+(owner?projectName(owner):pending.project?l(saidGermanCopy["addon-manager.project_unavailable"],"Project unavailable"):standalone)],
            ()=>switchProject(pending.project),{className:"addon-resume"}),
          scope && el("a",{href:"#/p/"+scope+"/progress"},l(saidGermanCopy["addon-manager.back_to_project"],"Back to project"))));
        return;
      }
      if(!install && pending.project && (!owner || owner.title!==pending.title || owner.edition!==pending.edition)){
        content.append(el("p",{role:"alert"},error("edition")),action("discard",l(saidGermanCopy["addon-manager.cancel"],"Cancel")));
        return;
      }
      const ok=el("input",{type:"checkbox"});
      const go=action(pending.stage,install?l(saidGermanCopy["addon-manager.install_locally"],"Install locally"):l(saidGermanCopy["addon-manager.enable_for_this_session"],"Enable for this session"),
        {confirmed:true,key:pending.key,sha256:pending.sha256},true);
      go.disabled=true;
      ok.onchange=()=>go.disabled=!ok.checked;
      const others=items.filter(x=>x.id===pending.id && x.key!==pending.key);
      content.append(el("section",{className:"addon-confirm stack"},
        el("h3",{},install?l(saidGermanCopy["addon-manager.review_installation"],"Review installation"):l(saidGermanCopy["addon-manager.review_input"],"Review input")),
        describe(pending),
        install && others.length>0 && el("small",{},l(saidGermanCopy["addon-manager.previous_versions_retained_"],"Previous versions retained · ")+others.map(x=>x.version).join(", ")),
        !install && el("strong",{},pending.source+" · "+pending.size.toLocaleString()+" Bytes"),
        !install && el("span",{},owner?projectName(owner):l(saidGermanCopy["addon-manager.standalone_check_title_and_edition_yourself"],"Standalone · Check title and edition yourself")),
        el("small",{},pending.operations.join(" · ")+" · "+pending.bytes+" Bytes"),
        el("code",{},"SHA-256 · "+pending.sha256),
        el("p",{},install?l(saidGermanCopy["addon-manager.said_stores_the_manifest_and_module_locally_no_autom"],"SAID stores the manifest and module locally. No automatic start."):
          l(saidGermanCopy["addon-manager.the_module_may_read_the_entire_selected_file_and_ret"],"The module may read the entire selected file and return a result. No system imports. Run separately.")),
        active && !install && el("small",{className:"warning"},l(saidGermanCopy["addon-manager.replaces_the_current_session_approval_"],"Replaces the current session approval.")),
        el("label",{className:"row"},ok,l(saidGermanCopy["addon-manager.i_checked_the_origin_and_module_hash"],"I checked the origin and module hash")),
        el("div",{className:"row"},action("discard",l(saidGermanCopy["addon-manager.cancel"],"Cancel")),go)));
      return;
    }
    const selected=projects.find(p=>p.id===scope);
    function projectName(row){
      const label=projectNames?.get(row.id);
      const name=label?.startsWith(row.label) ? label : row.label;
      return row.edition && !name.includes(row.edition) ? name+" · "+row.edition : name;
    }
    const select=el("select",{},el("option",{value:""},l(saidGermanCopy["addon-manager.standalone_all_versions"],"Standalone · all versions")),
      projects.map(p=>el("option",{value:p.id},projectName(p))));
    if(!selected && scope)select.append(el("option",{value:scope},l(saidGermanCopy["addon-manager.project_unavailable"],"Project unavailable")));
    select.value=scope;
    select.className="addon-scope";
    select.onchange=()=>switchProject(select.value);
    content.append(el("div",{className:"row"},
      field(l(saidGermanCopy["addon-manager.project_filter"],"Project filter"),select),
      action("inspect",[icon("layers"),l(saidGermanCopy["addon-manager.install_or_update"],"Install or update")],{},!items.length)),
      el("small",{},l(saidGermanCopy["addon-manager.on_the_said_computer_choose_a_package_said_addon_or_"],"On the SAID computer choose a package (.said-addon) or a manifest (.json) followed by its module (.wasm).")));
    if(!current.runtime)content.append(el("small",{className:"warning"},error("wasm_runtime")));
    if(scope && (!selected?.title || !selected?.edition))content.append(el("small",{className:"warning"},
      l(saidGermanCopy["addon-manager.title_or_edition_missing_complete_the_project_bible_"],
        "Title or edition missing. Complete the project Bible or verify the edition in standalone mode.")));
    if(selected)content.append(el("a",{href:"#/p/"+selected.id+"/progress"},icon("arrow"),l(saidGermanCopy["addon-manager.back_to_project"],"Back to project")));
    if(current.invalid)content.append(el("small",{className:"warning"},l(saidGermanCopy["addon-manager.skipped_packages_"],"Skipped packages · ")+current.invalid));
    if(active){
      const visible=active.project===scope;
      if(!visible){
        const owner=projects.find(row=>row.id===active.project);
        content.append(el("div",{className:"row"},
          el("small",{},l(saidGermanCopy["addon-manager.active_approval_"],"Active approval · ")+(owner?projectName(owner):active.project?
            l(saidGermanCopy["addon-manager.project_unavailable"],"Project unavailable"):l(saidGermanCopy["addon-manager.standalone"],"Standalone"))),
          button(l(saidGermanCopy["addon-manager.show_active_selection"],"Show active selection"),()=>switchProject(active.project))));
      }else{
        content.append(el("div",{className:"row"},el("strong",{},l(saidGermanCopy["addon-manager.active_"],"Active · ")+active.ui.label+" · "+active.source),
          action("disable",l(saidGermanCopy["addon-manager.disable"],"Disable"))));
        if(active.schema==="said.wasm.stream.v1"){
          content.append(el("div",{className:"row"},
            el("span",{},output?l(saidGermanCopy["addon-manager.new_file_"],"New file · ")+output:l(saidGermanCopy["addon-manager.browser_result_up_to_8_mib"],"Browser result · up to 8 MiB")),
            action("output",l(saidGermanCopy["addon-manager.choose_new_output_file"],"Choose new output file")),
            output && action("inline",l(saidGermanCopy["addon-manager.show_in_browser"],"Show in browser"))));
        }
        view=capabilityView(request,l,{revision,output,last:current.last});
        content.append(view);
      }
    }
    const rows=items.filter(row=>!scope || (selected && row.title===selected.title && row.edition===selected.edition));
    const list=el("div",{className:"addon-list"});
    if(!rows.length)list.append(el("p",{},items.length?l(saidGermanCopy["addon-manager.no_match_title_and_edition_must_match_exactly_"],"No match. Title and edition must match exactly."):l(saidGermanCopy["addon-manager.no_add_ons_installed_yet_"],"No add-ons installed yet.")));
    for(const row of rows.sort((a,b)=>b.version.localeCompare(a.version,undefined,{numeric:true}))){
      const pick=action("source",[icon("projects"),l(saidGermanCopy["addon-manager.choose_input_file"],"Choose input file")],{key:row.key,project:scope});
      pick.disabled=!current.runtime;
      list.append(el("article",{className:"stack"},describe(row),
        el("details",{},el("summary",{},l(saidGermanCopy["addon-manager.inspect_module"],"Inspect module")),el("code",{},row.sha256),el("p",{},row.operations.join(" · ")),action("backup",l(saidGermanCopy["addon-manager.save_local_package"],"Save local package"),{key:row.key})),pick));
    }
    content.append(el("h3",{},l(saidGermanCopy["addon-manager.installed"],"Installed")+" · "+rows.length),list,
      el("details",{},el("summary",{},l(saidGermanCopy["addon-manager.plan_a_new_feature_with_ai"],"Plan a new feature with AI")),
        el("p",{},l(saidGermanCopy["addon-manager.local_help_handles_navigation_choose_a_configured_ch"],"Local help handles navigation. Choose a configured chat provider for code drafts. Compile and review the module before installation. Nothing sent automatically.")),
        button([icon("assistant"),l(saidGermanCopy["addon-manager.start_draft_in_chat"],"Start draft in chat")],()=>chat(scope))));
  }
  load();
  return panel;
}

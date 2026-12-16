import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, el, formatBytes as size} from "./dom.js";
import {portableDownload} from "./project-portable.js";

function versionName(job,locale,tr){
  if(!job)return tr(saidGermanCopy["project-storage.workspace"],"Workspace");
  const code=job.replace(/^job-?/,"");
  const language=/^[a-z]/i.test(code) ? code : locale;
  return tr(saidGermanCopy["project-storage.version"],"Version")+" "+(language || code || "1").toUpperCase();
}

function usageGroups(result,labels,tr,locale){
  const panel=el("section",{className:"stack"},el("h3",{},tr(saidGermanCopy["project-storage.storage_by_category"],"Storage by category")));
  const rows=[];
  for(const group of result.groups){
    const name=group.job || group.current ?
      versionName(group.job,group.current ? locale : "",tr) : tr(saidGermanCopy["project-storage.shared"],"Shared");
    const categories=Object.entries(group.categories).sort((a,b)=>b[1].bytes-a[1].bytes);
    const total=categories.reduce((sum,[,item])=>sum+item.bytes,0);
    const active=group.current && group.job ? tr(saidGermanCopy["project-storage._current_"]," (current)") : "";
    const details=el("details",{},el("summary",{},name+active+" · "+size(total)));
    details.open=group.current || !group.job;
    if(!categories.length)details.append(el("small",{},tr(saidGermanCopy["project-storage.no_files_counted_"],"No files counted.")));
    for(const [key,item] of categories){
      const label=key==="workspace" ? tr(saidGermanCopy["project-storage.project_state"],"Project state") :
        key==="project" ? tr(saidGermanCopy["project-storage.shared_files"],"Shared files") : labels[key];
      const count=item.files.toLocaleString(document.documentElement.lang || "en");
      const info=count+" "+(item.files===1?tr(saidGermanCopy["project-storage.file"],"file"):tr(saidGermanCopy["project-storage.files"],"files"));
      details.append(el("div",{className:"stack"},
        el("div",{className:"section-head"},el("strong",{},label),el("span",{},size(item.bytes))),
        el("small",{},info+" · "+tr(saidGermanCopy["project-storage.largest_file"],"Largest file")+" · "+size(item.largest))));
      if(item.bytes)rows.push({name,label,bytes:item.bytes});
    }
    panel.append(details);
  }
  if(result.omitted_jobs)panel.append(el("small",{},tr(saidGermanCopy["project-storage.additional_versions_without_details"],"Additional versions without details")+" · "+result.omitted_jobs));
  const top=rows.sort((a,b)=>b.bytes-a.bytes)[0];
  if(top){
    const title=result.partial || result.omitted_jobs ?
      tr(saidGermanCopy["project-storage.largest_displayed_category"],"Largest displayed category") : tr(saidGermanCopy["project-storage.largest_category"],"Largest category");
    panel.prepend(el("strong",{},[title,top.name,top.label,size(top.bytes)].join(" · ")));
  }
  return panel;
}

export function projectStorage(ws,request,tr){
  if(ws.kind!=="project" || ws.read_only || ws.sandbox)return null;
  const title=tr(saidGermanCopy["project-storage.project_folders"],"Project folders");
  const trigger=button(title,()=>{
    const send=data=>request("/api/project-storage",{workspace:ws.id,...data});
    const body=el("div",{className:"stack"});
    const note=el("small",{role:"status"});
    const close=()=>dialog.close();
    const foldersTitle=tr(saidGermanCopy["project-storage.folders_and_paths"],"Folders and paths");
    const heading=el("h3",{},foldersTitle);
    const titleNode=el("h2",{id:"storage-title"},title);
    heading.tabIndex=-1;
    const jump=button(foldersTitle,()=>{
      if(!heading.isConnected)return;
      heading.focus({preventScroll:true});
      heading.scrollIntoView({block:"start"});
    });
    const refresh=button(tr(saidGermanCopy["project-storage.refresh"],"Refresh"),load);
    const dialog=el("dialog",{className:"plan-dialog storage-dialog","aria-labelledby":"storage-title",onclose:()=>{
      removeEventListener("hashchange",close);
      dialog.remove();
      if(trigger.isConnected && document.activeElement===document.body)trigger.focus();
    }},el("div",{className:"section-head"},titleNode,
      button(tr(saidGermanCopy["project-storage.close"],"Close"),close)),jump,el("strong",{},ws.label),
      el("div",{className:"row"},refresh,note),body);
    document.body.append(dialog);
    dialog.showModal();
    addEventListener("hashchange",close);
    load();

    async function load(){
      if(refresh.getAttribute("aria-disabled")==="true")return;
      refresh.setAttribute("aria-disabled","true");
      body.setAttribute("aria-busy","true");
      jump.disabled=true;
      body.replaceChildren();
      note.textContent=tr(saidGermanCopy["project-storage.checking_file_sizes_"],"Checking file sizes …");
      try{
        const result=await send({action:"describe"});
        if(!dialog.open)return;
        const {folders,bytes,partial,can_open}=result;
        const managed=folders.some(row=>row.id==="project");
        const current=result.groups?.find(group=>group.current);
        const labels={
          recordings:tr(saidGermanCopy["project-storage.voice_recordings_external"],"Voice recordings · external"),
          original:tr(saidGermanCopy["project-storage.original_folder_this_session"],"Original folder · this session"),
          project:tr(saidGermanCopy["project-storage.project_and_shared_source"],"Project and shared source"),
          workspace:managed ? versionName(current?.job || "job",ws.target_locale,tr) : tr(saidGermanCopy["project-storage.workspace"],"Workspace"),
          export:tr(saidGermanCopy["project-storage.exports"],"Exports"),
          context:tr(saidGermanCopy["project-storage.bible_and_context"],"Bible and context"),
          translations:tr(saidGermanCopy["project-storage.translations"],"Translations"),
          preview:tr(saidGermanCopy["project-storage.listening_previews"],"Listening previews")
        };
        const total=Object.values(bytes).reduce((a,b)=>a+b,0);
        note.textContent=(partial?tr(saidGermanCopy["project-storage.partial_count"],"Partial count"):tr(saidGermanCopy["project-storage.total"],"Total"))+" · "+size(total);
        body.append(el("small",{},tr(saidGermanCopy["project-storage.logical_file_sizes_hard_links_count_once_in_the_firs"],
          "Logical file sizes. Hard links count once in the first category scanned. External media are excluded.")));
        const media=result.recordings;
        if(media?.files)body.append(el("section",{className:"stack linked-media"},
          el("strong",{},tr(saidGermanCopy["project-storage.recordings_linked_at_import"],"Recordings linked at import")),
          el("span",{},media.linked+tr(saidGermanCopy["project-storage._links_"]," links · ")+media.files+tr(saidGermanCopy["project-storage._files_"]," files · ")+size(media.bytes)),
          el("small",{},folders.some(r=>r.id==="recordings")?
            tr(saidGermanCopy["project-storage.back_up_the_recordings_folder_separately_audio_is_ch"],
               "Back up the recordings folder separately. Audio is checked again when loaded."):
            tr(saidGermanCopy["project-storage.reconnect_the_original_project_folder_under_dialogue"],
               "Reconnect the original project folder under Dialogues."))));
        if(result.recordings_issue)body.append(el("small",{className:"recording-size-warning agent-warning"},
          tr(saidGermanCopy["project-storage.recording_inventory_unavailable_check_and_back_up_ex"],
             "Recording inventory unavailable. Check and back up external recordings separately.")));
        if(managed)body.append(el("small",{},tr(saidGermanCopy["project-storage.the_project_stores_one_shared_source_each_language_h"],
          "The project stores one shared source. Each language has its own workspace. Keep this folder structure intact.")));
        if(partial){
          const causes={
            deadline:tr(saidGermanCopy["project-storage.the_scan_timed_out_refresh_when_the_drive_is_less_bu"],
              "The scan timed out. Refresh when the drive is less busy."),
            link:tr(saidGermanCopy["project-storage.links_and_redirected_paths_were_skipped_"],"Links and redirected paths were skipped."),
            special_file:tr(saidGermanCopy["project-storage.special_files_were_skipped_"],"Special files were skipped."),
            protected_name:tr(saidGermanCopy["project-storage.protected_entries_were_skipped_"],"Protected entries were skipped."),
            unknown_file_id:tr(saidGermanCopy["project-storage.a_hard_linked_file_could_not_be_identified_"],"A hard-linked file could not be identified."),
            entry_limit:tr(saidGermanCopy["project-storage.too_many_files_for_the_quick_check_"],"Too many files for the quick check."),
            depth_limit:tr(saidGermanCopy["project-storage.deeply_nested_folders_were_skipped_"],"Deeply nested folders were skipped."),
            unreadable:tr(saidGermanCopy["project-storage.some_entries_were_unavailable_or_moved_during_the_sc"],
              "Some entries were unavailable or moved during the scan."),
            folder_overlap:tr(saidGermanCopy["project-storage.project_and_external_folders_overlap_"],"Project and external folders overlap.")
          };
          const details=(result.partial_reasons||[]).filter(key=>Object.hasOwn(causes,key));
          body.append(el("div",{className:"storage-reasons stack"},
            el("strong",{},tr(saidGermanCopy["project-storage.only_some_files_were_counted_"],"Only some files were counted.")),
            ...details.map(k=>el("small",{},causes[k]))));
        }
        if(managed && !ws.import_format){
          const backup=portableDownload(ws,request,tr);
          if(backup)body.append(backup);
        }
        if(result.groups)body.append(usageGroups(result,labels,tr,ws.target_locale));
        const back=button(tr(saidGermanCopy["project-storage.back_to_overview"],"Back to overview"),()=>{
          jump.focus({preventScroll:true});
          titleNode.scrollIntoView({block:"start"});
        });
        body.append(heading,back,
          el("small",{},tr(saidGermanCopy["project-storage.subfolders_with_their_own_row_are_counted_separately"],"Subfolders with their own row are counted separately.")));
        for(const row of folders){
          const name=labels[row.id];
          const status=el("small",{role:"status"});
          const path=el("code",{dir:"ltr"},row.path);
          path.tabIndex=0;
          path.style.overflowWrap="anywhere";
          path.style.userSelect="text";
          const leaf=row.path.split(/[\\/]/).pop().replace(/--[a-f0-9]{32}$/,"");
          const details=el("details",{},el("summary",{},
            (row.id==="workspace" && managed ? name : leaf)+" · "+tr(saidGermanCopy["project-storage.full_path"],"Full path")),path);
          const copy=button(tr(saidGermanCopy["project-storage.copy_path"],"Copy path"),async()=>{
            try{
              await navigator.clipboard.writeText(row.path);
              status.textContent=tr(saidGermanCopy["project-storage.path_copied_"],"Path copied.");
            }catch{
              if(!dialog.open || !path.isConnected)return;
              details.open=true;
              if(document.activeElement!==copy && document.activeElement!==document.body){
                status.textContent=tr(saidGermanCopy["project-storage.copy_the_displayed_path_manually_"],"Copy the displayed path manually.");
                return;
              }
              path.focus();
              getSelection()?.selectAllChildren(path);
              status.textContent=tr(saidGermanCopy["project-storage.copy_the_selected_path_manually_"],"Copy the selected path manually.");
            }
          });
          const open=button(tr(saidGermanCopy["project-storage.open_folder"],"Open folder"),async()=>{
            if(open.getAttribute("aria-disabled")==="true")return;
            open.setAttribute("aria-disabled","true");
            try{
              await send({action:"open",folder:row.id,revision:row.revision});
              status.textContent=tr(saidGermanCopy["project-storage.sent_to_explorer_"],"Sent to Explorer.");
            }catch{
              status.textContent=tr(saidGermanCopy["project-storage.folder_unavailable_refresh_and_retry_"],"Folder unavailable. Refresh and retry.");
            }finally{open.removeAttribute("aria-disabled");}
          });
          if(row.id==="project"){
            const pin=el("input",{name:"snapshot-pin",autocomplete:"off",maxLength:64});
            const feedback=el("small",{role:"status"});
            const choices=el("select",{name:"snapshot-history",onchange:()=>{pin.value=choices.value;}});
            const refreshHistory=async()=>{
              try{
                const result=await send({action:"history",revision:row.revision});
                choices.replaceChildren(el("option",{value:""},tr(saidGermanCopy["project-storage.choose_snapshot"],"Choose snapshot")),
                  ...result.history.map(item=>el("option",{value:item.pin},
                    new Date(item.time*1000).toLocaleString()+" · "+item.pin.slice(0,10))));
                choices.value=pin.value;
              }catch{feedback.textContent=tr(saidGermanCopy["project-storage.history_unavailable_"],"History unavailable.");}
            };
            const run=async action=>{
              save.disabled=restore.disabled=true;
              feedback.textContent=tr(saidGermanCopy["project-storage.checking_files_"],"Checking files …");
              try{
                const result=await send({action,revision:row.revision,pin:pin.value.trim()});
                if(result.pin){pin.value=result.pin;await refreshHistory();}
                feedback.textContent=result.cancelled?tr(saidGermanCopy["project-storage.cancelled"],"Cancelled"):
                  result.count+tr(saidGermanCopy["project-storage._files_verified_"]," files verified. ")+(result.pin?
                    tr(saidGermanCopy["project-storage.keep_the_key_separately_"],"Keep the key separately."):
                    tr(saidGermanCopy["project-storage.copy_created_in_selected_folder_"],"Copy created in selected folder."));
              }catch{feedback.textContent=tr(saidGermanCopy["project-storage.operation_failed_check_the_key_free_space_and_destin"],"Operation failed. Check the key, free space and destination.");}
              finally{save.disabled=restore.disabled=false;}
            };
            const save=button(tr(saidGermanCopy["project-storage.save_snapshot"],"Save snapshot"),()=>run("snapshot"));
            const restore=button(tr(saidGermanCopy["project-storage.restore_as_copy"],"Restore as copy"),()=>run("recover"));
            body.append(el("details",{ontoggle:e=>{if(e.target.open)refreshHistory();}},el("summary",{},tr(saidGermanCopy["project-storage.local_snapshots"],"Local snapshots")),
              el("small",{},tr(saidGermanCopy["project-storage.saves_project_folder_files_in_said_history_on_the_sa"],"Saves project folder files in .said-history on the same drive. Back up linked media separately.")),
              save,el("label",{className:"field"},tr(saidGermanCopy["project-storage.last_50_snapshots"],"Last 50 snapshots"),choices),el("label",{className:"field"},tr(saidGermanCopy["project-storage.key"],"Key"),pin),restore,feedback));
          }
          copy.setAttribute("aria-label",tr(saidGermanCopy["project-storage.copy_path"],"Copy path")+" · "+name);
          open.setAttribute("aria-label",tr(saidGermanCopy["project-storage.open_folder"],"Open folder")+" · "+name);
          body.append(el("section",{className:"stack","aria-label":name},
            el("div",{className:"section-head"},el("h3",{},name),el("small",{},(row.id==="original"||row.id==="recordings")?tr(saidGermanCopy["project-storage.external"],"External"):size(bytes[row.id]))),
            details,el("div",{className:"row"},...(can_open?[open]:[]),copy),status));
        }
        if("siblings" in bytes)body.append(el("small",{},tr(saidGermanCopy["project-storage.other_language_versions"],"Other language versions")+" · "+size(bytes.siblings)));
        if(!partial && !("export" in bytes))body.append(el("small",{},tr(saidGermanCopy["project-storage.this_version_has_no_export_folder_yet_"],"This version has no export folder yet.")));
        jump.disabled=false;
      }catch{
        note.textContent=tr(saidGermanCopy["project-storage.project_folders_unavailable_check_your_session_and_s"],
          "Project folders unavailable. Check your session and storage location.");
      }finally{refresh.removeAttribute("aria-disabled");body.removeAttribute("aria-busy");}
    }
  },{className:"project-storage"});
  return trigger;
}

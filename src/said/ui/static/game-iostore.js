import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, el, field} from "./dom.js";

export function ioTools(io, base, request, l, writable) {
  const sources = el("select", {}, io.sources.map(row => el("option", {value:row.id}, row.name)));
  const list = el("div", {className:"stack"});
  const notice = el("p", {role:"status"});
  const result = el("div", {className:"stack"});
  const selected = new Set();
  const total = el("span");
  let page, query="";
  const search=el("input",{type:"search",maxLength:200,onkeydown:event=>{
    if(event.key==="Enter"){event.preventDefault();load(0);}
  }});
  function locationBox(folder){
    const path=el("input",{readOnly:true,value:folder,"aria-label":l(saidGermanCopy["game-iostore.folder"],"Folder"),onfocus:()=>path.select()});
    return el("div",{className:"stack"},path,button(l(saidGermanCopy["game-iostore.copy_folder_path"],"Copy folder path"),async()=>{
      try{await navigator.clipboard.writeText(folder);notice.textContent=l(saidGermanCopy["game-iostore.path_copied_"],"Path copied.");}
      catch{path.focus();path.select();notice.textContent=l(saidGermanCopy["game-iostore.copy_the_selected_path_"],"Copy the selected path.");}
    }));
  }
  const call = (action, data) => request(base+"/iostore", {source:sources.value, action, ...data});
  const extract = button(l(saidGermanCopy["game-iostore.copy_selection_for_editing"],"Copy selection for editing"),()=>act("extract"));
  const controls = el("fieldset", {className:"stack io-controls"},
    el("legend",{},l(saidGermanCopy["game-iostore.raw_data_for_modding"],"Raw data for modding")),
    el("small",{},l(saidGermanCopy["game-iostore.only_use_compatible_cooked_files_no_changes_will_be_"],
      "Only use compatible, cooked files. No changes will be installed in the game.")),
    field(l(saidGermanCopy["game-iostore.game_file"],"Game file"),sources),
    field(l(saidGermanCopy["game-iostore.find_by_name_or_id_optional_"],"Find by name or ID (optional)"),search),
    button(l(saidGermanCopy["game-iostore.show_contents"],"Show contents"),()=>load(0)),
    list, writable ? el("div",{className:"row"},total,extract) : el("small",{},
      l(saidGermanCopy["game-iostore.start_said_with_a_work_folder_work_dir_to_copy_"],"Start SAID with a work folder (--work-dir) to copy.")),
    result);
  const panel = el("div",{className:"stack"},controls,notice);
  function refresh() {
    total.textContent = l(saidGermanCopy["game-iostore.selected"],"Selected")+" · "+selected.size+"/256";
    extract.disabled = !selected.size;
  }
  function reset(){
    selected.clear();page=null;notice.textContent="";list.replaceChildren();result.replaceChildren();refresh();
  }
  sources.onchange=()=>{reset();search.value="";query="";};
  refresh();
  async function busy(fn,error){
    if(controls.disabled)return;
    controls.disabled=true;
    notice.textContent=l(saidGermanCopy["game-iostore.please_wait_"],"Please wait…");
    try {await fn();}
    catch {notice.textContent=error;}
    finally {controls.disabled=false;}
  }
  function load(offset){
    return busy(async()=>{
      const filter=search.value.trim();
      if(filter!==query)offset=0;
      const next=await call("list",{offset,query:filter});
      query=filter;
      const stale=page && (page.toc_sha256!==next.toc_sha256 || page.scan!==next.scan);
      if(stale)reset();
      page=next;
      notice.textContent=stale?l(saidGermanCopy["game-iostore.container_changed_select_again_"],"Container changed. Select again."):"";
      if(!page.total){list.replaceChildren(el("p",{},l(saidGermanCopy["game-iostore.no_matches_"],"No matches.")));return;}
      list.replaceChildren(...page.entries.map(row=>{
        const checkbox=el("input",{type:"checkbox",checked:selected.has(row.id),disabled:!writable || row.bytes>67108864});
        checkbox.onchange=()=>{
          if(checkbox.checked && selected.size>=256){checkbox.checked=false;return;}
          if(checkbox.checked)selected.add(row.id);else selected.delete(row.id);
          result.replaceChildren();notice.textContent="";refresh();
        };
        return el("label",{className:"stack"},el("span",{},checkbox," ",row.path?.replace(/^([.][.]\/){3}/,"")||l(saidGermanCopy["game-iostore.unnamed"],"Unnamed")),
          el("small",{},row.id+" · "+row.bytes+" B"));
      }),el("div",{className:"row"},
        button(l(saidGermanCopy["game-iostore.back"],"Back"),()=>load(Math.max(0,offset-40)),{disabled:offset===0}),
        el("span",{},(offset+1)+"–"+(offset+page.entries.length)+" / "+page.total),
        button(l(saidGermanCopy["game-iostore.next"],"Next"),()=>load(offset+40),{disabled:offset+40>=page.total})));
    },l(saidGermanCopy["game-iostore.cannot_read_the_index_check_the_container_and_parts_"],"Cannot read the index. Check the container and parts."));
  }
  function act(action, revision){
    return busy(async()=>{
      const data=await call(action,{scan:page.scan,pin:page.toc_sha256,ids:[...selected],revision});
      notice.textContent="";
      const preview=button(l(saidGermanCopy["game-iostore.review_changes"],"Review changes"),()=>act("preview"));
      if(action==="extract"){
        result.replaceChildren(el("strong",{},data.reused?l(saidGermanCopy["game-iostore.work_copy_reopened"],"Work copy reopened"):
          l(saidGermanCopy["game-iostore.work_copy_created"],"Work copy created")),locationBox(data.folder),
          el("small",{},l(saidGermanCopy["game-iostore.edit_in_the_chunks_subfolder_keep_the_ids_as_filenam"],
            "Edit in the chunks subfolder. Keep the IDs as filenames.")),preview);
      }else if(action==="preview"){
        const names=new Map(page.entries.map(row=>[row.id,row.path]));
        result.replaceChildren(result.firstElementChild,result.children[1],preview,
          el("strong",{},l(saidGermanCopy["game-iostore.changed_chunks"],"Changed chunks")+" · "+data.changed.length),
          ...data.changed.map(id=>el("code",{},[names.get(id),id].filter(Boolean).join(" · "))));
        if(data.changed.length)result.append(page.packer?
          button(l(saidGermanCopy["game-iostore.save_changes_as_a_separate_package"],"Save changes as a separate package"),()=>act("pack",data.revision)):
          el("small",{},l(saidGermanCopy["game-iostore.missing_packer_said_retoc_"],"Missing packer (SAID_RETOC).")));
      }else{
        result.replaceChildren(el("strong",{},l(saidGermanCopy["game-iostore.package_verified_untested_in_game_"],"Package verified. Untested in game.")),
          locationBox(data.folder));
      }
    },action==="pack"?l(saidGermanCopy["game-iostore.no_package_released_review_edits_again_and_check_the"],
      "No package released. Review edits again and check the packer."):
      l(saidGermanCopy["game-iostore.check_selection_only_uncompressed_data_up_to_256_mib"],
        "Check selection. Only uncompressed data up to 256 MiB total. Reload if files changed."));
  }
  return panel;
}

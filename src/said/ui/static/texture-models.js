import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button,el,field,icon} from "./dom.js";

export function translationSetup(session,l) {
  if(session?.toolset==="text")return el("small",{},l(
    "Für lokale Vorschläge zuerst speichern, SAID schließen und mit Choose-SAID.cmd Sprache oder Studio wählen.",
    "For local suggestions, save your work, close SAID and choose Speech or Studio in Choose-SAID.cmd."));
  if(!session?.model_setup || session.model_setup.read_only || session.paired_device)
    return el("small",{},l("NLLB am SAID-PC einrichten.","Set up NLLB on the SAID computer."));
  return el("a",{href:"/#/models/translation",target:"_blank",rel:"noopener noreferrer"},
    l("NLLB einrichten (neuer Tab)","Set up NLLB (new tab)"));
}

export function translationRepair(node,error,session,l){
  const info=error.body;
  if(!["translation_file","translation_changed","translation_setup"].includes(info?.reason))return false;
  const cause=info.reason==="translation_file"?
    l("Die Prüfung dieser NLLB-Datei ist fehlgeschlagen: ","This NLLB file failed verification: "):
    info.reason==="translation_changed"?
      l("NLLB wurde beim Laden geändert. Bitte erneut versuchen.","NLLB changed while loading. Try again."):
      l("NLLB konnte nicht geladen werden.","NLLB could not load.");
  node.replaceChildren(el("span",{className:"translation-repair"},cause,info.file&&el("code",{},info.file),el("br"),
    info.override?l("SAID_PRINT_NLLB hat Vorrang. Prüfe diesen Ordner oder entferne die Vorgabe und starte SAID neu.",
      "SAID_PRINT_NLLB takes priority. Check that folder or remove the override and restart SAID."):
    [l("Prüfe die Modelldateien. Bei Abweichungen in einen leeren Ordner herunterladen, den neuen Pfad speichern und hier erneut versuchen. ",
      "Check the model files. If they differ, download into an empty folder, save the new path and retry here. "),
      translationSetup(session,l)]));
  return true;
}

export function taskName(key,l) {
  return ({
    svg:l(saidGermanCopy["texture-models.convert_to_vector_art_svg"],"Convert to vector art · SVG"),
    layers:l(saidGermanCopy["texture-models.separate_layers"],"Separate layers"),
    "print-translation":l(saidGermanCopy["texture-models.translate_short_passages_into_german"],"Translate short passages into German"),
    ocr:l(saidGermanCopy["texture-models.read_text_ocr"],"Read text · OCR"),
    mask:l(saidGermanCopy["texture-models.create_masks"],"Create masks"),
    inpaint:l(saidGermanCopy["texture-models.fill_image_regions"],"Fill image regions")
  })[key] || key;
}

export function textureTools({l,t,size,inputs,send,demo,inspect,checkMessage}) {
  const panel=el("div",{className:"model-extras stack",hidden:true});
  const cards=new Map();
  const list=el("div",{className:"texture-list stack"});
  const catalog=el("details",{className:"texture-catalog"},
    el("summary",{},icon("texture"),l(saidGermanCopy["texture-models.texture_ai"],"Texture AI")),
    el("p",{},l(saidGermanCopy["texture-models.for_game_artwork_paths_apply_across_projects_models_"],
      "For game artwork. Paths apply across projects. Models are not run here.")),list);
  const roots=el("div",{className:"row scan-roots"});
  const folders=el("textarea",{rows:2,spellcheck:false,placeholder:l(saidGermanCopy["texture-models.one_absolute_folder_path_per_line"],"One absolute folder path per line")});
  const report=el("div",{role:"status"});
  const results=el("div",{className:"scan-results stack"});
  const hint=l(saidGermanCopy["texture-models.filter_by_model_or_path"],"Filter by model or path");
  const search=el("input",{type:"search",placeholder:hint,"aria-label":hint,hidden:true,oninput:filter});
  const found=el("small",{role:"status"});
  function filter() {
    const term=search.value.trim().toLocaleLowerCase();
    let count=0;
    for(const item of results.children) {
      item.hidden=!item.dataset.terms.includes(term);
      if(!item.hidden) count++;
    }
    found.textContent=term?count+" / "+results.childElementCount:"";
  }
  const start=button([icon("search"),l(saidGermanCopy["texture-models.start_search"],"Start search")],()=>{
    const chosen=[...roots.querySelectorAll("input:checked")].map(node=>node.value);
    const paths=[...new Set([...chosen,...folders.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)])];
    if(!paths.length || paths.some(p=>!(/^[a-z]:[\\/]/i.test(p)||/^\/(?!\/)/.test(p)))) {
      report.textContent=l(saidGermanCopy["texture-models.select_a_drive_or_enter_an_absolute_local_folder_pat"],
        "Select a drive or enter an absolute local folder path.");
      folders.focus();
      return;
    }
    send({scan:paths},report);
  },{className:"primary"});
  const stop=button(l(saidGermanCopy["texture-models.stop_search"],"Stop search"),()=>send({scan:"stop"},report));
  const controls=el("fieldset",{},roots,field(l(saidGermanCopy["texture-models.custom_folders"],"Custom folders"),folders),start);
  const scan=el("details",{className:"scan-catalog"},
    el("summary",{},icon("search"),l(saidGermanCopy["texture-models.find_local_models"],"Find local models")),
    el("p",{},l(saidGermanCopy["texture-models.search_only_selected_locations_a_single_model_folder"],
      "Search only selected locations. A single model folder is faster. Results are unverified.")),
    controls,stop,report,search,found,results);
  const box=el("fieldset",{},scan,catalog);
  panel.append(box);
  const use=l(saidGermanCopy["texture-models.copy_path_to_form"],"Copy path to form");
  const saveHint=l(saidGermanCopy["texture-models.path_copied_review_and_save_separately_"],"Path copied. Review and save separately.");
  const pathInput=()=>el("input",{type:"text",autocomplete:"off",spellcheck:false});
  function copyPath(id,path) {
    const target=cards.get(id) || inputs[id];
    if(!target || !path || box.disabled) return;
    if(cards.has(id)) catalog.open=target.card.open=true;
    target.existing.value=path;
    target.existing.dispatchEvent(new Event("input"));
    target.outcome.textContent=saveHint;
    target.existing.focus();
    target.existing.scrollIntoView({block:"center"});
  }
  function review(pin,parent,outcome) {
    const dialog=el("dialog",{className:"download-review","aria-label":pin.name,onclose:()=>dialog.remove()},
      el("div",{className:"stack"},el("h2",{},pin.name),
        el("strong",{},size(total(pin))+" · "+pin.repository),el("code",{},pin.revision),
        el("small",{},l(saidGermanCopy["texture-models.destination"],"Destination")),el("code",{},parent),
        el("p",{},l(saidGermanCopy["texture-models.said_downloads_these_files_from_the_provider_and_che"],
          "SAID downloads these files from the provider and checks their hashes. Your active path stays unchanged.")),
        files(pin),el("div",{className:"row"},button(l(saidGermanCopy["texture-models.cancel"],"Cancel"),()=>dialog.close()),
          button(l(saidGermanCopy["texture-models.download_now"],"Download now"),()=>{
            dialog.close();
            send({install:"texture",variant:pin.id,parent},outcome);
          },{className:"primary"}))));
    document.body.append(dialog);
    dialog.showModal();
  }
  const total=pin=>pin.files.reduce((sum,f)=>sum+f.size,0);
  const files=pin=>el("details",{className:"model-pin"},el("summary",{},l(saidGermanCopy["texture-models.files_and_checksums"],"Files and checksums")),
    el("code",{},pin.repository+" · "+pin.revision),
    pin.files.map(f=>el("code",{},f.filename+" · "+size(f.size)+" · SHA-256 "+f.sha256+" · "+f.url)));
  function add(pin,data) {
    const existing=pathInput(),dir=pathInput();
    const saved=data.texture_paths?.[pin.id];
    existing.value=saved?.existing??"";
    dir.value=saved?.install_dir??"";
    const outcome=el("small",{role:"status"});
    const verified=el("div",{role:"status"});
    const progress=el("progress",{hidden:true,"aria-label":pin.name});
    const choose=button(use,()=>copyPath(pin.id,choose.path),{hidden:true});
    const state=el("small",{});
    for(const node of [existing,dir]) node.addEventListener("input",()=>{
      outcome.textContent=l(saidGermanCopy["texture-models.unsaved_changes_"],"Unsaved changes.");
    });
    const save=button([el("span",{},l(saidGermanCopy["texture-models.save_paths"],"Save paths"))," · "+pin.name],()=>send({texture:pin.id,
      existing:existing.value.trim()||null,install_dir:dir.value.trim()||null},outcome));
    const download=pin.files.length>0;
    const card=el("details",{className:"texture-card"},
      el("summary",{},icon(({ocr:"text",layers:"layers"})[pin.task]||"texture"),
        el("span",{},taskName(pin.task,l),el("small",{},pin.name)),state),
      el("div",{className:"stack"},pin.task==="print-translation"?el("p",{},l(
        "Für deutsche Übersetzungsvorschläge auf der CPU. Nur nichtkommerziell (CC BY-NC 4.0). Vorhandenen Ordner speichern oder herunterladen und danach den geprüften Pfad übernehmen und speichern. Im Editor erneut prüfen.",
        "German translation suggestions on CPU. Noncommercial only (CC BY-NC 4.0). Save an existing folder or download, copy the verified path and save it. Check again in the editor.")):pin.note && el("p",{},pin.note),
        pin.markers?.length && el("details",{},el("summary",{},l(saidGermanCopy["texture-models.expected_files"],"Expected files")),
          pin.markers.map(name=>el("code",{},name))) || null,
        field(t("modelSetup.existing"),existing),
        field(t("modelSetup.destination"),dir),
        download ? [files(pin),el("div",{className:"row"},
          data.suggested_folder && button(l(saidGermanCopy["texture-models.use_said_folder"],"Use SAID folder"),()=>{
            dir.value=data.suggested_folder;dir.dispatchEvent(new Event("input"));dir.focus();
          }),data.model_check && button(l(saidGermanCopy["texture-models.check_model_files"],"Check model files"),()=>
            inspect("texture",pin,dir.value.trim()||data.suggested_folder,outcome,existing.value.trim()||null,files(pin)),
            {className:"check-model"}),button(l(saidGermanCopy["texture-models.download"],"Download")+" · "+size(total(pin)),()=>{
            if(!dir.value.trim()){dir.focus();outcome.textContent=t("modelSetup.destinationRequired");return;}
            if(data.model_check) return inspect("texture",pin,dir.value.trim(),outcome,null,files(pin));
            review(pin,dir.value.trim(),outcome);
          },{className:"get-texture"}))] :
          el("small",{},l(saidGermanCopy["texture-models.existing_models_only_no_verified_download_available_"],
            "Existing models only. No verified download available.")),
        progress,verified,choose,save,outcome));
    list.append(card);
    cards.set(pin.id,{pin,existing,dir,card,state,outcome,verified,progress,choose});
  }
  let last="";
  const sizeStatus={
    size_mismatch:l(saidGermanCopy["texture-models.file_sizes_differ_this_may_be_another_version_or_an_"],
      "File sizes differ. This may be another version or an incomplete download."),
    sizes_match:l(saidGermanCopy["texture-models.file_sizes_match_checksums_not_checked_"],"File sizes match. Checksums not checked."),
  };
  function showScan(job,init) {
    scan.hidden=!job;
    if(!job) return;
    if(init) {
      roots.replaceChildren(...job.roots.map(path=>el("label",{},el("input",{type:"checkbox",value:path}),path)));
      if(job.state!=="idle") scan.open=true;
      last="";
    }
    const active=job.state==="scanning";
    controls.disabled=active;
    stop.hidden=!active;
    const caption=({scanning:l(saidGermanCopy["texture-models.searching_downloads_available_after_search_"],"Searching. Downloads available after search."),complete:l(saidGermanCopy["texture-models.finished"],"Finished"),
      stopped:l(saidGermanCopy["texture-models.stopped"],"Stopped"),failed:l(saidGermanCopy["texture-models.search_failed_check_folders_"],"Search failed. Check folders.")})[job.state];
    report.replaceChildren(...(active?[el("progress",{"aria-label":caption})]:[]),
      caption?[caption,job.visited+" "+l(saidGermanCopy["texture-models.checked"],"checked"),job.skipped+" "+l(saidGermanCopy["texture-models.skipped"],"skipped"),
      job.results.length+" "+l(saidGermanCopy["texture-models.matches"],"matches"),job.truncated && l(saidGermanCopy["texture-models.truncated_narrow_the_search_"],"Truncated. Narrow the search.")].filter(Boolean).join(" · "):"");
    const key=JSON.stringify(job.results);
    if(last===key) return;
    last=key;
    const focus=results.contains(document.activeElement)?document.activeElement.closest("article")?.dataset.terms:null;
    results.replaceChildren(...job.results.map(({model,path,variant,file_status})=>{
      const speech=model==="drama3" || model==="asr";
      const title=model==="parakeet" && inputs.parakeet ? "Parakeet v3" : speech?t("modelSetup."+model):cards.get(model)?.pin.name;
      const supported=title && (model!=="drama3" || variant==="q4");
      const item=el("article",{},el("strong",{},[title||model,variant].filter(Boolean).join(" · ")),el("code",{},path),
        sizeStatus[file_status] && el("small",{},l(saidGermanCopy["texture-models.search_result_"],"Search result · "),sizeStatus[file_status]),
        supported?button(use,()=>copyPath(model,path)):el("small",{},l(saidGermanCopy["texture-models.no_verified_default_runtime_"],"No verified default runtime.")));
      item.dataset.terms=[title,variant,path].join(" ").toLocaleLowerCase();
      return item;
    }));
    search.hidden=!job.results.length;
    if(search.hidden) search.value="";
    filter();
    if(focus) [...results.children].find(node=>node.dataset.terms===focus)?.querySelector("button")?.focus({preventScroll:true});
  }
  function show(data,init) {
    const presets=data.texture_presets??[];
    panel.hidden=!presets.length && !data.model_scan;
    catalog.hidden=!presets.length;
    if(init) {
      list.replaceChildren();
      cards.clear();
      for(const pin of presets){
        add(pin,data);
        if(pin.task==="print-translation")cards.get(pin.id).card.dataset.quickModel="translation";
      }
      if(location.hash==="#/models/translation"){
        const pin=presets.find(p=>p.task==="print-translation");
        const row=pin && cards.get(pin.id);
        if(row){
          catalog.open=row.card.open=true;
          requestAnimationFrame(()=>{
            if(!row.card.isConnected || location.hash!=="#/models/translation")return;
            row.card.querySelector("summary").focus({preventScroll:true});
            row.card.scrollIntoView({block:"start"});
          });
        }
      }
    }
    showScan(data.model_scan,init);
    for(const [id,row] of cards) {
      const job=data.texture_install;
      const saved=data.texture_paths?.[id]?.existing;
      const detail=({
        ...sizeStatus,
        markers_present:l(saidGermanCopy["texture-models.expected_files_found"],"Expected files found"),
        incomplete:l(saidGermanCopy["texture-models.expected_files_missing_empty_or_inaccessible"],"Expected files missing, empty or inaccessible"),
        unavailable:l(saidGermanCopy["texture-models.path_unavailable"],"Path unavailable"),
        custom:l(saidGermanCopy["texture-models.custom_path_unchecked"],"Custom path unchecked"),
      })[data.texture_status?.[id]];
      row.state.textContent=saved?[l(saidGermanCopy["texture-models.path_saved"],"Path saved"),detail].filter(Boolean).join(" · "):l(saidGermanCopy["texture-models.not_set"],"Not set");
      const install=row.card.querySelector(".get-texture");
      if(install) install.disabled=data.model_scan?.state==="scanning";
      const selected=job?.variant===id;
      const active=selected && job.state==="installing";
      row.progress.hidden=!active;
      row.choose.hidden=!selected || !["installed","checked"].includes(job.state) || !job.path;
      if(!selected) {row.verified.textContent="";continue;}
      if(init && job.state!=="idle") catalog.open=row.card.open=true;
      if(init && job.parent) row.dir.value=job.parent;
      if(job.checking) {
        row.progress.removeAttribute("value");
        row.choose.path=job.path;
        row.verified.textContent=checkMessage(job);
        continue;
      }
      if(active) {
        row.progress.max=job.total;
        row.progress.value=job.done;
        row.verified.textContent=job.done===job.total?l(saidGermanCopy["texture-models.verifying_files_"],"Verifying files …"):
          Math.floor(100*job.done/job.total)+" % · "+size(job.done)+" / "+size(job.total);
      } else if(job.state==="paused") {
        row.progress.hidden=false;
        row.progress.max=job.total;
        row.progress.value=job.done;
        row.verified.textContent=l(saidGermanCopy["texture-models.paused_download_again_into_the_same_folder_to_resume"],
          "Paused. Download again into the same folder to resume.");
      } else if(job.state==="installed") {
        row.choose.path=job.path;
        row.verified.textContent=l(saidGermanCopy["texture-models.verified_and_stored_at_download_"],"Verified and stored (at download)")+" · "+job.path;
      } else if(job.state!=="idle") {
        row.verified.textContent=({space:l(saidGermanCopy["texture-models.check_free_space_"],"Check free space."),
          resume:l(saidGermanCopy["texture-models.the_provider_cannot_resume_choose_another_folder_"],
            "The provider cannot resume. Choose another folder."),
          occupied:l(saidGermanCopy["texture-models.destination_occupied_choose_another_folder_"],"Destination occupied. Choose another folder."),
          checksum:l(saidGermanCopy["texture-models.checksum_mismatch_do_not_use_this_model_"],"Checksum mismatch. Do not use this model.")})[job.state]
          || l(saidGermanCopy["texture-models.download_failed_check_source_and_destination_"],"Download failed. Check source and destination.");
      }
    }
  }
  return {panel,show,lock:disabled=>{box.disabled=disabled||!!demo;},
    paths:()=>Array.from(cards,([id,row])=>[id,row.existing,row.dir,row.pin.name])};
}

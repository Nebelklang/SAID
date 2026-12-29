import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {flagDraft, button, copyFor, el, field, icon, languageName, localize, voiceToggle, voicePreference} from "./dom.js";

import {externalImport} from "./project-external.js";
const folderSources = new WeakMap();
const drafts = new Map();
const modEditors=new WeakMap();
const pendingStarts = new WeakMap();
const modelStateLabel = state => ({available: "alphaAvailable", unavailable: "alphaUnavailable"})[state] || "alphaUnmeasured";

export function mediaMarkers(chapters, href) {
  const de = () => document.documentElement.lang === "de";
  if (!chapters) return null;
  if (!chapters.length) return el("small",{},()=>de()? saidGermanCopy["project-start.no_readable_chapter_markers_"] : "No readable chapter markers.");
  const name = ()=>de()? saidGermanCopy["project-start.chapters"] : "Chapters";
  const clock = n => {
    const ms = Math.abs(n);
    const two = v => String(Math.floor(v)).padStart(2,"0");
    return (n<0?"-":"")+two(ms/3600000)+":"+two(ms/60000%60)+":"+two(ms/1000%60)+"."+String(ms%1000).padStart(3,"0");
  };
  const filter = el("input",{type:"search",placeholder:name,"aria-label":name});
  const list = el("ol",{className:"stack"});
  const count = el("small",{role:"status"});
  let offset=0;
  const more = button(()=>de()?saidGermanCopy["project-start.more_chapters"]:"More chapters",()=>{offset+=40;draw();});
  function draw() {
    const rows = chapters.map((marker,i)=>({marker,i})).filter(({marker,i})=>
      [marker.title,i+1,clock(marker.start_ms)].join(" ").toLowerCase().includes(filter.value.trim().toLowerCase()));
    list.replaceChildren(...rows.slice(0,offset+40).map(({marker,i})=>el("li",{},
      el(href?"a":"div",href?{href:href(i)}:{},el("strong",{},String(i+1).padStart(2,"0")," · ",marker.title || name),
        el("small",{},clock(marker.start_ms)," – ",clock(marker.end_ms))))));
    count.textContent = Math.min(rows.length,offset+40)+" / "+rows.length;
    more.hidden=offset+40>=rows.length;
  }
  filter.oninput=()=>{offset=0;draw();};
  draw();
  return el("details",{className:"media-markers",open:!!href},el("summary",{},icon("chapters"),name," · "+chapters.length),
    filter,count,list,more);
}

function boundProject(t, session, {confirm, open}) {
  const binding = session.project_create;
  const plan = questionnaire(session);
  plan.node.addEventListener("preset", event=>plan.choose(event.detail));
  const copy = copyFor(t);
  const detail = (label, value) => el("div", {className: "field"}, el("small", {}, copy(label)), el("span", {}, value));
  const status = el("small", {role: "status"});
  const modelStatus = el("small", {role: "status"});
  const paintModel = () => { modelStatus.textContent = "Drama 3 Q4 · " + t(modelStateLabel(session.model_presets?.standard)); };
  const trigger = button(copy("alphaCreate"), async () => {
    trigger.disabled = true;
    status.textContent = "";
    try {
      if (!plan.check()) return;
      await confirm(undefined,plan.read());
    } catch (error) {
      status.textContent = t(error.status === 409 ? error.message : "alphaCreateFailed");
    } finally {
      trigger.disabled = false;
    }
  });
  const panel = el("section", {className: "panel stack alpha-start", "aria-label": copy("alphaCreateSetup")},
    el("h2", {}, copy("alphaCreateSetup")),
    el("div", {className: "alpha-start-fields"},
      detail("alphaSource", binding.source_name), detail("alphaCreateTarget", binding.target_name),
      detail("alphaCreateFormat", binding.format), detail("alphaSourceLanguage", binding.source_locale),
      detail("alphaTarget", binding.target_locale), detail("alphaCreateSourceSha", binding.source_sha256)), modelStatus,
    !binding.workspace && plan.node,
    binding.workspace
      ? el("a", {className: "alpha-start-action", href: open(binding.workspace)}, copy("progress"))
      : el("div", {className: "row"}, trigger, status));
  panel.addEventListener("model.status", paintModel);
  paintModel();
  return panel;
}

import {gameDialogues} from "./game-dialogues.js";
import {modWorkspace} from "./mod-workspace.js";
import {gameVoiceBatch,speechIds,speechName,speechStatus,speechRoute} from "./model-setup.js";
import {questionnaire,matchingProfile,mediaChoices} from "./project-plan.js";
export function projectStart(t, session, previewLink, workspace, createActions) {
  if (!workspace && session.browser_projects) {
    // Keep the selected File only in this page, including trips to model setup or game inspection.
    if (!drafts.has(session)) drafts.set(session, browserStart(t, session, createActions));
    const form = drafts.get(session);
    form.relabel();
    localize(form);
    form.dispatchEvent(new Event("model.status"));
    return form;
  }
  if (!workspace && session.project_create) return boundProject(t, session, createActions);
  const copy = copyFor(t);
  const identity = workspace?.id ?? "";
  if (!drafts.has(identity)) {
    drafts.set(identity, {source: "", target: "", sourceLocale: "", preset: "standard", preview: "", expanded: false});
  }
  const draft = drafts.get(identity);
  const reviews = session.workspaces.filter(row => row.kind === "review");
  const fast = el("option", {value: "fast"}, () => t("alphaFast") + " · Reverb TTS");
  const preset = el("select", {"aria-label": copy("alphaPreset"), onchange: () => { draft.preset = preset.value; paint(); }},
    el("option", {value: "standard"}, () => t("alphaStandard") + " · Drama 3 Q4"), fast);
  preset.value = draft.preset;
  const availability = el("small", {role: "status"});
  const preview = el("select", {"aria-label": copy("alphaPreview"), onchange: () => { draft.preview = preview.value; paint(); }},
    el("option", {value: ""}, copy("alphaChoosePreview")),
    reviews.map(row => el("option", {value: row.id}, row.label)));
  preview.disabled = !reviews.length;
  preview.value = draft.preview;
  const open = el("a", {className: "alpha-start-action"});
  const absent = el("small", {className: "muted"}, copy("alphaNoPreview"));

  function paint() {
    const models = session.model_presets || {};
    fast.disabled = models.fast !== "available";
    if (fast.disabled && draft.preset === "fast") {
      draft.preset = "standard";
      preset.value = draft.preset;
    }
    const selected = reviews.find(row => row.id === preview.value);
    open.hidden = !selected;
    if (selected) {
      open.href = previewLink(selected.id);
      open.textContent = t("alphaOpenPreview") + " · " + selected.label;
    } else open.removeAttribute("href");
    absent.hidden = reviews.length > 0;
    availability.textContent = t("alphaModelStatus") + " · " + t(modelStateLabel(models[draft.preset]));
  }

  function input(key, maxLength) {
    return el("input", {type: "text", maxLength, spellcheck: false, value: draft[key],
      oninput: event => { draft[key] = event.target.value; }});
  }

  const source = workspace
    ? el("div", {className: "field"}, el("small", {}, copy("alphaSource")), el("span", {}, workspace.source_name))
    : field(copy("alphaSource"), input("source", 1024));
  const target = workspace
    ? el("div", {className: "field"}, el("small", {}, copy("alphaTarget")), el("span", {}, workspace.target_locale))
    : field(copy("alphaTarget"), input("target", 40));
  if (!workspace) target.querySelector("input").setAttribute("list", "alpha-target-options");
  const targets = [...new Set(session.workspaces.map(row => row.target_locale).filter(Boolean))];
  const targetOptions = !workspace && el("datalist", {id: "alpha-target-options"},
    targets.map(locale => el("option", {value: locale})));
  const advanced = el("details", {open: draft.expanded, ontoggle: event => { draft.expanded = event.target.open; }},
    el("summary", {}, copy("alphaAdvanced")), el("div", {className: "stack"},
      workspace
        ? el("small", {}, copy("alphaSourceLanguage"), " · ", workspace.source_locale)
        : field(copy("alphaSourceLanguage"), input("sourceLocale", 40)),
      el("code", {}, "said text init … --serve")));
  const panel = el("section", {className: "panel stack alpha-start", "aria-label": copy("alphaSetup")},
    el("small", {className: "muted"}, copy(workspace?.start ? "productionSetup" : "alphaSetup")),
    el("div", {className: "alpha-start-fields"}, source, target, field(copy("alphaPreset"), preset)), targetOptions,
    availability, el("div", {className: "alpha-start-preview"},
      field(copy("alphaPreview"), preview), open), absent, advanced);
  panel.addEventListener("model.status", paint);
  paint();
  return panel;
}

function discImport(request, session, {lock, goals, getPlan, identify, jump, captions}) {
  const l = (de, en) => () => document.documentElement.lang === "de" ? de : en;
  const count = n => n.toLocaleString(document.documentElement.lang);
  const size = n => n < 1024 ? count(n)+" B" : new Intl.NumberFormat(document.documentElement.lang,
    {maximumFractionDigits:2}).format(n / (n >= 2**30 ? 2**30 : n >= 2**20 ? 2**20 : 1024)) +
    (n >= 2**30 ? " GiB" : n >= 2**20 ? " MiB" : " KiB");
  const files = n => () => count(n)+" "+(n===1 ? l(saidGermanCopy["project-start.file"],"file") : l(saidGermanCopy["project-start.files"],"files"))();
  const status = el("div", {role:"status", tabIndex:-1});
  const body = el("div", {className:"stack"});
  const pick = (kind,symbol,title) => button([icon(symbol),title],()=>inspect(kind));
  const panel = el("section", {className:"disc-import stack", hidden:true},
    session.disc_picker && el("div",{className:"row disc-source"},
      pick("game","projects",l(saidGermanCopy["project-start.choose_game"],"Choose game"))),
    el("details",{},el("summary",{},l("Hilfe zur Spielauswahl","Game selection help")),
    session.disc_picker && el("small",{},l(
        "Bei Steam unter steamapps → common den Ordner eines einzelnen Spiels wählen. Oder die passende appmanifest_123.acf (Beispiel) in steamapps wählen.",
        "For Steam, choose one game inside steamapps → common. Or select the matching appmanifest_123.acf (example) in steamapps.")),
      session.disc_picker && el("small",{},l(saidGermanCopy["project-start.game_folder_or_disc_image_iso_cso_cue_"],"Game folder or disc image (ISO, CSO, CUE)")),
    el("small", {}, l(saidGermanCopy["project-start.choose_on_the_said_computer_no_upload_execution_or_c"],
      "Choose on the SAID computer. No upload, execution or copy protection bypass."))), body, status);
  let started = false, pending = false, refresh, binding, linkChoice, restoreIdentity;
  const valid = n => Number.isSafeInteger(n) && n >= 0;
  const denied = l(saidGermanCopy["project-start.access_denied_check_session_and_permissions_"],"Access denied. Check session and permissions.");
  const retry = () => button(l(saidGermanCopy["project-start.check_again"],"Check again"),()=>inspect());
  function wait(message) {
    pending = true;
    lock(true);
    status.replaceChildren(el("span",{},message), el("progress", {"aria-label":message}));
  }
  function matchingImport(){
    if(!binding || !session.external_import)return null;
    const {goals:chosen,tasks}=getPlan().read();
    if(tasks?.length || chosen.length!==1)return null;
    const kind=chosen[0]==="text"?"game_text":chosen[0]==="subtitles"?"game_captions":null;
    const node=kind && status.querySelector(kind==="game_text"?".folder-text":".folder-captions");
    return node?{kind,node}:null;
  }
  function finish() {
    pending = false;
    lock(false);
  }
  async function inspect(kind) {
    if (pending) return;
    started = true;
    const old = [...status.childNodes];
    wait(kind ? l(saidGermanCopy["project-start.choose_in_the_window_on_the_said_computer_"],"Choose in the window on the SAID computer…") :
      l(saidGermanCopy["project-start.checking_contents_"],"Checking contents…"));
    try {
      const disc = await request("/api/disc",kind ? {pick:kind} : undefined);
      if (disc.cancelled) {
        status.replaceChildren(...old);
        return;
      }
      if (!valid(disc.free_bytes) || !valid(disc.files) || !Array.isArray(disc.groups) ||
          typeof disc.revision!=="string" || !disc.revision ||
          disc.groups.some(g => !g.id || typeof g.id !== "string" || !valid(g.files) || !valid(g.bytes)) ||
          new Set(disc.groups.map(g=>g.id)).size !== disc.groups.length) throw Error();
      binding = refresh = linkChoice = restoreIdentity = null;
      body.replaceChildren();
      render(disc);
    } catch (e) {
      status.replaceChildren(el("span",{className:"disc-error"},e.status===403 ? denied : e.body?.error==="steam_manifest" ?
        l("Steam-Datei oder Installation nicht gefunden oder ungültig. Wähle den Spielordner direkt unter steamapps → common.",
          "Steam manifest or installation missing or invalid. Choose the game folder directly inside steamapps → common.") : e.body?.error==="steam_library" ?
        l("Du hast die ganze Steam-Bibliothek gewählt. Öffne steamapps → common und wähle darin dein Spiel.",
          "You chose the whole Steam library. Open steamapps → common and select one game inside.") : l(saidGermanCopy["project-start.cannot_read_source_check_format_and_access_or_choose"],
        "Cannot read source. Check format and access or choose an extracted folder.")), ...(kind ? old.filter(n=>n.className!=="disc-error") : [retry()]));
    } finally {
      finish();
      if (kind) (status.firstElementChild?.className==="disc-error" ? status : body.firstElementChild || panel.querySelector("button")).focus();
    }
  }
  function render(disc) {
    const folder = disc.source_kind === "folder";
    const trusted = ["metadata","profile"].includes(disc.title_basis);
    const sourceInfo=el("small",{},[disc.name,disc.format].filter(Boolean).join(" · ")," · ",files(disc.files));
    const heading = el("div",{className:"disc-title",tabIndex:-1},
      el("strong",{},trusted && disc.title || l(saidGermanCopy["project-start.check_title"],"Check title")),
      el("span",{},folder && l("Plattform: ","Platform: "),disc.platform || l(saidGermanCopy["project-start.unknown_platform"],"Unknown platform"),disc.edition && disc.edition!==disc.platform && " · "+disc.edition),
      !trusted && sourceInfo,
      !trusted && el("small",{},disc.title_basis==="filename" && disc.title ? [l(saidGermanCopy["project-start.filename_hint_"],"Filename hint · "),disc.title] :
        l(saidGermanCopy["project-start.enter_title_and_edition_below_"],"Enter title and edition below.")));
    body.append(heading);
    if(folder){
      const audio=disc.groups.find(g=>g.id==="audio");
      if(!audio && disc.groups.some(g=>g.id==="archives")) heading.append(el("small",{},l(
        "Archive gefunden. Keine einzelnen Audiodateien erkannt. Prüfe unter „Dateiauswahl anpassen“, welche Archive verfügbar sind. Der Inhalt wurde noch nicht entpackt.",
        "Archives found, but no loose audio files. Check Adjust files for available archives. Nothing has been unpacked.")));
      if((audio||disc.telltale_archives) && session.disc_picker && !session.model_setup?.read_only)body.append(gameDialogues(request,disc.revision,(a,b)=>document.documentElement.lang==="de"?a:b,!!session.model_setup));
      if(audio||disc.telltale_archives)heading.append(el("small",{},l(
        "Zum Prüfen öffnen. Ob du die Dateien ersetzen kannst, hängt vom jeweiligen Format ab. Im Spiel noch nicht geprüft.",
        "Open for inspection. Replacement depends on the individual format. Not yet verified in game.")));
      if(audio) heading.append(el("small",{},l(
        "Ordner erkannt. Audiodateien gefunden: "+count(audio.files)+". Darunter können auch Musik und Geräusche sein.",
        "Folder recognized. Audio files found: "+count(audio.files)+". These may include music and sound effects.")));
    }
    if(disc.format==="PSX CUE" && disc.profile_id && trusted){
      const reference=el("input",{type:"checkbox",onchange:()=>{
        binding=reference.checked?{revision:disc.revision,groups:[]}:null;
        refresh?.();
      }});
      linkChoice=reference;
      heading.append(el("small",{},l(saidGermanCopy["project-start.both_original_tracks_verified"],"Both original tracks verified")),
        el("label",{className:"inline"},reference,l(saidGermanCopy["project-start.link_profile_only_no_copy"],"Link profile only, no copy")));
    }
    restoreIdentity = () => identify(trusted ? disc.title : "",disc.edition);
    restoreIdentity();
    const choices = disc.groups.map(g=>({...g,box:el("input",{type:"checkbox",disabled:!g.files,onchange:update}),
      badge:el("small",{className:"disc-match"})}));
    if (!choices.some(g=>g.files)) {
      status.replaceChildren(l(saidGermanCopy["project-start.no_usable_groups_found_"],"No usable groups found.")(),retry());
      return;
    }
    const selected = () => choices.filter(g=>g.box.checked);
    const summary = el("strong", {"aria-live":"polite"});
    const extract = button([icon("projects"),folder ? l(saidGermanCopy["project-start.use_selection_in_place"],"Use selection in place") :
      l(saidGermanCopy["project-start.extract_selection_locally"],"Extract selection locally")], async () => {
      if (pending || extract.disabled) return;
      const selection = {groups:selected().map(g=>g.id),revision:disc.revision};
      if (!selection.groups.length) return;
      wait(folder ? l(saidGermanCopy["project-start.checking_folder_"],"Checking folder…") :
        l(saidGermanCopy["project-start.extracting_keep_this_page_open_"],"Extracting. Keep this page open."));
      try {
        const result = await request("/api/disc", selection);
        if (!valid(result.files) || !valid(result.bytes) || !result.folder || !!result.reused!==folder) throw Error();
        refresh = null;
        if (linkChoice) linkChoice.closest("label")?.remove();
        body.replaceChildren(heading,el("small",{},selected().map(g=>g.label).join(" · ")));
        const use = el("input",{type:"checkbox",checked:true,onchange:()=>{binding=use.checked?selection:null;}});
        linkChoice = use;
        binding = selection;
        status.replaceChildren(el("strong",{},folder ? l(saidGermanCopy["project-start.folder_used_in_place"],"Folder used in place") :
          l(saidGermanCopy["project-start.extracted_locally"],"Extracted locally"), " · ",files(result.files)," · ",size(result.bytes)),el("code",{},result.folder),
          el("label",{className:"inline"},use,l(saidGermanCopy["project-start.link_to_new_project"],"Link to new project")),
          el("small",{},l(saidGermanCopy["project-start.check_the_title_edition_and_dialogue_source_below_to"],
            "Check the title, edition and dialogue source below to create a project.")));
        if(folder && result.game_text && session.external_import){
          status.append(button(l("Spieltexte aus diesem Ordner öffnen","Open game text from this folder"),
            ()=>captions(selection,"game_text"),{className:"folder-text"}),
            el("small",{},l("Prüfe die Vorschau. Die Übernahme ersetzt die Ordnerverknüpfung und lässt die Originaldateien unverändert.",
              "Check the preview. Accepting replaces the folder link and leaves original files unchanged.")));
        }
        if(folder && result.captions && session.external_import){
          status.append(el("small",{},l("Beim Übernehmen ersetzt die Untertiteldatei die Ordnerverknüpfung. Das Spiel bleibt unverändert.","Accepting subtitles replaces the folder link. Game files stay unchanged.")));
          status.append(button(l("Untertitel aus diesem Ordner öffnen","Open subtitles from this folder"),
            ()=>captions(selection),{className:"folder-captions"}));
        }
      } catch (e) {
        refresh = null;
        status.replaceChildren(el("span",{},e.status===403 ? denied : e.status===409 ?
          l(saidGermanCopy["project-start.source_changed_or_busy_check_again_"],"Source changed or busy. Check again.") :
          folder ? l(saidGermanCopy["project-start.folder_not_confirmed_check_access_"],"Folder not confirmed. Check access.") :
          l(saidGermanCopy["project-start.extraction_not_confirmed_check_destination_and_free_"],"Extraction not confirmed. Check destination and free space.")),retry());
        extract.disabled = true;
        suggest.disabled = true;
        for (const {box} of choices) box.disabled = true;
      } finally {
        finish();
        status.focus();
      }
      const match=matchingImport();
      if(match && !manual && panel.isConnected)await captions(binding,match.kind,true);
    }, {className:"secondary", disabled:true});
    function update() {
      const rows = selected();
      const bytes = rows.reduce((n,g)=>n+g.bytes,0);
      const tooLarge = !folder && bytes > disc.free_bytes;
      extract.disabled = !rows.length || tooLarge;
      const names={audio:l(saidGermanCopy["project-start.audio"],"Audio"),video:l("Videos","Videos"),text:l(saidGermanCopy["project-start.text"],"Text"),
        textures:l(saidGermanCopy["project-start.images"],"Images"),archives:l(saidGermanCopy["project-start.data_packages"],"Data packages")};
      summary.replaceChildren(rows.length ? el("span",{},
        manual && l(saidGermanCopy["project-start.manual_"],"Manual · "),rows.map(g=>Object.hasOwn(names,g.id)?names[g.id]():g.label).join(" + "),
        " · ", files(rows.reduce((n,g)=>n+g.files,0)), !folder && " · "+size(bytes)) :
        l(saidGermanCopy["project-start.no_clear_match_review_files_or_change_the_project_go"],
          "No clear match. Review files or change the project goal.")());
      extract.hidden=!rows.length;
      if (!folder) extract.replaceChildren(icon("projects"),rows.length===1 && rows[0].id==="audio"
        ? l(saidGermanCopy["project-start.extract_audio_files"],"Extract audio files")() : l(saidGermanCopy["project-start.extract_selection_locally"],"Extract selection locally")());
      if (linkChoice?.checked) {
        extract.hidden=summary.hidden=adjust.hidden=true;
        status.replaceChildren();
        return;
      }
      summary.hidden=adjust.hidden=false;
      status.replaceChildren(tooLarge ? l(saidGermanCopy["project-start.insufficient_space_select_fewer_groups_"],"Insufficient space. Select fewer groups.")() : "");
      summary.classList.toggle("warning",tooLarge);
      if(tooLarge) summary.append(el("strong",{},l(saidGermanCopy["project-start._short_by_"]," · Short by ")()+size(bytes-disc.free_bytes)));
    }
    const hint = el("small",{role:"status",className:"disc-purpose"});
    const adjust = el("details",{className:"disc-advanced"},
      el("summary",{},l(saidGermanCopy["project-start.adjust_files"],"Adjust files")),
      trusted && sourceInfo,disc.serial && el("code",{},disc.serial),
      disc.format==="PSX CUE" && el("small",{},l(saidGermanCopy["project-start.xa_files_retain_complete_sectors_"],"XA files retain complete sectors.")),
      el("div",{className:"disc-choices"},choices.map(g=>el("label",{},g.box,
        el("div",{},el("strong",{},g.label),el("small",{},files(g.files)," · ",size(g.bytes)),g.badge,
          g.id==="archives" && el("small",{},l(saidGermanCopy["project-start.contents_unknown_select_only_if_needed_"],
            "Contents unknown. Select only if needed.")))))),
      el("small",{},folder ? l(saidGermanCopy["project-start.files_stay_in_the_selected_folder_"],"Files stay in the selected folder.") :
        [l(saidGermanCopy["project-start.free_at_destination"],"Free at destination")," · ",size(disc.free_bytes)]));
    let manual=false;
    const suggest = button(l(saidGermanCopy["project-start.restore_automatic_selection"],"Restore automatic selection"),()=>{
      manual=false;
      refresh();
    },{hidden:true});
    adjust.append(suggest);
    for(const g of choices) g.box.onchange=()=>{ manual=true;refresh(); };
    refresh = () => {
      const plan=getPlan();
      const {goals,tasks} = plan.read();
      const active = new Set(goals);
      if (tasks?.some(task=>task.methods.some(m=>!["original","bypass","edit"].includes(m)))) active.add("dub");
      if (tasks?.some(task=>task.methods.includes("edit"))) active.add("translate");
      for (const g of choices) {
        const matches = g.id==="archives" ? [] : (g.goals || []).filter(key=>active.has(key));
        g.badge.hidden = !g.files || !matches.length;
        g.badge.textContent = matches.map(plan.goalLabel).join(" · ");
        if (!manual) g.box.checked=!g.badge.hidden;
      }
      suggest.hidden=!manual;
      hint.textContent = [...active].map(plan.goalLabel).join(" · ") || l(saidGermanCopy["project-start.choose_a_goal"],"Choose a goal")();
      update();
    };
    body.append(el("div",{className:"row"},hint,button(l(saidGermanCopy["project-start.change_goal"],"Change goal"),jump)),
      summary,extract,adjust);
    refresh();
  }
  goals.addEventListener("goalchange",()=>refresh?.());
  return {panel,matchingImport, read:()=>binding, detach(selection){
    if(binding===selection && linkChoice){
      linkChoice.checked=false;
      binding=null;
    }
  }, show(active, fromCatalog) {
    if (!active && linkChoice) {
      linkChoice.checked = false;
      binding = null;
      refresh?.();
    }
    const reopen = panel.hidden && active;
    panel.hidden = !active;
    if (active && !started && session.disc) inspect();
    else if (reopen && !fromCatalog) restoreIdentity?.();
  }};
}

// File objects and edit history live only in this page, never in the project API.
const projectTakes = new Map();
const pendingAuditions = new WeakMap();
const fileKeys = new WeakMap();
export const hasProjectTake = ws => !!projectTakes.get(ws.id)?.hasTake;

async function openAudition(takeOpen,draft,request,t,active,failed,closed=()=>{},previous="",workspace="") {
    if(takeOpen.disabled)return;
    const de=document.documentElement.lang==="de";
    takeOpen.disabled=true;
    let editor,dialog;
    try {
      const {studio}=await import("./studio.js");
      if(!takeOpen.isConnected || !active()) return;
      editor=studio({standalone:true,sandbox:draft,key:"local",ordinal:"0",request,t,soundStudio:true,workspace});
      const title=de?saidGermanCopy["project-start.local_audition"]:"Local audition";
      dialog=el("dialog",{className:"local-take-editor","aria-label":title},
        el("div",{className:"section-head"},el("h2",{},title),
          button(de?saidGermanCopy["project-start.close"]:"Close",()=>dialog.close())),
        previous && el("p",{className:"agent-warning"},previous," · ",
          de?saidGermanCopy["project-start.separate_audition_project_source_is_unchanged_"]:"Separate audition. Project source is unchanged."),
        editor.panel);
      const leave=()=>{if(dialog.open) dialog.close();};
      dialog.onclose=()=>{
        window.removeEventListener("hashchange",leave);
        try { editor.dispose(); draft.hasTake=editor.hasLocalTake(); closed(); }
        finally {
          dialog.remove();
          takeOpen.disabled=false;
          if(takeOpen.isConnected) takeOpen.focus({preventScroll:true});
        }
      };
      document.body.append(dialog);
      dialog.showModal();
      window.addEventListener("hashchange",leave);
    } catch {
      dialog?.remove();
      editor?.dispose();
      failed(de?saidGermanCopy["project-start.take_editor_could_not_load_"]:"Take editor could not load.");
    } finally {if(!dialog?.open) takeOpen.disabled=false;}
}

// Hold just one linked recording draft per workspace. The ordinary project
// audition and the original source both keep their own identities.
const linkedDrafts=new Map();
addEventListener("beforeunload",event=>{
  if(!linkedDrafts.size)return;
  event.preventDefault();
  event.returnValue="";
});
function forgetLinked(id){
  linkedDrafts.delete(id);
  flagDraft(linkedDrafts,linkedDrafts.size>0);
}
export function recordingDesk(ws,request,t){
  const de=document.documentElement.lang==="de";
  const panel=el("div",{className:"linked-audition stack"});
  const importKey="import."+ws.id;
  const hint=el("small",{role:"status"});
  function show(){
    const saved=linkedDrafts.get(ws.id);
    panel.hidden=!saved && ws.import_format!=="fcproj";
    panel.replaceChildren();
    if(saved){
      const resume=button(de?saidGermanCopy["project-start.resume_recording_edit"]:"Resume recording edit",
        ()=>open(resume,saved));
      const forget=button(de?saidGermanCopy["project-start.discard_edit_"]:"Discard edit…",()=>{
        if(linkedDrafts.get(ws.id)!==saved)return;
        if(!confirm(de?saidGermanCopy["project-start.remove_this_edit_from_the_tab_unsaved_changes_will_b"]:
          "Remove this edit from the tab? Unsaved changes will be lost."))return;
        forgetLinked(ws.id);
        hint.textContent=de?saidGermanCopy["project-start.edit_removed_the_original_is_unchanged_"]:"Edit removed. The original is unchanged.";
        show();
      });
      panel.append(el("small",{},saved.label),el("div",{className:"row"},resume,forget));
    }
    panel.append(el("details",{className:"stack"},el("summary",{},"Voice Polish"),
      voiceToggle("auto",de?saidGermanCopy["project-start.automatic_for_ai_voices_across_projects_in_this_brow"]:"Automatic for AI voices across projects in this browser"),
      voiceToggle(importKey,de?saidGermanCopy["project-start.unmarked_takes_in_this_project_are_final_ai_voices"]:"Unmarked takes in this project are final AI voices"),
      el("small",{},de?saidGermanCopy["project-start.applies_when_opening_new_takes_in_the_editor_for_mix"]:
        "Applies when opening new takes in the editor. For mixed projects mark individual takes. Raw recordings stay unchanged.")),hint);
  }
  function open(trigger,draft){
    hint.textContent="";
    return openAudition(trigger,draft,request,t,
      ()=>panel.isConnected && linkedDrafts.get(ws.id)===draft,
      message=>{hint.textContent=message;},()=>{
        if(!draft.hasTake && linkedDrafts.get(ws.id)===draft)forgetLinked(ws.id);
        show();
      },draft.label);
  }
  show();
  return {panel,attach(trigger,blob,identity,label,original=blob,declared=false,generated=false){
    if(!panel.isConnected || !trigger.isConnected)return;
    const saved=linkedDrafts.get(ws.id);
    if(saved && saved.identity!==identity){
      panel.hidden=false;
      hint.textContent=de?saidGermanCopy["project-start.save_and_discard_the_previous_edit_first_"]:"Save and discard the previous edit first.";
      panel.scrollIntoView({block:"center"});
      panel.querySelector("button")?.focus({preventScroll:true});
      return;
    }
    const draft=saved||{index:{},identity,label,original,generated,declared:declared||voicePreference(importKey),
      recording:new File([blob],"Take.wav",{type:"audio/wav"})};
    linkedDrafts.set(ws.id,draft);
    flagDraft(linkedDrafts,true);
    return open(trigger,draft).finally(()=>{
      if(!trigger.disabled && !draft.hasTake && linkedDrafts.get(ws.id)===draft){
        forgetLinked(ws.id);
        show();
      }
    });
  }};
}

export function projectAudition(ws,session,request,t,notice) {
  if(!session.sound_studio || !ws?.start || ws.sandbox || ws.read_only || ws.kind!=="project")return null;
  const de=document.documentElement.lang==="de";
  const label=()=>projectTakes.get(ws.id)?.hasTake ?
    (de?saidGermanCopy["project-start.resume_edit"]:"Resume edit"):(de?saidGermanCopy["project-start.take_editor"]:"Take editor");
  const caption=el("span",{},label());
  const open=button([icon("takes"),caption],()=>{
    if(!projectTakes.has(ws.id))projectTakes.set(ws.id,{index:{}});
    openAudition(open,projectTakes.get(ws.id),request,t,()=>open.isConnected,notice,
      ()=>{caption.textContent=label();},"",ws.id);
  },{className:"project-audition",title:de?saidGermanCopy["project-start.local_audition_in_this_tab"]:"Local audition in this tab"});
  return open;
}

export const printTypes={
  book:["Buch","Book",".epub,.txt,.saidbook"],
  picturebook:["Bilderbuch / Bildband","Picture book / art book",".epub,.cbz,.png,.jpg,.jpeg,.saidbook,.saidprint,.saidcomic"],
  comic:["Comic","Comic",".cbz,.png,.jpg,.jpeg,.epub,.saidcomic,.saidprint,.saidbook"],
  manga:["Manga","Manga",".cbz,.png,.jpg,.jpeg,.epub,.saidcomic,.saidprint,.saidbook"]
};

function browserStart(t, session, {request, confirm}) {
  const c = copyFor(t);
  const option = (value, label) => el("option", {value}, label);
  const text = (name, props = {}) => el("input", {name, maxLength: 160, ...props});
  const medium = el("select", {name: "medium", required: true}, option("", c("startChoose")),
    ...["game", "film", "episode"].map(id => option(id, c("start" + id))),
    option("audiobook",()=>document.documentElement.lang==="de"?saidGermanCopy["project-start.audiobook"]:"Audiobook"),
    ...Object.entries(printTypes).map(([key,row])=>option(key,()=>row[document.documentElement.lang==="de"?0:1])));
  const game = el("select", {name: "game"}, option("", c("startManual")),
    session.games.map(row => option(row.id, row.name)));
  const library = field(c("startLibrary"), game);
  const gameLink = el("a", {}, c("startScan"));
  const portLink = el("a", {href:"#/mod-port",hidden:true},()=>document.documentElement.lang==="de"
    ? saidGermanCopy["project-start.port_an_existing_mod_to_other_platforms"] : "Port an existing mod to other platforms");
  const work = text("work", {required: true}), edition = text("edition");
  const number = name => text(name, {inputMode: "numeric", pattern: "[0-9]{1,4}", maxLength: 4});
  const season = number("season"), episode = number("episode");
  const series = el("div", {className: "alpha-start-fields"},
    field(c("startSeason"), season), field(c("startEpisode"), episode));
  const evidence = el("select", {name: "evidence"});
  const picker = field(c("startEvidence"), evidence);
  const status = el("small", {role: "status"});
  const locale = name => text(name, {required: true, maxLength: 40, placeholder: "en, de, fr …",
    pattern: "[a-zA-Z]{2,8}([_\\x2d][a-zA-Z0-9]{1,8})*"});
  const source = locale("source"), target = locale("target");
  const extra = text("additional_targets", {maxLength:1300, placeholder:"fr, it, es, pt-BR"});
  const extraCodes=()=>extra.value.trim().split(/[,;\s]+/).filter(Boolean);
  const languages=el("datalist",{id:"start-languages"},[...new Set([
    "de","en","fr","es","it","ja","ko","zh","pt","pl","tr","ru","ar","hi","nl","sv","uk",...session.locales
  ])].map(code=>el("option",{value:code,label:()=>languageName(code)})));
  const direction=el("small",{className:"direction",role:"status"});
  const languageWarning=el("small",{id:"language-error-"+crypto.randomUUID(),className:"language-warning",role:"alert",hidden:true});
  extra.setAttribute("aria-describedby",languageWarning.id);
  function languageError() {
    const additional=extraCodes();
    if(additional.length>31 || additional.some(x=>x.length>40 || !/^[a-z]{2,8}([-_][a-z0-9]{1,8})*$/i.test(x)))
      return de?saidGermanCopy["project-start.enter_up_to_31_more_language_codes_such_as_fr_it_es_"]:"Enter up to 31 more language codes, such as fr, it, es.";
    const normalize=x=>{
      const tag=x.toLowerCase().replaceAll("_","-");
      try { return Intl.getCanonicalLocales(tag)[0]; } catch { return tag; }
    };
    const seen=new Set([normalize(target.value.trim())]);
    for(const code of additional){
      if(seen.has(normalize(code)))return de?code+saidGermanCopy["project-start.label"]:code+" is repeated. Enter each target language only once.";
      seen.add(normalize(code));
    }
    return "";
  }
  extra.addEventListener("invalid",event=>{
    if(!extra.validity.customError)return;
    event.preventDefault();
    extra.focus({preventScroll:true});
    extra.scrollIntoView({block:"center"});
  });
  const routeHint=el("small",{className:"speech-route",role:"status",hidden:true});
  let speechModels;
  function showSpeechRoute() {
    routeHint.hidden=!audioSelected() || !speechModels?.parakeet;
    routeHint.replaceChildren();
    if (routeHint.hidden) return;
    routeHint.append(speechRoute(speechModels,source.validity.valid ? source.value : ""));
    if (session.model_setup && [speechModels.parakeet,speechModels.asr].some(row=>row?.state!=="asr_ready")){
      const missing=!speechModels.asr?.existing && speechModels.asr?.state!=="asr_ready" &&
        speechModels.parakeet?.state!=="asr_ready";
      routeHint.append(" ",el("a",{href:"#/models",onclick:event=>{
        if(missing && !event.ctrlKey && !event.metaKey && !event.shiftKey)session.reviewSpeechDownload=true;
      }},missing?(de?saidGermanCopy["project-start.set_up_speech_recognition"]:"Set up speech recognition"):c("models")));
    }
  }
  const suggestions=el("div",{className:"stack language-suggestions",hidden:true});
  const confirmCustom=el("input",{type:"checkbox",autocomplete:"off"});
  let languageSignature;
  function verifyCodes(){
    const values=[source.value,target.value,...extraCodes()].map(v=>v.trim());
    const signature=JSON.stringify(values);
    if(signature!==languageSignature)confirmCustom.checked=false;
    languageSignature=signature;
    const unrecognized=[];
    const ui=document.documentElement.lang || "en";
    const names=new Intl.DisplayNames([ui],{type:"language",fallback:"none"});
    for(const [index,value] of values.entries()){
      if(!value)continue;
      try{if(names.of(value.replaceAll("_","-")))continue;}catch{}
      // Region codes and names that are not in the local language data can
      // still be used with explicit approval. Never infer the project locale.
      unrecognized.push({index,value});
    }
    suggestions.hidden=!unrecognized.length;
    suggestions.replaceChildren();
    confirmCustom.required=!!unrecognized.length;
    if(!unrecognized.length)return true;
    const languageLabels=[...new Set([ui,"en","de"])].map(lang=>new Intl.DisplayNames([lang],{type:"language"}));
    const key=value=>value.trim().toLowerCase().normalize("NFC");
    const optionCodes=Array.from(languages.options,node=>node.value);
    for(const {index,value} of unrecognized.slice(0,6)){
      const matches=optionCodes.filter(code=>languageLabels.some(label=>{try{return key(label.of(code))===key(value);}catch{return false;}}));
      const prefix=index===0?(de?saidGermanCopy["project-start.source"]:"Source"):index===1?(de?saidGermanCopy["project-start.target"]:"Target"):(de?saidGermanCopy["project-start.additional_target"]:"Additional target");
      const note=el("div",{className:"row"},el("small",{},prefix+" · "+value+
        (de?saidGermanCopy["project-start._is_not_a_recognized_language_code_"]:" is not a recognized language code.")));
      if(matches.length===1){
        const code=matches[0];
        note.append(button([icon("swap"),(de?saidGermanCopy["project-start.use"]:"Use")+" · "+code+" · "+languageName(code)],()=>{
          const field=index===0?source:index===1?target:extra;
          if(field===extra){
            const more=extraCodes();
            more[index-2]=code;
            extra.value=more.join(", ");
          }else field.value=code;
          field.dispatchEvent(new Event("input",{bubbles:true}));
          field.focus();
        }));
      }
      suggestions.append(note);
    }
    suggestions.append(el("label",{className:"inline"},confirmCustom,
      de?saidGermanCopy["project-start.use_unrecognized_codes_as_entered"]:"Use unrecognized codes as entered"));
    return confirmCustom.checked;
  }
  confirmCustom.addEventListener("change",()=>{showDirection();updateSteps();confirmCustom.focus({preventScroll:true});});
  function showDirection() {
    showSpeechRoute();
    const named=input=>input.value.trim() && input.validity.valid ? languageName(input.value.trim().replaceAll("_","-")) : "…";
    const codesConfirmed=verifyCodes();
    const issue=languageError();
    extra.setCustomValidity(issue);
    extra.setAttribute("aria-invalid",String(!!issue));
    languageWarning.hidden=!issue;
    languageWarning.textContent=issue;
    if(issue || !codesConfirmed){direction.textContent="";return;}
    const other=extraCodes().map(code=>languageName(code.replaceAll("_","-")));
    direction.textContent=source.value || target.value ? named(source)+" → "+[named(target),...other].join(", ") : "";
  }
  extra.addEventListener("input",showDirection);
  // Suggest the interface language only after a different source was chosen.
  // Never overwrite imported language metadata or a manually cleared field.
  const clearedTargets=new Set();
  target.addEventListener("input",()=>{
    if(target.value.trim())clearedTargets.delete(medium.value);
    else clearedTargets.add(medium.value);
  });
  source.addEventListener("input",()=>{
    const lang=document.documentElement.lang.split("-")[0].toLowerCase();
    const from=source.value.trim().split(/[-_]/)[0].toLowerCase();
    if(target.value || clearedTargets.has(medium.value) || !source.validity.valid ||
       !from || from===lang || !Array.from(languages.options).some(opt=>opt.value===lang) ||
       !Array.from(languages.options).some(opt=>opt.value===from))return;
    target.value=lang;
    showDirection();
    updateSteps();
  });
  for(const input of [source,target]){
    input.setAttribute("list",languages.id);
    input.addEventListener("input",showDirection);
  }
  const fileInput=()=>el("input", {type:"file",required:true,accept:".json,.txt,application/json,text/plain"});
  let file=fileInput();
  let de = document.documentElement.lang === "de";
  const line = el("textarea",{rows:3,maxLength:4000,placeholder:()=>de? saidGermanCopy["project-start.first_source_line"] : "First source line"});
  const typed = el("input",{type:"checkbox"});
  const splitLines = el("input",{type:"checkbox"});
  const splitLabel = el("span",{});
  const lineMode = el("div",{className:"stack line-mode",hidden:true},
    el("label",{className:"inline"},splitLabel),
    el("small",{},()=>de?saidGermanCopy["project-start.leave_unchecked_to_keep_line_breaks_within_one_dialo"]:"Leave unchecked to keep line breaks within one dialogue."));
  function textRows(raw) {
    return raw.split(/\r\n?|\n/).map((text,index)=>["line_"+(index+1),text]).filter(([,text])=>text.trim());
  }
  function showLineMode(){
    const count=textRows(line.value).length;
    lineMode.hidden=!typed.checked || count<2;
    if(lineMode.hidden)splitLines.remove();
    else if(!splitLines.parentElement)splitLabel.before(splitLines);
    splitLabel.textContent=count+(de?saidGermanCopy["project-start._lines_as_separate_entries"]:" lines as separate entries");
  }
  line.addEventListener("input",showLineMode);
  typed.onchange = () => {
    fileChoice.hidden = file.disabled = file.hidden = typed.checked || !!track.value;
    line.parentElement.hidden = !typed.checked;
    line.disabled = line.hidden = !typed.checked || !!track.value;
    line.required = typed.checked;
    showLineMode();
  };
  line.disabled = line.hidden = true;
  const fileChoice = el("div",{className:"stack"},field(c("startFile"), file), el("small", {}, c("startExample")));
  // Bind encoding decisions to the selected File, never to its name or medium.
  const encodings=new WeakMap();
  const encodingChoice=el("div",{className:"encoding-choice stack",hidden:true});
  fileChoice.append(encodingChoice);
  function sourceWarning(message){
    fileChoice.querySelector(".source-problem")?.remove();
    const warning=el("small",{className:"source-problem",role:"alert",tabIndex:-1},message);
    file.after(warning);
    warning.focus({preventScroll:true});
    warning.scrollIntoView({block:"center"});
  }
  function showEncoding(){
    const chosen=file.files[0], state=encodings.get(chosen);
    encodingChoice.hidden=!state;
    encodingChoice.replaceChildren();
    if(!state)return;
    const hint=el("small",{role:"status"});
    const select=el("select",{},option("",()=>de?saidGermanCopy["project-start.choose_encoding"]:"Choose encoding"),
      ...[["windows-1252","Westeuropa","Western Europe"],["windows-1251","Kyrillisch","Cyrillic"],
        ["utf-16le","Unicode","Unicode"],["utf-16be","Unicode","Unicode"],
        ["shift_jis","Japanisch","Japanese"],["gb18030","Chinesisch","Chinese"],
        ["big5","Traditionelles Chinesisch","Traditional Chinese"],["euc-kr","Koreanisch","Korean"]]
        .map(([code,ger,eng])=>option(code,(de?ger:eng)+" · "+code.toUpperCase())));
    select.value=state.code;
    const preview=el("pre",{className:"source-encoding-preview"});
    function render(){
      preview.textContent=state.text?.slice(0,240) || "";
      preview.hidden=!state.text;
      hint.textContent=state.text?(de?saidGermanCopy["project-start.check_the_preview_the_source_file_stays_unchanged_"]:"Check the preview. The source file stays unchanged."):
        (de?saidGermanCopy["project-start.select_the_txt_encoding_said_does_not_guess_the_lang"]:"Select the TXT encoding. SAID does not guess the language.");
    }
    select.onchange=()=>{
      fileChoice.querySelector(".source-problem")?.remove();
      state.code=select.value;
      state.text=null;
      try{
        if(state.code){
          const decoded=new TextDecoder(state.code,{fatal:true}).decode(state.bytes);
          if(decoded.includes("\0"))throw new Error();
          state.text=decoded;
        }
      }catch{sourceWarning(de?saidGermanCopy["project-start.cannot_read_text_using_this_encoding_"]:"Cannot read text using this encoding.");}
      render();
      if(state.text)preview.scrollIntoView({block:"center"});
    };
    encodingChoice.append(field(()=>de?saidGermanCopy["project-start.encoding"]:"Encoding",select),hint,preview);
    render();
  }
  fileChoice.addEventListener("change",event=>{
    if(event.target===file){
      fileChoice.querySelector(".source-problem")?.remove();
      showEncoding();
    }
  });
  const manual = el("div", {className: "stack source-step"},
    el("label",{className:"inline"},typed,()=>de? saidGermanCopy["project-start.start_with_typed_text"] : "Start with typed text"),
    fileChoice,field(()=>de? saidGermanCopy["project-start.source_text"] : "Source text",line),lineMode);
  const track = el("select", {name: "track"}, option("", "JSON"));
  const inventory = el("div", {className: "stack media-inventory"});
  const scripts=new Map();
  const scriptPanel=el("div",{className:"video-script stack",hidden:true});
  const videoRow=()=>session.media?.tracks.find(t=>t.type==="video");
  const scriptTrack=()=>track.value!=="" && session.media?.tracks.find(t=>String(t.index)===track.value);
  const videoVoice=()=>["film","episode","game"].includes(medium.value) && plan.read().goals.includes("voice");
  const scriptKey=()=>JSON.stringify([medium.value,session.media?.revision,track.value]);
  const scriptRows=()=>scripts.get(scriptKey())||[];
  const stamp=value=>{
    const parts=value.trim().replace(",",".").split(":");
    if(parts.length>3 || !parts.every((p,i)=>i===parts.length-1?/^\d{1,6}(\.\d{1,3})?$/.test(p):/^\d{1,3}$/.test(p)) ||
        parts.slice(1).some(p=>Number(p)>=60))return NaN;
    return Math.round(parts.reduce((t,v)=>t*60+Number(v),0)*1000);
  };
  function addCue(){
    const key=scriptKey(),rows=scriptRows();
    if(rows.length>=1000)return;
    const input=(maxLength,placeholder)=>el("input",{type:"text",maxLength,placeholder});
    const start=input(14,"0:01"),end=input(14,"0:04"),speaker=input(80,"Optional"),words=input(400,de?"Was wird gesagt?":"What is said?");
    const row={start,end,speaker,words};
    const remove=button(()=>de?"Zeile entfernen":"Remove line",()=>{
      if([start,end,speaker,words].some(i=>i.value) && !window.confirm(de?"Diese Sprecherzeile entfernen?":"Remove this line?"))return;
      rows.splice(rows.indexOf(row),1);row.node.remove();saveScript();refreshScript();updateSteps();
    });
    row.node=el("div",{className:"script-cue"},
      field(()=>de?"Von":"From",start),field(()=>de?"Bis":"To",end),
      field(()=>de?"Rolle":"Speaker",speaker),field(()=>de?"Sprechtext":"Spoken text",words),remove);
    rows.push(row);scripts.set(key,rows);
    return start;
  }
  function refreshScript(){
    const selected=scriptTrack(),manual=selected?.type==="video";
    scriptPanel.hidden=!videoRow() || !selected || !(manual || (selected.format || audioSelected()) && videoVoice());
    if(scriptPanel.hidden)return;
    if(manual && !videoVoice()){
      scriptPanel.replaceChildren(el("small",{role:"alert"},de?"Für eigene Zeilen „Unvertontes vertonen“ wählen oder die Spur abwählen.":"Choose Voice unvoiced lines for your own lines or deselect the track."));
      return;
    }
    if(!scripts.has(scriptKey()) && session.draft_scope){
      try{
        const copy=JSON.parse(sessionStorage.getItem(scriptStore()));
        if(Array.isArray(copy) && copy.length<=1000 && copy.every(r=>Array.isArray(r) && r.length===4 && r.every(v=>typeof v==="string"))){
          for(const values of copy){
            addCue();
            const r=scriptRows().at(-1);
            [r.start.value,r.end.value,r.speaker.value,r.words.value]=values;
          }
        }
      }catch{}
    }
    if(manual && !scriptRows().length)addCue();
    const rows=scriptRows();
    const intro=manual?(de?"Nur deine Zeilen werden vorbereitet. Für zusätzliche Originaldialoge oben eine Ton- oder Untertitelspur wählen. ":"Only your lines are prepared. To include existing dialogue, select an audio or subtitle track above. "):
      audioSelected()?(de?"Eigene Zeilen ergänzen die erkannten Dialoge. ":"Your lines supplement recognized dialogue. "):
      (de?"Die gewählte Untertitelspur bleibt erhalten. ":"The selected subtitle track is kept. ");
    scriptPanel.replaceChildren(el("strong",{},de?"Eigene Sprecherzeilen":"Your voice lines"),
      el("small",{},()=>intro+(de?
        "Zeiten in Sekunden oder 1:23,500. Zeilen dürfen sich überschneiden. Unter „Dialogtexte bearbeiten“ speichern und einzeln vertonen.":
        "Enter seconds or 1:23.500. Lines can overlap. Review and voice individual lines in the text editor.")),
      ...rows.map(r=>r.node),button(()=>de?"Sprecherzeile hinzufügen":"Add voice line",()=>{
        const focus=addCue();refreshScript();updateSteps();focus?.focus();
      },{disabled:rows.length>=1000}));
  }
  const scriptStore=()=>"said-video-script-v1:"+session.draft_scope+":"+scriptKey();
  function saveScript(){
    if(!session.draft_scope)return;
    const values=scriptRows().map(r=>[r.start.value,r.end.value,r.speaker.value,r.words.value]);
    try{
      sessionStorage.removeItem(scriptStore());
      if(values.some(row=>row.some(Boolean)))sessionStorage.setItem(scriptStore(),JSON.stringify(values));
    }catch{
      mediaMessage.textContent=de?"Tab-Speicher nicht verfügbar. Vor Neuladen Zeilen kopieren.":"Tab storage unavailable. Copy your lines before reloading.";
    }
  }
  scriptPanel.addEventListener("input",saveScript);
  function validateScript(){
    const selected=scriptTrack();
    if(!selected)return true;
    if(selected.type==="video" && !videoVoice()){
      invalid(track,de?"Wähle Unvertontes vertonen oder eine andere Spur.":"Choose Voice unvoiced lines or another track.");return false;
    }
    if(scriptPanel.hidden){
      if(scriptRows().some(r=>r.words.value.trim()) && !window.confirm(de?"Die eigenen Zeilen sind für dieses Ziel ausgeblendet. Ohne sie fortfahren?":"Your lines are hidden for this goal. Continue without them?"))return false;
      return true;
    }
    for(const row of scriptRows()){
      const a=stamp(row.start.value),b=stamp(row.end.value);
      const bad=!Number.isFinite(a)?row.start:!(b>a) || b>(videoRow().duration_ms??359999999)?row.end:null;
      if(bad){invalid(bad,de?"Start und späteres Ende innerhalb des Videos eintragen, z. B. 0:01 bis 0:04.":"Enter a start and later end within the video, e.g. 0:01 to 0:04.");return false;}
      if(!row.words.value.trim()){invalid(row.words,de?"Sprechtext eingeben.":"Enter the line.");return false;}
    }
    return true;
  }
  function scriptPayload(){
    if(scriptPanel.hidden || !scriptRows().length)return {};
    return {script:scriptRows().map(r=>({start_ms:stamp(r.start.value),end_ms:stamp(r.end.value),speaker:r.speaker.value,text:r.words.value}))};
  }

  const audioSelected = () => session.media?.tracks.some(row =>
    row.type === "audio" && String(row.index) === track.value);
  const dialogue = el("input", {type: "checkbox", name: "dialogue", autocomplete: "off"});
  const reset = button(c("audioReset"), () => {
    track.value = "";
    track.onchange();
    updateSteps();
    track.focus();
  });
  const audio = el("div", {className: "stack", hidden: true},
    el("small", {className:"clip-hint"}, c("audioHint")), el("label", {className: "inline"}, dialogue, " ", el("span",{className:"speech-confirm"},c("audioConfirm")),
      el("span",{className:"book-confirm",hidden:true},()=>de?saidGermanCopy["project-start.this_track_contains_speech_only_"]:"This track contains speech only.")), reset);
  const mediaMessage=el("small",{role:"status",tabIndex:-1});
  const mediaPicker=button([],()=>changeMedia("pick"),{className:"media-pick"});
  const disconnect=button(()=>de?saidGermanCopy["project-start.disconnect"]:"Disconnect",()=>changeMedia("clear"),{className:"media-disconnect"});
  const mediaRefresh=button(()=>de?saidGermanCopy["project-start.refresh_selection"]:"Refresh selection",()=>changeMedia("refresh"),
    {className:"media-refresh",hidden:true});
  async function changeMedia(action){
    if(busy)return;
    busy=true;
    inputs.disabled=true;
    mediaMessage.textContent=action==="pick"?(de?saidGermanCopy["project-start.choose_a_file_on_the_said_computer_said_will_read_tr"]:
      "Choose a file on the SAID computer. SAID will read tracks and chapters."):(de?saidGermanCopy["project-start.loading_"]:"Loading …");
    let focus=mediaMessage;
    try{
      const data=await (action==="refresh"?request("/api/session"):
        request("/api/project-media",{action,revision:session.media?.revision??null}));
      if(data.cancelled){
        mediaMessage.textContent=de?saidGermanCopy["project-start.cancelled_previous_selection_unchanged_"]:"Cancelled. Previous selection unchanged.";
        focus=mediaPicker;
        return;
      }
      session.media=data.media??null;
      populateMedia();
      if(videoVoice() && videoRow() && !catalog && !work.value && !game.value){
        const name=session.media.name.replace(/\.[^.]*$/,"").trim();
        if(name && name.length<=work.maxLength)work.value=name;
      }
      if(videoVoice() && !plan.read().goals.includes("dub") && videoRow() && !typed.checked && !file.files.length && !folderSources.has(file) &&
          !session.media.tracks.some(t=>t.format))track.value=String(videoRow().index);
      const sole=medium.value==="audiobook" && track.options.length===2 && session.media?.tracks.some(row=>row.type==="audio");
      if(sole)track.selectedIndex=1;
      track.onchange();
      updateSteps();
      mediaRefresh.hidden=true;
      mediaMessage.textContent=!session.media?(de?saidGermanCopy["project-start.no_file_connected_"]:"No file connected."):
        scriptTrack()?.type==="video"?(de?"Video verbunden. Trage unten deine Sprecherzeilen ein.":"Video linked. Enter your lines below."):
        sole?(de?saidGermanCopy["project-start.one_audio_track_detected_confirm_its_content_below_"]:"One audio track detected. Confirm its content below."):
        track.options.length>1?(de?saidGermanCopy["project-start.choose_the_track_you_want_nothing_has_been_imported_"]:
          "Choose the track you want. Nothing has been imported yet."):
        (de?saidGermanCopy["project-start.no_usable_track_choose_another_file_or_enter_text_"]:"No usable track. Choose another file or enter text.");
      focus=track.options.length>1?track:mediaPicker;
    }catch(e){
      mediaRefresh.hidden=e.body?.error!=="mediaChanged";
      mediaMessage.textContent=mediaRefresh.hidden?(de?
        saidGermanCopy["project-start.cannot_read_file_check_the_media_format_and_ffprobe_"]:
        "Cannot read file. Check the media format and ffprobe. The previous selection is unchanged."):
        (de?saidGermanCopy["project-start.another_tab_changed_the_selection_refresh_it_and_che"]:
          "Another tab changed the selection. Refresh it and check the track.");
    }finally{
      busy=false;
      inputs.disabled=false;
      if(inventory.isConnected){
        focus.focus({preventScroll:true});
        focus.scrollIntoView({block:"center"});
      }
    }
  }
  function populateMedia(){
    inventory.replaceChildren();
    track.replaceChildren(option("",()=>de?saidGermanCopy["project-start.no_track_txt_json_or_typed_text"]:"No track · TXT, JSON or typed text"));
    if(session.media_picker){
      mediaPicker.replaceChildren(icon("chapters"),el("span",{},()=>session.media?(de?saidGermanCopy["project-start.change_file"]:"Change file"):
        medium.value==="audiobook"?(de?saidGermanCopy["project-start.choose_audiobook_recording"]:"Choose audiobook recording"):(de?saidGermanCopy["project-start.choose_mkv_or_mp4"]:"Choose video file")));
      inventory.append(el("div",{className:"row"},mediaPicker,session.media && disconnect,mediaRefresh),mediaMessage);
    }
    if (session.media) {
      const list = el("ul", {className: "stack"});
      for (const row of session.media.tracks) {
        const label = () => ["#" + row.index, row.type, row.title, row.codec, row.channels && row.channels + " ch",
          row.language ? (row.language===saidGermanCopy["project-start.iso_639_undetermined"]?t("unknown"):languageName(row.language)) + " (" + row.language + ")" : t("unknown")].filter(Boolean).join(" · ");
        list.append(el("li", {}, label));
        if (row.format || row.type === "audio") {
          const kind=row.type==="audio" ? (()=>de?saidGermanCopy["project-start.audio"]:"Audio") : (()=>de?saidGermanCopy["project-start.subtitles"]:"Subtitles");
          track.append(option(String(row.index),()=>label().replace(" · "+row.type+" · "," · "+kind()+" · ")));
        }
      }
      inventory.append(el("strong", {}, session.media.name), list, mediaMarkers(session.media.chapters),
        el("small", {className:"media-hint",hidden:medium.value==="audiobook"}, c(session.media.tracks.some(row => row.format) ? "mediaChoose" : "mediaNoText")));
      if(videoRow() && ["film","episode","game"].includes(medium.value)){
        const opt=option(String(videoRow().index),()=>de?"Eigene Sprecherzeilen mit Zeitangaben":"Timed voice lines");
        opt.dataset.script="1";
        track.append(opt);
      }
      if (track.options.length > 1) inventory.append(field(c("source"), track), audio);
    } else if(!session.media_picker)inventory.append(el("small",{},()=>de?saidGermanCopy["project-start.local_video_selection_unavailable_in_this_session_"]:"Local video selection unavailable in this session."));
  }
  populateMedia();
  track.onchange = () => {
    if(scriptTrack()?.type==="video" && !videoVoice()){
      const current=plan.read().goals;
      plan.choose({goals:current.length===1 && current[0]==="dub"?["voice"]:[...current,"voice"]});
    }
    const bound=folderSources.has(file);
    manual.hidden = typed.disabled = track.value !== "" || bound;
    typed.onchange();
    if(bound)file.disabled=true;
    dialogue.checked = false;
    mixedTrack.checked=false;
    refreshCaptions();
    dialogue.required = Boolean(audioSelected());
    audio.hidden = dialogue.disabled = !dialogue.required;
    submit.disabled = dialogue.required;
    showSpeechRoute();
    submit.replaceChildren(el("span", {}, c(dialogue.required ? "audioStart" : "alphaCreate")));
    error.textContent = "";
  };
  const error = el("small", {role: "alert", tabIndex: -1});
  const submit = el("button", {type: "submit", className: "primary"}, c("alphaCreate"));
  let pausing=false;
  const bookStatus=el("small",{role:"status"});
  const pauseBook=button(de?saidGermanCopy["project-start.pause_after_this_section"]:"Pause after this section",()=>{
    pausing=true;
    pauseBook.disabled=true;
    bookStatus.textContent=de?saidGermanCopy["project-start.saving_this_section_before_pausing_"]:"Saving this section before pausing.";
  });
  const bookRun=el("div",{className:"row",hidden:true},bookStatus,pauseBook);
  dialogue.onchange = () => { submit.disabled = audioSelected() && !dialogue.checked; };
  const models = el("small", {role: "status"});
  let revision = 0, choices = [], busy = false, catalog;
  const proofData=el("small");
  const proof=el("details",{className:"work-proof",hidden:true},
    el("summary",{},()=>document.documentElement.lang==="de"?saidGermanCopy["project-start.from_the_work_catalogue_source"]:"From the work catalogue · Source"),
    proofData);
  function setCatalogue(ref){
    catalog=ref;
    status.hidden=!!ref;
    proof.hidden=!ref;
    proof.open=false;
    proofData.textContent=ref?ref.pack+" · "+ref.release:"";
  }
  let profileTicket=0, profileDelay;
  function clearCatalogue() {
    setCatalogue(undefined);
    profileTicket++;
    clearTimeout(profileDelay);
    plan.suggest(null);
  }
  function suggestCollection(name=work.value.trim()) {
    if(!name || !medium.value) return;
    const ticket=++profileTicket;
    clearTimeout(profileDelay);
    profileDelay=setTimeout(async()=>{
      const row=await matchingProfile(request,name,medium.value);
      if(row && ticket===profileTicket && !busy) plan.suggest(row);
    },280);
  }

  // Keep each medium and registered game separate. Never restore an audio consent or disc binding.
  const scopes=pendingStarts.get(session)??new Map();
  let activeScope="",autoFields={};
  const scoped=[work,edition,season,episode,source,target,line,extra];
  const draftHint=el("small",{className:"start-restore",role:"status",hidden:true});
  async function lookup(fromCatalog = false) {
    for(const node of typeButtons.children)node.setAttribute("aria-pressed",String(node.value===medium.value));
    const print=printTypes[medium.value];
    const narration=medium.value==="audiobook";
    regular.hidden=regular.disabled=!!print;
    printStart.hidden=!print;
    if(!print)printStart.replaceChildren();
    stepsBar.hidden=models.hidden=panel.querySelector('a[href="#/models"]').hidden=!!print;
    audioBookHint.hidden=!narration;
    const hint=inventory.querySelector(".media-hint");
    if(hint)hint.hidden=narration;
    audio.querySelector(".clip-hint").hidden=audio.querySelector(".speech-confirm").hidden=narration;
    audio.querySelector(".book-confirm").hidden=!narration;
    if(print){
      const kind=medium.value;
      const picker=printFiles.get(kind)||el("input",{type:"file",accept:print[2]});
      printFiles.set(kind,picker);
      const note=el("small",{role:"status"});
      const start=button(de?saidGermanCopy["project-start.import_and_open"]:"Import and open",async()=>{
        if(busy)return;
        const file=picker.files[0];
        if(!file?.size || file.size>33554432){note.textContent=de?saidGermanCopy["project-start.choose_a_file_up_to_32_mib_"]:"Choose a file up to 32 MiB.";picker.focus();return;}
        busy=inputs.disabled=true;
        note.textContent=de?saidGermanCopy["project-start.importing_"]:"Importing…";
        try{
          const {printRequest}=await import("./print-studio.js");
          const draft=await printRequest(request,file,kind,libraryChoice.value);
          printFiles.delete(kind);
          if(printStart.isConnected && medium.value===kind)location.hash="#/print/"+draft.id;
        }catch(e){note.textContent=de?saidGermanCopy["project-start.cannot_open_file_check_its_format_and_size_"]:"Cannot open file. Check its format and size.";}
        finally{busy=inputs.disabled=false;}
      },{className:"primary"});
      printStart.replaceChildren(field(print[de?0:1],picker),
        helpPrint(kind,print[2]),start,note,
        el("a",{href:"#/print/new/"+medium.value},de?saidGermanCopy["project-start.editor_and_existing_drafts"]:"Editor and existing drafts"),
        el("a",{href:"#/library"},de?saidGermanCopy["project-start.saved_works_in_the_library"]:"Saved works in the library"));
      ++revision;
      return;
    }
    const key=JSON.stringify([medium.value,game.value]);
    if(activeScope && activeScope!==key) {
      scopes.set(activeScope,{plan,values:scoped.map(node=>node.value),file,typed:typed.checked,split:splitLines.checked,
        catalog,autoFields,choice:choices[evidence.selectedIndex-1],expanded:goals.open});
    }
    const previous=activeScope!==key && scopes.get(key);
    if(previous) scopes.delete(key);
    const switching=activeScope && activeScope!==key;
    if(switching || previous) {
      autoFields=previous?.autoFields ?? {};
      const next=previous?.plan ?? newPlan();
      localize(next.node);
      plan.node.replaceWith(next.node);
      plan=next;
      const incoming=previous?.file??fileInput();
      file.replaceWith(incoming);
      file=incoming;
      showEncoding();
      typed.checked=previous?.typed??false;
      splitLines.checked=previous?.split??false;
      scoped.forEach((node,i)=>{node.value=previous?.values[i]??"";});
    }
    if(activeScope || medium.value || previous) activeScope=key;
    draftHint.hidden=!previous || !previous.values.some(Boolean) && !previous.file.files.length;
    draftHint.replaceChildren(el("span",{},()=>de?saidGermanCopy["project-start.draft_restored_in_this_tab_"]:"Draft restored in this tab."));
    profileTicket++;
    clearTimeout(profileDelay);
    setCatalogue(previous?.catalog);
    const current = ++revision;
    plan.setMedium(medium.value);
    if(narration && !previous && fromCatalog!==true && !plan.read().tasks?.length && !work.value)plan.choose("voice");
    if(session.media_picker)populateMedia();
    goals.open=previous?.expanded??(!!medium.value && medium.value!=="game");
    const isGame = medium.value === "game";
    library.hidden = !isGame || !session.games.length;
    portLink.hidden = !session.mod_port || !isGame;
    portLink.onclick=()=>{session.portSelection={id:game.value,title:work.value.trim()};};
    series.hidden = medium.value !== "episode";
    folder?.show(folderSources.get(file));
    if(folder)folder.panel.hidden=!medium.value || !!game.value;
    track.value = "";
    track.onchange();
    showDirection();
    otherLanguages.open=!!extra.value.trim();
    gameLink.hidden = !game.value;
    if (game.value) gameLink.href = "#/g/" + game.value;
    else gameLink.removeAttribute("href");
    choices = [];
    evidence.replaceChildren(option("", c("startManual")));
    picker.hidden = true;
    if(!switching && !previous && fromCatalog===true) clearCatalogue();
    status.textContent = error.textContent = "";
    disc?.show(isGame && !game.value, fromCatalog===true);
    if (disc) goals.querySelector(".back-to-disc").hidden=disc.panel.hidden;
    updateSteps();
    if (!medium.value || (isGame && !game.value)) {
      if (isGame && !disc) status.textContent = t("startNoGame");
      return;
    }
    status.textContent = t("startChecking");
    try {
      const result = await request("/api/project-options", {medium: medium.value, game: game.value});
      if (current !== revision) return;
      choices = result.choices;
      if (!work.value && result.state==="matched" && choices.length===1) suggestCollection(choices[0].work);
      for (const row of choices) {
        const owner=session.workspaces.find(ws=>row.evidence==="Bible · "+ws.id);
        const origin=owner?["Bible",owner.source_locale+" → "+owner.target_locale,owner.id.slice(0,8)].join(" · "):
          (de?saidGermanCopy["project-start.evidence_"]:"Evidence ")+row.evidence;
        evidence.append(option(row.evidence,[row.work,row.season && "S"+row.season,row.episode && "E"+row.episode,
          row.edition || (de?saidGermanCopy["project-start.profile_has_no_edition"]:"Profile has no edition"),origin].filter(Boolean).join(" · ")));
      }
      picker.hidden = !choices.length;
      if(previous?.choice && scoped.every((node,i)=>node.value===previous.values[i])){
        const match=choices.findIndex(row=>["evidence","work","edition","season","episode"]
          .every(key=>row[key]===previous.choice[key]));
        evidence.selectedIndex=match+1;
      }
      status.replaceChildren(el("span", {}, c("start" + (result.state === "matched" && choices.length > 1
        ? "ambiguous" : result.state))));
      if(evidence.value) updateSteps();
    } catch {
      if (current === revision) status.textContent = t("startUnavailable");
    }
  }
  medium.onchange = () => { game.value = ""; lookup(); };
  game.onchange = lookup;
  evidence.onchange = () => {
    clearCatalogue();
    const selected = choices[evidence.selectedIndex - 1];
    autoFields=selected ? {...selected} : {};
    work.value = selected?.work || "";
    edition.value = selected?.edition || "";
    season.value = selected?.season || "";
    episode.value = selected?.episode || "";
    suggestCollection();
    if (!selected) {status.textContent=t("startManual");work.focus();}
    else if (!series.hidden) season.focus();
    else edition.focus();
  };
  for (const input of [work, edition, season, episode]) input.oninput = () => {
    if(input===work && autoFields.work && work.value.trim()!==autoFields.work){
      for(const field of [edition,season,episode]){
        if(autoFields[field.name] && field.value===autoFields[field.name])field.value="";
      }
      autoFields={};
    }else if(input!==work)delete autoFields[input.name];
    if ([work,edition].includes(input)) {clearCatalogue();suggestCollection();}
    if (choices[evidence.selectedIndex - 1]?.[input.name]) {evidence.value = "";status.textContent=t("startManual");}
  };

  function newPlan() {
    const next=questionnaire(session);
    next.node.addEventListener("preset",event=>{next.node.closest("details").open=true;next.choose(event.detail);});
    return next;
  }
  let plan=newPlan();
  const goalHint=el("small",{className:"goal-hint"});
  const goals=el("details",{className:"start-goals"},
    el("summary",{},icon("layers"),()=>de?saidGermanCopy["project-start.choose_project_goals"]:"Choose project goals",goalHint),plan.node);
  function captionsOnly(){
    const selected=plan.read().goals;
    return ["film","episode","game"].includes(medium.value)&&selected.includes("subtitles")&&
      selected.every(k=>["subtitles","translate"].includes(k));
  }
  const captionHelp=el("small",{className:"caption-help",hidden:true},()=>de?
    "Tonspur wählen, um Untertitel zu erstellen. Zum Übersetzen eine Untertitelspur oder eine vorhandene Untertiteldatei importieren. Für beides Tonspur und Zielsprache wählen. Ohne Übersetzung dieselbe Sprache zweimal wählen. Vorhandene Einzelaufträge bleiben als Entwürfe erhalten. Die Untertitel starten keine Vertonung.":
    "Choose audio to generate subtitles, or import existing subtitles to translate. For both, select audio and a target language. Use the same language twice for transcription only. Existing tasks stay as drafts. No dubbing starts.");
  const captionAudio=el("small",{hidden:true},()=>de?"Lange Dialogspuren werden abschnittsweise gespeichert. Zur Fortsetzung dieselbe Datei, Spur, Sprache und Erkennung wählen.":"Long dialogue tracks are saved in sections. Resume with the same file, track, language and recognizer.");
  const videoConflict=el("small",{role:"alert",hidden:true},()=>de?
    "Die gewählte Videospur ist noch verbunden. Zurück zu „Nur Untertitel“ oder unter Quelle „Keine Spur“ wählen.":
    "The video track is still selected. Choose Subtitles only or select No track under Source.");
  const mixedTrack=el("input",{type:"checkbox",name:"mixed",autocomplete:"off"});
  const mixedLabel=el("label",{className:"inline",hidden:true},mixedTrack,
    ()=>de?"Fertige Tonmischung · Dialog vor der Erkennung trennen":"Mixed soundtrack · isolate dialogue before recognition");
  const mixedConsent=el("span",{hidden:true},()=>de?"Ich darf diese Tonspur lokal verarbeiten.":"I may process this soundtrack locally.");
  dialogue.parentElement.append(mixedConsent);
  mixedTrack.onchange=()=>{
    dialogue.checked=false;
    submit.disabled=dialogue.required;
    refreshCaptions();
  };
  audio.prepend(captionAudio,mixedLabel);
  function refreshCaptions(){
    const active=captionsOnly(), book=medium.value==="audiobook";
    const gameVoice=videoVoice() && !plan.read().goals.some(k=>["text","texture"].includes(k));
    videoConflict.hidden=medium.value!=="game"||active||gameVoice||!track.value;
    inventory.hidden=!medium.value||folderSources.has(file)||(medium.value==="game"&&!active&&!gameVoice&&!track.value);
    refreshScript();
    const hint=inventory.querySelector(".media-hint");
    if(hint)hint.hidden=book || !!(videoRow() && videoVoice());
    if(!videoConflict.hidden){
      dialogue.checked=false;
      submit.disabled=dialogue.required;
    }
    captionHelp.hidden=!active;
    captionAudio.hidden=!(active || videoVoice() && videoRow());
    audio.querySelector(".clip-hint").hidden=book||active||!!(videoVoice() && videoRow());
    mixedLabel.hidden=!(active || videoVoice() && videoRow());
    if(mixedLabel.hidden&&mixedTrack.checked){
      mixedTrack.checked=false;
      dialogue.checked=false;
      submit.disabled=dialogue.required;
    }
    mixedConsent.hidden=!mixedTrack.checked;
    audio.querySelector(".speech-confirm").hidden=book||mixedTrack.checked;
    audio.querySelector(".book-confirm").hidden=!book;
  }
  goals.addEventListener("goalchange",refreshCaptions);
  let filledTitle="", filledEdition="";
  const disc = session.disc === true || session.disc_picker === true ? discImport(request,session,{
    captions:(selection,action,automatic)=>{
      updateSteps();
      if(automatic && (track.value || typed.checked || file.files.length || folderSources.has(file)))return;
      return folder?.gameCaptions(selection,action,automatic);
    },
    goals,getPlan:()=>plan, lock(value) { inputs.disabled = busy = value; },
    jump() { goals.open=true; goals.querySelector("summary").focus(); },
    identify(title,version) {
      if (catalog || game.value || medium.value!=="game") return;
      if ((!work.value || work.value===filledTitle) && (!edition.value || edition.value===filledEdition)) {
        clearCatalogue();
        work.value=filledTitle=title?.length<=work.maxLength ? title : "";
        edition.value=filledEdition=version?.length<=edition.maxLength ? version : "";
        updateSteps();
        suggestCollection();
      }
    }
  }) : null;
  if (disc) goals.append(button([icon("games"),()=>de?saidGermanCopy["project-start.back_to_game_source"]:"Back to game source"],()=>{
    disc.panel.scrollIntoView({block:"start"});
    disc.panel.querySelector("button,input,.disc-title")?.focus({preventScroll:true});
  },{className:"back-to-disc"}));
  const mismatch=el("div",{className:"source-mismatch stack",role:"alert",tabIndex:-1,hidden:true});
  function wrongGameSource(binding){
    if(medium.value!=="game" || !binding?.gameAction)return false;
    const {goals:chosen,tasks}=plan.read();
    if(tasks?.length || chosen.length!==1)return false;
    const menus=binding.gameAction==="game_text";
    if(chosen[0]!== (menus?"subtitles":"text"))return false;
    const match=disc?.matchingImport();
    mismatch.replaceChildren(el("span",{},menus?
      (de?"Du hast Spieltexte geöffnet, aber Untertitel gewählt.":"You opened game text but selected subtitles."):
      (de?"Du hast Untertitel geöffnet, aber Spieltexte gewählt.":"You opened subtitles but selected game text.")),
      button(menus?(de?"Nur Spieltexte":"Game text only"):(de?"Nur Untertitel":"Subtitles only"),()=>{
        plan.choose(menus?"menus":"captions");
        folder.panel.open=true;
        folder.panel.querySelector("summary").focus();
      }),
      button(de?"Andere Vorlage wählen":"Choose another source",()=>{
        mismatch.hidden=true;
        if(match)match.node.click();
        else {folder.panel.open=true;folder.clear.focus();}
      }));
    mismatch.hidden=false;
    mismatch.focus();
    return true;
  }
  const folder=session.external_import ? externalImport(request,{
    projectTarget:target,
    busy:()=>busy, lock:value=>{inputs.disabled=busy=value;},
    accept(binding,item,selection){
      if(wrongGameSource(binding))return;
      mismatch.hidden=true;
      if (track.value || typed.checked || file.files.length || (disc?.read() && disc.read()!==selection)){
        error.textContent=de?saidGermanCopy["project-start.another_source_is_active_clear_that_selection_first_"]:
          "Another source is active. Clear that selection first.";
        error.focus();
        return;
      }
      if(selection)disc.detach(selection);
      folderSources.set(file,binding);
      if(!work.value && !catalog)work.value=item.work;
      if(!source.value && item.language)source.value=item.language;
      if(!target.value && binding.ticket.locale)target.value=binding.ticket.locale;
      if(medium.value==="episode" && work.value===item.work && !evidence.value){
        if(!season.value)season.value=item.season;
        if(!episode.value)episode.value=item.episode;
      }
      folder.show(binding);
      inventory.hidden=true;
      track.onchange();
      showDirection();
      updateSteps();
      work.focus();
    },
    release(){
      folderSources.delete(file);
      folder.show(null);
      track.onchange();
      updateSteps();
      file.focus();
    }
  }):null;
  let attempt=null;
  // Retain only opaque identifiers for unconfirmed requests in this tab.
  async function importAttempt(payload) {
    const id=crypto.randomUUID().replaceAll("-","");
    if(!session.draft_scope || !crypto.subtle)return {payload,id};
    const bytes=new TextEncoder().encode(session.draft_scope+"|"+payload);
    const digest=new Uint8Array(await crypto.subtle.digest("SHA-256",bytes));
    const key="said.import."+Array.from(digest,b=>b.toString(16).padStart(2,"0")).join("");
    try {
      const prior=sessionStorage.getItem(key);
      if(prior && /^[0-9a-f]{32}$/.test(prior))return {payload,id:prior,key};
      sessionStorage.setItem(key,id);
      return {payload,id,key};
    } catch {return {payload,id};}
  }
  const selectedProject=()=>Object.fromEntries([medium, game, work, edition, season, episode, evidence]
    .map(node => [node.name, node.value.trim()]));
  function pendingGameText(){
    if(medium.value==="game" && !track.value && !typed.checked && !file.files.length && !folderSources.has(file))
      return disc?.matchingImport()?.node;
  }
  async function create(event) {
    event.preventDefault();
    if (busy || printTypes[medium.value] || (audioSelected() && !dialogue.checked)) return;
    if(wrongGameSource(folderSources.get(file)))return;
    if(pendingGameText()){pendingGameText().click();return;}
    if(!verifyCodes()){
      confirmCustom.reportValidity();
      suggestions.scrollIntoView({block:"center"});
      return;
    }
    inputs.querySelector(".source-problem")?.remove();
    const chosen = file.files[0];
    const selection = selectedProject();
    const collapsed=!goals.open;
    goals.open=true;
    if (!plan.check()) return;
    if(collapsed) goals.open=false;
    const data = {selection, plan:plan.read(), source: source.value.trim(), target: target.value.trim()};
    const additional=extraCodes();
    if(additional.length){
      if(languageError()){showDirection();extra.reportValidity();return;}
      data.additional_targets=additional;
    }
    if (catalog) data.catalog=catalog;
    if (disc && !disc.panel.hidden && disc.read()) data.disc=disc.read();
    if(!selection.work) return invalid(work,de?saidGermanCopy["project-start.enter_a_title_"]:"Enter a title.");
    if(!track.value && typed.checked && !line.value.trim())
      return invalid(line,de?saidGermanCopy["project-start.enter_the_first_line_of_dialogue_"]:"Enter the first line of dialogue.");
    const bound=folderSources.get(file);
    if(!validateScript())return;
    if(selection.medium==="game"&&track.value&&(data.disc||!videoConflict.hidden))
      return invalid(track,de?"Für ein Spielvideo nur Untertitel wählen und die Spielquelle lösen. Alternativ die Videospur abwählen.":"For a game video, select subtitles only and disconnect the game source, or deselect the video track.");
    if(bound && data.disc)return invalid(work,de?saidGermanCopy["project-start.remove_one_source_first_"]:"Remove one source first.");
    if(!bound && !track.value && !typed.checked && (!chosen || chosen.size>120*1024))
      return invalid(file,de?saidGermanCopy["project-start.choose_a_txt_or_json_file_up_to_120_kib_or_start_wit"]:
        "Choose a TXT or JSON file up to 120 KiB or start with typed text.");
    // Bind the in-tab take to the submitted fields before file reads or digest computation.
    const auditionKey=localTakeKey(), audition=localDrafts.get(auditionKey);
    busy = true;
    inputs.disabled = true;
    creating.hidden=false;
    error.textContent = audioSelected() ? t("audioRunning") : "";
    let waitingForConfirmation=false;
    try {
      if (bound) data.external=bound.ticket;
      else if (track.value) data.track = {revision: session.media.revision, index: Number(track.value), ...scriptPayload(),
        ...(audioSelected() ? {dialogue: dialogue.checked,...(!mixedLabel.hidden&&mixedTrack.checked?{mixed:true}:{})} : {})};
      else if (typed.checked) data.text = JSON.stringify(splitLines.checked && !lineMode.hidden ?
        Object.fromEntries(textRows(line.value)) : {line_1:line.value});
      else {
        const plain=/\.txt$/i.test(chosen.name);
        let raw=encodings.get(chosen)?.text;
        if(raw==null){
          const bytes=await chosen.arrayBuffer();
          try{
            raw=new TextDecoder("utf-8", {fatal:true}).decode(bytes);
            if(raw.includes("\0"))throw new Error();
          }catch{
            if(plain){
              encodings.set(chosen,{bytes,code:"",text:null});
              showEncoding();
            }
            sourceWarning(plain?(de?saidGermanCopy["project-start.not_readable_utf_8_choose_the_encoding_and_check_the"]:"Not readable UTF-8. Choose the encoding and check the preview."):
              (de?saidGermanCopy["project-start.save_json_as_utf_8_and_select_it_again_"]:"Save JSON as UTF-8 and select it again."));
            return;
          }
        }
        if(plain && !raw.trim()){
          sourceWarning(de?saidGermanCopy["project-start.the_txt_file_contains_no_dialogue_choose_another_fil"]:
            "The TXT file contains no dialogue. Choose another file or enter text.");
          return;
        }
        data.text=plain?JSON.stringify(Object.fromEntries(textRows(raw))):raw;
      }
      // A retry after an interrupted response must refer to the same import.
      if(session.locations){
        if(!libraryChoice.value || libraryChoice.selectedOptions[0]?.disabled){
          libraryPanel.open=true;
          libraryChoice.focus();
          return;
        }
        data.location=libraryChoice.value;
      }
      const payload=JSON.stringify(data);
      if(attempt?.payload!==payload)attempt=await importAttempt(payload);
      data.import_id=attempt.id;
      waitingForConfirmation=true;
      pausing=false;
      pauseBook.disabled=false;
      bookRun.hidden=!((medium.value==="audiobook"||captionsOnly()||videoVoice() && videoRow()) && audioSelected());
      if(!bookRun.hidden){
        error.textContent="";
        bookStatus.textContent=de?saidGermanCopy["project-start.checking_recording_and_saved_sections_"]:"Checking recording and saved sections …";
      }
      const updated=await confirm(data,undefined,id=>{
        if(audition && (audition.hasTake || audition.reference)){
          projectTakes.set(id,audition);
          if(localDrafts.get(auditionKey)===audition)localDrafts.delete(auditionKey);
        }
      },progress=>{
        const position=[Math.floor(progress.seconds/3600),Math.floor(progress.seconds/60)%60,progress.seconds%60]
          .map(n=>String(n).padStart(2,"0")).join(":");
        bookStatus.textContent=(de?saidGermanCopy["project-start.saved_through_"]:"Saved through ")+position+" · "+
          (de?saidGermanCopy["project-start.section_"]:"Section ")+progress.sections;
        if(!panel.isConnected || pausing){
          error.textContent=bookStatus.textContent+(de?saidGermanCopy["project-start._start_again_to_resume_"]:". Start again to resume.");
          submit.textContent=captionsOnly()?(de?"Untertitel fortsetzen":"Resume subtitles"):de?saidGermanCopy["project-start.resume_audiobook"]:"Resume audiobook";
          return false;
        }
        return true;
      });
      if(updated===null)return;
      try {if(attempt.key)sessionStorage.removeItem(attempt.key);} catch {}
      attempt=null;
      if(updated && scopes.size) pendingStarts.set(updated,scopes);
      if(data.track?.script && session.draft_scope){
        try{sessionStorage.removeItem(scriptStore());}catch{}
      }
      drafts.delete(session);
    } catch (reason) {
      const key = reason.body?.error;
      if(waitingForConfirmation && !key && !reason.status){
        error.textContent=de?
          saidGermanCopy["project-start.no_confirmation_received_retry_create_project_withou"]:
          "No confirmation received. Retry Create project without changing the form. SAID checks this session for the completed import.";
        error.focus();
        return;
      }
      if(key==="externalChanged"){
        error.textContent=de?saidGermanCopy["project-start.source_changed_or_preview_expired_choose_the_folder_"]:
          "Source changed or preview expired. Choose the folder and check the preview again.";
        error.focus();
        return;
      }
      const specific={
        scriptInvalid:de?"Prüfe Zeiten, Rollen und Sprechtexte im Video.":"Check the video times, speakers and lines.",
        externalEpisode:de?saidGermanCopy["project-start.one_episode_per_project_check_season_and_episode_"]:"One episode per project. Check season and episode.",
        externalDirection:de?saidGermanCopy["project-start.match_source_and_first_target_to_the_two_project_lan"]:"Match source and first target to the two project lanes.",
        externalLocale:de?saidGermanCopy["project-start.include_the_reference_language_as_a_target_"]:"Include the reference language as a target.",
        externalLimit:de?saidGermanCopy["project-start.split_selection_up_to_16_files_20_000_entries_and_8_"]:"Split selection. Up to 16 files, 20,000 entries and 8 MiB project text.",
        externalPair:de?saidGermanCopy["project-start.check_the_reference_match_and_language_"]:"Check the reference match and language.",
        externalDuplicate:de?saidGermanCopy["project-start.select_identical_files_only_once_"]:"Select identical files only once.",
        importConflict:de?saidGermanCopy["project-start.this_request_no_longer_matches_the_selection_check_e"]:"This request no longer matches the selection. Check existing projects first.",
        sourceJSON:de?saidGermanCopy["project-start.invalid_json_use_utf_8_with_text_ids_and_text_values"]:"Invalid JSON. Use UTF-8 with text IDs and text values.",
        sourceEmpty:de?saidGermanCopy["project-start.the_json_file_has_no_dialogue_lines_"]:"The JSON file has no dialogue lines.",
        sourceBlank:de?saidGermanCopy["project-start.a_dialogue_line_is_empty_or_contains_only_whitespace"]:
          "A dialogue line is empty or contains only whitespace. Fill it in a copy of the JSON file and select the copy.",
        sourceIDs:de?saidGermanCopy["project-start.duplicate_text_id_use_a_unique_id_for_each_line_"]:"Duplicate text ID. Use a unique ID for each line.",
        decoderMissing:de?saidGermanCopy["project-start.ffmpeg_missing_set_up_ffmpeg_locally_or_choose_json_"]:"FFmpeg missing. Set up FFmpeg locally or choose JSON.",
        mediaChanged:session.media_picker?(de?saidGermanCopy["project-start.the_file_changed_or_was_replaced_choose_the_file_aga"]:"The file changed or was replaced. Choose the file again and check the track."):
          (de?saidGermanCopy["project-start.media_changed_reopen_the_session_with_the_current_fi"]:"Media changed. Reopen the session with the current file or choose TXT or JSON."),
        gameVideo:de?"Wähle ein Spielvideo mit Tonspur (MKV, MP4, MOV, WebM oder Bink).":"Choose a game video with audio (MKV, MP4, MOV, WebM or Bink).",
        mediaInvalid:de?saidGermanCopy["project-start.unreadable_track_check_the_format_and_local_decoder_"]:"Unreadable track. Check the format and local decoder or choose JSON.",
        profileChanged:de?saidGermanCopy["project-start.the_profile_changed_select_the_evidence_again_"]:"The profile changed. Select the evidence again."
      };
      const detail=reason instanceof TypeError && !track.value && chosen && !typed.checked && !data.text ?
        (de?saidGermanCopy["project-start.file_cannot_be_read_as_utf_8_"]:"File cannot be read as UTF-8."):specific[key];
      if(detail){
        if(key==="mediaChanged" && session.media_picker)mediaRefresh.hidden=false;
        const field=key==="profileChanged"?evidence:track.value?track:file;
        const message=el("small",{className:"source-problem",role:"alert",tabIndex:-1},detail);
        if(field===file){file.value="";file.dispatchEvent(new Event("change",{bubbles:true}));}
        field.after(message);
        error.textContent="";
        message.focus();
        return;
      }
      if(key==="dialogueModel"){
        error.textContent=de?"Dialogtrennung noch nicht bereit. Modellstatus und Downloads prüfen und danach erneut starten.":"Dialogue separation is not ready. Check models and downloads, then retry.";
        error.focus();
        return;
      }
      if(key==="bookRead"){
        error.textContent=de?saidGermanCopy["project-start.section_not_confirmed_check_the_recording_ffmpeg_and"]:
          "Section not confirmed. Check the recording, FFmpeg and recognizer. Start again to resume after the last saved section.";
        if (/\.(bik2?|bk2)$/i.test(session.media?.name || "")) {
          error.textContent += de
            ? " Bei Bink müssen FFmpeg und FFprobe die Tonspur lesen können. Falls nötig, setze SAID_BINK_TOOLS vor dem Start auf den Ordner mit beiden Programmen."
            : " For Bink, FFmpeg and FFprobe must support the audio track. If needed, set SAID_BINK_TOOLS to the folder containing both programs before launch.";
        }
        error.focus();
        return;
      }
      error.textContent = speechModels?.parakeet && key==="audioModel" ? (de?
        saidGermanCopy["project-start.check_the_local_model_folders_and_runtime_for_parake"] :
        "Check the local model folders and runtime for Parakeet v3 and Faster Whisper.") : t(reason.status === 409 ? "project_locked" :
        ["mediaInvalid", "audioInvalid", "audioModel", "audioEmpty", "audioHint"].includes(key) ? key : "startInvalid");
      error.focus();
    } finally {
      bookRun.hidden=creating.hidden=true;
      inputs.disabled = busy = false;
    }
  }

  // A new File object is a new selection even when its basename matches.
  // Keep unattached edits inspectable across project creations in this tab.
  if(!pendingAuditions.has(session))pendingAuditions.set(session,{takes:new Map(),sequence:0});
  const pending=pendingAuditions.get(session),localDrafts=pending.takes;
  function localTakeKey() {
    const chosen=!track.value && !typed.checked && file.files[0];
    if(chosen && !fileKeys.has(chosen)) fileKeys.set(chosen,crypto.randomUUID());
    return JSON.stringify([selectedProject(),source.value.trim(),target.value.trim(),extraCodes(),catalog,
      disc && !disc.panel.hidden?disc.read():null,session.media?.revision,track.value,scriptPayload(),
      folderSources.get(file)?.ticket,typed.checked?[line.value,!lineMode.hidden && splitLines.checked]:null,chosen?[fileKeys.get(chosen),encodings.get(chosen)?.code]:null]);
  }
  const takeOpen=button([icon("takes"),()=>de?saidGermanCopy["project-start.take_editor_wav_and_effects"]:"Take editor · WAV and effects"],()=>{
    if(!session.sound_studio || !medium.value) return;
    const kind=localTakeKey();
    const take=localDraft(kind);
    openAudition(takeOpen,take,request,t,()=>localTakeKey()===kind,
      message=>{error.textContent=message;error.focus();},()=>{
        // Native dialog close may arrive after the next source change.
        if(!take.hasTake && !take.reference && !take.noGameFx && localDrafts.get(kind)===take)localDrafts.delete(kind);
        showOtherTakes();
      });
  },{hidden:true,className:"local-take-open"});
  let openSound;
  function localDraft(kind) {
    if(!localDrafts.has(kind)) {
      const language=[source.value,target.value].filter(Boolean).join(" → ");
      const name=track.value?session.media?.name:!typed.checked && file.files[0]?.name;
      const title=["#"+(++pending.sequence),work.value.trim(),edition.value.trim(),
        season.value && "S"+season.value,episode.value && "E"+episode.value,language,name].filter(Boolean).join(" · ");
      localDrafts.set(kind,{index:{},title});
    }
    return localDrafts.get(kind);
  }
  const otherList=el("div",{className:"stack"});
  const otherCount=el("small");
  const others=el("details",{className:"other-auditions",hidden:true},
    el("summary",{},icon("takes"),()=>de?saidGermanCopy["project-start.other_auditions_in_this_tab"]:"Other auditions in this tab"," · ",otherCount),
    el("small",{},()=>de?saidGermanCopy["project-start.open_to_listen_or_save_these_edits_are_not_attached_"]:
      "Open to listen or save. These edits are not attached to the new project. Reloading loses unsaved edits."),
    otherList);
  function showOtherTakes(){
    if(!session.sound_studio || !localDrafts.size){others.hidden=true;return;}
    const current=localTakeKey();
    const available=[...localDrafts].filter(([key,item])=>key!==current && item.hasTake);
    others.hidden=!available.length;
    otherCount.textContent=String(available.length);
    if(available.length===otherList.childElementCount &&
       available.every(([,item],i)=>otherList.children[i].audition===item))return;
    otherList.replaceChildren(...available.map(([key,item])=>{
      const open=button([icon("takes"),item.title],()=>openAudition(open,item,request,t,
        ()=>localDrafts.get(key)===item,
        message=>{error.textContent=message;error.focus();},showOtherTakes,item.title));
      open.audition=item;
      return open;
    }));
  }
  const sound=button([icon("brand"),()=>de?saidGermanCopy["project-start.sound_studio_effects_or_separation"]:"Sound studio · Effects or separation"],async()=>{
    sound.disabled=true;
    try {
      const kind=localTakeKey(), route=location.hash;
      const {soundStudio}=await import("./sound-studio.js");
      if(sound.isConnected && route===location.hash && kind===localTakeKey()) {
        openSound??=soundStudio(request,{referenceTarget:()=>{
          const key=localTakeKey();
          return ref=>{
            if(!sound.isConnected || route!==location.hash || key!==localTakeKey()) return false;
            localDraft(key).reference=ref;
            return true;
          };
        }});
        sound.disabled=false;
        sound.focus({preventScroll:true});
        openSound();
      }
    } catch {
      error.textContent=de?saidGermanCopy["project-start.sound_studio_could_not_load_"]:"Sound studio could not load.";
      error.focus();
    } finally {sound.disabled=false;}
  },{hidden:true,className:"sound-open"});
  const printFiles=new Map();
  function helpPrint(kind,formats){
    const text=kind==="manga"?(de?saidGermanCopy["project-start.new_image_pages_read_right_to_left_"]:"New image pages read right to left. "):
      kind==="picturebook"?(de?saidGermanCopy["project-start.image_only_pages_and_illustrated_epubs_are_supported"]:"Image-only pages and illustrated EPUBs are supported. "):"";
    return el("small",{},text+formats.replaceAll(",",", ")+(de?saidGermanCopy["project-start._up_to_32_mib"]:" · up to 32 MiB"));
  }
  const printStart=el("section",{className:"stack print-start",hidden:true});
  const audioBookHint=el("p",{className:"audiobook-hint",hidden:true},()=>de?
    saidGermanCopy["project-start.choose_a_manuscript_or_a_complete_recording_said_spl"]:
    "Choose a manuscript or a complete recording. SAID splits long recordings and saves each section. To resume, select the same file, track, language and recognizer.");
  const libraryChoice=el("select",{name:"project-location"});
  const locationNote=el("small",{role:"status"});
  const locationButton=button(()=>de?saidGermanCopy["project-start.choose_folder"]:"Choose folder",()=>changeLibrary("pick"));
  const setLibrary=button(()=>de?saidGermanCopy["project-start.make_default"]:"Make default",()=>changeLibrary("default"));
  const libraryPanel=el("details",{hidden:!session.locations},
    el("summary",{},()=>de?saidGermanCopy["project-start.storage_location"]:"Storage location"),
    field(()=>de?saidGermanCopy["project-start.project_library"]:"Project library",libraryChoice),
    el("div",{className:"row"},locationButton,setLibrary),
    el("small",{},()=>de?saidGermanCopy["project-start.said_projects_is_created_in_the_chosen_folder_the_de"]:"SAID-Projects is created in the chosen folder. The default applies to new projects."),
    locationNote);
  const versions=el("div",{className:"stack"});
  const rescueNote=el("small",{role:"status"});
  const rescue=el("details",{className:"project-rescue",hidden:!!session.paired_device},
    el("summary",{},()=>de?"Projektsicherung wiederherstellen":"Restore project backup"),
    el("p",{},()=>de?"Auch wenn das Projekt nicht mehr öffnet. Wähle oben den bisherigen Speicherort und unten einen Stand. SAID legt eine separate Kopie an.":
      "Even if a project no longer opens, choose its library above and a backup below. SAID restores a separate copy."),
    rescueNote,versions);
  libraryPanel.append(rescue);
  let generation=0;
  async function browseBackups(offset=0){
    const id=libraryChoice.value, stamp=++generation;
    versions.replaceChildren();
    rescueNote.textContent=de?"Sicherungen suchen …":"Finding backups …";
    try{
      const data=await request("/api/project-locations",{action:"catalog",id,offset});
      if(!rescue.isConnected || stamp!==generation || libraryChoice.value!==id)return;
      rescueNote.textContent=data.failed?(de?"Einige Einträge waren nicht lesbar.":"Some entries could not be read."):
        data.items.length?"":de?"Keine Projektsicherungen gefunden.":"No project backups found.";
      for(const row of data.items){
        const name=row.owner.replace(/--[a-f0-9]{32}$/,"");
        const restore=button(()=>de?"Zielordner für Kopie wählen":"Choose destination for copy",async()=>{
          if(stamp!==generation || id!==libraryChoice.value)return;
          versions.inert=true;
          try{
            const answer=await request("/api/project-locations",{action:"rescue",id,owner:row.owner,pin:row.pin});
            rescueNote.textContent=answer.cancelled?(de?"Abgebrochen.":"Cancelled."):
              answer.count+(de?" Dateien als Kopie wiederhergestellt.":" files restored as a copy.");
          }catch{
            rescueNote.textContent=de?"Kopie fehlgeschlagen. Prüfe Speicherplatz und Sicherung und wähle einen leeren Zielordner.":
              "Copy failed. Check free space and the backup, then choose an empty folder.";
          }finally{versions.inert=false;rescueNote.scrollIntoView({block:"nearest"});}
        });
        versions.append(el("div",{className:"row"},el("strong",{},name),
          el("small",{},new Date(row.time*1000).toLocaleString()+" · "+row.pin.slice(0,10)),restore));
      }
      if(offset)versions.append(button(()=>de?"Zurück":"Previous",()=>browseBackups(offset-25)));
      if(data.more)versions.append(button(()=>de?"Weitere Sicherungen":"More backups",()=>browseBackups(offset+25)));
    }catch{
      if(stamp===generation)rescueNote.textContent=de?"Speicherort nicht erreichbar. Zum erneuten Prüfen wieder aufklappen.":
        "Library unavailable. Close and reopen this section to retry.";
    }
  }
  rescue.ontoggle=()=>{if(rescue.open)browseBackups();};
  function showLibraries(info){
    if(!info)return;
    session.locations=info;
    libraryChoice.replaceChildren(...info.roots.map(r=>el("option",{value:r.id,disabled:r.offline},
      r.name+(r.id===info.default?(de?saidGermanCopy["project-start._default_"]:" (default)"):"")+(r.offline?" (offline)":""))));
    libraryChoice.value=info.selected||info.default;
    if(rescue.open)browseBackups();
    libraryChoice.title=libraryChoice.selectedOptions[0]?.textContent||"";
    if(info.unindexed){
      libraryPanel.open=true;
      locationNote.textContent=de?saidGermanCopy["project-start.incomplete_project_index_check_storage_and_permissio"]:"Incomplete project index. Check storage and permissions.";
    }
    if(info.failed||libraryChoice.selectedOptions[0]?.disabled){
      libraryPanel.open=true;
      locationNote.textContent=de?saidGermanCopy["project-start.storage_unavailable_check_your_drive_and_settings_"]:"Storage unavailable. Check your drive and settings.";
    }
  }
  async function changeLibrary(action){
    const previous=libraryChoice.value;
    locationButton.disabled=setLibrary.disabled=libraryChoice.disabled=true;
    try{
      const answer=await request("/api/project-locations",action==="pick"?{action}:{action,id:previous});
      locationNote.textContent="";
      showLibraries(answer);
      if(answer.restart)locationNote.textContent=de?"Bibliothek wieder verbunden. Starte SAID neu, um die Titel zu sehen.":"Library reconnected. Restart SAID to see its titles.";
      if(action==="pick"&&!answer.selected)libraryChoice.value=previous;
      if(action==="default")locationNote.textContent=de?saidGermanCopy["project-start.default_saved_"]:"Default saved.";
    }catch{
      locationNote.textContent=de?saidGermanCopy["project-start.choose_a_writable_folder_without_another_said_projec"]:"Choose a writable folder without another SAID-Projects library.";
    }finally{locationButton.disabled=setLibrary.disabled=libraryChoice.disabled=false;}
  }
  libraryChoice.onchange=()=>{if(rescue.open)browseBackups();libraryChoice.title=libraryChoice.selectedOptions[0]?.textContent||"";locationNote.textContent="";};
  showLibraries(session.locations);
  const otherLanguages=el("details",{className:"more-languages"},
    el("summary",{},()=>de?saidGermanCopy["project-start.more_target_languages"]:"More target languages"),
    field(()=>de?saidGermanCopy["project-start.separate_languages_with_commas"]:"Separate languages with commas",extra),
    el("small",{},()=>de?saidGermanCopy["project-start.for_example_fr_it_es_each_language_keeps_its_own_pro"]:
      "For example fr, it, es. Each language keeps its own progress."));
  const gameQuick=el("section",{className:"game-quick stack",hidden:true},
    el("strong",{},()=>de?"Was möchtest du im Spiel ändern?":"What would you like to change in the game?"),
    el("div",{className:"row"},...[
      ["dub","Stimmen","Voices"],["sync","Stimmen und Untertitel","Voices and subtitles"],
      ["captions","Nur Untertitel","Subtitles only"],["menus","Nur Spieltexte","Game text only"],["text","Texte und Bilder","Text and images"]
    ].map(([key,title,en])=>button(()=>de?title:en,()=>plan.choose(key),{value:key}))),
    folder && button(()=>de?"Vorhandene Übersetzung korrigieren":"Revise an existing translation",()=>{
      plan.choose("menus");
      folder.panel.open=true;
      folder.panel.scrollIntoView({block:"center"});
      folder.panel.querySelector(".external-pick:not([hidden])")?.focus();
    },{className:"revise-game"}),
    el("small",{className:"game-source-hint"}));
  const videoQuick=el("section",{className:"video-quick stack",hidden:true},
    el("strong",{},()=>de?"Was möchtest du im Video machen?":"What would you like to do with the video?"),
    el("small",{},()=>de?"Auch für Dokus, Reportagen und Aufnahmen von Visual Novels. Für mehrere Fassungen „Weitere Zielsprachen“ öffnen.":"Includes documentaries, reports and visual novel recordings. Open More target languages for multiple versions."),
    el("div",{className:"row"},...[
      ["dub","Stimmen ersetzen","Dub voices"],["voice","Stumme Stellen vertonen","Voice silent scenes"],
      ["both","Beides","Both"],["captions","Nur Untertitel","Subtitles only"]
    ].map(([key,title,en])=>button(()=>de?title:en,()=>{
      plan.choose(key==="both"?{goals:["dub","voice"]}:key);
      goals.open=false;
      if(key==="voice" || key==="both")otherLanguages.open=true;
      if(key==="voice" && videoRow() && !track.value && !typed.checked && !file.files.length && !folderSources.has(file)){
        track.value=String(videoRow().index);track.onchange();updateSteps();
      }
    },{value:key}))),el("small",{className:"video-help"}));
  const regular = el("fieldset", {className: "stack"},
    audioBookHint,draftHint,videoQuick,disc?.panel,gameQuick,mismatch,folder?.panel, gameLink, portLink, status,
    session.speech_missing?.length ? el("small",{className:"missing-asr"},()=> (de?saidGermanCopy["project-start.speech_recognition_needs_"]:"Speech recognition needs: ")+session.speech_missing.join(", ")+
      (de?saidGermanCopy["project-start._see_docs_install_md_text_import_remains_available_"]:". See docs/install.md. Text import remains available.")):null,
    picker,proof,
    el("div", {className: "alpha-start-fields"}, field(c("startWork"), work), field(c("startEdition"), edition)),
    series, el("small", {}, c("startHint")),
    el("div",{className:"row start-audio"},sound,takeOpen),others,
    goals, videoConflict, captionHelp, el("h3",{className:"source-heading"},icon("text"),()=>de?saidGermanCopy["project-start.source"]:"Source"),inventory, scriptPanel, manual,
    el("h3",{},icon("swap"),()=>de?saidGermanCopy["project-start.languages"]:"Languages"),languages,
    el("div", {className: "language-pair"}, field(()=>de?saidGermanCopy["project-start.original_language"]:"Original language", source),
      button(icon("swap"), () => {
        [source.value, target.value] = [target.value, source.value];
        showDirection();
        updateSteps();
        source.focus();
      }, {"aria-label": c("swapLanguages"), title: c("swapLanguages")}),
      field(()=>de?saidGermanCopy["project-start.target_language"]:"Target language", target)),
    otherLanguages,languageWarning,suggestions,
    direction, routeHint, submit);
  const typeButtons=mediaChoices([...medium.options].slice(1).map(o=>[o.value,()=>o.value==="film"&&["de","en"].includes(document.documentElement.lang)?"Film / Video":o.value==="picturebook"?(de?saidGermanCopy["project-start.picture_book"]:"Picture book"):o.textContent]),
    c("startMedium"),id=>{
      if(medium.value!==id){medium.value=id;medium.onchange();}
    });
  typeButtons.classList.add("start-types");
  medium.className="sr-only";
  medium.tabIndex=-1;
  medium.addEventListener("invalid",e=>{e.preventDefault();typeButtons.firstElementChild.focus();error.textContent=t("startChoose");});
  // Creating another project replaces the form, but not this session's local mod edits.
  const cached=modEditors.get(session);
  cached?.events.abort();
  const mods=cached?.mods??modWorkspace(request,(a,b)=>de?a:b);
  const events=new AbortController();
  modEditors.set(session,{mods,events});
  mods.hidden=true;
  const batch=session.model_setup?gameVoiceBatch(request,(a,b)=>de?a:b):null;
  if(batch)batch.hidden=true;
  for(const tool of [mods,batch].filter(Boolean)){
    const options={signal:events.signal};
    // Independent tools in the project form should never submit a new project.
    tool.addEventListener("keydown",event=>{
      if(event.key==="Enter"&&event.target.matches("input:is([type=text],[type=search])"))event.preventDefault();
    },options);
    for(const name of ["input","change"])tool.addEventListener(name,event=>event.stopPropagation(),options);
    tool.addEventListener("toggle",()=>{
      const other=tool===mods?batch:mods;
      if(tool.open&&other)other.open=false;
      if(!tool.open)for(const player of tool.querySelectorAll("audio"))player.pause();
    },options);
  }
  const inputs=el("fieldset",{className:"stack"},
    el("div",{className:"sr-only"},field(c("startMedium"),medium)),typeButtons,library,libraryPanel,printStart,regular,mods,batch);
  function invalid(node,message){
    node.setCustomValidity(message);
    node.reportValidity();
    node.setCustomValidity("");
  }

  // This navigation reads the form, never creates a project or selects a source.
  const sourceTarget=()=>pendingGameText() || (folderSources.has(file)?(folder.panel.open=true,folder.clear):track.value ? audioSelected() && !dialogue.checked ? dialogue : track :
    typed.checked ? line : file.files.length ? file : !inventory.hidden && track.options.length>1 ? track : !inventory.hidden && session.media_picker ? mediaPicker : typed);
  const steps=[
    ["projects",()=>de?saidGermanCopy["project-start.title"]:"Title",()=>medium.value ? work : typeButtons.firstElementChild],
    ["layers",()=>de?saidGermanCopy["project-start.goals"]:"Goals",()=>{goals.open=true;return goals.querySelector("summary");}],
    ["text",()=>de?saidGermanCopy["project-start.source_2"]:"Source",sourceTarget],
    ["swap",()=>de?saidGermanCopy["project-start.languages"]:"Languages",()=>source.validity.valid && !target.validity.valid ? target : source]
  ];
  const links=steps.map(([symbol,title,resolve])=>{
    const value=el("small");
    const link=button([icon(symbol),el("span",{},title),value],()=>{
      const node=resolve();
      node.focus({preventScroll:true});
      node.scrollIntoView({block:"center"});
    });
    return {link,value,title};
  });
  const contextLabel=el("small",{className:"draft-context"});
  const stepsBar=el("div",{className:"start-steps",role:"group","aria-label":()=>de?saidGermanCopy["project-start.jump_to_setup_section"]:"Jump to setup section"},
    contextLabel,links.map(item=>item.link));
  function updateSteps(){
    mismatch.hidden=true;
    showOtherTakes();
    const snapshot=plan.read();
    const tasks=snapshot.tasks?.length||0;
    const goalCount=tasks+snapshot.goals.length;
    videoQuick.hidden=!["film","episode"].includes(medium.value);
    const wantsVoice=snapshot.goals.includes("voice");
    for(const choice of videoQuick.querySelectorAll("button")){
      const keys=choice.value==="both"?["voice","dub"]:[choice.value==="captions"?"subtitles":choice.value];
      choice.setAttribute("aria-pressed",String(keys.length===snapshot.goals.length && keys.every(k=>snapshot.goals.includes(k))));
    }
    videoQuick.querySelector(".video-help").textContent=!wantsVoice?"":
      snapshot.goals.includes("dub")?(de?"Wähle die Dialog- oder Untertitelspur und ergänze darunter eigene Zeilen. Du bestimmst, welche Stellen eine Stimme bekommen.":"Select a dialogue or subtitle track, then add your lines below. You choose which parts to voice."):
      (de?"Wähle unter Vorlage dein Video und dann eigene Sprecherzeilen oder eine Untertitelspur. Du bestimmst, welche Stellen eine Stimme bekommen.":"Choose a video under Source, then timed voice lines or a subtitle track. You choose which parts to voice.");
    const hint=gameQuick.querySelector(".game-source-hint");
    const textMode=!tasks && snapshot.goals.length===1 && snapshot.goals[0]==="text";
    const captionsMode=!tasks && captionsOnly();
    const noVoice=textMode || captionsMode || (!tasks && snapshot.goals.length>0 &&
      snapshot.goals.every(key=>!["dub","voice"].includes(key)));
    sound.hidden=takeOpen.hidden=!session.sound_studio || !medium.value || noVoice;
    panel.querySelector(".start-models").hidden=noVoice;
    panel.querySelector(".start-models").nextElementSibling.hidden=noVoice && !audioSelected();
    const missing=regular.querySelector(".missing-asr");
    if(missing)missing.hidden=wantsVoice && !audioSelected() || textMode || !!folderSources.get(file) || (captionsMode && !audioSelected());
    if(textMode)hint.textContent=de?
      "Spielordner wählen und die Vorschau prüfen. Für Menüs und Dialogtexte brauchst du kein Sprachmodell.":
      "Choose the game folder and review the preview. Menus and dialogue text need no speech model.";
    else if(captionsMode)hint.textContent=de?
      "Vorhandene Untertitel im Spielordner wählen. Nur für Sprache aus einem Video brauchst du Spracherkennung.":
      "Choose existing subtitles in the game folder. Only spoken audio needs speech recognition.";
    else hint.textContent=de?
      "Spielordner wählen. Du kannst die Dateien prüfen, bevor du Sprachmodelle einrichtest.":
      "Choose your game folder. You can inspect files before setting up speech models.";
    const goalNames=snapshot.goals.map(plan.goalLabel);
    if(tasks) goalNames.push(tasks+(de?saidGermanCopy["project-start._tasks"]:" tasks"));
    mods.hidden=medium.value!=="game";
    if(mods.hidden)mods.open=false;
    if(batch){
      batch.hidden=medium.value!=="game" || noVoice;
      if(batch.hidden)batch.open=false;
    }
    regular.classList.toggle("voice-focus",medium.value==="game" && !game.value && plan.read().goals.join()==="dub");
    gameQuick.hidden=medium.value!=="game" || !!game.value || (!session.disc_picker && !folder) || goals.open;
    for(const choice of gameQuick.querySelectorAll("button[value]")){
      const preset=plan.node.querySelector('button[name="'+choice.value+'"]');
      choice.hidden=!preset || preset.hidden;
      choice.setAttribute("aria-pressed",preset?.getAttribute("aria-pressed")||"false");
    }
    goalHint.textContent=goalNames.join(" · ");
    contextLabel.textContent=(de?saidGermanCopy["project-start.new_draft"]:"New draft")+(work.value.trim()?" · "+work.value.trim():"");
    if(evidence.value){
      const selected=choices[evidence.selectedIndex-1];
      if(selected) status.textContent=[t("startSelected"),selected.work,edition.value.trim()?
        (selected.edition ? (selected.evidence.startsWith("Bible · ") ? (de?saidGermanCopy["project-start.bible_edition"]:"Bible edition") : (de?saidGermanCopy["project-start.profile_edition"]:"Profile edition")):(de?saidGermanCopy["project-start.manual_edition"]:"Manual edition"))+" · "+edition.value.trim():
        (de?saidGermanCopy["project-start.edition_pending"]:"Edition pending")].join(" · ");
    }
    const sourceInfo=(!scriptPanel.hidden && scriptRows().length?(de?"Sprecherzeilen":"Voice lines")+" · "+scriptRows().length:null) || folderSources.get(file)?.name || (pendingGameText()?(de?"Vorschau prüfen":"Review preview"):null) || (track.value ? audioSelected() && !dialogue.checked ? "" : "#"+track.value :
      typed.checked ? line.value.trim() && (de?saidGermanCopy["project-start.typed_text"]:"Typed text") : file.files[0]?.name);
    const values=[medium.value && work.value.trim(),goalCount ? String(goalCount)+(de?saidGermanCopy["project-start._selected"]:" selected") :
      snapshot.defaults ? (de?saidGermanCopy["project-start.defaults"]:"Defaults") : "",sourceInfo,
      source.validity.valid && target.validity.valid ? direction.textContent : ""];
    links.forEach(({link,title,value},i)=>{
      const text=values[i] || (de?saidGermanCopy["project-start.pending"]:"Pending");
      value.textContent=text;
      link.title=title()+" · "+text;
      link.setAttribute("aria-description",text);
      link.classList.toggle("filled",!!values[i] && !(i===2 && pendingGameText()));
    });
  }
  inputs.addEventListener("input",()=>{inputs.querySelector(".source-problem")?.remove();updateSteps();});
  inputs.addEventListener("change",updateSteps);
  goals.addEventListener("goalchange",updateSteps);
  goals.addEventListener("toggle",updateSteps);
  inputs.addEventListener("invalid",event=>{
    for(let node=event.target.parentElement;node && node!==inputs;node=node.parentElement)
      if(node.tagName==="DETAILS") node.open=true;
  },true);
  const creating=el("progress",{hidden:true,"aria-label":c("startNew")});
  const panel = el("form", {className: "panel stack alpha-start browser-start", onsubmit: create},
    el("h2", {}, icon("projects"),()=>document.documentElement.lang==="de"?saidGermanCopy["project-start.new_project"]:document.documentElement.lang==="en"?"New project":t("startNew")), stepsBar,inputs, creating, bookRun, error,
    el("details",{className:"start-models"},el("summary",{},()=>de?saidGermanCopy["project-start.local_speech_models"]:"Local speech models"),
      models),el("a", {href: "#/models"}, c("models")));
  panel.addEventListener("catalog",async({detail:item})=>{
    const held=scopes.get(JSON.stringify([item.medium,""]));
    if (busy || folderSources.has(file) || (held && folderSources.has(held.file)) || disc?.read() || work.value || game.value || track.value || edition.value || season.value || episode.value ||
        line.value || file.files.length || held?.values.some(Boolean) || held?.file.files.length) {
      error.textContent=de? saidGermanCopy["project-start.existing_draft_kept_title_not_replaced_"] : "Existing draft kept. Title not replaced.";
      error.focus();
      return;
    }
    medium.value=item.medium;
    if(item.startOnly){medium.onchange();typeButtons.querySelector('[aria-pressed=true]')?.focus();return;}
    const pending=lookup(true), ticket=revision;
    await pending;
    if (ticket!==revision || work.value || edition.value || busy || disc?.read()) return;
    autoFields={work:item.work,edition:item.edition};
    work.value=item.work;
    edition.value=item.edition;
    plan.suggest(item.profile);
    setCatalogue(item.ref);
    updateSteps();
    (series.hidden ? work : season).focus();
  });
  for (const row of session.workspaces.filter(row => row.kind === "review"))
    panel.append(el("a", {href: "#/p/" + row.id + "/inbox"}, c("alphaOpenPreview"), " · ", row.label));
  lookup();
  let lastLocale = document.documentElement.lang;
  panel.relabel = () => {
    if(lastLocale===document.documentElement.lang)return;
    lastLocale=document.documentElement.lang;
    de=lastLocale==="de";
    if(printTypes[medium.value]){lookup();return;}
    plan.setMedium(medium.value);
    showDirection();
    showLineMode();
    showEncoding();
    updateSteps();
  };
  panel.addEventListener("model.status", () => request("/api/model-setup").then(({models: installed}) => {
    speechModels=installed;
    showSpeechRoute();
    models.replaceChildren(...speechIds(installed).map(name => el("span", {},
      ()=>speechName(t,name,installed), " · ", ()=>speechStatus(t,name,installed[name]), " ")));
  }).catch(() => { models.textContent = t("alphaUnmeasured"); }));
  return panel;
}

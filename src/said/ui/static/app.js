import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {bindDraftSession, draftsPending, button, downloadJSON, copyFor, el, icon, localize, soundRibbon, pageTail} from "./dom.js";
import {openMix} from "./game-mix.js";
import {shareClip,deviceLink} from "./share-clip.js";
import {audioPage,signal,soundOptions} from "./feedback.js";
import {detailView} from "./inbox.js";
import {progressView,projectMeter,sampleReviews,shelfProgress,dubReview} from "./progress.js";
import {modelSetupView, modelInventory, speechIds, speechName} from "./model-setup.js";
import {dash2Panel} from "./dash2.js";
import {projectStart,printTypes,mediaMarkers,projectAudition,hasProjectTake,recordingDesk} from "./project-start.js";
import {bibleView, bibleMatches, bibleDrafts} from "./bible.js";
import {gamesView} from "./games.js";
import {textEditor,dialogueBackup,canEditText,dialogueMatches,textDrafts,visitText} from "./text-editor.js";
import {addonManager} from "./addon-manager.js";
import {capabilityView} from "./capabilities.js";
import {projectStorage} from "./project-storage.js";
import {formatExportControl} from "./project-format-export.js";
import {portableRestore} from "./project-portable.js";
import {gameAddons} from "./game-addons.js";
import {takesSection} from "./takes.js";
import {player} from "./audio.js";
import {quickAudio} from "./quick-audio.js";

const dom = id => document.getElementById(id);
const main = dom("main");
import {library, editPlan, retainGoalAddons, planOf, planLabel,workPicker,voiceHint,projectMatcher,searchText} from "./project-plan.js";
const bilingual = (de,en) => document.documentElement.lang === "de" ? de : en;
function addTakeTask(ws) {
  if (!ws || ws.plan_error || (ws.read_only && !ws.sandbox)) return null;
  return {
    add:task=>planButton(ws,{...task,append:true})?.click(),
    hint:target=>voiceHint(session,ws,target)
  };
}
let switchingLanguage=null;
function planButton(ws,preset) {
  if (!ws || ws.kind !== "project" || (ws.read_only && !ws.sandbox)) return null;
  if (ws.plan_error) return el("small",{},bilingual(saidGermanCopy["app.plan_unavailable"],"Plan unavailable"));
  const label = bilingual(saidGermanCopy["app.project_goals"],"Project goals");
  const caption = () => {
    const count=(planOf(ws).goals?.length || 0)+(ws.plan?.tasks?.length || 0);
    return label+(count ? " · "+count : "");
  };
  const control = button([icon("layers"),el("span",{},caption())],()=>!switchingLanguage && editPlan(ws,session,request,()=>{
    if (route.view === "library") navigate();
    else if(route.project===ws.id) {
      for (const button of main.querySelectorAll(".plan-open")) {
        button.querySelector("span").textContent=caption();
        button.title=planLabel(ws);
      }
      main.querySelector(".project-meter")?.paint();
      main.querySelector(".plan-summary")?.replaceChildren(planLabel(ws));
      for(const node of main.querySelectorAll(".take-plan-hint")) node.dispatchEvent(new Event("planchange"));
    }
  },preset),{className:"plan-open",title:planLabel(ws)});
  return control;
}
dom("workspaces").before(el("a", {id:"title-badge", hidden:true}));
dom("jump").before(button([icon("assistant"), el("span", {id: "agent-caption"})],
  () => openAgent(), {id: "agent-links", "aria-haspopup": "dialog"}));
dom("agent-caption").dataset.copy = "agentLinks";
// Browser privacy or quota settings must never prevent navigation or startup.
const tabPreferences = new Map();
function remembered(key) {
  if (tabPreferences.has(key)) return tabPreferences.get(key);
  try { return localStorage.getItem("said." + key); }
  catch { return null; }
}
function remember(key, value) {
  try {
    localStorage.setItem("said." + key, value);
    tabPreferences.delete(key);
  } catch { tabPreferences.set(key, String(value)); }
}
const views = ["library", "progress", "inbox", "bible", "projects", "inventory", "models"];
const kinds = ["listening_ab", "adaptation_approval", "speaker_uncertain"];
let session, language, strings = {}, stream, live = false, gpu = {};
let englishFeatureCopy;
let stopProcessPanel, stopSetupModel, updateTextExport, languageUpdate = 0, streamEpoch = 0;
let route = {view: "projects"}, assistantView;
const pageSize = 50;
let queue = [], view, selected, cardRenderVersion, dirty = false, blockers = 0, filter = "", pending = false;
let cursor = 0, nextCursor = null, pageRequest, interactiveCardRead;
let generation = 0, listUpdate = 0, cardUpdate = 0, timer, progressUpdate = 0;
const t = key => strings[key] || key;
const copy = copyFor(t);
const link = (screen, id = route.project, card) => {
  if (screen === "library" || screen === "models" || screen === "inventory") return "#/" + screen;
  if (id && screen !== "projects") return "#/p/" + id + "/" + screen + (card ? "/" + card : "");
  return "#/projects";
};
const base = id => "/api/workspaces/" + id;

let sessionChanged=false;
function activeSamples(sandbox){
  const drafts=sampleDrafts.get(sandbox), samples={};
  if(!drafts) return samples;
  for(const kind of assetKinds(sandbox)){
    sandbox.samples[kind].forEach((_,index)=>{
      if(!sampleChanged(sandbox,kind,index)) return;
      // Only current editing values. The same Map holds queries and reset history.
      for(const suffix of ["",":scale",":frame",":frame:pending"]){
        const key=kind+index+suffix;
        if(drafts.has(key)) samples[key]=drafts.get(key);
      }
    });
  }
  return samples;
}
function textBackup(){
  const demos=session.workspaces.filter(ws=>sampleDraftCount(ws)>0).map(({id,label,sandbox})=>({
    id,label,takes:Object.fromEntries(takeDrafts.get(sandbox)||[]),
    samples:activeSamples(sandbox)
  }));
  for(const ws of session.workspaces){
    const edits=textDrafts(ws,session.draft_scope);
    const bible=bibleDrafts(ws.id,true);
    if(bible.length)demos.push({id:ws.id,label:ws.label,bible});
    if(edits?.size)demos.push(dialogueBackup(ws,edits));
  }
  return demos;
}
function sessionWarning(changed=false){
  if(!session || (!changed && dom("session-warning"))) return;
  dom("notice").hidden=true;
  if(changed){
    sessionChanged=true;
    stream?.close();
    live=false;
    dom("live").textContent=t("offline");
    dom("live").classList.remove("active");
  }
  const message=el("span",{},sessionChanged?
    bilingual(saidGermanCopy["app.a_different_said_session_is_active_save_open_edits_a"],
      "A different SAID session is active. Save open edits and reopen SAID with the local launcher."):
    bilingual(saidGermanCopy["app.local_access_denied_displayed_data_may_be_stale_save"],
      "Local access denied. Displayed data may be stale. Save any edits before reloading."));
  const backup=button(bilingual(saidGermanCopy["app.save_demo_text_drafts"],"Save demo text drafts"),()=>{
    downloadJSON("said-text-drafts.json",JSON.stringify(textBackup(),null,2));
  },{id:"draft-backup",title:bilingual(saidGermanCopy["app.readable_json_excludes_media"],"Readable JSON, excludes media")});
  backup.refresh=()=>{
    const real=session.workspaces.some(ws=>textDrafts(ws,session.draft_scope)?.size || bibleDrafts(ws.id).length);
    backup.hidden=message.hidden || (!real && !session.workspaces.some(ws=>sampleDraftCount(ws)>0));
    if(real)backup.textContent=session.workspaces.some(ws=>bibleDrafts(ws.id,true).some(d=>d.snapshot!==undefined))?
      bilingual(saidGermanCopy["app.save_drafts_including_bible_json"],"Save drafts including Bible JSON"):
      bilingual(saidGermanCopy["app.save_text_drafts"],"Save text drafts");
  };
  backup.refresh();
  const check=button(bilingual(saidGermanCopy["app.check_session"],"Check session"),async()=>{
    check.disabled=true;
    try{
      await request("/api/session");
      banner.remove();
      notice(bilingual(saidGermanCopy["app.session_active_review_failed_actions_individually_"],
        "Session active. Review failed actions individually."));
    }catch{
      message.textContent=bilingual(saidGermanCopy["app.previous_session_unavailable_save_open_edits_and_use"],
        "Previous session unavailable. Save open edits and use the local SAID launcher.");
    }finally{check.disabled=false;}
  });
  const toggle=button(icon("chevron"),()=>{
    message.hidden=!message.hidden;
    check.hidden=message.hidden;
    backup.refresh();
    toggle.setAttribute("aria-expanded",String(!message.hidden));
  },{"aria-label":bilingual(saidGermanCopy["app.session_notice"],"Session notice"),"aria-expanded":"true"});
  const banner=el("aside",{id:"session-warning",role:"alert"},icon("warning"),message,backup,!sessionChanged && check,toggle);
  const old=dom("session-warning");
  if(old){
    old.replaceWith(banner);
  }else document.body.append(banner);
}

let lastUiProblem=0,lastFailedJob="",previousScreen="other";
const diagnosticViews=["projects","library","progress","print","texture","games","models","inventory","bible","inbox","mod-port","capabilities"];
function recordUiProblem(problem){
  if(!session?.diagnostics?.enabled || sessionChanged || Date.now()-lastUiProblem<2000)return;
  lastUiProblem=Date.now();
  const view=diagnosticViews.includes(route?.view)?route.view:"other";
  void request("/api/diagnostics",{action:"issue",problem,view}).catch(()=>{});
}
async function request(path, data, readHeaders, locationId, signal) {
  if(sessionChanged) throw Object.assign(new Error("local_session_required"),{status:403});
  const share=path==="/api/share-clip"||path==="/api/mix-store";
  const print=path==="/api/print";
  const port=path==="/api/mod-port" && data instanceof Blob;
  const file=print && data instanceof File;
  const portable=path==="/api/project-portable";
  const upload=portable && data?.content instanceof Uint8Array;
  let envelope;
  if(upload){
    const {content,...meta}=data;
    envelope=JSON.stringify(meta);
    if(envelope.length>1024 || /[^\x20-\x7e]/.test(envelope))throw new Error("portable_metadata");
  }
  const options = data === undefined ? {headers: readHeaders} : {method: "POST", headers: {
    ...(share?{"X-SAID-Clip":JSON.stringify(data.options)}:{}),
    "Content-Type": share||file||upload||port?"application/octet-stream":"application/json", "X-SAID-Token": session.token,
    ...(upload?{"X-SAID-Portable":envelope}:{}),
    ...(print ? {Accept:"application/octet-stream"} : {}),
    ...(file ? {"X-SAID-Filename":encodeURIComponent(data.name)} : {}),
    ...(file && locationId?{"X-SAID-Location":locationId}:{}),
    ...(file && Object.hasOwn(printTypes,readHeaders)?{"X-SAID-Print-Medium":readHeaders}:{}),
    ...(data.expected_version ? {"If-Match": '"' + data.expected_version + '"'} : {})
  }, body: share?data.blob:file||port?data:upload?data.content:JSON.stringify(data)};
  let response;
  if(signal)options.signal=signal;
  try {response=await fetch(path,options);}
  catch(error){
    if(path!=="/api/diagnostics" && error.name!=="AbortError")recordUiProblem("unavailable");
    throw error;
  }
  const diagnosticId=response.headers.get("X-SAID-Diagnostic-ID");
  if(!response.ok && diagnosticId && /^[a-f0-9]{32}$/.test(diagnosticId))lastFailedJob=diagnosticId;
  else if(path!=="/api/diagnostics" && (response.status===409 || response.status>=500)){
    recordUiProblem(response.status===409?"conflict":"service");
  }
  if(path==="/api/mix-store"&&response.ok&&!sessionChanged&&response.headers.has("X-SAID-Mix"))
    return {blob:await response.blob(),revision:response.headers.get("X-SAID-Mix")};
  if(path==="/api/share-clip"&&response.ok&&!sessionChanged)return response.blob();
  if(path==="/api/scene-provider" && data?.action==="download" && response.ok){
    const media=await response.blob();
    if(sessionChanged||!["video/webm","video/mp4"].includes(media.type))throw new Error("preview_changed");
    return media;
  }
  if(path==="/api/sound-studio" && data?.action==="listen" && response.ok){
    const media=await response.blob();
    if(sessionChanged || !["audio/wav","video/mp4"].includes(media.type)) throw new Error("preview_changed");
    return media;
  }
  if(port && response.ok && response.headers.get("Content-Type")==="audio/wav"){
    const audio=await response.blob();
    if(sessionChanged)throw new Error("local_session_required");
    return {audio};
  }
  if(port && response.ok && response.headers.get("Content-Type")==="application/zip"){
    const blob=await response.blob();
    const digest=response.headers.get("X-SAID-Port-SHA256");
    const bytes=await crypto.subtle.digest("SHA-256",await blob.arrayBuffer());
    if(sessionChanged || Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,"0")).join("")!==digest)
      throw new Error("verify");
    return {blob,digest};
  }
  if(portable && response.ok && data?.binary===true){
    const sha256=response.headers.get("X-SAID-Portable-SHA256");
    if(response.headers.get("Content-Type")!=="application/octet-stream" || !/^[0-9a-f]{64}$/.test(sha256))
      throw new Error("portable_download");
    const content=new Uint8Array(await response.arrayBuffer());
    if(sessionChanged)throw Object.assign(new Error("local_session_required"),{status:403});
    return {content,sha256};
  }
  if(path==="/api/project-recording" && data?.action==="audio" && response.ok){
    const audio=await response.blob();
    if(sessionChanged || !["audio/wav","audio/flac"].includes(audio.type))throw new Error("recording_changed");
    return {audio,clock:JSON.parse(response.headers.get("X-SAID-Source-Clock")||"{}")};
  }
  const body = print && response.ok && response.headers.has("X-SAID-Extension") ?
    {blob:await response.blob(),extension:response.headers.get("X-SAID-Extension"),report:JSON.parse(response.headers.get("X-SAID-Pixel-Check"))} : await response.json();
  if(sessionChanged) throw Object.assign(new Error("local_session_required"),{status:403});
  if(response.status===403 && body.error==="local_session_required") sessionWarning();
  if (!response.ok) throw Object.assign(new Error(body.error), {body, status: response.status});
  if(path==="/api/session" && session && body.token!==session.token){
    sessionWarning(true);
    throw Object.assign(new Error("local_session_required"),{status:403});
  }
  if(path==="/api/session") retainGoalAddons(session,body);
  return body;
}

function notice(message) {
  const bar = dom("notice");
  clearTimeout(timer);
  bar.textContent = message;
  bar.hidden = false;
  timer = setTimeout(() => { bar.hidden = true; }, 3500);
}

function browserLanguage(locales) {
  const preferences = new Set([navigator.language, ...(navigator.languages || [])]);
  for (const preference of preferences) {
    if (!preference) continue;
    let requested;
    try { requested = new Intl.Locale(preference); }
    catch { continue; }
    const exact = locales.find(value => value.toLowerCase() === requested.baseName.toLowerCase());
    if (exact) return exact;
    const target = requested.maximize();
    const matching = locales.map(value => [value, new Intl.Locale(value).maximize()])
      .filter(([, locale]) => locale.language === target.language && locale.script === target.script);
    const regional = matching.find(([, locale]) => locale.region === target.region);
    if (regional || matching.length) return (regional || matching[0])[0];
  }
  return locales.includes("en") ? "en" : locales[0];
}

function setLanguageOptions(preference) {
  const languageSelect = dom("language");
  languageSelect.replaceChildren(el("option", {value: "auto"}, t("languageAuto")),
    ...session.locales.map(value => {
      const nativeName = new Intl.DisplayNames([value], {type: "language"}).of(value) || value;
      return el("option", {value, lang: value}, nativeName);
    }));
  languageSelect.value = preference;
}

async function changeLanguage(value) {
  const update = ++languageUpdate;
  let translated;
  try {
    translated = await request("/i18n/" + value + ".json");
    const needsModelCopy = (session.model_setup || session.demo_models) && !translated.models;
    const needsBibleCopy = !translated.bibleFileChoose;
    if ((needsModelCopy || needsBibleCopy) && session.locales.includes("en")) {
      englishFeatureCopy ??= (await request("/i18n/en.json"));
      const featureCopy = Object.fromEntries(Object.entries(englishFeatureCopy)
        .filter(([key]) => key === "models" || key.startsWith("modelSetup.") ||
          key.startsWith("bibleFile") || key.startsWith("bibleVoice")));
      translated = {...featureCopy, ...translated};
    }
  } catch (error) {
    if (update !== languageUpdate) return false;
    throw error;
  }
  if (update !== languageUpdate) return false;
  language = value;
  strings = translated;
  document.documentElement.lang = value;
  document.documentElement.dir = /^(ar|fa|he|ur)(-|$)/.test(value) ? "rtl" : "ltr";
  dom("language").setAttribute("aria-label", t("changeLanguage"));
  dom("agent-links").title = t("agentLinks");
  dom("agent-links").setAttribute("aria-label", t("agentLinks"));
  dom("jump").setAttribute("aria-label", t("quickAccess"));
  dom("jump").title = t("quickAccess") + " · Ctrl + K";
  const helpTitle=t("shortcuts")+bilingual(saidGermanCopy["app._sounds_and_music"]," · Sounds and music");
  dom("help").setAttribute("aria-label",helpTitle);
  dom("help").title=helpTitle;
  dom("shortcuts").querySelector(".ui-audio")?.remove();
  dom("shortcuts").querySelector("h3").before(soundOptions());
  dom("shortcuts-title").textContent=bilingual(saidGermanCopy["app.help_and_audio"],"Help and audio");
  if(dom("guide-label")) dom("guide-label").textContent=bilingual(saidGermanCopy["app.start_tour"],"Start tour");
  dom("workspaces").setAttribute("aria-label", t("workspace"));
  for (const node of document.querySelectorAll("[data-copy]")) node.textContent = t(node.dataset.copy);
  dom("keys").replaceChildren(...[
    ["Ctrl + K", "quickAccess"], ["J / K", "keyMove"], ["O / A / B", "keyPlay"], ["Space / R", "keyStop"], ["1–5", "keyDecide"], ["?", "shortcuts"]
  ].flatMap(([key, text]) => [el("dt", {}, key), el("dd", {}, t(text))]));
  return true;
}

let portPrompt="",portTake=null;
function preparePortTake(clip,label,section,voice){
  if(route.view!=="progress" || !(clip instanceof Blob) || clip.size>24*1024**2)return;
  portTake={clip,label,section,voice,back:location.hash};
  location.hash="#/mod-port";
}
function navigationTargets() {
  const workspace = preferredWorkspace();
  const available = views.filter(screen => {
    if (screen === "models") return session.model_setup || session.demo_models;
    if (screen === "inbox" && (workspace?.sandbox?.screen || workspace?.sandbox?.scan)) return false;
    if (screen === "library" || screen === "projects" || screen === "inventory") return true;
    return workspace && (screen !== "bible" || workspace.source_name || workspace.sandbox);
  });
  const targets = available.map(screen => [link(screen, workspace?.id),
    screen === "library" ? bilingual(saidGermanCopy["app.library"],"Library") : t(screen === "bible" ? "bibleTitle" : screen === "inventory" ? "modelCheck" : screen), screen]);
  if(session.capabilities){
    const target=session.addon_manager && workspace && !workspace.read_only && !workspace.sandbox && (route.project || route.scope)
      ? "#/capabilities/"+workspace.id : "#/capabilities";
    targets.push([target,bilingual(saidGermanCopy["app.add_on_tools"],"Add-on tools"),"layers"]);
  }
  if (session.diagnostics) targets.push(["#/diagnostics",bilingual(saidGermanCopy["app.diagnostics"],"Diagnostics"),"clock"]);
  if (session.mod_port) targets.push(["#/mod-port",bilingual(saidGermanCopy["app.port_a_mod"],"Port a mod"),"layers"]);
  if (session.texture) targets.push(["#/texture",bilingual(saidGermanCopy["app.texture_preview"],"Texture preview"),"texture"]);
  if (session.games?.length) targets.push(["#/g/" + (route.game || session.games[0].id), t("games"), "games"]);
  return targets;
}

const recentSections = new WeakMap();
let resumeSection;
function localizedResume(){
  if(!resumeSection) return null;
  const {workspace,href}=resumeSection;
  if(!session.workspaces.includes(workspace)) return null;
  const title=href===link("bible",workspace.id) ? t("bibleTitle") :
    allDestinations(workspace).find(item=>item[0]===href)?.[1];
  return title?{...resumeSection,title}:null;
}

function recentLinks(workspace) {
  if(route.project===workspace?.id && workspace) {
    if(resumeSection?.workspace!==workspace) resumeSection=null;
    if(route.view==="bible" && (workspace.sandbox || workspace.source_name)){
      resumeSection={workspace,href:link("bible",workspace.id),symbol:"bible"};
    }
  }
  const sandbox = workspace?.sandbox;
  if (!sandbox) return [];
  let recent = recentSections.get(sandbox) || [];
  const card = route.view === "progress" && route.card;
  if (card && !card.startsWith("studio:")) {
    const item = allDestinations().find(([href]) => href === location.hash);
    if (item) {
      recent = [item, ...recent.filter(([href]) => href !== item[0])].slice(0, 5);
      recentSections.set(sandbox, recent);
      resumeSection={workspace,href:item[0],symbol:item[2]};
    }
  }
  return recent.filter(([href]) => href !== location.hash).slice(0, 4);
}

function chrome() {
  const navigation = dom("navigation");
  const workspace = preferredWorkspace();
  const chat=chatWorkspace();
  chatBubble.title=chat ? bilingual(saidGermanCopy["app.project_chat"],"Project chat")+" · "+chat.label :
    bilingual(saidGermanCopy["app.said_help_without_project"],"SAID help without project");
  chatBubble.setAttribute("aria-label",chatBubble.title);
  const hint=bilingual(saidGermanCopy["app.drag_or_use_arrow_keys_to_change_sides"],"Drag or use arrow keys to change sides");
  chatBubble.setAttribute("aria-description",hint);
  chatBubble.title+=" · "+hint;
  const badge = dom("title-badge");
  if (badge.dataset.project !== (workspace?.id || "")) {
    badge.dataset.project = workspace?.id || "";
    badge.hidden = !workspace;
    badge.replaceChildren();
    if (workspace) {
      badge.href = workspaceDestination(workspace);
      badge.title = workspace.label;
      badge.classList.toggle("demo-mark", !!workspace.sandbox);
      badge.append(workspace.sandbox && !workspace.sandbox.screen ? "VI" : icon(workspaceSymbol(workspace)));
      if (workspace.cover || workspace.steam_app_id) {
        const image = el("img", {alt:"", decoding:"async", src:base(workspace.id) + "/title-icon"});
        image.onload = () => { if (badge.dataset.project === workspace.id) badge.replaceChildren(image); };
      }
    }
  }
  const recent = recentLinks(workspace);
  const signature = JSON.stringify([navigationTargets(), route.view, blockers, recent]);
  if (navigation.dataset.signature !== signature) {
    navigation.dataset.signature = signature;
    renderNavigation(navigation, recent);
  }
  dom("live").hidden = !stream;
  dom("live").textContent = t(live ? "live" : "offline");
  dom("live").classList.toggle("active", live);
  dom("gpu").textContent = "GPU · " + t(gpu.state || "unmeasured") +
    (Number.isFinite(gpu.free_mib) ? " · " + (gpu.free_mib / 1024).toFixed(1) + " GiB" : "");
  dom("gpu").classList.toggle("warn", gpu.state === "active" || gpu.state === "queued");
}

function edgeHints(rail) {
  rail.classList.toggle("more-left",rail.scrollLeft>2);
  rail.classList.toggle("more-right",rail.scrollWidth-rail.clientWidth-rail.scrollLeft>2);
}
function centerNavigation(navigation) {
  const active=navigation.querySelector(":scope > :focus-visible") ?? navigation.querySelector("[aria-current]");
  if(active && navigation.scrollWidth>navigation.clientWidth) {
    navigation.scrollLeft+=active.getBoundingClientRect().left-navigation.getBoundingClientRect().left
      -(navigation.clientWidth-active.offsetWidth)/2;
  }
  edgeHints(navigation);
}
function renderNavigation(navigation, recent) {
  const focused = navigation.contains(document.activeElement) ? document.activeElement.hash : null;
  const scroll = navigation.scrollLeft;
  navigation.replaceChildren(...navigationTargets().map(([href, title, screen]) =>
    el("a", {href, "aria-current": (route.view===screen || (screen==="library" && route.view==="print") || href===location.hash) ? "page" : null}, icon(screen), title,
      screen === "inbox" && blockers > 0 ? el("span", {className: "count"}, String(blockers)) : null)));
  if (focused) [...navigation.children].find(node => node.hash === focused)?.focus({preventScroll: true});
  navigation.scrollLeft = scroll;
  centerNavigation(navigation);
  if (recent.length) navigation.append(el("section", {className:"rail-actions recent-links"},
    el("small", {}, icon("clock"), " ", document.documentElement.lang === "de" ? saidGermanCopy["app.control"] : "Recent"),
    recent.map(([href, title, symbol]) => button([icon(symbol), title], () => { location.hash = href; }))));
  navigation.append(el("div", {className:"rail-actions"},
    button([icon("assistant"), t("agentLinks")], () => openAgent()),
    button([icon("search"), t("quickAccess")], quickAccess),
    button([icon("bible"), t("shortcuts")], () => dom("shortcuts").showModal())));
}

function preferredWorkspace() {
  if(route.view==="capabilities")return session.workspaces.find(ws=>ws.id===route.scope && !ws.read_only && !ws.sandbox);
  if (route.view === "library" || (route.view==="projects" && session.browser_projects)) return undefined;
  const preferred = route.project || remembered("workspace");
  return session.workspaces.find(ws => ws.id === preferred) || session.workspaces[0];
}

function workspaceSymbol(ws){
  if(ws.sandbox?.screen || ["film","episode"].includes(ws.start?.medium))return "chapters";
  return ws.sandbox || ws.start?.medium==="game" ? "games":"projects";
}

function workspaceDestination(ws) {
  return link(ws.kind === "review" ? "inbox" : "progress", ws.id);
}

function readRoute() {
  if (/^#\/library(?:\/[^/]*){0,2}$/.test(location.hash)) {
    try { return {view:"library",path:location.hash.split("/").slice(2).map(decodeURIComponent)}; }
    catch { return {view:"library",path:[]}; }
  }
  if(session.capabilities && /^#\/capabilities(?:\/[a-zA-Z0-9_-]+)?$/.test(location.hash))
    return {view:"capabilities",scope:location.hash.split("/")[2]};
  if (session.diagnostics && location.hash === "#/diagnostics") return {view:"diagnostics"};
  if (session.mod_port && location.hash === "#/mod-port") return {view:"mod-port"};
  const print=/^#\/print(?:\/([a-f0-9]{32})|\/new\/(book|picturebook|comic|manga))?$/.exec(location.hash);
  if (session.browser_projects && print) return {view:"print",draft:print[1],medium:print[2]};
  if (session.texture && location.hash === "#/texture") return {view:"texture"};
  if (location.hash === "#/inventory") return {view:"inventory"};
  if ((session.model_setup || session.demo_models) && ["#/models","#/models/translation"].includes(location.hash)) return {view: "models"};
  const match = /^#\/p\/([a-f0-9]{20})\/(inbox|progress|bible)(?:\/([A-Za-z0-9][A-Za-z0-9._:-]{0,119}))?$/.exec(location.hash);
  if (match && session.workspaces.some(ws => ws.id === match[1])) {
    const sandbox=session.workspaces.find(ws=>ws.id===match[1]).sandbox;
    if(sandbox?.scan && (match[2]==="inbox" || (match[2]==="progress" && match[3] &&
       !sandbox.groups.some(row=>"group:"+row.id===match[3]) && !Object.keys(sandbox.index).some(key=>"index:"+key===match[3]))))
      return {project:match[1],view:"progress"};
    return {project: match[1], view: match[2], card: match[3]};
  }
  const game = /^#\/g\/([a-f0-9]{20})$/.exec(location.hash);
  if (game && session.games?.some(row => row.id === game[1])) return {view: "games", game: game[1]};
  return {view: "projects", project: session.browser_projects ? undefined : preferredWorkspace()?.id};
}

function updateModelPresets(presets) {
  session.model_presets = presets;
  main.querySelector(".alpha-start")?.dispatchEvent(new Event("model.status"));
}

function watchSetupModel() {
  if (route.project || !session.project_create || !session.model_status_live) return;
  const setupSession = session;
  let active = true;
  let timer;
  function schedule() {
    if (active && setupSession === session && session.model_presets?.standard === "unmeasured") {
      timer = setTimeout(readModel, 1000);
    }
  }
  async function readModel() {
    try {
      const current = await request("/api/session");
      if (!active || setupSession !== session) return;
      updateModelPresets(current.model_presets);
      if (!current.model_status_live) return;
    } catch (error) {
      if (error.status === 401 || error.status === 403) return;
    }
    schedule();
  }
  schedule();
  return () => { active = false; clearTimeout(timer); };
}

function connect(project) {
  if (stream?.project === project) return;
  stream?.close();
  stream = undefined;
  live = false;
  if (!project) return;
  const source = new EventSource("/api/events?project=" + project);
  source.project = project;
  stream = source;
  let modelUpdate = 0;
  async function refreshModelPresets() {
    const update = ++modelUpdate;
    try {
      const current = await request("/api/session");
      if (stream !== source || update !== modelUpdate) return;
      updateModelPresets(current.model_presets);
    } catch {
      // Keep the last measured state until the authenticated stream reconnects.
    }
  }
  source.addEventListener("model.status", refreshModelPresets);
  const refreshAssistant = () => {
    if (stream === source && assistantView?.workspace === project) assistantView.refresh();
  };
  source.addEventListener("assistant.changed", refreshAssistant);
  source.addEventListener("inbox.updated", refreshAssistant);
  source.onopen = () => {
    if (stream !== source) return;
    live = true;
    chrome();
    refreshModelPresets();
    refreshAssistant();
    if (route.view === "inbox") refreshProgress(true);
  };
  source.onerror = () => {
    if (stream !== source) return;
    live = false;
    streamEpoch++;
    chrome();
  };
  for (const event of ["reset", "inbox.updated", "receipt.changed", "lock.changed", "gpu.status"]) {
    source.addEventListener(event, () => {
      if (stream !== source) return;
      if (event === "reset") refreshModelPresets();
      if (route.view === "progress" || event === "gpu.status") refreshProgress(event === "gpu.status");
      if (route.view === "inbox" && ["reset", "inbox.updated"].includes(event)) {
        refreshQueue();
        if (selected && !pageRequest && (!dirty || view?.invalidateAudio)) loadCard(selected, false, true);
      }
    });
  }
}

let observedProgress;
function reportChange(project,{stages,blockers}){
  const before=observedProgress;
  observedProgress={project,blockers,states:new Map(stages.map(r=>[r.stage,r.state]))};
  if(before?.project!==project) return;
  const changed=stages.filter(r=>before.states.has(r.stage) && before.states.get(r.stage)!==r.state);
  if(changed.some(r=>r.state==="failed")) signal("error");
  else if(blockers>before.blockers || changed.some(r=>r.state==="blocked")) signal("alert");
  else if(changed.some(r=>r.state==="fresh")) signal("stage");
}
async function refreshProgress(headerOnly = false) {
  const id = route.project;
  if (!id) return;
  const update = ++progressUpdate;
  try {
    const progress = await request(base(id) + "/progress");
    if (update !== progressUpdate || id !== route.project) return;
    reportChange(id,progress);
    gpu = progress.gpu;
    blockers = progress.blockers;
    chrome();
    if (route.view === "progress") {
      if (dom("progress-review")) dom("progress-review").querySelector("span").textContent = progress.blockers ? t("inbox") + " · " + progress.blockers : t("inbox");
      updateTextExport?.(progress.text_export);
      main.querySelector(".project-meter")?.paint(progress.stages);
      const target = dom("progress-detail");
      const activityOpen = target.querySelector(".production-activity")?.open;
      target.replaceChildren(...progressView(progress, t));
      if (activityOpen) target.querySelector(".production-activity").open = true;
    }
  } catch (error) {
    if (update === progressUpdate && !headerOnly && route.view === "progress" && id === route.project) {
      updateTextExport?.({action:"retry"});
      main.querySelector(".project-meter")?.paint([]);
      dom("progress-detail").textContent = t(error.message);
    }
  }
}

function workspaceDetails(ws) {
  return [ws.kind === "review" ? t("listening_ab") : null,
    ws.source_locale && ws.target_locale ? ws.source_locale + " → " + ws.target_locale : null,
    ws.read_only ? t("readOnly") : null].filter(Boolean).join(" · ");
}

function workspaceSubtitle(ws) {
  return bilingual(ws.subtitle,ws.sandbox?.subtitle_en || ws.subtitle);
}

// Include a short ID only where the human-readable title and platform collide.
let labelSource;
const duplicateLabels=new Set();
function workspaceLabel(ws,includePlatform=true) {
  if(!ws.start) return ws.label;
  const key=row=>JSON.stringify([row.label,row.disc?.platform]);
  if(labelSource!==session.workspaces){
    labelSource=session.workspaces;
    duplicateLabels.clear();
    const seen=new Set();
    for(const row of labelSource){
      const name=key(row);
      if(seen.has(name)) duplicateLabels.add(name);
      seen.add(name);
    }
  }
  const platform=includePlatform && ws.disc?.platform;
  return [ws.label,platform && !ws.label.includes(platform) && platform,duplicateLabels.has(key(ws)) && ws.id.slice(0,8)]
    .filter(Boolean).join(" · ");
}

function refreshWorkspaceSelector() {
  dom("workspaces").replaceChildren(el("option",{value:""},bilingual(saidGermanCopy["app.all_titles"],"All titles")), ...session.workspaces.map(ws => el("option", {value: ws.id}, workspaceLabel(ws))));
  dom("workspaces").hidden = !session.workspaces.length;
}

let pendingWork;
function prepareWork(work) {
  pendingWork=work;
  if (route.view==="projects") fillWork();
  else location.hash="#/projects";
}
function fillWork() {
  if (!pendingWork) return;
  main.querySelector(".browser-start")?.dispatchEvent(new CustomEvent("catalog",{detail:pendingWork}));
  pendingWork=undefined;
}
function sandboxSession() {
  return session.workspaces.length>0 && session.workspaces.every(ws=>ws.sandbox);
}

function tour() {
  const l=bilingual;
  if(document.querySelector("dialog[open]")) return;
  const steps=[];
  function step(selector,symbol,title,text) {
    const target=document.querySelector(selector);
    if(target?.getClientRects().length) steps.push({target,symbol,title,text});
  }
  step(".browser-start .start-types","chapters",l(saidGermanCopy["app.choose_your_medium"],"Choose your medium"),
    l(saidGermanCopy["app.choose_the_type_of_work_check_title_and_edition_leav"],
      "Choose the type of work. Check title and edition. Leave uncertain matches open."));
  step(".shelf-tools input","search",l(saidGermanCopy["app.find_a_title"],"Find a title"),
    l(saidGermanCopy["app.search_for_a_title_or_series_open_a_collection_then_"],
      "Search for a title or series. Open a collection, then a title. Use the path above to go back."));
  step(".projects .project-name a","projects",l(saidGermanCopy["app.resume"],"Resume"),
    l(saidGermanCopy["app.select_a_title_to_open_its_project_you_can_revise_it"],
      "Select a title to open its project. You can revise its goals later."));
  step(".plan-open, .start-goals summary, .alpha-start .plan h3","layers",l(saidGermanCopy["app.choose_your_goals"],"Choose your goals"),
    l(saidGermanCopy["app.dub_only_selects_existing_voices_voice_unvoiced_line"],
      "Dub only selects existing voices. Voice unvoiced lines selects silent dialogue. Choose translation and subtitles separately."));
  step(".browser-start .source-step","text",l(saidGermanCopy["app.try_a_single_line"],"Try a single line"),
    l(saidGermanCopy["app.type_a_line_or_choose_a_txt_or_json_file_for_films_c"],
      "Type a line or choose a TXT or JSON file. For films, check the available tracks. Use a separate dialogue track for speech recognition."));
  step(".browser-start .language-pair","swap",l(saidGermanCopy["app.check_languages"],"Check languages"),
    l(saidGermanCopy["app.enter_the_source_language_first_then_the_translation"],
      "Enter the source language first, then the translation language. For example en for English and de for German. Only the button below starts the project."));
  step(".project-tabs","chapters",l(saidGermanCopy["app.navigate_the_title"],"Navigate the title"),
    l(saidGermanCopy["app.the_highlighted_tab_shows_where_you_are_swipe_the_ta"],
      "The highlighted tab shows where you are. Swipe the tab strip sideways on a phone."));
  step(".project-meter summary","progress",l(saidGermanCopy["app.check_progress"],"Check progress"),
    l(saidGermanCopy["app.expand_the_bar_to_see_active_goals_and_tasks_pending"],
      "Expand the bar to see active goals and tasks. Pending values have no measurement yet."));
  step(".studio-open","brand",l(saidGermanCopy["app.listen"],"Listen"),
    l(saidGermanCopy["app.select_a_range_compare_original_and_dub_and_try_vari"],
      "Select a range, compare original and dub and try variations using sample audio."));
  step(".model-inventory .model-cards article h2","inventory",l(saidGermanCopy["app.read_model_status"],"Read model status"),
    l(saidGermanCopy["app.check_the_detected_path_and_task_finding_a_file_does"],
      "Check the detected path and task. Finding a file does not confirm a successful model run."));
  step(".model-inventory a[href='#/models']","layers",l(saidGermanCopy["app.select_models"],"Select models"),
    l(saidGermanCopy["app.open_setup_to_select_existing_models_or_review_an_in"],
      "Open setup to select existing models or review an installation."));
  step(".model-setup .setup-card input","inventory",l(saidGermanCopy["app.use_an_existing_model"],"Use an existing model"),
    l(saidGermanCopy["app.enter_the_local_model_path_saved_settings_apply_to_a"],
      "Enter the local model path. Saved settings apply to all projects."));
  step(".model-setup .download-options","layers",l(saidGermanCopy["app.review_a_download"],"Review a download"),
    l(saidGermanCopy["app.check_the_variant_and_folder_installation_requires_c"],
      "Check the variant and folder. Installation requires confirmation. Your current model stays selected."));
  step(".model-benchmark summary","levelmatch",l(saidGermanCopy["app.compare_speed"],"Compare speed"),
    l(saidGermanCopy["app.check_which_models_can_be_measured_this_tour_does_no"],
      "Check which models can be measured. This tour does not start a benchmark."));
  step(".addon-scope","projects",l(saidGermanCopy["app.check_the_project_filter"],"Check the project filter"),
    l(saidGermanCopy["app.select_a_title_and_edition_standalone_mode_also_show"],
      "Select a title and edition. Standalone mode also shows packages for other games."));
  step(".addon-inspect","layers",l(saidGermanCopy["app.inspect_an_add_on"],"Inspect an add-on"),
    l(saidGermanCopy["app.choose_a_local_package_check_version_and_permissions"],
      "Choose a local package. Check version and permissions before granting access."));
  step(".bible-filter input","bible",l(saidGermanCopy["app.find_guidance"],"Find guidance"),
    l(saidGermanCopy["app.find_a_character_or_rule_and_verify_its_scope_indivi"],
      "Find a character or rule and verify its scope. Individual decisions stay separate from the baseline."));
  step(".text-editor summary","text",l(saidGermanCopy["app.review_dialogue"],"Review dialogue"),
    l(saidGermanCopy["app.check_and_save_each_translation_if_a_bible_is_presen"],
      "Check and save each translation. If a Bible is present, this confirms the displayed context too."));
  step("#jump","search",l(saidGermanCopy["app.quick_access"],"Quick access"),
    l(saidGermanCopy["app.use_the_magnifier_or_ctrl_k_to_find_files_takes_and_"],
      "Use the magnifier or Ctrl+K to find files, takes and sections."));
  step("#chat-bubble","assistant",l(saidGermanCopy["app.project_chat_2"],"Project chat"),
    l(saidGermanCopy["app.describe_your_goal_for_local_suggestions_external_pr"],
      "Describe your goal for local suggestions. External providers require setup and confirmation."));
  if(!steps.length) return;
  const shell=main.closest(".shell");
  const before={x:scrollX,y:scrollY,inner:shell.scrollTop};
  let index=0,active;
  const title=el("h2",{id:"guide-title"});
  const body=el("p",{id:"guide-body"});
  const count=el("small",{});
  const bar=el("progress",{max:steps.length,"aria-label":l("Tour","Tour")});
  const back=button(l(saidGermanCopy["app.back"],"Back"),()=>show(index-1));
  const next=button("",()=>index===steps.length-1 ? dialog.close() : show(index+1),{className:"primary"});
  const dialog=el("dialog",{className:"guide","aria-labelledby":title.id,"aria-describedby":body.id},
    el("div",{className:"stack","aria-live":"polite"},count,bar,title,body),
    el("div",{className:"row"},button(l(saidGermanCopy["app.exit"],"Exit"),()=>dialog.close()),back,next));
  const stop=new AbortController();
  const close=()=>dialog.close();
  function show(i) {
    active?.classList.remove("guide-focus");
    index=i;
    const step=steps[i];
    active=step.target;
    active.classList.add("guide-focus");
    title.replaceChildren(icon(step.symbol),step.title);
    body.textContent=step.text;
    count.textContent="SAID · "+(i+1)+" / "+steps.length;
    bar.value=i+1;
    back.disabled=!i;
    next.textContent=i===steps.length-1?l(saidGermanCopy["app.finish"],"Finish"):l(saidGermanCopy["app.next"],"Next");
    if(!active.closest(".topbar") && active.id!=="chat-bubble")
      active.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
    else if(active.closest(".topbar")) window.scrollTo(0,0);
    const rect=active.getBoundingClientRect();
    dialog.classList.toggle("guide-top",rect.top+rect.height/2>innerHeight/2);
    dialog.classList.toggle("guide-left",rect.left+rect.width/2>innerWidth/2+1);
    dialog.firstElementChild.scrollTop=0;
    next.focus({preventScroll:true});
  }
  dialog.onclose=()=>{
    stop.abort();
    active?.classList.remove("guide-focus");
    dialog.remove();
    if(active?.isConnected) {window.scrollTo(before.x,before.y);shell.scrollTop=before.inner;}
  };
  window.addEventListener("hashchange",close,{signal:stop.signal});
  window.addEventListener("resize",()=>show(index),{signal:stop.signal});
  document.body.append(dialog);
  dialog.showModal();
  show(0);
}

function welcome() {
  const l=bilingual;
  const demo=sandboxSession();
  const start=route.view==="projects" && session.browser_projects;
  const key=demo?"intro-demo":"intro";
  if(remembered(key)==="done") return;
  const banner=el("section",{className:"welcome"},
    el("div",{className:"stack"},el("h2",{},icon(demo?"play":"brand"),
      demo?l(saidGermanCopy["app.explore_the_demo"],"Explore the demo"):start?l(saidGermanCopy["app.set_up_your_project"],"Set up your project"):l(saidGermanCopy["app.welcome_to_said"],"Welcome to SAID")),
      el("p",{},demo?l(saidGermanCopy["app.open_a_title_to_try_the_tools_the_demo_leaves_game_f"],
        "Open a title to try the tools. The demo leaves game files untouched."):
        start?l(saidGermanCopy["app.choose_a_medium_and_your_goals_one_line_is_enough_to"],
          "Choose a medium and your goals. One line is enough to start. Set up models later."):
        l(saidGermanCopy["app.open_a_title_or_check_local_models_find_the_tour_any"],
          "Open a title or check local models. Find the tour any time under ?."))),
    el("div",{className:"row"},button([icon("play"),l(saidGermanCopy["app.start_tour"],"Start tour")],tour,{className:"primary"}),
      !demo && el("a",{href:"#/inventory"},icon("inventory"),t("modelCheck")),
      button(l(saidGermanCopy["app.dismiss"],"Dismiss"),()=>{
        remember(key,"done");banner.remove();
        main.querySelector("input:not([hidden]),select,.project-name a,.shelf-cover")?.focus({preventScroll:true});
      })));
  if(route.view==="library") main.querySelector(".shelf-types,.shelf-tools").before(banner);
  else main.firstElementChild.after(banner);
}

// Preserve tab-local edits that are keyed by this authenticated session and
// its workspace objects. Never reuse them for another session or permission.
function refreshSession(next) {
  if (!session?.token || next.token!==session.token) throw new Error("local_session_required");
  function replace(current,latest) {
    for(const key of Object.keys(current)) if(!Object.hasOwn(latest,key)) delete current[key];
    return Object.assign(current,latest);
  }
  const old=new Map(session.workspaces.map(ws=>[ws.id,ws]));
  next.workspaces=next.workspaces.map(ws=>{
    const current=old.get(ws.id);
    return current && current.kind===ws.kind && current.read_only===ws.read_only && !ws.sandbox && !current.sandbox
      ? replace(current,ws) : ws;
  });
  replace(session,next);
}

function canUseQuickAudio(){
  return session.disc_picker && session.model_setup && !session.model_setup.read_only && !session.paired_device && !sandboxSession();
}

let audioBatch;
addEventListener("beforeunload",event=>{
  if(audioBatch?.hasDraft()){
    event.preventDefault();
    event.returnValue="";
  }
});

function appendQuickAudio(){
  if(!canUseQuickAudio())return;
  if(!audioBatch?.hasWork()){
    audioBatch=quickAudio(request,t,(onSaved,dramaRequest)=>modelSetupView({t,request,session,onSaved,dramaRequest,quickAudio:true}),
      session.browser_projects?()=>prepareWork({medium:"game",startOnly:true,focusFolder:true}):null);
  }else{
    localize(audioBatch);
  }
  main.prepend(audioBatch);
}

function workspaceList() {
  const title = el("h1", {}, t("projects"));
  const port = session.discovery_port;
  const heading = port ? el("div", {className: "row"}, title,
    el("a", {href: "http://localhost:" + port + "/", target: "_blank", rel: "noopener noreferrer"},
      copy("openLocalDiscovery"))) : title;
  main.replaceChildren(heading);
  appendQuickAudio();
  if (!sandboxSession()) main.append(projectStart(t, session, id => link("inbox", id), undefined, {
      request, open: id => link("progress", id),
      confirm: async (data,plan,onCreated,onSection) => {
        let result;
        do {
          result = await request(data ? "/api/project-import" : "/api/project-create", data || {plan});
          if(result.audiobook && !onSection?.(result.audiobook))return null;
        } while(result.audiobook);
        refreshSession(await request("/api/session"));
        onCreated?.(result.workspace);
        const selection = dom("workspaces").value;
        refreshWorkspaceSelector();
        if (route.view === "projects" && readRoute().view === "projects") {
          location.hash = link("progress", result.workspace);
        } else {
          // A slow import may finish while another project or editor is in use.
          dom("workspaces").value = selection;
          const created = session.workspaces.find(ws => ws.id === result.workspace);
          notice([bilingual(saidGermanCopy["app.project_created"], "Project created"), created?.label].filter(Boolean).join(" · "));
        }
        return session;
      }
    }));
  if(session.browser_projects && !sandboxSession()){
    main.append(portableRestore(request,bilingual,async result=>{
      refreshSession(await request("/api/session"));
      const selected=dom("workspaces").value;
      refreshWorkspaceSelector();
      if(route.view==="projects" && readRoute().view==="projects" &&
         session.workspaces.some(ws=>ws.id===result.workspace)){
        location.hash=link("progress",result.workspace);
      }else{
        dom("workspaces").value=selected;
        notice(bilingual(saidGermanCopy["app.copy_saved"],"Copy saved"));
      }
    }));
  }
  welcome();
  if (!session.workspaces.length) {
    if (session.browser_projects) return;
    main.append(el("p", {className: "muted"}, t("noWorkspaces")));
    return;
  }
  const search=el("input",{type:"search",placeholder:bilingual(saidGermanCopy["app.search_workspaces"],"Search workspaces"),
    "aria-label":t("projects")});
  if(main.querySelector(".browser-start")) {
    const jump=button([icon("projects"),bilingual(saidGermanCopy["app.existing_projects"],"Existing projects")+" · "+session.workspaces.length],()=>{
      search.focus({preventScroll:true});
      search.scrollIntoView({block:"center"});
    },{className:"workspace-jump"});
    const head=el("div",{className:"section-head workspace-head"});
    heading.replaceWith(head);
    head.append(heading,jump);
  }
  const result=el("small",{role:"status"});
  const list=el("ul", {className: "projects"}, session.workspaces.map(ws => {
    const title = "workspace-" + ws.id;
    const details = workspaceDetails(ws);
    return el("li", {className: "project-row", "aria-labelledby": title},
      workspaceCover(ws, "project-cover") || el("span",{className:"work-symbol"},
        icon(workspaceSymbol(ws))),
      el("div", {className: "project-name"},
        el("a", {id: title, href: workspaceDestination(ws)}, workspaceLabel(ws)),
        ws.subtitle && el("small", {className: "muted"}, workspaceSubtitle(ws)),
        ws.disc?.name && el("small",{className:"muted"},ws.disc.name),
        details && el("small", {className: "muted"}, details)),
      el("div", {className: "project-links"},
        projectStorage(ws,request,bilingual),
        ws.kind === "project" && el("a", {href: link("progress", ws.id)}, icon("progress"),t("progress")),
        !ws.sandbox?.screen && !ws.sandbox?.scan && el("a", {href: link("inbox", ws.id)}, icon("inbox"),t("inbox"))));
  }));
  search.oninput=()=>{
    const matches=projectMatcher(search.value);
    let count=0;
    for(const [index,row] of Array.from(list.children).entries()) {
      const ws=session.workspaces[index];
      row.hidden=!matches([row.querySelector(".project-name").textContent,ws.source_name,ws.media?.name,ws.sandbox?.screen?.file,ws.id].filter(Boolean).join(" "));
      if(!row.hidden) count++;
    }
    result.textContent=count ? count+" / "+list.children.length : bilingual(saidGermanCopy["app.no_matches_clear_the_search_"],"No matches. Clear the search.");
  };
  search.oninput();
  main.append(el("div",{className:"row work-search"},search,result),list);
}

function workspaceArt(ws,kind,className) {
  if(!ws?.artwork?.includes(kind) && !ws?.steam_app_id) return null;
  return el("img",{className,alt:"",decoding:"async",src:base(ws.id)+"/"+kind,
    onerror:event=>event.currentTarget.remove()});
}

function workspaceCover(workspace, className) {
  if (!workspace?.cover && !workspace?.steam_app_id) return null;
  return el("img", {className, alt: "", decoding: "async", src: base(workspace.id) + "/cover",
    onerror: event => { event.currentTarget.hidden = true; }});
}

function confirmSavedText(ws,action,edits) {
  return new Promise(resolve=>{
    const route=location.hash;
    const close=()=>dialog.close();
    const dialog=el("dialog",{className:"export-drafts","aria-labelledby":"export-warning",
      onclose:()=>{
        removeEventListener("hashchange",close);
        dialog.remove();
        if(route===location.hash && dialog.returnValue==="review")visitText(ws,edits.keys().next().value);
        resolve(route===location.hash && dialog.returnValue==="export");
      }},
      el("h2",{id:"export-warning"},icon("text")," ",t("exportDrafts")," · "+edits.size),
      el("p",{},t("exportSavedOnly")),
      el("div",{className:"stack"},
        button(t("exportReview"),()=>dialog.close("review"),{className:"primary"}),
        button(t(action==="create"?"exportCreate":"exportDownload"),()=>dialog.close("export")),
        button(t("close"),close)));
    document.body.append(dialog);
    dialog.showModal();
    addEventListener("hashchange",close,{once:true});
  });
}

function textExportControl(ws) {
  const project = ws.id;
  function review(id) {
    visitText(ws,id);
    notice(bilingual(saidGermanCopy["app.check_and_confirm_this_line_s_bible_context_before_e"],
                     "Check and confirm this line’s Bible context before exporting."));
  }
  let choice, pending = false;
  const control = button("", async () => {
    if (pending || !choice) return;
    const {action, version} = choice;
    if (action === 'review') return review(choice.id);
    if (action === "retry") {
      pending=true;
      control.setAttribute("aria-disabled","true");
      try { await refreshProgress(); }
      finally { pending=false; control.setAttribute("aria-disabled","false"); }
      return;
    }
    pending = true;
    control.setAttribute("aria-disabled", "true");
    const path = base(project) + "/text-export";
    try {
      const edits=textDrafts(ws,session.draft_scope);
      if(edits?.size && (!await confirmSavedText(ws,action,edits) || !control.isConnected))return;
      if (action === "create") {
        await request(path, {version});
        if(control.isConnected) signal("done");
      } else {
        const response = await fetch(path + "?" + new URLSearchParams({version}));
        if (!response.ok) throw new Error("exportUnavailable");
        const filename = /^attachment; filename="(translation\.(?:json|locres))"$/.exec(
          response.headers.get("Content-Disposition") || "")?.[1];
        if (!filename) throw new Error("exportUnavailable");
        const payload = await response.blob();
        if (!control.isConnected || route.project !== project || switchingLanguage) return;
        const url = URL.createObjectURL(payload);
        const download = el("a", {href: url, download: filename});
        download.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (error) {
      if (control.isConnected && error.body?.error === "context_review" && canEditText(ws)) review(error.body.id);
      else if (control.isConnected) {signal("error");notice(t(error.body?.error || "exportUnavailable"));}
    } finally {
      pending = false;
      control.setAttribute("aria-disabled", "false");
      if (control.isConnected) refreshProgress();
    }
  }, {hidden: true});
  const native=session.external_import && !ws.read_only && /^(json|csv|tsv|po|xlf|xliff|resx|srt|vtt|webvtt|collection|fcproj)$/.test(ws.import_format) &&
    formatExportControl({
      project,request,token:()=>session.token,notice,bilingual,
      active:()=>!sessionChanged && route.project===project && !switchingLanguage,
      sessionExpired:()=>sessionWarning(),
      confirmSaved:async()=>{
        const edits=textDrafts(ws,session.draft_scope);
        return !edits?.size || await confirmSavedText(ws,"download",edits);
      }
    });
  const timed=ws.media&&["film","episode","game"].includes(ws.start?.medium);
  const captionNote=el("small",{role:"status"});
  async function captions(fmt,original){
    if(pending||(!original&&choice?.action!=="download"))return;
    pending=true;
    try{
      const params=new URLSearchParams({subtitles:fmt,...(original?{original:"1"}:{version:choice.version})});
      if(!original){
        const edits=textDrafts(ws,session.draft_scope);
        if(edits?.size&&!await confirmSavedText(ws,"download",edits))return;
      }
      const res=await fetch(base(project)+"/text-export?"+params);
      if(!res.ok)throw Error();
      const {wide,fast,overlap}=JSON.parse(res.headers.get("X-SAID-Subtitle-Checks"));
      const blob=await res.blob();
      if(!control.isConnected||route.project!==project||switchingLanguage)return;
      captionNote.textContent=bilingual("Prüfhinweise","Review")+" · "+wide+bilingual(" zu breit"," wide")+" · "+fast+bilingual(" zu schnell"," fast")+" · "+overlap+bilingual(" überlappend"," overlapping");
      const url=URL.createObjectURL(blob);
      el("a",{href:url,download:(original?"transcript.":"translation.")+fmt}).click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch{notice(t("exportUnavailable"));}finally{pending=false;}
  }
  const translated=["srt","vtt"].map(f=>button(f.toUpperCase()+" · "+bilingual("Bearbeitet","Edited"),()=>captions(f,false),{disabled:true}));
  const sidecars=timed&&el("details",{className:"subtitle-sidecars"},
    el("summary",{},bilingual("Untertitel herunterladen","Download subtitles")),
    el("small",{},bilingual("Original enthält keine Änderungen. Für die bearbeitete Fassung zuerst den Textexport erstellen. Zeiten und Wortlaut prüfen, besonders nach Spracherkennung.","Original excludes edits. Create the text export first for the edited version. Check timing and wording, especially after speech recognition.")),
    el("div",{className:"row"},...["srt","vtt"].map(f=>button(f.toUpperCase()+" · Original",()=>captions(f,true))),...translated),captionNote);
  const guide=native && el("small",{className:"return-guide",hidden:true},
    ws.import_format==="fcproj"?
      bilingual(saidGermanCopy["app.create_the_text_export_first_then_download_a_private"],
        "Create the text export first. Then download a private project copy with updated dialogue notes and original paths. Audio and subtitles stay unchanged."):
      bilingual(saidGermanCopy["app.create_the_text_export_first_said_can_then_check_whe"],
        "Create the text export first. SAID can then check whether the original format is available."));
  updateTextExport = next => {
    if(native){
      guide.hidden=next?.action!=="create";
      native.update(next);
    }
    choice = next;
    for(const b of translated)b.disabled=next?.action!=="download";
    if(next?.action==="retry"){
      control.hidden=false;
      control.textContent=bilingual(saidGermanCopy["app.recheck_export"],"Recheck export");
      return;
    }
    if(next?.action==="review"){
      control.hidden=false;
      control.textContent=bilingual(saidGermanCopy["app.review_bible_before_export"],"Review Bible before export")+" · "+next.count;
      return;
    }
    control.hidden = next?.action !== "create" && next?.action !== "download";
    control.textContent = t(next?.action === "download" ? "exportDownload" : "exportCreate");
  };
  return native||timed?el("div",{className:"row export-actions"},control,native?.node,guide,sidecars):control;
}


function stopAssistant() {
  assistantView?.controller.abort();
  assistantView = undefined;
}

async function readAssistantReply(response, append) {
  if (!response.ok) {
    await response.json();
    throw new Error("assistantError");
  }
  if (response.headers.get("Content-Type")?.split(";")[0].trim().toLowerCase() !== "application/x-ndjson"
      || !response.body) throw new Error("assistantError");
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8", {fatal: true});
  let pending = "";
  function line(text) {
    if (!text.trim()) return false;
    const event = JSON.parse(text);
    if (typeof event?.error === "string") throw new Error("assistantError");
    if (event?.done === true) return true;
    if (typeof event?.delta !== "string") throw new Error("assistantError");
    append(event.delta);
    return false;
  }
  try {
    for (;;) {
      const {value, done} = await reader.read();
      pending += decoder.decode(value, {stream: !done});
      const lines = pending.split("\n");
      pending = lines.pop();
      if (lines.some(line) || (done && line(pending))) return;
      if (done) throw new Error("assistantError");
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

function assistantPanel(workspace) {
  const offer = session.assistant;
  if (!offer || workspace.id !== offer.workspace || !Array.isArray(offer.providers)) {
    stopAssistant();
    return null;
  }
  const hash = location.hash;
  if (assistantView?.workspace === workspace.id && assistantView.hash === hash) {
    assistantView.localize();
    return assistantView.panel;
  }
  stopAssistant();
  const controller = new AbortController();
  const {signal} = controller;
  const url = base(workspace.id) + "/assistant";
  const active = () => !signal.aborted && ["progress", "bible"].includes(route.view)
    && route.project === workspace.id && location.hash === hash;
  const providers = offer.providers.filter(provider => typeof provider?.id === "string"
    && provider.id && typeof provider.label === "string");
  const provider = el("select", {"aria-label": copy("assistantProvider")},
    providers.map(row => el("option", {value: row.id}, row.label)));
  const input = el("textarea", {rows: 2, placeholder: copy("assistantPrompt"),
    "aria-label": copy("assistantPrompt")});
  const send = el("button", {type: "submit"}, copy("assistantSend"));
  const log = el("ol", {className: "assistant-transcript", "aria-label": copy("assistantTitle")});
  const status = el("small", {className: "muted", role: "status"});
  let statusKey = "";
  let busy = true, historyUpdate = 0;
  const canSend = providers.length > 0 && !workspace.read_only;
  function showStatus(key) {
    statusKey = key;
    status.textContent = key ? t(key) : "";
  }
  function controls() {
    provider.disabled = busy || !canSend;
    input.disabled = busy || !canSend;
    send.disabled = busy || !canSend || !input.value.trim();
  }
  function message(role, text, providerId) {
    const label = role === "assistant" ? providers.find(row => row.id === providerId)?.label : undefined;
    return el("li", {}, el("small", {className: "muted"},
      copy(role === "user" ? "assistantYou" : "assistantTitle"), label && " · " + label), el("p", {}, text));
  }
  function row(event) {
    if (event?.kind === "message" && ["user", "assistant"].includes(event.role)
        && typeof event.text === "string") return message(event.role, event.text, event.provider);
    if (event?.kind === "change" && typeof event.target === "string") {
      return el("li", {className: "assistant-change"}, el("small", {className: "muted"},
        copy(event.state === "applied" ? "assistantChangeApplied" : "assistantChange")), " · ", event.target);
    }
    return null;
  }
  async function history() {
    const update = ++historyUpdate;
    const response = await fetch(url, {signal});
    if (!response.ok) throw new Error("assistantError");
    const result = await response.json();
    if (!Array.isArray(result?.events)) throw new Error("assistantError");
    if (active() && historyUpdate === update) {
      log.replaceChildren(...result.events.map(row).filter(Boolean));
      log.scrollTop = log.scrollHeight;
    }
  }
  async function submit(event) {
    event.preventDefault();
    const text = input.value.trim();
    if (busy || !canSend || !text || !active()) return;
    busy = true;
    historyUpdate++;
    input.value = "";
    controls();
    showStatus("assistantResponding");
    const output = document.createTextNode("");
    const selectedProvider = provider.value;
    log.append(message("user", text), message("assistant", output, selectedProvider));
    log.scrollTop = log.scrollHeight;
    let failed = false, completed = false;
    try {
      const response = await fetch(url, {method: "POST", headers: {
        "Content-Type": "application/json", "X-SAID-Token": session.token
      }, body: JSON.stringify({provider: selectedProvider, text, id: crypto.randomUUID()})});
      await readAssistantReply(response, delta => {
        if (!active()) return;
        const following = log.scrollHeight - log.scrollTop - log.clientHeight < 16;
        output.appendData(delta);
        if (following) log.scrollTop = log.scrollHeight;
      });
      completed = true;
    } catch {
      failed = true;
    }
    if (!active()) return;
    try {
      await history();
    } catch {
      failed = true;
    }
    if (!active()) return;
    if (!completed && !input.value) input.value = text;
    busy = false;
    controls();
    showStatus(failed ? "assistantError" : "");
  }
  input.addEventListener("input", controls);
  const panel = el("section", {className: "assistant-panel stack", "aria-label": copy("assistantTitle")},
    el("h2", {}, copy("assistantTitle")), log,
    canSend && el("form", {className: "assistant-compose", onsubmit: submit},
      input, el("div", {className: "assistant-actions"}, provider, send)),
    status);
  assistantView = {
    workspace: workspace.id, hash, panel, controller,
    localize() {
      localize(panel);
      showStatus(statusKey);
    },
    draft(text) {
      if (!active() || busy || !canSend || input.value.trim()) return false;
      input.value = text.slice(0, 8192);
      controls();
      input.focus();
      return true;
    },
    refresh() {
      if (busy || !active()) return;
      history().then(() => {
        if (active() && !busy) showStatus(canSend ? "" : "assistantUnavailable");
      }, () => {
        if (active() && !busy) showStatus("assistantError");
      });
    }
  };
  if (canSend && session.model_setup && !session.model_setup.read_only) {
    const view = assistantView;
    request("/api/model-setup").then(({models}) => {
      if (!active()) return;
      const missing = speechIds(models).filter(id => models[id]?.state === "unconfigured");
      if (!missing.length) return;
      const question = () => t("mediaModelQuestion").replace("{models}",
        missing.map(id => speechName(t,id,models)).join(", "));
      panel.append(el("small", {}, question), el("a", {href: "#/models"}, copy("models")),
        button(copy("bibleAsk"), () => {
          if (!view.draft(question())) showStatus("bibleDraftBusy");
        }));
    }).catch(() => { if (active()) panel.append(el("a", {href: "#/models"}, copy("models"))); });
  }
  controls();
  showStatus("assistantLoading");
  history().then(() => {
    if (active()) showStatus(canSend ? "" : "assistantUnavailable");
  }, () => {
    if (active()) showStatus("assistantError");
  }).finally(() => {
    if (!active()) return;
    busy = false;
    controls();
  });
  return panel;
}

function queuePager({title, empty, unavailable, newerLabel, olderLabel, readPage, renderRow,
  optional = false, untracked, pageSize, cursors = [null]}) {
  let nextCursor, queueRead = 0, pageReading = false, renderedPage = "", absent = false;
  const rows = el("ul", {className: "stack"});
  const queueStatus = el("small", {role: "status"});
  const newer = button(copy(newerLabel), () => {
    if (cursors.length > 1) {
      cursors.pop();
      refresh(true);
    }
  });
  const older = button(copy(olderLabel), () => {
    if (nextCursor) {
      cursors.push(nextCursor);
      refresh(true);
    }
  });
  newer.disabled = older.disabled = true;
  const range = pageSize && el("small", {className: "page-range"});
  const nav = el("div", {className: "row"}, newer, range, older);
  const footer=pageSize?pageTail(nav,newer,older):null;
  const section = el("section", {className: "stack", hidden: optional},
    el("strong", {}, title === "takesTitle" ? icon("takes") : title === "productionJobsTitle" && icon("queue"),
      copy(title)), queueStatus, pageSize ? [nav, rows, footer] : [rows, nav]);

  async function refresh(changePage = false) {
    if (absent || !section.isConnected || (pageReading && !changePage)) return;
    const read = ++queueRead;
    const onPage = () => read === queueRead && section.isConnected;
    pageReading = true;
    if (changePage) {
      rows.replaceChildren();
      renderedPage = "";
      newer.disabled = older.disabled = true;
      queueStatus.textContent = "";
    }
    try {
      const {items, cursor, tracked = true} = await readPage(cursors.at(-1));
      if (!onPage()) return;
      section.hidden = false;
      nav.hidden = !tracked;
      nextCursor = cursor;
      if (range) {
        const start = (cursors.length - 1) * pageSize;
        range.textContent = items.length ? number(start + 1) + " – " + number(start + items.length) : "";
      }
      newer.disabled = cursors.length < 2;
      older.disabled = !nextCursor;
      const signature = JSON.stringify([tracked, items]);
      const label=!tracked ? t(untracked) : items.length ? "" : t(empty);
      if(queueStatus.textContent!==label) queueStatus.textContent=label;
      if (signature === renderedPage) return;
      renderedPage = signature;
      rows.replaceChildren(...items.map(renderRow));
    } catch (error) {
      if (!onPage()) return;
      if(renderedPage && error.message==="local_session_required"){
        queueStatus.textContent=bilingual(saidGermanCopy["app.last_known_state_check_session"],"Last known state · Check session");
        return;
      }
      absent = optional && error.status === 404;
      section.hidden = absent;
      nav.hidden = false;
      nextCursor = null;
      newer.disabled = cursors.length < 2;
      older.disabled = true;
      renderedPage = "";
      rows.replaceChildren();
      queueStatus.textContent = t(unavailable);
    } finally {
      if (onPage()) {
        pageReading=false;
        footer?.update(cursors.length);
        // The list briefly collapses while the next cursor page is in flight.
        if(changePage && document.activeElement===nav) nav.scrollIntoView({block:"start"});
      }
    }
  }
  return {section, refresh};
}

function productionJobs(project) {
  return queuePager({
    title: "productionJobsTitle", empty: "productionJobsEmpty", untracked: "productionJobsUntracked",
    unavailable: "productionJobsUnavailable", newerLabel: "productionJobsNewer", olderLabel: "productionJobsOlder",
    optional: true,
    async readPage(before) {
      const query = before ? "?" + new URLSearchParams({before}) : "";
      const {jobs, next_cursor: cursor, tracked} = await request(base(project) + "/production-jobs" + query);
      return {items: jobs, cursor, tracked};
    },
    renderRow({job, state, generation, attempts, selected}) {
      return el("li", {className: "row"},
        el("code", {title: job}, job.slice(0, 8)),
        el("small", {}, copy("productionJob_" + state)),
        el("small", {}, () => t("productionJobDetails")
          .replace("{generation}", generation).replace("{attempts}", attempts)),
        !selected && el("small", {}, copy("productionJobNotSelected")));
    }
  });
}

function chapterControls(project, sandbox) {
  const endpoint = base(project) + "/chapters";
  const buttons = new Map();
  let absent = false, reading = false, shown = "", page, armed = null, armTimer, launching = null;
  let note = "", listNote = "";
  const status = el("small", {role: "status"}, () => note || listNote ? t(note || listNote) : "");
  const rows = el("ul", {className: "chapter-grid"});
  const section = el("section", {className: "stack chapters", hidden: true, "aria-label": copy("chaptersTitle")},
    el("h3", {}, icon("chapters"), copy("chaptersTitle")), status, rows);
  const phase = chapter => launching === chapter ? "chaptersLaunching" : armed === chapter ? "chaptersConfirm" : "chaptersRender";
  function sync() {
    for (const node of buttons.values()) node.disabled = launching !== null;
    localize(section);
  }
  function disarm() {
    clearTimeout(armTimer);
    if (armed !== null) {
      armed = null;
      sync();
    }
  }
  async function launch(item) {
    clearTimeout(armTimer);
    launching = item.chapter;
    armed = null;
    note = "";
    sync();
    try {
      await request(endpoint + "/launch",
        {revision: page.revision, chapter: item.chapter, request_id: crypto.randomUUID()});
      note = "chaptersLaunched";
    } catch (error) {
      const reason = "chaptersBlocked_" + error.body?.reason;
      note = error.body?.error === "chapterBlocked" && strings[reason] ? reason
        : error.body?.error === "chapterUnavailable" ? "chaptersUnavailable" : "chaptersLaunchFailed";
    } finally {
      launching = null;
      if (section.isConnected) {
        sync();
        refresh();
      }
    }
  }
  function press(item) {
    if (launching !== null) return;
    if (armed === item.chapter) {
      launch(item);
      return;
    }
    clearTimeout(armTimer);
    armed = item.chapter;
    armTimer = setTimeout(disarm, 5000);
    note = "";
    sync();
  }
  function row(item) {
    const labels = [item.chapter === page.active && "chaptersStateActive",
      item.blocked ? "chaptersBlocked_" + item.blocked : item.launchable ? "chaptersStateReady"
        : item.jobs && item.done === item.jobs ? "chaptersStateComplete" : null].filter(Boolean);
    let action = null;
    if (item.launchable && !page.read_only) {
      // All labels share one grid cell, so arming never changes the button width.
      action = button(["chaptersRender", "chaptersConfirm", "chaptersLaunching"].map(key =>
        el("span", {className: () => phase(item.chapter) === key ? "" : "chapter-ghost"}, copy(key))),
      () => press(item), {className: "chapter-action", "aria-live": "polite", onblur: () => {
        if (action.isConnected) disarm();
      }});
      action.prepend(icon("play"));
      action.disabled = launching !== null;
      buttons.set(item.chapter, action);
    }
    const active = item.chapter === page.active || item.running > 0;
    const complete = item.jobs && item.done === item.jobs;
    const symbol = active ? "progress" : complete ? "done" : item.failed ? "warning" :
      ({crosswalk_unverified: "layers", foreign_leases: "clock", no_jobs: "empty"})[item.blocked] ||
      (item.blocked ? "lock" : "chapters");
    const counts = () => t("chaptersCounts").replace("{done}", item.done).replace("{jobs}", item.jobs)
      .replace("{running}", item.running).replace("{failed}", item.failed);
    return el("li", {className: "chapter-row chapter-" + symbol},
      sandbox ? el("a", {className: "chapter-name", href: link("progress", project, "chapter:" + item.chapter)},
        icon(symbol), el("strong", {}, item.title), icon("arrow"))
        : el("div", {className: "chapter-name"}, icon(symbol), el("strong", {}, item.title)),
      item.jobs > 0 && el("progress", {value: item.done, max: item.jobs, "aria-label": item.title}),
      item.jobs > 0 && el("small", {className: "chapter-counts"},bilingual(saidGermanCopy["app.take_production_"],"Take production · "), counts),
      el("div", {className: "chapter-footer"},
        el("small", {className: "chapter-state"}, () => item.failed && item.launchable && !item.blocked ?
          bilingual(saidGermanCopy["app.can_start"],"Can start") : labels.map(t).join(" · ")),
        sandbox && item.failed>0 && button([icon("warning"),bilingual(saidGermanCopy["app.review_failures"],"Review failures")],()=>{
          if(!catalogPositions.has(sandbox)) catalogPositions.set(sandbox,new Map());
          const positions=catalogPositions.get(sandbox), card="chapter:"+item.chapter;
          const before=positions.get(card)||{};
          positions.set(card,{search:":failed",focusFailure:true,beforeDraft:before.beforeDraft||before});
          location.hash=link("progress",project,card);
        },{className:"chapter-failures"}),action));
  }
  function draw() {
    const focused = [...buttons].find(([, node]) => node === document.activeElement)?.[0];
    buttons.clear();
    if (!page.items.some(item => item.chapter === armed && item.launchable)) armed = null;
    rows.replaceChildren(...page.items.map(row));
    if (focused) buttons.get(focused)?.focus();
  }
  async function refresh() {
    if (absent || reading || !section.isConnected) return;
    reading = true;
    try {
      const result = await request(endpoint);
      if (!section.isConnected) return;
      page = result;
      section.hidden = false;
      listNote = result.items.length ? "" : "chaptersEmpty";
      const signature = JSON.stringify(result);
      if (signature !== shown) {
        shown = signature;
        draw();
      }
    } catch (error) {
      if (!section.isConnected) return;
      absent = error.status === 404;
      section.hidden = absent;
      listNote = "chaptersUnavailable";
      shown = "";
      page = undefined;
      buttons.clear();
      rows.replaceChildren();
    } finally {
      reading = false;
      localize(status);
    }
  }
  const away = event => {
    if (!section.isConnected) document.removeEventListener("click", away);
    else if (armed !== null && event.target.closest?.("button") !== buttons.get(armed)) disarm();
  };
  document.addEventListener("click", away);
  return {section, refresh};
}

function previewControl(workspace) {
  const offer = session.preview;
  if (!offer || workspace.read_only || offer.workspace !== workspace.id) return null;
  const endpoint = base(workspace.id) + "/preview";
  const canPoll = session.preview_status_available;
  const canRerender = canPoll && session.preview_rerender_available;
  const canPage = session.preview_queue_available;
  let state, job, variation, statusKey = null, reading = false, rendering = false, opening = false;
  const stateLabel = el("small", {className: "preview-status", role: "status"}, () => statusKey ? t(statusKey) : "");
  const status = el("small", {role: "status"});
  const canOpen = () => !canPoll || ["qc", "ready"].includes(state);
  const canRepeat = () => job && ["qc", "ready", "failed"].includes(state);
  function update() {
    localize(stateLabel);
    control.hidden = !!(canRerender && state && state !== "idle");
    control.disabled = rendering || opening || (canPoll && state !== "idle");
    if (review) review.disabled = opening || rendering || !canOpen();
    if (rerender) {
      rerender.hidden = !canRepeat();
      rerender.disabled = rendering || opening || !canRepeat();
    }
  }
  async function refreshStatus() {
    if (!canPoll || reading || rendering || !panel.isConnected) return;
    reading = true;
    try {
      const result = await request(endpoint + "?" + new URLSearchParams({revision: offer.revision}));
      if (!panel.isConnected || rendering) return;
      state = result.state;
      job = result.job;
      if (variation?.expected_job !== job) variation = undefined;
      statusKey = "previewState_" + state;
    } catch {
      if (!panel.isConnected || rendering) return;
      state = undefined;
      statusKey = "previewStatusUnavailable";
    } finally {
      reading = false;
      if (panel.isConnected) update();
    }
  }
  async function render(again) {
    if (rendering || opening || (again ? !canRepeat() : (canPoll && state !== "idle"))) return;
    rendering = true;
    update();
    status.textContent = "";
    try {
      if (again) variation ??= {expected_job: job, request_id: crypto.randomUUID()};
      const result = await request(endpoint + (again ? "/rerender" : ""),
        {revision: offer.revision, ...(again ? variation : {})});
      if (!canPoll) { status.textContent = t("queued"); return; }
      variation = undefined;
      job = result.job;
      state = "queued";
      statusKey = "previewState_queued";
    } catch {
      status.textContent = t("previewSubmissionFailed");
    } finally {
      rendering = false;
      update();
      refresh();
    }
  }
  const control = button(copy("previewRender"), () => render(false), {className: "primary"});
  const rerender = canRerender && button(copy("previewRerender"), () => render(true));
  async function openReview(target) {
    if (rendering || opening) return;
    const pageGeneration = generation;
    const hash = location.hash;
    opening = true;
    update();
    status.textContent = "";
    try {
      const result = await request(endpoint + "/review", {revision: offer.revision, ...(target ? {job: target} : {})});
      const current = await request("/api/session");
      if (pageGeneration !== generation || hash !== location.hash) return;
      if (current.preview?.revision !== offer.revision || current.preview.workspace !== workspace.id
          || !current.workspaces.some(ws => ws.id === result.workspace && ws.kind === "review")) {
        status.textContent = t("alphaUnavailable");
        return;
      }
      refreshSession(current);
      refreshWorkspaceSelector();
      location.hash = link("inbox", result.workspace, result.request_id);
    } catch (error) {
      if (pageGeneration === generation && hash === location.hash) status.textContent = t(error.message);
    } finally {
      opening = false;
      if (panel.isConnected) update();
    }
  }
  const review = session.preview_review_available && button(copy("alphaOpenPreview"), () => {
    if (canOpen()) openReview(canRerender ? job : undefined);
  });

  const queue = canPage && queuePager({
    title: "previewQueueTitle", empty: "previewQueueEmpty", unavailable: "previewStatusUnavailable",
    newerLabel: "previewNewerAttempts", olderLabel: "previewOlderAttempts",
    async readPage(after) {
      const query = new URLSearchParams({revision: offer.revision});
      if (after) query.set("after", after);
      const {items, next_cursor: cursor} = await request(endpoint + "/queue?" + query);
      return {items, cursor};
    },
    renderRow({job, state}) {
      return el("li", {className: "row"},
        el("code", {title: job}, job.slice(0, 8)),
        el("small", {}, copy("previewState_" + state)),
        state === "ready" && review && button(copy("alphaOpenPreview"), () => openReview(job)));
    }
  });
  function refresh() {
    return Promise.all([refreshStatus(), queue ? queue.refresh() : undefined]);
  }
  const panel = el("div", {className: "preview-work stack"}, stateLabel,
    el("div", {className: "row"}, control, rerender, review),
    status, queue && queue.section);
  update();
  return {panel, refresh};
}

const number = value => new Intl.NumberFormat(language, {maximumFractionDigits: 3}).format(value);

function sceneRegister(ws) {
  const title = el("h2", {id: "scene-register-title"}, copy("sceneRegisterTitle"));
  const body = el("div", {className: "scene-register-body"});
  const section = el("section", {className: "scene-register", "aria-labelledby": title.id}, title, body);
  queueMicrotask(async () => {
    try {
      const {build, coverage, scenes, pilot, catalog_counts: catalogCounts} =
        await request(base(ws.id) + "/scene-register");
      if (!section.isConnected) return;
      const counted = (key, value) => () => t(key).replace("{count}", number(value));
      const term = (prefix, value) => {
        const key = prefix + value;
        const translated = t(key);
        return translated === key ? value.replaceAll("_", " ") : translated;
      };
      const dataCount = ({key, value, unit}) => el("li", {},
        () => `${term("sceneCount_", key)} · ${number(value)} ${term("sceneUnit_", unit)}`);
      const field = (name, value) => el("div", {}, el("dt", {}, copy(name)), el("dd", {}, value));
      const rows = scenes.map(scene => el("li", {className: "scene-register-row"},
        el("div", {className: "scene-register-title"},
          el("strong", {}, scene.label),
          scene.engine_window_missing && el("small", {}, copy("sceneBoundaryUnknown")),
          scene.id === pilot.scene_id && el("div", {className: "scene-register-pilot"},
            el(pilot.workspace ? "a" : "small", pilot.workspace ? {href: link("inbox", pilot.workspace)} : {},
              counted("scenePilot", pilot.cases)),
            el("small", {}, () => t("scenePilotVerdicts").replace("{pending}", number(pilot.pending))
              .replace("{rejected}", number(pilot.rejected)).replace("{accepted}", number(pilot.accepted))))),
        el("ul", {className: "scene-register-variants"}, ...scene.variants.map(variant =>
          el("li", {}, el("dl", {className: "scene-register-fields"},
            field("sceneEdition", el("span", {}, copy("sceneKind_" + variant.kind),
              el("small", {}, variant.variant_id))),
            field("sceneEvidence", el("span", {}, counted("sceneSources", variant.evidence),
              variant.window_ms !== null && el("small", {}, counted("scenePlaybackSeconds", variant.window_ms / 1000)))),
            field("sceneStatus", copy("sceneState_" + variant.state))))))));
      body.replaceChildren(el("p", {className: "scene-register-scope"},
        el("span", {}, counted(coverage.complete ? "sceneScopeComplete" : "sceneScopeSlice", coverage.known_scenes)),
        el("span", {}, coverage.total_scenes === null ? copy("sceneTotalUnknown") : counted("sceneTotal", coverage.total_scenes)),
        el("span", {}, build)),
      el("small", {className: "scene-register-description"}, coverage.scope),
      rows.length ? el("ul", {className: "scene-register-rows"}, ...rows) : null,
      catalogCounts.length ? el("details", {className: "scene-register-counts"},
        el("summary", {}, copy("sceneInventoryCounts")), el("ul", {}, ...catalogCounts.map(dataCount))) : null);
    } catch {
      if (section.isConnected) body.replaceChildren(el("p", {role: "status"}, copy("sceneRegisterUnavailable")));
    }
  });
  return section;
}

// Only the synthetic host supplies samples. Drafts never leave this browser tab.
const sampleDrafts = new WeakMap();
const takeDrafts = new WeakMap();
const catalogPositions = new WeakMap();
const videoPosition=ws=>catalogPositions.get(ws.sandbox)?.get("index:video");

function titleProgress(ws,l){
  return [shelfProgress(ws,l),dubReview(videoPosition(ws),l),draftCount(ws)>0 && draftButton(ws)];
}

function mediaChoices(sandbox) {
  return [["video", "Videos", "chapters"], ["audio", sandbox.scan ? bilingual(saidGermanCopy["app.bink_audio_tracks"],"Bink audio tracks") : bilingual(saidGermanCopy["app.audio_files"],"Audio files"), "takes"], ["banks", bilingual(saidGermanCopy["app.archive_tracks"],"Archive tracks"), "radio"]]
    .filter(([id]) => sandbox.index[id]);
}

function collectionTile(project, path, symbol, label, count) {
  return el("a", {className: "collection-tile", href: link("progress", project, path)},
    icon(symbol), el("strong", {}, label), el("small", {}, number(count)), icon("arrow"));
}

function sandboxOverview(project, sandbox) {
  const tile = (...args) => collectionTile(project, ...args);
  const symbols = {world: "people", tutorial: "bible", radio: "radio", ambient: "progress", unknown: "inbox"};
  const media = mediaChoices(sandbox);
  return el("section", {className: "collection-overview stack"},
    el("h3", {}, icon("people"), copy("catalogFree")),
    el("div", {className: "collection-grid"}, sandbox.groups.map(group =>
      tile("group:" + group.id, symbols[group.id] || "takes", group.title, group.count))),
    media.length > 0 && [el("h3", {}, icon("projects"), bilingual(saidGermanCopy["app.local_index"],"Local index")),
      el("small", {}, bilingual(saidGermanCopy["app.file_names_and_archive_addresses_from_the_local_inde"],"File names and archive addresses from the local index")),
      el("div", {className: "collection-grid assets media-grid"}, media.map(([id, title, symbol]) =>
        tile("index:" + id, symbol, title, sandbox.index[id])))],
    el("h3", {}, icon("layers"), copy("catalogAssets")),
    el("div", {className: "collection-grid assets"}, ["text", "texture"].map(kind =>
      tile(kind, kind, copy("catalog_" + kind), sandbox.samples[kind].length))));
}

const assetKinds=s=>s.scan ? [] : s.screen ? ["text","frames"] : ["text","texture"];
const assetIcon=k=>k==="frames"?"texture":k;
const assetName=(s,k)=>s.screen ? (k==="frames"? bilingual(saidGermanCopy["app.on_screen_text"],"On-screen text"):
  bilingual(saidGermanCopy["app.subtitles"],"Subtitles")) : t("catalog_"+k);

const initialFrame=screen=>({x:50,y:30,start:0,end:screen.markers[0].end_ms/1000});

function sampleChanged(sandbox,kind,index){
  const drafts=sampleDrafts.get(sandbox);
  if(!drafts) return false;
  const key=kind+index;
  const text=drafts.get(key);
  if(text!=null && text!==sandbox.samples[kind][index][2]) return true;
  if((drafts.get(key+":scale")??"100")!=="100" || drafts.has(key+":frame:pending")) return true;
  const frame=drafts.get(key+":frame");
  return !!frame && Object.entries(initialFrame(sandbox.screen)).some(([name,value])=>frame[name]!==value);
}

let studioDrafts=()=>[];
function draftCount(ws){
  return sampleDraftCount(ws)+(textDrafts(ws,session.draft_scope)?.size || 0)+
    bibleDrafts(ws.id).length+studioDrafts(ws.sandbox).length+Number(hasProjectTake(ws));
}

function sampleDraftCount({sandbox}){
  if(!sandbox || sandbox.scan) return 0;
  let count=takeDrafts.get(sandbox)?.size??0;
  for(const kind of assetKinds(sandbox)){
    sandbox.samples[kind].forEach((_,index)=>{if(sampleChanged(sandbox,kind,index)) count++;});
  }
  return count;
}

function draftButton(ws){
  const buttonNode=button([],()=>showJump([],"",ws),
    {className:"draft-list",title:bilingual(saidGermanCopy["app.drafts_for_this_title_in_the_tab"],"Drafts for this title in the tab")});
  buttonNode.refresh=()=>{
    const count=draftCount(ws);
    dom("draft-backup")?.refresh();
    buttonNode.hidden=!count;
    buttonNode.replaceChildren(icon("layers"),bilingual(saidGermanCopy["app.drafts"],"Drafts")+" · "+count);
  };
  buttonNode.refresh();
  return buttonNode;
}

function framePreview(ws,preview,drafts,key) {
  const l=bilingual;
  const clip=ws.sandbox.screen.markers;
  const last=clip.at(-1).end_ms/1000;
  const capture=key+":frame";
  const incomplete=capture+":pending";
  const initial=initialFrame(ws.sandbox.screen);
  const data={...initial,...drafts.get(capture)};
  const video=el("video",{muted:true,controls:true,playsInline:true,preload:"auto"});
  const controller=new AbortController();
  let src;
  import("./studio.js").then(({loadSample})=>loadSample(base(ws.id),"preview.mp4",controller.signal))
    .then(blob=>{
      if(!controller.signal.aborted) video.src=src=URL.createObjectURL(blob);
    }).catch(()=>{status.textContent=l(saidGermanCopy["app.test_clip_unavailable"],"Test clip unavailable");});
  const disposePrevious=stopProcessPanel;
  stopProcessPanel=()=>{
    disposePrevious?.();
    controller.abort();
    video.pause();
    if(src) URL.revokeObjectURL(src);
  };
  const stage=el("div",{className:"frame-stage"},video,preview);
  const status=el("small",{role:"status"});
  const inputs={};
  const positions={};
  const n=number=>number.toLocaleString(document.documentElement.lang,{minimumFractionDigits:2,maximumFractionDigits:2});
  const clock=()=>Math.min(last,Math.round(video.currentTime*100)/100);
  const mark=(field,label)=>button([icon("clock"),label],()=>{
    video.pause();
    inputs[field].value=clock();
    inputs[field].dispatchEvent(new Event("input",{bubbles:true}));
  });
  const startHere=mark("start",l(saidGermanCopy["app.start_here"],"Start here"));
  const endHere=mark("end",l(saidGermanCopy["app.end_here"],"End here"));
  function place(x,y){
    preview.style.left=x+"%";
    preview.style.top=y+"%";
    preview.style.transform="translate(-"+x+"%,-"+y+"%)";
    for(const [key,value] of [["x",x],["y",y]]){
      positions[key].textContent=value+" %";
      inputs[key].value=value;
      inputs[key].setAttribute("aria-valuetext",value+" %");
    }
  }
  let drag;
  preview.onpointerdown=event=>{
    if(!event.isPrimary || event.button!==0 || drag || preview.hidden) return;
    video.pause();
    const bounds=stage.getBoundingClientRect(),box=preview.getBoundingClientRect();
    drag={id:event.pointerId,left:event.clientX,top:event.clientY,x:data.x,y:data.y,
      width:bounds.width-box.width,height:bounds.height-box.height};
    preview.setPointerCapture(event.pointerId);
  };
  preview.onpointermove=event=>{
    if(event.pointerId!==drag?.id) return;
    const move=(base,delta,extent)=>extent>0 ? Math.max(10,Math.min(90,Math.round(base+delta*100/extent))) : base;
    drag.x=move(data.x,event.clientX-drag.left,drag.width);
    drag.y=move(data.y,event.clientY-drag.top,drag.height);
    place(drag.x,drag.y);
  };
  preview.onpointerup=event=>{
    if(event.pointerId!==drag?.id) return;
    const {x,y}=drag;
    drag=null;
    if(data.x===x && data.y===y) return;
    Object.assign(data,{x,y});
    inputs.x.dispatchEvent(new Event("input",{bubbles:true}));
  };
  preview.onlostpointercapture=preview.onpointercancel=event=>{
    if(event.pointerId===drag?.id){drag=null;place(data.x,data.y);}
  };
  function show() {
    if(!drag) place(data.x,data.y);
    const unavailable=video.readyState<1 || video.error || video.seeking;
    startHere.disabled=!!unavailable || !(clock()<inputs.end.valueAsNumber);
    endHere.disabled=!!unavailable || !(clock()>inputs.start.valueAsNumber);
    if(inputs.start?.validity.customError) {preview.hidden=true;return;}
    preview.hidden=video.currentTime<data.start || video.currentTime>=data.end;
    const tip=unavailable || !video.paused ? "" : startHere.disabled ?
      l(saidGermanCopy["app._start_before_"]," · Start before ")+n(data.end)+" s" : endHere.disabled ?
      l(saidGermanCopy["app._end_after_"]," · End after ")+n(data.start)+" s" : "";
    status.textContent=video.error?l(saidGermanCopy["app.test_clip_unavailable"],"Test clip unavailable"):
      n(video.currentTime)+" s · "+(preview.hidden?l(saidGermanCopy["app.outside_selection"],"Outside selection"):l(saidGermanCopy["app.visible"],"Visible"))+tip;
  }
  function apply(values) {
    inputs.start.setCustomValidity("");
    drafts.delete(incomplete);
    Object.assign(data,values);
    for(const k in inputs) inputs[k].value=data[k];
    drafts.set(capture,{...data});
    video.currentTime=data.start;
    show();
  }
  function control(k,label,position=false) {
    const input=inputs[k]=el("input",{type:position?"range":"number",min:position?10:0,max:position?90:last,
      step:position?1:.01,value:data[k]});
    input.oninput=()=>{
      if(position) {
        data[k]=Number(input.value);
        drafts.set(capture,{...data});
        show();
        return;
      }
      const start=inputs.start.valueAsNumber,end=inputs.end.valueAsNumber;
      if(!(0<=start && start<end && end<=last) || inputs.start.validity.stepMismatch || inputs.end.validity.stepMismatch){
        drafts.set(incomplete,{start:inputs.start.value,end:inputs.end.value});
        preview.hidden=true;
        status.textContent=l(saidGermanCopy["app.start_before_end_0_to_"],"Start before end, 0 to ")+last+" s";
        inputs.start.setCustomValidity(status.textContent);
        video.pause();
        show();
        return;
      }
      inputs.start.setCustomValidity("");
      drafts.delete(incomplete);
      Object.assign(data,{start,end});
      drafts.set(capture,{...data});
      video.currentTime=start;
      show();
    };
    return el("label",{className:"field"},el("small",{},label,position && (positions[k]=el("b",{}))),input);
  }
  for(const event of ["loadedmetadata","seeking","seeked","timeupdate","pause","playing","error"]) video.addEventListener(event,()=>{
    if(event==="loadedmetadata") video.currentTime=data.start;
    show();
  });
  const node=el("div",{className:"frame-preview stack"},stage,status,
    el("div",{className:"row mark-frame"},startHere,endHere),
    el("div",{className:"row"},clip.map(({title,start_ms,end_ms})=>button(title,()=>{
      apply({start:start_ms/1000,end:end_ms/1000});
      node.dispatchEvent(new Event("input",{bubbles:true}));
    }))),
    el("div",{className:"goal-grid"},control("start",l(saidGermanCopy["app.show_from_s_"],"Show from (s)")),
      control("end",l(saidGermanCopy["app.hide_from_s_"],"Hide from (s)")),control("x",l("Horizontal","Horizontal"),true),control("y",l(saidGermanCopy["app.vertical"],"Vertical"),true)),
    el("small",{},l(saidGermanCopy["app.drag_the_text_or_use_the_sliders_the_test_clip_stays"],
      "Drag the text or use the sliders. The test clip stays unchanged.")));
  function restorePending(values){
    if(!values) return;
    inputs.start.value=values.start;
    inputs.end.value=values.end;
    inputs.start.oninput();
  }
  restorePending(drafts.get(incomplete));
  show();
  return {node,reset:()=>apply(initial),snapshot:()=>({data:{...data},pending:drafts.get(incomplete)}),
    restore:saved=>{apply(saved.data);restorePending(saved.pending);}};
}
function sampleEditor(ws, kind, ordinal) {
  const {sandbox}=ws;
  if (!sampleDrafts.has(sandbox)) sampleDrafts.set(sandbox, new Map());
  const drafts = sampleDrafts.get(sandbox);
  const searchLabel=assetName(sandbox,kind)+bilingual(saidGermanCopy["app._search"]," · Search");
  const approved=sampleReviews(sandbox);
  const savedKey=kind+":filter";
  const draftList=draftButton(ws);
  const saved=ordinal==null && drafts.get(savedKey);
  let mode=saved?.mode||"all",last;
  const search=el("input",{type:"search",value:saved?.query||"",placeholder:searchLabel,
    "aria-label":searchLabel,oninput:()=>filter()});
  const meter=el("progress",{"aria-label":bilingual(saidGermanCopy["app.review_progress"],"Review progress")});
  const status=el("strong",{role:"status"});
  const pendingCards=()=>[...section.querySelectorAll(".sample-card:not([hidden]) .review-item[aria-pressed=false]")]
    .map(node=>node.closest(".sample-card"));
  function focusNext(){
    if(!pendingCards().length){
      mode="open";
      filter();
    }
    const remaining=pendingCards();
    const target=remaining.find(row=>last && (last.compareDocumentPosition(row)&Node.DOCUMENT_POSITION_FOLLOWING))??remaining[0];
    target?.querySelector("input").focus();
  }
  const next=button([bilingual(saidGermanCopy["app.next_pending_item"],"Next pending item"),icon("arrow")],focusNext);
  const modes=[
    ["all","layers",bilingual(saidGermanCopy["app.all"],"All")],["open","clock",bilingual(saidGermanCopy["app.pending"],"Pending")],
    ["done","reviewed",bilingual(saidGermanCopy["app.reviewed"],"Reviewed")],["invalid","warning",bilingual(saidGermanCopy["app.check_input"],"Check input")]
  ];
  const choices=el("div",{className:"sample-filters",role:"group","aria-label":bilingual(saidGermanCopy["app.review_status"],"Review status")});
  for(const [key,symbol,title] of modes){
    choices.append(button([icon(symbol),title,el("span")],()=>{mode=key;filter();}));
  }
  const clear=button([icon("undo"),bilingual(saidGermanCopy["app.reset_filters"],"Reset filters")],()=>{
    mode="all";search.value="";filter();search.focus();
  });
  const note=el("small",{role:"status"});
  function filter(keep){
    const query=search.value.trim().toLocaleLowerCase();
    drafts.set(savedKey,{mode,query:search.value});
    const counts={all:0,open:0,done:0,invalid:0};
    let kept=false;
    for(const row of section.querySelectorAll(".sample-card")){
      const review=row.querySelector(".review-item");
      const found=(row.dataset.source+" "+row.querySelector("input").value).toLocaleLowerCase().includes(query);
      const state=review.getAttribute("aria-pressed")==="true"?"done":"open";
      if(found){
        counts.all++;counts[state]++;
        if(review.disabled) counts.invalid++;
      }
      const show=found && (mode==="all" || mode===state || (mode==="invalid" && review.disabled));
      let hint=row.querySelector(".kept-hint");
      if(!show && row===keep){
        kept=true;
        if(!hint){
          hint=el("small",{className:"kept-hint"},bilingual(saidGermanCopy["app.edited_outside_filter"],"Edited · outside filter"));
          row.prepend(hint);
        }
      }
      if(hint) hint.hidden=show;
      row.hidden=!show && row!==keep;
    }
    modes.forEach(([key],i)=>{
      const button=choices.children[i];
      button.querySelector("span").textContent=String(counts[key]);
      button.setAttribute("aria-pressed",String(key===mode));
    });
    const text=counts.all ? Math.floor(100*counts.done/counts.all)+" % · "+counts.done+"/"+counts.all+
      bilingual(saidGermanCopy["app._reviewed"]," reviewed") : t("quickEmpty");
    status.textContent=text;
    meter.max=counts.all||1;
    meter.value=counts.done;
    meter.setAttribute("aria-valuetext",text);
    clear.hidden=!query && mode==="all";
    next.disabled=!counts.open && !pendingCards().length;
    note.hidden=!kept && !!counts[mode];
    note.textContent=kept?bilingual(saidGermanCopy["app.this_draft_stays_visible_until_you_filter_again_"],"This draft stays visible until you filter again."):
      bilingual(saidGermanCopy["app.no_matching_items_"],"No matching items.");
  }
  const section=el("section",{className:"sample-editor stack"},
    el("div",{className:"row"},search,clear,draftList),
    el("div",{className:"sample-status"},meter,status,next),choices,note,
    el("p", {className: "muted"}, copy("catalogDrafts")),
    sandbox.samples[kind].map(([title, source, target], index) => {
      const key = kind + index;
      const undoKey=key+":before-reset";
      const preview = el("div", {className: kind === "texture" ? "sample-sign sign-" + index : "sample-caption"});
      const frame=kind==="frames" && sandbox.studio ? framePreview(ws,preview,drafts,key) : null;
      // Keep pasted text intact, even when it cannot yet be marked reviewed.
      const limit=80;
      const warning=el("small",{className:"length-warning",id:"length-"+key,role:"alert",hidden:true});
      const input = el("input", {value: drafts.get(key) ?? target, "aria-describedby":warning.id, oninput: () => {
        drafts.set(key, input.value);
        render(false);
      }});
      const original = button(copy("source"), () => render(true));
      const translated = button(copy("translation"), () => render(false));
      const scale = el("select", {"aria-label": copy("fontSize"), onchange: () => {
        drafts.set(key + ":scale", scale.value);
        resize();
      }}, [70, 85, 100, 115, 130].map(value => el("option", {value,
        selected: String(value) === (drafts.get(key + ":scale") || "100")}, value + " %")));
      const length = el("small", {className: "draft-length"});
      function resize() {
        preview.style.setProperty("--preview-scale", Number(scale.value) / 100);
      }
      function render(showSource) {
        preview.textContent = showSource ? source : input.value;
        original.setAttribute("aria-pressed", String(showSource));
        translated.setAttribute("aria-pressed", String(!showSource));
        const count=Array.from(input.value).length;
        length.textContent = count + " / " + limit;
        warning.hidden=count<=limit;
        warning.textContent=warning.hidden?"":bilingual(
          saidGermanCopy["app.full_text_retained_shorten_to_80_characters_before_r"],
          "Full text retained. Shorten to 80 characters before review.");
        input.setAttribute("aria-invalid",String(!warning.hidden));
        resize();
      }
      render(false);
      const undo=button([icon("undo"),bilingual(saidGermanCopy["app.undo_reset"],"Undo reset")],()=>{
        const previous=drafts.get(undoKey);
        if(!previous) return;
        input.value=previous.value;
        scale.value=previous.scale;
        drafts.set(key,input.value);
        drafts.set(key+":scale",scale.value);
        if(frame && previous.frame) frame.restore(previous.frame);
        if(previous.approved) approved.add(key); else approved.delete(key);
        drafts.delete(undoKey);
        render(false);
        refresh();
        input.focus();
      },{className:"undo-reset",title:bilingual(saidGermanCopy["app.restore_previous_draft"],"Restore previous draft")});
      const review=button("",()=>{
        if(approved.has(key)) approved.delete(key); else approved.add(key);
        refresh(false);
        if(card.hidden){
          if(pendingCards().length) focusNext();
          else choices.querySelector('[aria-pressed="true"]').focus();
        }
      },{className:"review-item"});
      function refresh(keep=true){
        const done=approved.has(key);
        undo.hidden=!drafts.has(undoKey);
        review.setAttribute("aria-pressed",String(done));
        review.disabled=!warning.hidden || !input.value.trim() || !!frame?.node.querySelector("input:invalid");
        review.replaceChildren(icon(done?"reviewed":"search"),done?bilingual(saidGermanCopy["app.reviewed"],"Reviewed"):bilingual(saidGermanCopy["app.mark_reviewed"],"Mark reviewed"));
        if(section.isConnected){
          draftList.refresh();
          filter(keep?card:null);
          main.querySelector(".project-meter")?.paint();
        }
      }
      function invalidate(){
        drafts.delete(undoKey);
        approved.delete(key);
        refresh();
      }
      const card=el("article", {className: "sample-card",onfocusin:()=>{last=card},oninput:invalidate},
        el("div", {className: "stack"}, el("strong", {}, title),
          el("small", {}, copy("source"), " · ", source),
          el("label", {className: "field"}, el("small", {}, copy("translation")), input),warning,
          el("div", {className: "row"}, button([icon("assistant"), copy("agentSuggest")], () => openAgent({input, source,limit})),
          review,button(copy("catalogReset"), () => {
            if(!drafts.has(undoKey)) drafts.set(undoKey,{value:input.value,scale:scale.value,
              approved:approved.has(key),frame:frame?.snapshot()});
            drafts.delete(key);
            drafts.delete(key + ":scale");
            if(frame) frame.reset();
            scale.value = "100";
            input.value = target;
            approved.delete(key);
            refresh();
            render(false);
            undo.focus();
          }),undo)), el("div", {className: "stack"},
            el("div", {className: "row sample-controls"}, original, translated, scale, length), frame?.node || preview));
      card.dataset.source=title+" "+source;
      card.refresh=refresh;
      scale.addEventListener("change",invalidate);
      return card;
    }));
  for(const card of section.querySelectorAll(".sample-card")) card.refresh();
  filter();
  if (/^\d+$/.test(ordinal)) queueMicrotask(()=>section.querySelectorAll(".sample-card input:not([type])")[Number(ordinal)]?.focus());
  return section;
}

function screenOverview(ws) {
  const {screen,studio}=ws.sandbox;
  const episodes=session.workspaces.filter(row=>screen.series && row.sandbox?.screen?.series===screen.series);
  return el("section",{className:"production-queue stack catalog-home"},
    el("h2",{},icon("chapters"),screen.episode ? screen.series+bilingual(saidGermanCopy["app._season_1"]," · Season 1") : bilingual(saidGermanCopy["app.movie"],"Movie")),
    episodes.length>0 && el("div",{className:"row episode-list"},episodes.map(row=>el("a",{
      href:link("progress",row.id),"aria-current":row===ws ? "page":null},row.label))),
    el("small",{},"Demo · ",screen.file,bilingual(saidGermanCopy["app._sample_chapter_markers"]," · Sample chapter markers")),
    mediaMarkers(screen.markers,studio ? i=>link("progress",ws.id,"studio:marker:"+i) : null),
    el("div",{className:"collection-grid"},assetKinds(ws.sandbox).map(kind=>
      collectionTile(ws.id,kind,assetIcon(kind),assetName(ws.sandbox,kind),ws.sandbox.samples[kind].length))));
}

function openVideoFilter(ws,mode,trackFilter="",query=""){
  const {sandbox,id}=ws;
  if(!catalogPositions.has(sandbox)) catalogPositions.set(sandbox,new Map());
  const positions=catalogPositions.get(sandbox);
  const position=positions.get("index:video")??{};
  Object.assign(position,{mode,trackFilter,query,offset:0,focusFilter:true});
  positions.set("index:video",position);
  const href=link("progress",id,"index:video");
  if(location.hash===href) navigate();
  else location.hash=href;
}

function scanOverview(ws) {
  const {id,sandbox}=ws;
  const video=videoPosition(ws);
  const {scan,groups,index}=sandbox;
  const l=bilingual;
  return el("section",{className:"scan-overview stack"},
    el("h2",{},icon("projects"),l(saidGermanCopy["app.local_scans"],"Local scans")),
    dubReview(video,l,mode=>openVideoFilter(ws,mode)),
    el("div",{className:"collection-grid"},
      groups.map(row=>collectionTile(id,"group:"+row.id,"takes",row.title,row.count)),
      mediaChoices(sandbox).map(([key,title,symbol])=>collectionTile(id,"index:"+key,symbol,title,index[key]))),
    !groups.length && el("p",{},l(saidGermanCopy["app.no_dialogue_index_attached_"],"No dialogue index attached.")),
    el("small",{},!!index.video && l(saidGermanCopy["app.video_previews_require_a_linked_local_file_"],
      "Video previews require a linked local file. "),
      !!index.banks && l(saidGermanCopy["app.archive_streams_are_sampled_"],"Archive streams are sampled. "),
      l(saidGermanCopy["app.chapters_speakers_and_textures_are_not_inferred_from"],
        "Chapters, speakers and textures are not inferred from IDs or filenames.")),
    scan.rpf!=null && el("section",{className:"scan-evidence stack"},
      el("h3",{},icon("bible"),l(saidGermanCopy["app.profile_records_sha_256_checked_locally"],"Profile records · SHA-256 checked locally")),
      el("div",{className:"scan-stats"},[["rpf","RPF"],["awc",l(saidGermanCopy["app.awc_locations"],"AWC locations")],
        ["bink","Bink"],["tracks",l(saidGermanCopy["app.audio_tracks"],"Audio tracks")],["rows",l(saidGermanCopy["app.text_pairs"],"Text pairs")]].map(
          ([key,name])=>el("div",{},el("strong",{},number(scan[key])),el("small",{},name)))),
      el("small",{},l(saidGermanCopy["app.profile_counts_and_local_records_are_separate_source"],
        "Profile counts and local records are separate sources. An ID alone does not establish an audio match."))));
}

function sandboxDetail(ws) {
  const {sandbox, id} = ws;
  const [type, key, ordinal, origin, parent] = route.card.split(":");
  if (!catalogPositions.has(sandbox)) catalogPositions.set(sandbox, new Map());
  const positions = catalogPositions.get(sandbox);
  const position = positions.get(route.card) || {};
  const asset = assetKinds(sandbox).includes(type);
  const item = (type === "chapter" ? sandbox.chapters : type === "group" ? sandbox.groups : [])
    .find(row => row.id === key);
  if (item || (type === "index" && Object.hasOwn(sandbox.index, key))) positions.set(route.card, position);
  const body = el("section", {className: "production-queue stack catalog-detail"});
  const url = part => link("progress", id, part);
  const indexed = Object.hasOwn(sandbox.index, key);
  if ((type === "index" && indexed) || (type === "studio" && sandbox.studio)) {
    if (type === "studio" && key === "take" && (origin === "chapter" || origin === "group") && parent) {
      const section = origin === "chapter" ? sandbox.chapters : sandbox.groups;
      const previous = section.find(row => row.id === parent);
      if(previous) body.append(el("a",{className:"catalog-back",href:url(origin+":"+parent)},
        icon("arrow"),previous.title));
    }
    import("./studio.js").then(({inventory, studio, studioDrafts:readDrafts}) => {
      studioDrafts=readDrafts;
      if (!body.isConnected) return;
      if (type === "index") {
        const listing=inventory({endpoint: base(id), key, url, position, enabled: sandbox.studio, request,
          label:mediaChoices(sandbox).find(([id])=>id===key)?.[1],
          showMovie:target=>{
            const video=positions.get("index:video")||{};
            video.fromAudio=target;
            positions.set("index:video",video);
            location.hash=url("index:video");
          }});
        body.append(listing);
        stopProcessPanel=listing.dispose;
      } else {
        const editor = studio({sandbox,soundStudio:session.sound_studio===true,plan:addTakeTask(ws), returnDemo:navigate, endpoint: base(id), key, ordinal, request, t});
        body.append(editor.panel);
        stopProcessPanel = editor.dispose;
      }
    }).catch(() => body.append(el("p", {role: "alert"},
      type === "index" ? saidGermanCopy["app.control_2"] :
        saidGermanCopy["app.control_3"])));
    return body;
  }
  if (sandbox.screen && type === "chapters") {
    body.append(el("h2",{},icon("chapters"),t("chaptersTitle")+" · "+sandbox.screen.file),
      mediaMarkers(sandbox.screen.markers,sandbox.studio ? i=>url("studio:marker:"+i) : null));
    return body;
  }
  if (type === "chapters" || type === "groups") {
    const chapters = type === "chapters";
    const heading = el("h2", {tabIndex: -1}, t(chapters ? "chaptersTitle" : "catalogFree"));
    body.append(heading, el("div", {className: "collection-grid"},
      (chapters ? sandbox.chapters : sandbox.groups).map(row =>
        collectionTile(id, (chapters ? "chapter:" : "group:") + row.id, chapters ? "chapters" : "people", row.title, row.count))));
    queueMicrotask(() => heading.isConnected && heading.focus());
    return body;
  }
  if (!item && !asset) {
    body.append(el("p", {role: "alert"}, copy("quickEmpty")));
    return body;
  }
  const title = el("h2", {tabIndex: -1}, asset ? assetName(sandbox,type) : item.title + " · " + number(item.count));
  body.append(title);
  queueMicrotask(() => title.isConnected && title.focus());
  if (asset) body.append(sampleEditor(ws, type, key));
  else {
    if (!takeDrafts.has(sandbox)) takeDrafts.set(sandbox, new Map());
    const takes = takesSection({endpoint: base(id) + (sandbox.scan?"/sandbox-cues":"/takes"), plan:addTakeTask(ws), collection: {indexed:!!sandbox.scan,openAgent, position, [type]: key, speakers: item.speakers,
        drafts: takeDrafts.get(sandbox), card:route.card, title:item.title,
        draftList:sandbox.scan?null:draftButton(ws),
        restoreList:()=>{
          positions.set(route.card,position.beforeDraft);
          navigate();
        },
        editor: sandbox.studio ? take => url("studio:take:" + take.slice(0, 8) + ":" + type + ":" + key) : null},
      request, t, copy, queuePager, player});
    body.append(takes.section);
    let timer;
    async function refresh() {
      if (!body.isConnected) return;
      await takes.refresh();
      if (body.isConnected && !sandbox.scan) timer = setTimeout(refresh, 2000);
    }
    stopProcessPanel = () => { clearTimeout(timer); takes.stop(); };
    queueMicrotask(refresh);
  }
  return body;
}

function languagePicker(ws) {
  if (!ws.language_group) return null;
  const siblings = session.workspaces.filter(other=>other.language_group===ws.language_group);
  if (siblings.length<2) return null;
  const select=el("select", {
    "aria-label":bilingual(saidGermanCopy["app.project_language"],"Project language"),
    className:"project-language",title:ws.target_locale,
    onchange:async()=>{
      const next=select.value;
      select.value=ws.id;
      if(switchingLanguage || !select.isConnected)return;
      const hash=location.hash;
      const release=()=>{
        if(switchingLanguage!==release)return;
        switchingLanguage=null;
        main.inert=select.disabled=false;
        main.removeAttribute("aria-busy");
      };
      switchingLanguage=release;
      main.inert=select.disabled=true;
      main.setAttribute("aria-busy","true");
      const timeout=setTimeout(()=>{
        if(switchingLanguage===release) {
          release();
          notice(bilingual(saidGermanCopy["app.language_switch_timed_out_try_again_"],"Language switch timed out. Try again."));
        }
      },10000);
      try {
        // A second tab may have corrected a title since the selector was built.
        const {workspaces}=await request("/api/session");
        if(!select.isConnected || switchingLanguage!==release || location.hash!==hash)return;
        const matching=workspaces.filter(row=>row.language_group===ws.language_group);
        if(![next,ws.id].every(id=>matching.some(row=>row.id===id))){
          notice(bilingual(saidGermanCopy["app.the_binding_changed_reopen_the_title_from_the_librar"],
            "The binding changed. Reopen the title from the library."));
          return;
        }
        location.hash=link("progress",next);
      } catch {
        if(select.isConnected && switchingLanguage===release)notice(bilingual(saidGermanCopy["app.could_not_verify_the_language_version_"],"Could not verify the language version."));
      } finally {
        clearTimeout(timeout);
        // Keep the old controls inert until hashchange has replaced the view.
        if(location.hash===hash)release();
      }
    }
  }, siblings.map(other=>el("option",{value:other.id,selected:other.id===ws.id},other.target_locale)));
  return select;
}

function splitLanguages(ws) {
  if(!ws.language_family)return [];
  const other=session.workspaces.filter(row=>row.language_family===ws.language_family && row.language_group!==ws.language_group);
  if(!other.length)return [];
  return [el("div",{className:"row agent-warning language-split"},
    el("span",{},bilingual(saidGermanCopy["app.different_title_episode_or_cut"],"Different title, episode or cut")+" · "+
      other.map(row=>row.target_locale).join(", ")),
    el("a",{href:"#/library"},icon("projects"),bilingual(saidGermanCopy["app.open_library"],"Open library")))];
}

function projectBar(ws) {
  const {sandbox, id} = ws;
  const [type, key, ordinal, origin, parent] = (route.card || "").split(":");
  const tabs = el("div", {className: "project-tabs",onscroll:()=>edgeHints(tabs),
    onfocusin:event=>{if(event.target.matches(":focus-visible"))centerNavigation(tabs);}});
  const home = link("progress", id);
  const title = el("span", {className: "project-trail"}, ws.label);
  let current = null;
  function activate(tab) {
    current?.removeAttribute("aria-current");
    current = tab;
    tab.setAttribute("aria-current", "page");
    tabs.scrollLeft += tab.getBoundingClientRect().left-tabs.getBoundingClientRect().left
      -(tabs.clientWidth-tab.offsetWidth)/2;
  }
  function entry(name, symbol, target, active = false) {
    const node = typeof target === "string"
      ? el("a", {href: target}, icon(symbol), name)
      : button([icon(symbol), name], () => { activate(node); target(); });
    tabs.append(node);
    if (active) current = node;
  }
  const go = path => link("progress", id, path);
  if (sandbox) {
    entry(el("span",{},t("projectOverview")), "projects", home, !type);
    tabs.firstElementChild.classList.add("overview-tab");
    tabs.firstElementChild.title=t("projectOverview");
    if(sandbox.scan) for(const row of sandbox.groups) entry(row.title,"takes",go("group:"+row.id),type==="group");
    else entry(t("chaptersTitle"), "chapters", go("chapters"), ["chapter", "chapters"].includes(type));
    if (!sandbox.screen && !sandbox.scan) entry("Freie Takes", "people", go("groups"), ["group", "groups"].includes(type));
    for (const [media, label, symbol] of mediaChoices(sandbox)) {
      entry(label, symbol, go("index:" + media), type === "index" && key === media);
    }
    for (const kind of assetKinds(sandbox)) entry(assetName(sandbox,kind), assetIcon(kind), go(kind), type === kind);
    entry(t("bibleTitle"), "bible", link("bible", id));
    if (sandbox.studio) entry("Take-Editor", "brand", type === "studio" ? location.hash : go("studio"), type === "studio");
    const item = [...sandbox.chapters, ...sandbox.groups].find(row => row.id === (origin ? parent : key));
    if (item && !sandbox.scan && type !== "studio") title.append(el("small", {}, item.title));
    if (key === "take" && /^[0-9a-f]{8}$/.test(ordinal)) {
      title.append(el("small", {}, "#" + String(parseInt(ordinal, 16) + 1).padStart(6, "0")));
    }
  } else {
    for (const [label, symbol, selector] of [
      ["projectOverview", "projects", ".production-hero"],
      ...(!route.card && canEditText(ws) ? [[null,"text",".text-editor"]] : []),
      ["chaptersTitle", "chapters", ".chapters"],
      ["takesTitle", "takes", ".takes"], ["productionSetup", "models", ".production-settings"],
      ["progress", "progress", "#progress-detail"]
    ]) {
      entry(label ? t(label) : bilingual(saidGermanCopy["app.dialogue"],"Dialogue"), symbol, () => {
        if (symbol === "text") { visitText(ws); return; }
        const panel = (symbol==="progress" && main.querySelector(".project-meter:not([hidden])")) ||
          main.querySelector(selector);
        if (!panel) return;
        if (panel.tagName === "DETAILS") panel.open = true;
        panel.tabIndex = -1;
        panel.focus({preventScroll: true});
        panel.scrollIntoView({block: "start"});
      }, symbol === "projects");
      tabs.lastElementChild.className = "jump-" + symbol;
    }
  }
  tabs.onkeydown = event => {
    const node = event.target;
    if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(event.key) || event.altKey || event.metaKey || event.ctrlKey) return;
    event.preventDefault();
    const available = [...tabs.children].filter(element => element.offsetWidth);
    const step = event.key === "ArrowLeft" ? -1 : 1;
    const index = (available.indexOf(node) + step + available.length) % available.length;
    (event.key === "Home" ? available[0] : event.key === "End" ? available.at(-1) : available[index]).focus();
  };
  const bar = el("div", {className: "project-bar", role: "navigation", "aria-label": ws.label},
    el("div", {className: "trail-row"},
      sandbox && el("small", {className: "sandbox-tag"}, sandbox.scan ? "Index" : "Demo"),
      el("span", {className: "trail-home"}, sandbox?.scan && route.card ? workspaceArt(ws,"logo","trail-logo") : icon("projects"), title),
      languagePicker(ws),
      sandbox && route.card && planButton(ws),
      button(icon("search"), quickAccess, {className:"project-search","aria-label": t("quickAccess")})), tabs);
  const center=()=>{
    if(!bar.isConnected) return;
    if(current) activate(current);
    edgeHints(tabs);
  };
  queueMicrotask(()=>{
    center();
    if (!bar.isConnected) return;
    const jump=tabs.querySelector(".jump-text");
    const editor=main.querySelector(".text-editor");
    if (jump && editor) {
      editor.addEventListener("focusin",()=>{if(current!==jump)activate(jump);});
      editor.addEventListener("toggle",()=>{
        if (!editor.open && current===jump) activate(tabs.firstElementChild);
      });
    }
  });
  const resize=new ResizeObserver(center);
  resize.observe(tabs);
  // Stop observing this navigation rail when the view changes.
  bar.dispose=()=>resize.disconnect();
  return bar;
}

function progressShell() {
  const ws = session.workspaces.find(candidate => candidate.id === route.project);
  const title = ws?.label || t("progress");
  const details = ws && workspaceDetails(ws);
  const project = ws?.kind === "project";
  const tools = el("aside", {className: "production-tools stack"},
    project && assistantPanel(ws),
    ws?.source_name && el("details", {className: "production-settings"},
      el("summary", {}, copy("productionSetup")),
      projectStart(t, session, id => link("inbox", id), ws)));
  main.replaceChildren(...(ws?.sandbox?.scan && route.card ? [] : [el("header", {className: ws?.sandbox ? "production-hero sandbox-hero" : "production-hero"},
    workspaceArt(ws,"hero","hero-art") || soundRibbon(),workspaceArt(ws,"logo","hero-logo"),
    !ws?.artwork?.includes("hero") && workspaceCover(ws, "project-cover production-cover"),
    el("div", {className: "production-title stack"},
      el("h1", {}, title),
      ws?.subtitle && el("p", {className: "project-subtitle"}, workspaceSubtitle(ws)),
      details && el("small", {}, details),
      project && !ws.sandbox && el("small",{className:"plan-summary"},planLabel(ws)),
      ws?.disc && el("small",{className:"project-disc"},icon("games"),
        [...new Set([ws.disc.platform || bilingual(saidGermanCopy["app.unknown_platform"],"Unknown platform"),ws.start?.edition,
          ws.disc.edition,ws.disc.name].filter(Boolean))].join(" · ")),
      ws?.media && el("small", {}, ws.media.name, " · #", String(ws.media.track.index),
        " · ", ws.media.track.codec, " · ", ws.media.spoken_reference ? "Tag " : "", ws.media.track.language || copy("unknown")),
      (ws?.media?.container_sha256 || ws?.media?.clock?.container_sha256) && !ws.read_only && !session.paired_device &&
        button(bilingual("Originaldatei neu verbinden","Reconnect original file"),async event=>{
          const control=event.currentTarget;
          control.disabled=true;
          try{
            const reply=await request("/api/project-media",{action:"relink",workspace:ws.id});
            if(!reply.cancelled){
              session.media=reply.media;
              control.textContent=bilingual("Für diese Sitzung verbunden","Connected for this session")+" · "+reply.media.name;
            }
          }catch{
            control.textContent=bilingual("Original prüfen und erneut wählen","Check and reselect the original");
          }finally{control.disabled=false;}
        }),
      ws?.media?.window_checks && el("details",{className:"window-checks"},
        el("summary",{},bilingual("Spracherkennung prüfen","Check transcription")+" · "+
          (ws.media.window_checks.agree||0)+bilingual(" übereinstimmend"," matching")+" · "+
          ["timing","disagree","repeat","review"].reduce((n,k)=>n+(ws.media.window_checks[k]||0),ws.media.missed_count||0)+bilingual(" auffällig"," flagged")),
        el("small",{},(ws.media.dialogue_model||bilingual("Dialogspur","Dialogue track"))+" · "+
          bilingual("Zwei versetzte Durchläufe. Auch übereinstimmende Stellen können falsch sein. Bis zu 100 Hinweise anzeigen.",
                    "Two offset passes. Matching results can still be wrong. Showing up to 100 flags.")),
        ...(ws.media.missed_ms||[]).map(([a,b])=>el("small",{},
          (a/1000).toFixed(2)+" – "+(b/1000).toFixed(2)+" s · "+bilingual("Mögliche Sprache ohne Text","Possible speech without a transcript"))),
        ...(ws.media.flagged_windows||[]).map(([id,ms,flag])=>button(
          (ms/1000).toFixed(2)+" s · "+(flag==="timing"?bilingual("Zeitversatz","Timing"):
          flag==="review"?bilingual("Erkennung prüfen","Check recognizer"):flag==="repeat"?bilingual("Wiederholung","Repetition"):bilingual("Wortlaut abweichend","Wording differs")),
          ()=>visitText(ws,id)))),
      ws?.media?.audiobook && el("small",{},ws.media.audiobook.sections,bilingual(saidGermanCopy["app._sections_review_text_and_timing"]," sections · Review text and timing")),
      ws?.media?.spoken_reference && el("small", {}, copy("audioDerived"), " · PTS ",
        String(ws.media.clock.first_pts), " × ", ws.media.clock.time_base, " s",
        ws.media.engine ? " · " + (ws.media.engine === "parakeet-v3" ? "Parakeet v3" : "Faster Whisper") : "",
        ws.media.review_required ? bilingual(saidGermanCopy["app._review_wording_and_timing"]," · Review wording and timing") : ""),
      ws?.start && el("small", {}, ws.start.medium==="audiobook"?bilingual(saidGermanCopy["app.audiobook"],"Audiobook"):copy("start" + ws.start.medium), " · ",
        copy(ws.start.evidence ? "startSelected" : "startManual"), " · ",
        copy(ws.start.edition && (ws.start.medium !== "episode" || (ws.start.season && ws.start.episode))
          ? "startBound" : "startPartial"), ws.start.edition ? " · "+ws.start.edition : bilingual(saidGermanCopy["app._missing_edition"]," · Missing edition"),
        ws.start.medium==="episode" && !(ws.start.season && ws.start.episode) && bilingual(saidGermanCopy["app._check_season_and_episode"]," · Check season and episode"),
        " · ", ws.source_name, " · ", ws.id.slice(0, 8)),
      el("div", {className: "project-links"},
        (project||ws?.sandbox||ws?.scene_register) &&
          button(ws?.start?.medium==="game"?bilingual(saidGermanCopy["app.compare_game_mixes"],"Compare game mixes"):bilingual(saidGermanCopy["app.compare_tracks"],"Compare tracks"),()=>openMix(ws,bilingual,null,request),{className:"mix-open"}),
        project && projectStorage(ws,request,bilingual),
        projectAudition(ws,session,request,t,notice),
        ws?.sandbox?.studio && el("a", {className: "studio-open", href: link("progress", ws.id, "studio")},
          icon("brand"), "Take-Editor"),
        project && session.addon_manager && !ws.read_only && !ws.sandbox &&
          el("a",{href:"#/capabilities/"+ws.id},icon("layers"),bilingual("Add-ons","Add-ons")),
        !ws?.sandbox?.screen && !ws?.sandbox?.scan && el("a", {id: "progress-review", href: link("inbox")}, icon("inbox"), el("span", {}, copy("inbox"))),
        ws?.source_name && el("a", {href: link("bible", ws.id)}, copy("bibleTitle"),
          ws.start && (!ws.start.edition || (ws.start.medium==="episode" && !(ws.start.season && ws.start.episode))) &&
          bilingual(saidGermanCopy["app._complete_details"]," · Complete details")),
        ws?.start?.game && session.games?.some(g=>g.id===ws.start.game) &&
          el("a",{href:"#/g/"+ws.start.game},icon("games"),bilingual(saidGermanCopy["app.game_scan"],"Game scan")),
        !(ws?.sandbox && route.card) && planButton(ws), project && textExportControl(ws))))]),
    ...(project ? [projectBar(ws),...splitLanguages(ws),projectMeter(ws,bilingual,path=>{
      const href=link("progress",ws.id,path);
      if(location.hash===href) navigate(); else location.hash=href;
    })] : []),
    el("div", {className: "production-board"},
      el("div", {className: "production-main stack"},
        project && !route.card && canEditText(ws) &&
          textEditor(request,base(ws.id)+"/text-editor",ws,bilingual,openAgent,()=>{
            // Retire both download links before exposing the new saved revision.
            if(route.project!==ws.id || route.view!=="progress")return;
            updateTextExport?.({action:"retry"});
            return refreshProgress();
          },session.draft_scope,
            session.sound_studio && !ws.sandbox ? recordingDesk(ws,request,t):null,
            session.mod_port && ws.import_format==="fcproj" ? preparePortTake:null,
            ws.sandbox?null:session),
        project && !route.card && (ws.start?.medium==="game" || (ws.sandbox && !ws.sandbox.screen)) &&
          gameAddons({session,request,workspace:ws,id:ws.id,
            showVideo:name=>openVideoFilter(ws,"all","",name),alive:()=>route.project===ws.id && !route.card && route.view==="progress"}),
        ws?.sandbox && route.card ? sandboxDetail(ws) : ws?.sandbox?.scan ? scanOverview(ws) : ws?.sandbox?.screen ? screenOverview(ws) :
          project && processPanel(ws.id, {production: true, preview: previewControl(ws), sandbox: ws.sandbox}),
        project && !ws.read_only && !route.card && ws.disc?.profile_id==="title:rockman-dash2-episode1-jp-demo" &&
          dash2Panel(ws,request,bilingual),
        mediaMarkers(ws?.media?.chapters),
        ws?.scene_register && sceneRegister(ws),
        el("div", {id: "progress-detail", hidden: !!(ws?.sandbox?.scan || (ws?.sandbox && route.card)), className: "stack"})),
      tools.childElementCount > 0 && tools));
  const back = main.querySelector(".catalog-back");
  const trail = main.querySelector(".trail-row");
  if (back && trail) trail.querySelector(".trail-home").before(back);
  if (ws?.sandbox && route.card) main.querySelector(".production-hero")?.classList.add("compact-hero");
}

let bibleQuery;
function bibleShell() {
  const workspace = preferredWorkspace();
  const assistant = assistantPanel(workspace);
  const operator = workspace.sandbox ? {current: () => "Demo", remember: () => {}} :
    {current: () => remembered("actor") || "", remember: value => remember("actor", value)};
  main.replaceChildren(el("div", {className: "production-board"},
    bibleView(workspace, t, request, operator, assistant ? text => assistantView?.draft(text) : null, async () => {
      const refreshed = await request("/api/session");
      for (const candidate of session.workspaces) {
        if (candidate===workspace || (workspace.language_family && candidate.language_family===workspace.language_family)) {
          const latest=refreshed.workspaces.find(row=>row.id===candidate.id);
          if(latest) Object.assign(candidate,{subtitle:null},latest);
        }
      }
      refreshWorkspaceSelector();
      dom("workspaces").value = route.project || "";
    },bibleQuery?.id===workspace.id ? bibleQuery.query : "",bibleQuery?.id===workspace.id ? bibleQuery.draft : undefined),
    assistant && el("aside", {className: "production-tools"}, assistant)));
  bibleQuery=undefined;
}

function processPanel(project, {production = false, preview = null, sandbox = null} = {}) {
  const url = base(project) + "/process-control";
  let state, pending = false, delayed = false, timer, stopped = false, statusRead = 0, rendered = false;
  let spacePress;
  const summary = el("p", {role: "status"}, summaryText);
  const actionButton = button(() => state?.action ? t("process_" + state.action) : "", async event => {
    if (event.detail > 1 || pending || delayed || !state?.action) return;
    const {action, revision} = state;
    clearTimeout(timer);
    statusRead++;
    pending = true;
    render();
    try {
      state = await request(url, {action, revision});
    } catch (error) {
      if (!stopped) {signal("error");notice(t(error.body?.error || "process_status_error"));}
      state = error.body?.status;
    } finally {
      pending = false;
      if (!stopped) {
        render();
        refresh();
      }
    }
  }, {hidden: true, "aria-describedby": "process-summary", onkeydown: event => {
    if (event.repeat && event.key === "Enter") event.preventDefault();
    // Space activates on keyup, possibly after the status poll changed the action.
    if (event.key === " " && !event.repeat) {
      spacePress = !pending && !delayed && state?.action
        ? {action: state.action, revision: state.revision, streamEpoch}
        : undefined;
    }
  }, onkeyup: event => {
    if (event.key !== " ") return;
    if (!spacePress || spacePress.streamEpoch !== streamEpoch ||
        spacePress.action !== state?.action || spacePress.revision !== state.revision) {
      event.preventDefault();
    }
    spacePress = undefined;
  }, onblur: () => { spacePress = undefined; }});
  summary.id = "process-summary";
  const metrics = production && el("dl", {className: "job-metrics", hidden: true});
  const views = production && (!session.no_production_views || sandbox);
  const jobs = views && productionJobs(project);
  const chapters = views && chapterControls(project, sandbox);
  const workspace=session.workspaces.find(ws=>ws.id===project);
  const takes = views && !sandbox && takesSection({workspace,endpoint: base(project) + "/takes", plan:addTakeTask(workspace), chaptersEndpoint: base(project) + "/chapters",
    request, t, copy, queuePager, player});
  const controls = production && [
    el("div", {className: "section-head"}, el("h2", {}, icon("queue"), copy("productionQueue")), actionButton),
    summary, metrics];
  const panel = production
    ? el("section", {className: "production-queue stack" + (sandbox ? " catalog-home" : ""), "aria-label": copy("processControl")},
      !sandbox && controls, chapters?.section, takes && takes.section,
      sandbox ? [sandboxOverview(project, sandbox), el("details", {className: "stack catalog-jobs"},
        el("summary", {}, copy("productionJobsTitle")), controls, jobs.section)] : jobs?.section, preview?.panel)
    : el("section", {className: "panel process-panel", "aria-label": copy("processControl")}, summary, actionButton);

  function summaryText() {
    if (!rendered) return t("processLoading");
    let text = state ? t("process_" + state.state) +
      (state.active_claims === undefined || (production && state.queue)
        ? "" : " · " + t("processClaims") + " " + state.active_claims) +
      (state.action === null ? " · " + t("readOnly") : "")
      : t(delayed ? "process_status_delayed" : "process_status_error");
    if (state?.queue) {
      const {queued, awaiting_review, completed, technical_hold, admission} = state.queue;
      if (!production) {
        text += " · " + (queued ? t("processQueued") + " " + queued : t("processQueueEmpty"));
        if (awaiting_review) text += " · " + t("processAwaitingReview") + " " + awaiting_review;
        if (completed) text += " · " + t("processCompleted") + " " + completed;
      }
      if (technical_hold) text += " · " + t("processTechnicalHold");
      if (state.state === "accepting" && admission) {
        const {worker, job_kind, state: admissionState} = admission;
        text += " · " + t("processAdmissionWorker") + " " + worker + " (" + t("processAdmissionKind_" + job_kind)
          + ") · " + t("processAdmission_" + admissionState);
      }
    }
    return state && delayed ? text + " · " + t("process_status_delayed") : text;
  }

  function render() {
    rendered = true;
    if (metrics) {
      metrics.hidden = !state?.queue;
      if (state?.queue) {
        metrics.replaceChildren(...[
          ["processClaims", state.active_claims], ["processQueued", state.queue.queued],
          ["processAwaitingReview", state.queue.awaiting_review], ["processCompleted", state.queue.completed]
        ].filter(([, count]) => Number.isInteger(count) && count >= 0).map(([label, count]) =>
          el("div", {}, el("dt", {}, copy(label)), el("dd", {}, String(count)))));
      }
    }
    localize(panel);
    actionButton.hidden = !state?.action;
    actionButton.setAttribute("aria-disabled", String(pending || delayed));
  }

  async function refresh() {
    const read = ++statusRead;
    try {
      const current = await request(url, undefined, {"X-SAID-Queue-Status": "1"});
      if (stopped || read !== statusRead) return;
      const prior=state?.queue, next=current.queue;
      if(prior && next && !delayed){
        if(!prior.technical_hold && next.technical_hold) signal("error");
        else if(next.awaiting_review>prior.awaiting_review) signal("alert");
        else if(next.completed>prior.completed)
          signal(next.queued===0 && current.active_claims===0 ? "done" : "stage");
      }
      state = current;
      delayed = false;
    } catch (error) {
      if (stopped || read !== statusRead) return;
      delayed = error.body?.error === "process_busy";
      if (!delayed) state = undefined;
    }
    render();
    preview?.refresh();
    if (jobs) jobs.refresh();
    if (chapters) chapters.refresh();
    if (takes) takes.refresh();
    if (preview || state?.state !== "unavailable") timer = setTimeout(refresh, 2000);
  }

  stopProcessPanel = () => { stopped = true; clearTimeout(timer); };
  refresh();
  if (preview) queueMicrotask(() => preview.refresh());
  if (jobs) queueMicrotask(() => jobs.refresh());
  if (chapters) queueMicrotask(() => chapters.refresh());
  if (takes) queueMicrotask(() => takes.refresh());
  return panel;
}

function inboxShell() {
  const selector = el("select", {id: "filter", "aria-label": copy("filter")},
    el("option", {value: ""}, copy("allTypes")), kinds.map(kind => el("option", {value: kind}, copy(kind))));
  selector.value = filter;
  selector.onchange = () => {
    filter = selector.value;
    changePage(0);
  };
  const onlyPending = el("input", {type: "checkbox", checked: pending});
  onlyPending.onchange = () => { pending = onlyPending.checked; changePage(0); };
  const ws = session.workspaces.find(ws => ws.id === route.project);
  main.replaceChildren(el("div", {className: "section-head"}, el("h1", {className: "sr-only"}, copy("inbox")),
    el("div", {className: "row"}, selector, el("label", {className: "inline"}, onlyPending, copy("pending")))),
    ws?.kind === "project" ? processPanel(ws.id) : "",
    el("div", {className: "split"}, el("section", {className: "panel stack", id: "inbox-list"},
      el("div", {id: "queue", className: "queue", "aria-label": copy("queue")}),
      el("div", {id: "paging", className: "row"})),
    el("div", {id: "card-slot"})));
}

function releaseCard() {
  cardUpdate++;
  interactiveCardRead = undefined;
  view?.stop?.();
  view = undefined;
  cardRenderVersion = undefined;
  dirty = false;
}

function focusCard(panel) {
  panel.focus({preventScroll: true});
  panel.querySelector("h2").scrollIntoView({block: "nearest"});
}

function chooseCard(id) {
  if (pageRequest) return;
  if (id === selected && dom("detail")) {
    focusCard(dom("detail"));
    return;
  }
  listUpdate++;
  selectCard(id, true);
}

function selectCard(id, focus = false) {
  if (selected !== id) {
    releaseCard();
    dom("card-slot").replaceChildren();
  }
  route.card = id;
  if (location.hash !== link("inbox", route.project, id)) {
    history.replaceState(null, "", link("inbox", route.project, id));
  }
  selected = id;
  for (const node of dom("queue")?.querySelectorAll("button") || []) {
    node.removeAttribute("aria-current");
    if (node.dataset.card === id) node.setAttribute("aria-current", "true");
  }
  if (id) loadCard(id, focus);
  else dom("card-slot").replaceChildren(el("p", {className: "panel muted"}, copy("empty")));
}

const renderVersion = card => JSON.stringify([card.version, card.detail.evidence_revision, card.detail.group?.review, card.detail.group?.unavailable, card.speaker_suggestion]);

async function loadCard(id, focus = false, liveRefresh = false) {
  if (liveRefresh && interactiveCardRead !== undefined) return;
  const project = route.project;
  const parent = dom("card-slot");
  const update = ++cardUpdate;
  if (!liveRefresh) interactiveCardRead = update;
  try {
    const card = await request(base(project) + "/inbox/" + id);
    if (update !== cardUpdate || route.project !== project || route.view !== "inbox" || selected !== id) return;
    if (liveRefresh && view?.updateEvidence && !view.stale &&
        card.version === view.cardVersion && card.detail.version === view.audioVersion) {
      const version = renderVersion(card);
      if (version !== cardRenderVersion) {
        view.updateEvidence(card.detail.evidence);
        cardRenderVersion = version;
      }
      return;
    }
    const audioChanged = view?.audioVersion && view.audioVersion !== card.detail.version;
    if (liveRefresh && dirty) {
      if (audioChanged) view.invalidateAudio();
      return;
    }
    if (!liveRefresh || renderVersion(card) !== cardRenderVersion) {
      const restoreFocus = liveRefresh && parent.contains(document.activeElement);
      renderCard(card, project, parent, focus || restoreFocus);
      if (liveRefresh && audioChanged) {signal("alert");notice(t("listeningInputsChanged"));}
    }
  } catch (error) {
    if (update === cardUpdate && parent?.isConnected && !liveRefresh) {
      parent.replaceChildren(el("p", {className: "warning"}, copy(error.message)));
    }
  } finally {
    if (interactiveCardRead === update) interactiveCardRead = undefined;
  }
}

function renderCard(card, project, parent, focus) {
  view?.stop?.();
  const id = card.id;
  cardRenderVersion = renderVersion(card);
  dirty = false;
  const active = () => view === nextView && route.project === project && route.view === "inbox" && selected === id && parent.isConnected;
  const nextView = detailView(card, t, {
    openAgent, actor: remembered("actor") || "",
    openOccurrence: id=>{
      const ws=session.workspaces.find(w=>w.id===project);
      if(!active() || !ws || !canEditText(ws))return;
      visitText(ws,id);
      location.hash=workspaceDestination(ws);
    },
    saveActor: value => remember("actor", value),
    notice,
    media: (kind, label) => base(project) + "/" + kind + "/" + id + "/" + label,
    post: (op, data) => request(base(project) + "/inbox/" + id + "/" + op, data),
    reload: () => { if (active()) loadCard(id, true); },
    recheck: () => { if (active()) loadCard(id, false, true); },
    saved: (next, message) => {
      if (!active() || nextView.stale) return;
      cardUpdate++;
      renderCard(next, project, parent, true);
      notice(message);
      signal("stage");
      refreshQueue();
    }
  });
  view = nextView;
  view.panel.addEventListener("input", () => { dirty = true; });
  parent.replaceChildren(view.panel);
  if (focus) focusCard(view.panel);
}

function changePage(offset, {last = false, focus = false} = {}) {
  pageRequest = {offset, last, focus};
  return refreshQueue();
}

async function refreshQueue() {
  const project = route.project;
  const update = ++listUpdate;
  const requested = pageRequest;
  const offset = requested?.offset ?? cursor;
  const anchor = requested ? undefined : selected ?? route.card;
  const params = new URLSearchParams({cursor: offset, limit: pageSize, pending: pending ? "1" : "0"});
  if (anchor) params.set("anchor", anchor);
  if (filter) params.set("kind", filter);
  if (pending && session.workspaces.some(ws => ws.id === project && ws.kind === "review")) {
    params.set("review_page", "1");
  }
  try {
    const data = await request(base(project) + "/inbox?" + params);
    if (update !== listUpdate || route.project !== project || route.view !== "inbox") return;
    pageRequest = undefined;
    cursor = data.cursor ?? offset;
    nextCursor = data.next_cursor;
    queue = data.items;
    const keepDraft = dirty && !requested;
    const fallback = requested?.last ? queue.at(-1) : queue[0];
    const target = queue.find(row => row.id === anchor) ?? (keepDraft ? undefined : fallback);
    blockers = data.blockers;
    chrome();
    const active = document.activeElement?.dataset.card;
    dom("queue").replaceChildren(...queue.map(card => {
      const row = button([el("span", {className: "title"}, card.title),
        el("small", {}, () => t(card.mix_preview ? "mixPreviewOnly" : card.kind) + (card.resolved ? " · " + t("decided") : card.blocking ? " · " + t("blocking") : ""))],
        () => chooseCard(card.id), {"aria-current": card.id === target?.id ? "true" : null});
      row.dataset.card = card.id;
      return row;
    }));
    if (active) [...dom("queue").children].find(row => row.dataset.card === active)?.focus({preventScroll: true});
    dom("paging").replaceChildren(
      pending && data.total === null ? el("small", {className: "muted"}, copy("openPageOnly")) : "",
      cursor ? button(copy("previousPage"), () => changePage(Math.max(0, cursor - pageSize))) : "",
      nextCursor !== null ? button(copy("nextPage"), () => changePage(nextCursor)) : "");
    if (!keepDraft && (target?.id !== selected || !target)) selectCard(target?.id, requested?.focus);
  } catch (error) {
    if (update !== listUpdate || route.project !== project || route.view !== "inbox") return;
    pageRequest = undefined;
    if (queue.length) notice(t(error.message));
    else dom("queue").replaceChildren(el("span", {}, copy(error.message)));
  }
}

async function navigate() {
  switchingLanguage?.();
  main.querySelector(".model-setup")?.keepPaths?.();
  main.querySelector(".mod-port")?.dispose?.();
  const update = ++generation;
  const old = route.project;
  if(route.view!=="diagnostics")previousScreen=diagnosticViews.includes(route.view)?route.view:"other";
  route = readRoute();
  if(route.view!=="mod-port"){portPrompt="";portTake=null;}
  audioPage();
  if (assistantView && (!["progress", "bible"].includes(route.view) || route.project !== assistantView.workspace
      || location.hash !== assistantView.hash)) stopAssistant();
  main.querySelector(".addon-manager,.capabilities")?.dispose?.();
  main.querySelector(".project-bar")?.dispose?.();
  stopProcessPanel?.();
  stopProcessPanel = undefined;
  stopSetupModel?.();
  stopSetupModel = undefined;
  updateTextExport = undefined;
  releaseCard();
  selected = undefined;
  queue = [];
  pageRequest = undefined;
  nextCursor = null;
  if (old !== route.project) { observedProgress=undefined; cursor = 0; blockers = 0; gpu = {}; }
  if (route.project) remember("workspace", route.project);
  dom("workspaces").value = preferredWorkspace()?.id || "";
  connect(route.project);
  chrome();
  if (route.view === "library") {
    main.replaceChildren(library({session,route,cover:workspaceCover,art:workspaceArt,link,resumeSection:localizedResume(),shelfProgress:titleProgress,draftCount,label:workspaceLabel,request,choose:prepareWork,edit:ws=>planButton(ws)}));
    if(!route.path.length){
      welcome();
      appendQuickAudio();
      const tools=el("div",{className:"stack"},shareClip(request,bilingual,null,null,t));
      if(!session.paired_device)tools.append(deviceLink(request,bilingual));
      main.querySelector(".shelf-types,.shelf-tools")?.after(tools);
    }
  } else if (route.view === "projects") {
    workspaceList();
    fillWork();
    stopSetupModel = watchSetupModel();
  } else if (route.view === "capabilities") {
    const projectNames=new Map(session.workspaces.map(ws=>[ws.id,workspaceLabel(ws)]));
    main.replaceChildren(session.addon_manager ?
      addonManager(request,bilingual,route.scope,scope=>openAgent(null,false,{scope}),projectNames) : capabilityView(request,bilingual));
  } else if (route.view === "diagnostics") {
    const {diagnosticLog}=await import("./diagnostic-log.js");
    if(route.view==="diagnostics" && update===generation)main.replaceChildren(diagnosticLog(request,bilingual,lastFailedJob,previousScreen));
  } else if (route.view === "mod-port") {
    const {modPort}=await import("./mod-port.js");
    if(route.view==="mod-port" && update===generation){
      main.replaceChildren(modPort(session.mod_port,request,bilingual,portPrompt,portTake,session));
      portPrompt="";portTake=null;
    }
  } else if (route.view === "print") {
    const {printStudio}=await import("./print-studio.js");
    if(route.view==="print" && update===generation) main.replaceChildren(printStudio(session,request,route.draft,route.medium,printTypes));
  } else if (route.view === "texture") {
    const {texturePreview}=await import("./texture-preview.js");
    if(route.view==="texture") main.replaceChildren(texturePreview(session.texture,request,bilingual));
  } else if (route.view === "inventory") {
    main.replaceChildren(modelInventory({t, request, session, openBenchmark, sandbox: preferredWorkspace()?.sandbox || (session.workspaces.every(w=>w.sandbox) && session.workspaces[0]?.sandbox)}));
  } else if (route.view === "models") {
    main.replaceChildren(modelSetupView({t, request,session,demo:session.demo_models}));
  } else if (route.view === "inbox") {
    inboxShell();
    await refreshQueue();
  } else if (route.view === "bible") {
    bibleShell();
  } else if (route.view === "games") {
    main.replaceChildren(gamesView(route.game, {session, t, copy, request, queuePager, player}));
  } else {
    progressShell();
    await refreshProgress();
  }
  if (update === generation) chrome();
}

// Only offer internal destinations. Navigation never submits a project or a render.
function openModelPanel(selector){
  const focus=()=>{
    const panel=main.querySelector(selector);
    if(!panel) return;
    panel.open=true;
    panel.querySelector("summary").focus({preventScroll:true});
    panel.scrollIntoView({block:"start"});
  };
  if(route.view==="models") return focus();
  addEventListener("hashchange",()=>{if(route.view==="models") focus();},{once:true});
  location.hash=link("models");
}

function openBenchmark(){openModelPanel(".model-benchmark");}

function quickAccess() {
  if(switchingLanguage)return;
  document.querySelector(".jump:not([open])")?.remove();
  const destinations = allDestinations();
  showJump(destinations);
}

function allDestinations(ws=preferredWorkspace()) {
  const destinations = navigationTargets();
  if(session.browser_projects)destinations.push(["#/print",bilingual(saidGermanCopy["app.comics_and_books"],"Comics and books"),"print"]);
  for(const node of main.querySelectorAll(".local-take-open,.sound-open,.project-audition")){
    if(node.disabled || !node.getClientRects().length)continue;
    const here=location.hash;
    destinations.push([here,node.textContent.split(" · ")[0],node.matches(".sound-open")?"brand":"takes",()=>{
      if(node.isConnected && location.hash===here && node.getClientRects().length)node.click();
    }]);
  }
  const catalog = ws?.sandbox;
  if(canEditText(ws))destinations.push([workspaceDestination(ws),bilingual(saidGermanCopy["app.edit_dialogue"],"Edit dialogue"),"text",()=>visitText(ws)]);
  if (catalog) {
    const add = (path, title, symbol) => destinations.push([link("progress", ws.id, path), title, symbol]);
    if (catalog.screen) {
      add("chapters",catalog.screen.file,"chapters");
      for (const [i,row] of catalog.screen.markers.entries()) add(catalog.studio?"studio:marker:"+i:"chapters",row.title,"chapters");
    }
    if (catalog.studio) add("studio", "Take-Editor", "brand");
    for (const item of catalog.chapters) add("chapter:" + item.id, item.title, "chapters");
    for (const item of catalog.groups) add("group:" + item.id, item.title, "people");
    for (const [id, label, symbol] of mediaChoices(catalog)) add("index:" + id, label, symbol);
    for (const kind of assetKinds(catalog)) add(kind, assetName(catalog,kind), assetIcon(kind));
  }
  for (const row of session.workspaces) destinations.push([workspaceDestination(row), workspaceLabel(row), "projects"]);
  for (const row of session.games || []) destinations.push(["#/g/" + row.id, row.name, "games"]);

  return destinations;
}

let bubbleDrag=null,suppressBubbleClick=false;
const chatBubble=button(icon("assistant"),event=>{
  if(!suppressBubbleClick || !event.detail) openAgent(null,true);
},{id:"chat-bubble","aria-expanded":"false","aria-keyshortcuts":"ArrowLeft ArrowRight"});
document.body.append(chatBubble);
chatBubble.classList.toggle("dock-left",remembered("chatSide")==="left");
function dockChat(left){
  chatBubble.classList.toggle("dock-left",left);
  remember("chatSide",left?"left":"right");
}
function dockControl(){
  const control=button(icon("swap"),()=>{
    dockChat(!chatBubble.classList.contains("dock-left"));
    describe();
  },{className:"switch-dock"});
  function describe(){
    control.title=chatBubble.classList.contains("dock-left")?
      bilingual(saidGermanCopy["app.move_chat_bubble_right"],"Move chat bubble right"):bilingual(saidGermanCopy["app.move_chat_bubble_left"],"Move chat bubble left");
    control.setAttribute("aria-label",control.title);
  }
  describe();
  return control;
}
chatBubble.onkeydown=event=>{
  if(event.altKey || event.ctrlKey || event.metaKey || !["ArrowLeft","ArrowRight"].includes(event.key)) return;
  event.preventDefault();
  dockChat(event.key==="ArrowLeft");
};
chatBubble.onpointerdown=event=>{
  if(event.button!==0 || !event.isPrimary) return;
  suppressBubbleClick=false;
  bubbleDrag={id:event.pointerId,x:event.clientX,rect:chatBubble.getBoundingClientRect()};
  chatBubble.setPointerCapture(event.pointerId);
};
chatBubble.onpointermove=event=>{
  if(event.pointerId!==bubbleDrag?.id) return;
  const dx=event.clientX-bubbleDrag.x;
  if(!suppressBubbleClick && Math.abs(dx)<9) return;
  suppressBubbleClick=true;
  const {left,right}=bubbleDrag.rect;
  chatBubble.style.transform="translateX("+Math.max(-left,Math.min(innerWidth-right,dx))+"px)";
};
function releaseBubble(event){
  if(event.pointerId!==bubbleDrag?.id) return;
  if(suppressBubbleClick && event.type==="pointerup") dockChat(event.clientX<innerWidth/2);
  chatBubble.style.transform="";
  bubbleDrag=null;
}
chatBubble.onpointerup=chatBubble.onlostpointercapture=chatBubble.onpointercancel=releaseBubble;
function chatWorkspace() {
  if(route.view==="capabilities")return preferredWorkspace();
  return ["progress","inbox","bible"].includes(route.view) ?
    session.workspaces.find(ws=>ws.id===route.project) : undefined;
}
async function openAgent(target = null,bubble=false,addon=false) {
  if(switchingLanguage)return;
  const existing=document.querySelector(".docked-chat[open]");
  if(existing) {
    existing.close();
    if(!target && !addon) return;
  }
  const hash = location.hash;
  try {
    const {agentLinks} = await import("./agent-links.js");
    if (hash !== location.hash || document.querySelector("dialog[open]")) return;
    const workspace=addon?session.workspaces.find(ws=>ws.id===addon.scope):chatWorkspace();
    await agentLinks({t, request, target, addon,
      openPort:session.mod_port && route.view!=="mod-port" ? text=>{
        portPrompt=text.slice(0,480);
        location.hash="#/mod-port";
      }:null, docked:!target,dockControl,bubble,workspace,destinations: allDestinations(workspace??null), offer: session.assistant,
      view: assistantView, link, models:session.chat_models || {},
      benchmark:session.model_setup || session.demo_models?openBenchmark:null,
      openDrafts:workspace && (draftCount(workspace)>0 || (workspace.sandbox && !workspace.sandbox.scan)) ? ()=>showJump([],"",workspace) : null,
      videoPosition:()=>workspace && videoPosition(workspace),
      filterVideos:workspace?.sandbox?.scan && workspace.sandbox.index?.video ? (mode,tracks)=>openVideoFilter(workspace,mode,tracks) : null,
      search: query=>showJump(allDestinations(),query),
      plan: main.querySelector(".alpha-start .plan") ? preset=>{
        const node = main.querySelector(".alpha-start .plan");
        node.dispatchEvent(new CustomEvent("preset",{detail:preset}));
        if(preset?.goals) return;
        node.scrollIntoView({block:"center"});
        node.querySelector(preset?.chain?".project-source":"input").focus({preventScroll:true});
      } : planButton(workspace) ? preset=>planButton(workspace,preset).click() : null});
  } catch {
    notice(t("agentRestart"));
  }
}

const searchFiles = new WeakMap();
async function catalogMatches(ws,query) {
  const {sandbox,id} = ws;
  const results = [];
  if (!catalogPositions.has(sandbox)) catalogPositions.set(sandbox,new Map());
  function hit(card,name,symbol,position) {
    const href = link("progress",id,card);
    results.push([href,name,symbol,()=>{
      const positions=catalogPositions.get(sandbox);
      // The outgoing player's dispose handler still writes its playhead into this object.
      if(card==="index:video") position=Object.assign(positions.get(card)??{},position,{mode:"all",trackFilter:""});
      positions.set(card,position);
      if (location.hash === href) navigate();
    }]);
  }
  if (!searchFiles.has(sandbox)) searchFiles.set(sandbox,new Map());
  const files = searchFiles.get(sandbox);
  await Promise.all(mediaChoices(sandbox).map(async ([key,label,symbol])=>{
    if (!files.has(key)) files.set(key,request(base(id)+"/sandbox-names/"+key));
    try {
      const rows = await files.get(key);
      let found = 0;
      for (const row of rows) {
        if (!row.slice(0,3).join(" ").toLowerCase().includes(query.toLowerCase())) continue;
        hit("index:"+key,label+" · "+row.slice(0,2).join(" · "),symbol,{query:row.slice(0,3).join(" "),offset:0});
        if (++found===5) break;
      }
    } catch {files.delete(key);}
  }));
  if (sandbox.screen || (sandbox.scan && !sandbox.groups.length)) return results;
  const term = /^#?\d{1,6}$/.test(query) ? "#"+query.replace("#","").padStart(6,"0") : query;
  const page = await request(base(id)+(sandbox.scan?"/sandbox-cues":"/takes")+"?limit=6&search="+encodeURIComponent(term)).catch(()=>null);
  for (const item of page?.items || []) {
    let n = parseInt(item.take.slice(0,8),16);
    const parent = sandbox.scan ? sandbox.groups[0] : [...sandbox.chapters,...sandbox.groups].find(row=>(n-=row.count)<0);
    if (!parent) continue;
    const card = (item.chapter ? "chapter:" : "group:")+parent.id;
    hit(card,[parent.title,item.speaker,item.text].filter(Boolean).join(" · "),"takes",{search:item.text.slice(0,7)});
  }
  return results;
}

function showJump(destinations,initial="",draftWorkspace=null) {
  const workspace = draftWorkspace??preferredWorkspace();
  const catalog = workspace?.sandbox;
  const changedSamples=[];
  if(!draftWorkspace && (session.model_setup || session.demo_models)){
    destinations.push([link("models"),bilingual(saidGermanCopy["app.benchmark_and_auto_tuning"],"Benchmark and auto-tuning"),
      "inventory",openBenchmark]);
  }
  if (catalog) for (const kind of assetKinds(catalog)) {
    catalog.samples[kind].forEach(([name,source,target],index)=>{
      const value = sampleDrafts.get(catalog)?.get(kind+index) ?? target;
      const href = link("progress",workspace.id,kind+":"+index);
      const changed=sampleChanged(catalog,kind,index);
      const label=[changed && bilingual(saidGermanCopy["app.draft"],"Draft"),assetName(catalog,kind),name,source,
        value || bilingual(saidGermanCopy["app.missing_input"],"Missing input")].filter(Boolean).join(" · ");
      const hit=[href,label,assetIcon(kind),()=>{if(location.hash===href) navigate();}];
      destinations.push(hit);
      if(changed) changedSamples.push(hit);
    });
  }
  const fileAliases = new Map(session.workspaces.map(ws=>[workspaceDestination(ws),
    [ws.source_name,ws.media?.name,ws.sandbox?.screen?.file,ws.disc?.name].filter(Boolean)]));
  const normalize = searchText;
  const hint=draftWorkspace?bilingual(saidGermanCopy["app.search_drafts"],"Search drafts"):t("quickAccess");
  const input = el("input", {type: "search", placeholder: hint, "aria-label": hint,
    role: "combobox", "aria-expanded": "true", "aria-controls": "jump-list", autocomplete: "off"});
  const list = el("div", {role: "listbox", id: "jump-list", "aria-label": t("quickAccess")});
  const empty = el("small", {role: "status"}, t("quickEmpty"));
  const dialog = el("dialog", {className: "jump", "aria-label": hint,
    onclose: () => dialog.remove()},draftWorkspace && el("strong",{className:"draft-title"},
      bilingual(saidGermanCopy["app.drafts_"],"Drafts · ")+workspaceLabel(workspace)),
    el("div", {className: "jump-head"}, icon("search"), input,
    button(t("close"), () => dialog.close())), list, empty);
  let current;
  function highlight(option) {
    current?.setAttribute("aria-selected", "false");
    current = option;
    if (!current) return input.removeAttribute("aria-activedescendant");
    current.setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", current.id);
    current.scrollIntoView({block: "nearest"});
  }
  let debounce,serial=0;
  input.value=initial;
  input.oninput = () => {
    clearTimeout(debounce);
    const ticket=++serial;
    const words = normalize(input.value).trim().split(/\s+/);
    const query=input.value.trim();
    const draftsOnly=!!draftWorkspace || (!!workspace && /^(entwurf|draft):/i.test(query));
    const dubsOnly=!!catalog && /^dub:/i.test(query);
    let exactDub=false;
    const matches=[];
    if(!dubsOnly && !draftsOnly)for(const destination of destinations){
      const [href,name,symbol]=destination;
      const includes=label=>words.every(word=>normalize(label).includes(word));
      if(includes(name))matches.push(destination);
      else if(symbol==="projects"){
        const alias=fileAliases.get(href)?.find(file=>includes(name+" · "+file));
        if(alias)matches.push([href,name+" · "+alias,symbol]);
      }
    }
    const position=catalog && videoPosition(workspace);
    const drafts=catalog && takeDrafts.get(catalog);
    const terms=normalize(query.replace(/^(entwurf|draft):/i,"")).trim().split(/\s+/);
    if(draftsOnly) {
      const entries=[...changedSamples];
      for(const [id,draft] of textDrafts(workspace,session.draft_scope)??[]){
        entries.push([link("progress",workspace.id),[bilingual(saidGermanCopy["app.dialogue_2"],"Dialogue"),id,draft.text].join(" · "),"text",
          ()=>visitText(workspace,id)]);
      }
      bibleDrafts(workspace.id).forEach((fields,index)=>{
        const href=link("bible",workspace.id);
        entries.push([href,["Bible",fields.subject || fields.id,fields.value].filter(Boolean).join(" · "),"bible",()=>{
          if(location.hash===href)main.querySelectorAll(".bible-draft button")[index]?.click();
          else bibleQuery={id:workspace.id,draft:index};
        }]);
      });
      for(const path of studioDrafts(catalog)){
        const suffix=path.startsWith("studio:take:")?" · #"+(parseInt(path.split(":")[2],16)+1):"";
        entries.push([link("progress",workspace.id,path),bilingual(saidGermanCopy["app.take_editor_edits"],"Take editor · Edits")+suffix,"takes"]);
      }
      if(hasProjectTake(workspace)){
        const href=link("progress",workspace.id);
        entries.push([href,bilingual(saidGermanCopy["app.take_editor_resume_edit"],"Take editor · Resume edit"),"takes",()=>{
          const resume=()=>{if(location.hash===href)main.querySelector(".project-audition")?.click();};
          if(location.hash===href)resume();
          else addEventListener("hashchange",()=>requestAnimationFrame(resume),{once:true});
        }]);
      }
      matches.push(...entries.filter(([,label])=>terms.every(term=>normalize(label).includes(term))).slice(0,40));
    }
    if((query || draftWorkspace) && drafts?.size && (!dubsOnly || draftWorkspace)){
      const local=[];
      for(const [take,draft] of drafts){
        const {card,title,number,speaker,value}=draft;
        const name=[bilingual(saidGermanCopy["app.draft"],"Draft"),title,number,speaker,value].filter(Boolean).join(" · ");
        const searchable=normalize(draftsOnly?name:value);
        if(!terms.every(term=>searchable.includes(term))) continue;
        const href=link("progress",workspace.id,card);
        local.push([href,name,"takes",()=>{
          const positions=catalogPositions.get(catalog);
          const prior=positions.get(card)??{};
          positions.set(card,{search:number,selected:take,focusDraft:take,list:prior.list,beforeDraft:prior.beforeDraft??prior});
          if(location.hash===href) navigate();
        }]);
        if(local.length===20) break;
      }
      matches.unshift(...local);
    }
    if(query && !draftsOnly && position?.localDubs?.size){
      const terms=normalize(query.replace(/^dub:/i,"")).trim().split(/\s+/);
      const href=link("progress",workspace.id,"index:video");
      const local=[];
      for(const [movieIndex,file] of position.localDubs){
        if(!position.dubStats?.has(movieIndex)) continue;
        const name=position.videoRows?.[movieIndex]?.[0];
        if(!name) continue;
        const label="Dub · "+file.name+" · "+name;
        if(normalize(file.name)===normalize(query)) exactDub=true;
        const haystack=normalize(dubsOnly?label:file.name);
        if(!terms.every(word=>haystack.includes(word))) continue;
        local.push([href,label,"takes",()=>{
          position.fromDub={movieIndex,file,at:0,dub:true};
          if(location.hash===href) navigate();
        }]);
        if(local.length===10) break;
      }
      matches.unshift(...local);
    }
    if (query && !dubsOnly && !draftsOnly) {
      for (const node of main.querySelectorAll("h2,h3,summary,li strong,.take-row span,.bible-results button,.model-cards code")) {
        if (node.closest("[hidden]") || matches.some(([href,label])=>href===node.closest("a")?.hash || label===node.textContent.trim()) || !node.textContent.trim() || !words.every(w=>normalize(node.textContent).includes(w))) continue;
        matches.push([location.hash,bilingual(saidGermanCopy["app.on_this_page"],"On this page")+" · "+node.textContent.slice(0,150),"search",()=>{
          for(let parent=node.parentElement;parent;parent=parent.parentElement) if(parent.tagName==="DETAILS") parent.open=true;
          node.tabIndex=-1; node.focus(); node.scrollIntoView({block:"center"});
        }]);
        if (matches.length>=30) break;
      }
    }
    const option=([href,name,symbol,select],i)=>el("a",{id:"jump-"+i,href,role:"option",tabIndex:-1,
      onclick:event=>{if(href===location.hash) event.preventDefault();dialog.close();select?.();}},icon(symbol),el("span",{},name),icon("arrow"));
    list.replaceChildren(...matches.map(option));
    if (!dubsOnly && !draftsOnly && !exactDub && (workspace || session.browser_projects) && query.length>=2 && query.length<=80) debounce=setTimeout(async()=>{
      if (!dialog.open) return;
      const [more,entries,works,lines]=await Promise.all([
        catalog ? catalogMatches(workspace,query) : [],
        catalog || workspace?.source_name ? bibleMatches(workspace,request,t,query).catch(()=>[]) : [],
        session.browser_projects ? request("/api/works?q="+encodeURIComponent(query)).catch(()=>null) : null,
        canEditText(workspace)?dialogueMatches(workspace,query,request,base(workspace.id)+"/text-editor",session.draft_scope,bilingual):[]
      ]);
      for(const [id,title] of lines)
        more.push([workspaceDestination(workspace),title,"text",()=>visitText(workspace,id)]);
      for (const entry of entries) {
        const href=link("bible",workspace.id);
        more.push([href,"Bible · "+(entry.subject || entry.id),"bible",()=>{
          if (location.hash===href) {
            const field=main.querySelector(".bible-filter input");
            if (field) {
              main.querySelector(".bible-filter select").value="";
              field.value=entry.id;
              field.dispatchEvent(new Event("input"));
              field.focus();
            }
          } else bibleQuery={id:workspace.id,query:entry.id};
        }]);
      }
      for (const row of works?.works.slice(0,6) || []) {
        more.push([location.hash,[row.title,row.franchise_name,row.medium,row.year].filter(Boolean).join(" · "),"bible",
          ()=>workPicker({result:works,query,row,choose:prepareWork})]);
      }
      if (!dialog.open || ticket!==serial || !more.length) return;
      list.append(...more.map((row,i)=>option(row,i+matches.length)));
      empty.hidden=true;
      if (!current) highlight(list.firstElementChild);
    },220);
    empty.hidden = !!matches.length;
    highlight(list.firstElementChild);
  };
  input.onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === "Escape") {
      event.preventDefault();
      dialog.close();
      return;
    }
    if (!current) return;
    if (event.key === "ArrowDown") highlight(current.nextElementSibling || list.firstElementChild);
    else if (event.key === "ArrowUp") highlight(current.previousElementSibling || list.lastElementChild);
    else if (event.key === "Enter") current.click();
    else return;
    event.preventDefault();
  };
  document.body.append(dialog);
  dialog.showModal();
  input.oninput();
}

function shortcuts(event) {
  if (document.querySelector("dialog:modal") || event.target.closest(".docked-chat")) return;
  if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k" &&
      !event.isComposing && dom("shortcut-toggle").checked &&
      !event.target.closest("input:not([type=search]),textarea,select,[contenteditable=true]")) {
    event.preventDefault();
    quickAccess();
    return;
  }
  if (event.altKey || event.ctrlKey || event.metaKey || event.repeat ||
      event.target.closest("input,textarea,select,button,summary,[contenteditable=true]") || dom("shortcuts").open) return;
  if (event.key === "?") { dom("shortcuts").showModal(); return; }
  if (!dom("shortcut-toggle").checked || route.view !== "inbox") return;
  const key = event.key.toLowerCase();
  if (["j", "k"].includes(key)) {
    if (!pageRequest) {
      const index = queue.findIndex(row => row.id === selected);
      const target = queue[index + (key === "j" ? 1 : -1)];
      if (target) chooseCard(target.id);
      else if (index >= 0 && key === "j" && nextCursor !== null) changePage(nextCursor, {focus: true});
      else if (index === 0 && key === "k" && cursor > 0) changePage(Math.max(0, cursor - pageSize), {last: true, focus: true});
    }
  } else if (["a", "b", "o"].includes(key)) view?.play?.(key.toUpperCase());
  else if (key === "r") view?.repeat?.();
  else if (key === " ") view?.stop?.();
  else if (/^[1-5]$/.test(key)) view?.verdict?.(Number(key) - 1);
  else return;
  event.preventDefault();
}

function startupGerman(){
  const preference = remembered("language") || session?.lang;
  return (preference && preference!=="auto" ? preference : navigator.language)?.startsWith("de");
}

async function boot() {
  const title=dom("startup")?.querySelector("h1");
  if(title)title.textContent=startupGerman()?saidGermanCopy["app.loading_local_session_"]:"Loading local session …";
  session = await request("/api/session");
  bindDraftSession(session.draft_scope);
  document.documentElement.dataset.saidVersion = session.said_version;
  addEventListener("error",()=>recordUiProblem("unhandled"));
  addEventListener("unhandledrejection",()=>recordUiProblem("rejection"));
  if(title)title.textContent=startupGerman()?saidGermanCopy["app.loading_workspace_"]:"Loading workspace …";
  const options = ["auto", ...session.locales];
  const rememberedLanguage = remembered("language");
  const preferred = options.includes(rememberedLanguage) ? rememberedLanguage :
    options.includes(session.lang) ? session.lang : "auto";
  const initial = session.locales.includes(preferred) ? preferred : browserLanguage(session.locales);
  let activePreference = preferred;
  try {
    await changeLanguage(initial);
  } catch (error) {
    const fallback = initial !== "en" && session.locales.includes("en")
      ? "en" : session.locales.find(value => value !== initial);
    if (!fallback) throw error;
    await changeLanguage(fallback);
    activePreference = fallback;
  }
  setLanguageOptions(activePreference);
  dom("host").textContent = location.host;
  // In the mobile shell a partly visible control can still be behind the
  // sticky project bar or below the scrollport, even after native Tab scrolling.
  main.addEventListener("focusin",event=>{
    const target=event.target;
    if(!target.matches(":focus-visible") || target.closest(".project-bar,.start-steps,dialog"))return;
    const shell=main.closest(".shell");
    if(shell.scrollHeight<=shell.clientHeight)return;
    requestAnimationFrame(()=>{
      if(target!==document.activeElement || getComputedStyle(target).position==="fixed")return;
      const frame=shell.getBoundingClientRect(),r=target.getBoundingClientRect();
      const bar=main.querySelector(".project-bar")?.getBoundingClientRect();
      const top=Math.max(frame.top,bar && bar.top<=frame.top+2 ? bar.bottom : 0)+4;
      const bottom=frame.bottom-4;
      if(bottom<=top || r.height>bottom-top)return;
      if(r.top<top)shell.scrollTop+=r.top-top;
      else if(r.bottom>bottom)shell.scrollTop+=r.bottom-bottom;
    });
  });
  dom("navigation").onscroll=event=>edgeHints(event.currentTarget);
  dom("navigation").addEventListener("focusin",event=>{
    if(event.target.matches(":focus-visible")) centerNavigation(event.currentTarget);
  });
  new ResizeObserver(()=>centerNavigation(dom("navigation"))).observe(dom("navigation"));
  refreshWorkspaceSelector();
  dom("workspaces").onchange = () => {
    const selected = session.workspaces.find(ws => ws.id === dom("workspaces").value);
    if(route.view==="capabilities" && session.addon_manager && !selected?.read_only && !selected?.sandbox){
      location.hash=selected?"#/capabilities/"+selected.id:"#/capabilities";
    }else location.hash = selected ? workspaceDestination(selected) : "#/library";
  };
  dom("jump").append(icon("search"), el("span", {className:"jump-caption"}, t("quickAccess")), el("kbd", {}, "Ctrl K"));
  dom("jump").querySelector("span").dataset.copy = "quickAccess";
  dom("jump").onclick = quickAccess;
  dom("jump").disabled=false;
  dom("help").onclick = () => dom("shortcuts").showModal();
  dom("help").disabled=false;
  dom("shortcuts").addEventListener("close",()=>{dom("shortcuts").scrollTop=0;});
  dom("shortcuts").append(button([icon("play"),el("span",{id:"guide-label"},bilingual(saidGermanCopy["app.start_tour"],"Start tour"))],()=>{
    dom("shortcuts").close();
    requestAnimationFrame(tour);
  },{id:"start-tour"}));
  if(!session.paired_device){
    const status=el("p",{role:"status","aria-live":"polite"});
    const check=button(bilingual(saidGermanCopy["app.check_for_updates"],"Check for updates"),()=>manage("check"),{id:"check-release"});
    const install=button(bilingual(saidGermanCopy["app.install_and_restart"],"Install and restart"),()=>manage("install"),{hidden:true});
    const back=button(bilingual("Vorherige Version starten","Start previous version"),()=>manage("rollback"),{id:"rollback-said",hidden:!session.rollback});
    const quit=button(bilingual(saidGermanCopy["app.shut_down_said"],"Shut down SAID"),()=>manage("shutdown"),{id:"quit-said"});
    const auto=el("input",{type:"checkbox",id:"auto-said-update",disabled:true});
    const autoText=el("p",{},bilingual(
      "Bei jedem Start prüfen und verfügbare Updates beim Beenden installieren.",
      "Check at startup and install available updates when shutting down."));
    let offeredVersion=null;
    let installable=false;
    async function loadUpdateSettings(){
      try{
        const result=await request("/api/lifecycle",{action:"update_settings"});
        auto.checked=result.auto;
        auto.disabled=!result.supported;
        if(!result.supported)autoText.textContent=bilingual(
          "Automatisches Installieren benötigt einen vertrauenswürdigen Signaturschlüssel.",
          "Automatic installation requires a trusted signing key.");
        if(result.supported&&result.auto)await manage("check");
      }catch{auto.disabled=true;}
    }
    auto.onchange=async()=>{
      auto.disabled=true;
      const wanted=auto.checked;
      try{
        const result=await request("/api/lifecycle",{action:"set_auto_update",auto:wanted});
        auto.checked=result.auto;
        if(result.auto)await manage("check");
      }catch{auto.checked=!wanted;status.textContent=bilingual("Einstellung konnte nicht gespeichert werden.","Could not save setting.");}
      finally{auto.disabled=false;}
    };
    async function manage(action){
      const protect=async()=>{
        if(!await draftsPending())return false;
        status.textContent=bilingual(
          "SAID bleibt geöffnet. Speichere oder verwirf offene Änderungen in deinen SAID-Tabs und versuche es erneut.",
          "SAID is still running. Save or discard pending changes in your SAID tabs and try again.");
        return true;
      };
      if(action!=="check" && await protect())return;
      if(action!=="check" && !confirm(bilingual(
        saidGermanCopy["app.save_changes_in_all_tabs_first_said_will_wait_for_ru"],
        "Save changes in all tabs first. SAID will wait for running work. ")+
        (action==="rollback"?bilingual("Zur vorherigen Version wechseln? Deine Projekte bleiben gespeichert. Die ältere Version kann neuere Projekte oder mehrteilige Sicherungen möglicherweise nicht öffnen. Zum Wiederherstellen dann die neuere Version starten.","Return to the previous version? Your projects stay saved. The older version may not read newer projects or multi-part backups. Use the newer version to restore those backups."):
        action==="install"?bilingual(saidGermanCopy["app.download_the_update_and_dependencies_and_restart_"],"Download the update and dependencies and restart?"):
          bilingual(saidGermanCopy["app.shut_down_said_now_"],"Shut down SAID now?"))))return;
      check.disabled=back.disabled=install.disabled=quit.disabled=true;
      const automatic=action==="shutdown"&&auto.checked&&offeredVersion&&installable;
      status.textContent=action==="install"||automatic?bilingual(saidGermanCopy["app.preparing_update_"],"Preparing update …"):bilingual(saidGermanCopy["app.please_wait_"],"Please wait …");
      try{
        if(action!=="check" && await protect())return;
        const intent=automatic?{action:"prepare_auto",version:offeredVersion}:
          action==="install"?{action:"prepare_install",version:offeredVersion}:
          action==="rollback"?{action:"prepare_rollback"}:{action};
        let result=await request("/api/lifecycle",intent);
        if(automatic&&result.deferred){
          if(await protect())return;
          result=await request("/api/lifecycle",{action:"shutdown"});
        }
        while(Number.isSafeInteger(result.backup_bytes) && (result.backup_bytes>0 || result.offline_ticket)){
          const mib=Math.ceil(result.backup_bytes/1048576);
          const size=mib>=1024?(mib/1024).toFixed(2)+" GiB":mib+" MiB";
          const offline=result.offline_count;
          const missing=offline?bilingual(
            "Nicht erreichbare Bibliotheken: "+offline+". Für diese Projekte wird keine Sicherung erstellt. Zum Sichern abbrechen, Laufwerke verbinden und erneut versuchen.",
            "Offline libraries: "+offline+". Their projects will have no new backup. To include them, cancel, reconnect the drives and try again.")+"\n\n":"";
          const cost=mib?bilingual("Zusätzlicher Speicherbedarf für Sicherungen: "+size+". ",
            "Additional backup space: "+size+". "):"";
          if(!confirm(missing+cost+(offline?bilingual("Ohne die fehlenden Bibliotheken fortfahren?",
            "Continue without the missing libraries?"):bilingual("Sichern und fortfahren?","Back up and continue?")))){
            status.textContent=bilingual("Abgebrochen. Die aktuelle Version bleibt aktiv.","Cancelled. The current version stays active.");
            check.disabled=back.disabled=install.disabled=quit.disabled=false;
            return;
          }
          if(await protect())return;
          result=await request("/api/lifecycle",{...intent,backup_bytes:result.backup_bytes,
            ...(result.offline_ticket?{offline_ticket:result.offline_ticket}:{})});
        }
        if(result.ticket){
          if(await protect())return;
          result=await request("/api/lifecycle",{action:"confirm_switch",ticket:result.ticket});
        }
        if(result.closing){
          status.textContent=action!=="shutdown"?bilingual(saidGermanCopy["app.said_will_restart_after_current_work_finishes_you_ca"],"SAID will restart after current work finishes. You can close this tab."):
            bilingual(saidGermanCopy["app.said_will_close_after_current_work_finishes_you_can_"],"SAID will close after current work finishes. You can close this tab.");
          return;
        }
        offeredVersion=result.version;
        installable=!!result.installable;
        install.hidden=!installable;
        status.textContent=result.version?bilingual(saidGermanCopy["app.new_version_available"],"New version available")+" · "+result.version+
          (result.installable?"":bilingual(saidGermanCopy["app._manual_installation_required"]," · Manual installation required")):
          bilingual(saidGermanCopy["app.no_newer_version_found_"],"No newer version found.");
      }catch(error){
        install.hidden=true;
        installable=false;
        if(automatic)status.textContent=bilingual(
          "Update konnte nicht vorbereitet werden. Du kannst SAID erneut beenden.",
          "Update preparation failed. You can shut down SAID again.");
        else status.textContent=error.body?.error==="backup_library"?bilingual(
          "SAID bleibt geöffnet. Prüfe unter Arbeitsbereiche die Speicherorte, verbinde fehlende Laufwerke und starte SAID neu. Bei beschädigter Speicherortliste die Sicherung der Liste wiederherstellen.",
          "SAID stays open. Check storage locations in Workspaces, reconnect missing drives and restart SAID. If the location list is damaged, restore its backup."):
          error.body?.error==="backup_changed"?bilingual(
          "Die Sicherung konnte nicht bestätigt werden. SAID bleibt geöffnet. Beende andere Schreibvorgänge und prüfe die Projektablage vor dem nächsten Versuch.",
          "The backup could not be verified. SAID stays open. Finish other writes and check project storage before retrying."):
          error.body?.error==="backup_space"?bilingual(
          "Zu wenig Speicherplatz. Die aktuelle Version bleibt aktiv. Schaffe Platz und versuche es erneut.",
          "Not enough disk space. The current version stays active. Free up space and try again."):
          bilingual(saidGermanCopy["app.action_failed_check_your_connection_and_try_again_"],"Action failed. Check your connection and try again.");
      }finally{
        check.disabled=back.disabled=install.disabled=quit.disabled=false;
      }
    }
    const profiles=button(bilingual("SAID Profiles – Updates","SAID Profiles updates"),()=>{
      dom("shortcuts").close();
      openModelPanel(".profile-sync");
    });
    dom("shortcuts").append(el("hr"),el("h3",{},"SAID "+session.said_version),check,install,back,
      el("label",{className:"row"},auto,bilingual("Automatische SAID-Updates","Automatic SAID updates")),autoText,profiles,quit,status);
    loadUpdateSettings();
  }
  dom("close-help").onclick = () => dom("shortcuts").close();
  dom("shortcut-toggle").checked = remembered("shortcuts") !== "off";
  dom("shortcut-toggle").onchange = () => remember("shortcuts", dom("shortcut-toggle").checked ? "on" : "off");
  addEventListener("languagechange",()=>{
    // Keep active editors intact. On the next launch auto always resolves afresh.
    if (activePreference==="auto" && dom("language").value==="auto" && route.view==="library"
        && !main.querySelector("dialog[open],form:focus-within,input:focus,textarea:focus")
        && browserLanguage(session.locales)!==language) dom("language").onchange();
  });
  dom("language").onchange = async () => {
    const preference = dom("language").value;
    const next = preference === "auto" ? browserLanguage(session.locales) : preference;
    try {
      if (!(await changeLanguage(next))) return;
    } catch (error) {
      dom("language").value = activePreference;
      notice(t(error.message));
      return;
    }
    activePreference = preference;
    remember("language", preference);
    setLanguageOptions(preference);
    if (route.view === "inbox" || route.view === "print") {
      localize(main);
      view?.localize?.();
      chrome();
    } else await navigate();
  };
  addEventListener("hashchange", navigate);
  addEventListener("keydown", shortcuts);
  addEventListener("pagehide", () => {
    stream?.close();
    view?.stop?.();
    stopProcessPanel?.();
    stopSetupModel?.();
    stopAssistant();
  });
  if (!location.hash) {
    let destination = link("projects");
    if (session.project_create?.workspace) destination = link("progress", session.project_create.workspace);
    else if (!session.browser_projects && !session.project_create && !session.model_setup?.read_only && session.model_setup?.needs_input && !session.workspaces.length) {
      destination = link(canUseQuickAudio() ? "library" : "models");
    }
    else if (!session.media && !session.project_create && session.workspaces.length === 1) destination = workspaceDestination(session.workspaces[0]);
    history.replaceState(null, "", destination);
  }
  await navigate();
}

boot().catch(error => {
  const de=startupGerman();
  const panel=el("section",{id:"startup",className:"stack",role:"alert"});
  main.replaceChildren(panel);
  if(error.message==="local_session_required"){
    panel.append(el("h1",{},de?saidGermanCopy["app.reopen_said"]:"Reopen SAID"),
      el("p",{},de?saidGermanCopy["app.control_4"]:
        "Open the WebUI with the local SAID launcher. The start link can only be used once."));
    return;
  }
  panel.append(el("h1",{},de?saidGermanCopy["app.said_could_not_start"]:"SAID could not start"),
    el("p",{},de?saidGermanCopy["app.control_5"]:
      "Check that SAID is still running on this computer, then reload the page."),
    button([icon("rerender"),de?saidGermanCopy["app.reload_page"]:"Reload page"],()=>location.reload(),
      {id:"startup-retry",className:"primary"}));
});

import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, downloadJSON, el, field, icon} from "./dom.js";

import {resolveVoice,voiceDefaults} from "./voice-plan.js";

const l = (de,en) => document.documentElement.lang === "de" ? de : en;
const options = [
  ["dub","brand",saidGermanCopy["project-plan.dub_existing_voices"],"Dub existing voices"],
  ["voice","voice_repair",saidGermanCopy["project-plan.voice_silent_dialogue"],"Voice silent dialogue"],
  ["translate","swap",saidGermanCopy["project-plan.translate_dialogue"],"Translate dialogue"],
  ["subtitles","text",saidGermanCopy["project-plan.edit_subtitles"],"Edit subtitles"],
  ["sync","clock",saidGermanCopy["project-plan.match_subtitles_to_dub"],"Match subtitles to dub"],
  ["text","text",saidGermanCopy["project-plan.translate_interface_and_game_text"],"Translate interface and game text"],
  ["frames","texture",saidGermanCopy["project-plan.translate_signs_and_on_screen_text"],"Translate signs and on-screen text"],
  ["texture","texture",saidGermanCopy["project-plan.localize_textures"],"Localize textures"]
];
const methods = [
  ["seed_vc","brand","Seed-VC","Seed-VC"],["rvc","voice_repair","RVC","RVC"],
  ["record","takes",saidGermanCopy["project-plan.record_voice"],"Record voice"],["import","projects",saidGermanCopy["project-plan.use_recording"],"Use recording"],
  ["infill","depunch","Drama 3 · Infill","Drama 3 · Infill"],["render","rerender",saidGermanCopy["project-plan.drama_3_revoice"],"Drama 3 · Revoice"],
  ["edit","text",saidGermanCopy["project-plan.rewrite_dialogue"],"Rewrite dialogue"],["timing","clock",saidGermanCopy["project-plan.adjust_timing"],"Adjust timing"],
  ["repair","levelmatch",saidGermanCopy["project-plan.repair_audio"],"Repair audio"],
  ["original","radio",saidGermanCopy["project-plan.use_original"],"Use original"],["bypass","stop",saidGermanCopy["project-plan.no_conversion"],"No conversion"]
];
function taskKey({all,character="",chapter="",take="",methods=[],range_ms=null,note=""}){
  return JSON.stringify([!!all,character.trim(),chapter.trim(),take.trim(),[...methods].sort(),range_ms,note.trim()]);
}
function taskLabel(task) {
  const who = task.all ? l(saidGermanCopy["project-plan.all_takes"],"All takes") : [task.character,task.chapter,task.take].filter(Boolean).join(" / ");
  const span = task.range_ms ? " · "+task.range_ms.map(x=>x/1000).join("–")+" s" : "";
  const selected=methods.filter(([key])=>task.methods.includes(key));
  const conversion=([key])=>["rvc","seed_vc","bypass"].includes(key);
  const names=rows=>rows.map(([, ,de,en])=>l(de,en)).join(" + ");
  const how=[names(selected.filter(row=>!conversion(row))),names(selected.filter(conversion))].filter(Boolean).join(" → ");
  return [who+span,how,task.note].filter(Boolean).join(" · ") || l(saidGermanCopy["project-plan.new_task"],"New task");
}
function taskList(initial,update) {
  const list=el("section",{className:"task-list stack"});
  const items=[];
  function add(data={},focus=true) {
    if (items.length>=32) {
      list.querySelector(".task-limit")?.remove();
      list.append(el("small",{className:"task-limit",role:"alert"},()=>l(saidGermanCopy["project-plan.up_to_32_tasks_per_plan_"],"Up to 32 tasks per plan.")));
      return;
    }
    const input=(key,placeholder)=>el("input",{className:"scope-"+key,value:data[key] || "",maxLength:key==="note"?400:160,placeholder});
    const character=input("character",()=>l(saidGermanCopy["project-plan.e_g_driver"],"e.g. Driver"));
    const chapter=input("chapter",()=>l("Optional","Optional"));
    const take=input("take",()=>l(saidGermanCopy["project-plan.number_or_id"],"Number or ID"));
    const note=input("note",()=>l(saidGermanCopy["project-plan.e_g_restore_missing_words"],"e.g. restore missing words"));
    const all=el("input",{type:"checkbox",checked:!!data.all});
    const times=[0,1].map(i=>el("input",{type:"number",min:0,max:86400,step:.001,
      value:Number.isFinite(data.range_ms?.[i]) ? data.range_ms[i]/1000 : ""}));
    const boxes=methods.map(([key])=>el("input",{type:"checkbox",value:key,checked:data.methods?.includes(key)}));
    const label=el("summary",{});
    const targets=el("div",{className:"goal-grid"},field(()=>l(saidGermanCopy["project-plan.character"],"Character"),character),
      field(()=>l(saidGermanCopy["project-plan.chapter_scene"],"Chapter / scene"),chapter),field("Take",take),
      el("div",{className:"time-scope"},field(()=>l(saidGermanCopy["project-plan.from_s_"],"From (s)"),times[0]),field(()=>l(saidGermanCopy["project-plan.to_s_"],"To (s)"),times[1])));
    function read() {
      return {all:all.checked,character:all.checked?"":character.value.trim(),chapter:all.checked?"":chapter.value.trim(),
        take:all.checked?"":take.value.trim(),note:note.value.trim(),
        methods:boxes.filter(box=>box.checked).map(box=>box.value),
        range_ms:all.checked || times.every(n=>!n.value) ? null : times.map(n=>Math.round(n.valueAsNumber*1000))};
    }
    const preview=el("div",{className:"chain-preview"});
    const error=el("small",{role:"alert",id:"task-error-"+crypto.randomUUID(),hidden:true});
    let invalidControl;
    function clearError(){
      invalidControl?.removeAttribute("aria-invalid");
      invalidControl?.removeAttribute("aria-describedby");
      invalidControl=null;
      error.hidden=true;
      error.textContent="";
    }
    function check() {
      const row=read(), span=row.range_ms;
      if (!span && !row.all && !row.character && !row.chapter && !row.take)
        return fail(character,l(saidGermanCopy["project-plan.choose_a_character_scene_or_take_"],"Choose a character, scene or take."));
      if (span && !row.take) return fail(take,l(saidGermanCopy["project-plan.specify_the_take_for_this_interval_"],"Specify the take for this interval."));
      if (span && !(span[0]>=0 && span[1]>span[0] && span[1]<=86400000))
        return fail(times[0],l(saidGermanCopy["project-plan.enter_a_start_and_a_later_end_in_seconds_"],"Enter a start and a later end in seconds."));
      if (!row.methods.length) return fail(boxes[0],l(saidGermanCopy["project-plan.choose_a_method_"],"Choose a method."));
      return true;
    }
    function fail(control,msg) {
      card.open=true;
      clearError();
      invalidControl=control;
      control.setAttribute("aria-invalid","true");
      control.setAttribute("aria-describedby",error.id);
      (control.closest(".time-scope") || control.closest("label")).before(error);
      error.textContent=msg;
      error.hidden=false;
      control.focus({preventScroll:true});
      error.scrollIntoView({block:"center",behavior:"instant"});
      return false;
    }
    const card=el("details",{className:"task-card",open:focus},label,
      el("div",{className:"stack"},el("strong",{},()=>l(saidGermanCopy["project-plan.who_or_which_segment_"],"Who or which segment?")),
      el("small",{},()=>l(saidGermanCopy["project-plan.choose_a_character_chapter_or_take_a_time_range_requ"],"Choose a character, chapter or take. A time range requires a take.")),
      el("label",{className:"inline"},all,()=>l(saidGermanCopy["project-plan.every_take_in_this_project"],"Every take in this project")),targets,
      el("strong",{},()=>l(saidGermanCopy["project-plan.what_should_happen_"],"What should happen?")),
      el("small",{},()=>l(saidGermanCopy["project-plan.empty_stages_inherit_defaults_multiple_converters_ar"], "Empty stages inherit defaults. Multiple converters are alternatives.")),
      el("div",{className:"goal-grid task-methods"},methods.map(([,symbol,de,en],i)=>
        el("label",{className:"inline"},boxes[i],icon(symbol),()=>l(de,en)))),
      preview,field(()=>l(saidGermanCopy["project-plan.direction_change"],"Direction / change"),note),error,
      button(()=>l(saidGermanCopy["project-plan.remove_from_plan"],"Remove from plan"),()=>{
        const i=items.indexOf(item);
        items.splice(i,1);
        const undo=button(()=>l(saidGermanCopy["project-plan.restore_task"],"Restore task"),()=>{
          if(items.length>=32) return;
          items.splice(Math.min(i,items.length),0,item);undo.replaceWith(card);refresh();label.focus();
        });
        card.replaceWith(undo);update();undo.focus();
      })));
    function refresh() {
      targets.hidden=all.checked;
      for(const node of [character,chapter,take,...times]) node.disabled=all.checked;
      label.textContent=taskLabel(read());
      clearError();
      update();
    }
    const duplicate=number=>fail(note,l(saidGermanCopy["project-plan.label"]+number+saidGermanCopy["project-plan.label_2"],
      "Already planned as task "+number+". Give a variant a different direction."));
    const item={read,check,card,preview,duplicate,relabel:()=>{label.textContent=taskLabel(read());}};
    items.push(item);
    list.append(card);
    card.oninput=event=>{
      const selected=event.target;
      if(boxes.includes(selected) && selected.checked) {
        for(const [off,group] of [["original",["render","infill","record","import"]],["bypass",["seed_vc","rvc"]]]) {
          for(const box of boxes) if((selected.value===off && group.includes(box.value)) ||
            (box.value===off && group.includes(selected.value))) box.checked=false;
        }
      }
      refresh();
    };
    refresh();
    if(focus && card.isConnected) character.focus();
  }
  return {list,add,items,load:()=>initial.forEach(row=>add(row,false))};
}

const presets = {
  dub:["dub"], captions:["subtitles"], sync:["dub","subtitles"], voice:["voice"], frames:["frames"], menus:["text"], text:["text","texture"]
};
function presetLabel(key){
  return {
    captions:l("Nur Untertitel","Subtitles only"),
    dub:l(saidGermanCopy["project-plan.dub_only"],"Dub only"),sync:l(saidGermanCopy["project-plan.dub_subtitles"],"Dub + subtitles"),
    voice:l(saidGermanCopy["project-plan.voice_unvoiced_lines"],"Voice unvoiced lines"),frames:l(saidGermanCopy["project-plan.on_screen_text"],"On-screen text"),
    menus:l("Nur Spieltexte","Game text only"),
    text:l(saidGermanCopy["project-plan.text_textures"],"Text + textures")
  }[key];
}
const allowedGoal=(key,screen)=>screen ? !["text","texture"].includes(key) : key!=="frames";
export function goalSuggestion(text,screen){
  // Keep the older genre wording as a chat alias only. Never infer translation from dubbing.
  const explicit=new Set();
  const voice=new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern"], "i").test(text);
  if(voice) explicit.add("voice");
  if(new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_2"], "i").test(text)) explicit.add("dub");
  if(new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_3"], "i").test(text) && !new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_4"], "i").test(text)){
    explicit.add("subtitles");
    if(/anpassen|abstimmen|align|match|timing/i.test(text)) explicit.add("sync");
  }
  if(new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_5"], "i").test(text)) explicit.add("frames");
  if(new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_6"], "i").test(text)) explicit.add("text");
  if(/textur/i.test(text)) explicit.add("texture");
  if(new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_7"], "i").test(text) ||
     ((voice || explicit.has("dub")) && new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_8"], "i").test(text) &&
       !/textur|spieltext|untertitel|subtitle/i.test(text))) explicit.add("translate");
  if(!explicit.size && /visual novel/i.test(text)) explicit.add("voice");
  if(!explicit.size && !new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_9"], "i").test(text)) return null;
  if(!explicit.size || [...explicit].some(k=>!allowedGoal(k,screen)) ||
     new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_10"], "i").test(text.replace(new RegExp(saidGermanCopy["project-plan.goalsuggestion_pattern_11"], "ig"),""))) return {};
  const preset=Object.keys(presets).find(p=>presets[p].length===explicit.size && presets[p].every(k=>explicit.has(k)));
  return {goals:[...explicit],label:preset?presetLabel(preset):
    options.filter(([key])=>explicit.has(key)).map(([, ,de,en])=>l(de,en)).join(" + ")};
}
function peersFor(session,workspace) {
  return session.workspaces.filter(ws=>ws!==workspace && !!ws.sandbox===!!workspace?.sandbox && ws.kind==="project").map(planOf);
}
export function voiceHint(session,ws,target) {
  const values=resolveVoice(planOf(ws),peersFor(session,ws),target);
  if(values.every(row=>row.scope.startsWith("1 · ") || row.scope.startsWith("2 · "))) return "";
  return l("Plan","Plan")+" · "+values.map(row=>row.value+" ("+row.scope+")").join(" → ");
}
export function activities(ws) {
  const {goals=[],tasks=[]}=planOf(ws);
  return [...options.filter(([key])=>goals.includes(key)).map(([key,symbol,de,en])=>({key,symbol,label:l(de,en)})),
    ...tasks.map((task,i)=>({key:"task"+i+JSON.stringify(task),symbol:"takes",label:taskLabel(task)}))];
}
export function planLabel(ws) {
  return activities(ws).map(row=>row.label).join(" · ");
}

export function planOf(ws) {
  if (ws.plan || !ws.sandbox) return ws.plan || {};
  if (ws.sandbox.screen) return {franchise:"",series:ws.sandbox.screen.series,goals:presets.sync};
  const franchise = ws.sandbox.franchise || "Demo";
  if (ws.sandbox.scan) return {franchise,series:"",goals:[]};
  const series = ws.label.split(" ", 1)[0] + " · Demo";
  return {franchise,series,goals:presets.dub};
}

export async function matchingProfile(request,name,medium) {
  if(!name || !medium || name.length>160) return null;
  const result=await request("/api/works?q="+encodeURIComponent(name)).catch(()=>null);
  if(!result || result.total>result.works.length) return null;
  const normalize=text=>text.trim().normalize("NFKC").toLowerCase();
  const exact=result.works.filter(row=>(row.medium===medium || (row.medium==="series" && medium==="episode")) &&
    [row.title,...row.aliases].some(value=>normalize(value)===normalize(name)));
  return exact.length===1 ? exact[0] : null;
}

// Goal add-ons are data only. Project persistence and validation stay with the regular plan.
const goalAddons=new WeakMap();
// The server refreshes workspace metadata after import and review creation.
// Keep the tab-local collection only for the same authenticated session.
export function retainGoalAddons(previous,next){
  if(previous?.token && previous.token===next?.token && goalAddons.has(previous))
    goalAddons.set(next,goalAddons.get(previous));
}
const addonSchema="said.goals.v1";
function goalExtensions(session,optionsForPlan){
  const {allowed,goalLabel,read,add}=optionsForPlan;
  if(!goalAddons.has(session)) goalAddons.set(session,new Map());
  const loaded=goalAddons.get(session);
  const note=el("small",{role:"status"});
  const list=el("div",{className:"stack"});
  const name=el("input",{type:"text",maxLength:60,placeholder:()=>l(saidGermanCopy["project-plan.preset_name"],"Preset name"),
    "aria-label":()=>l(saidGermanCopy["project-plan.preset_name"],"Preset name"),onkeydown:e=>{if(e.key==="Enter") e.preventDefault();}});
  const validName=value=>typeof value==="string" && value.trim() && value.length<=60 &&
    !/[\p{C}\p{Zl}\p{Zp}]/u.test(value);
  function draw(){
    list.replaceChildren();
    let slot=0;
    for(const [id,item] of loaded){
      slot++;
      const blocked=item.goals.filter(k=>!allowed(k));
      const apply=button([icon("layers"),l(saidGermanCopy["project-plan.add"],"Add")],()=>{
        if(!item.goals.every(allowed)) return;
        add(item.goals);
        note.textContent=item.name+l(saidGermanCopy["project-plan._goals_added"]," · Goals added");
      },{className:"addon-apply",disabled:!!blocked.length,"aria-label":l(saidGermanCopy["project-plan.add"],"Add")+" · "+item.name});
      const unload=button(l(saidGermanCopy["project-plan.unload"],"Unload"),()=>{
        loaded.delete(id);
        draw();
        load.focus();
        note.textContent=l(saidGermanCopy["project-plan.unloaded_your_selection_is_unchanged_"],"Unloaded. Your selection is unchanged.");
      },{"aria-label":l(saidGermanCopy["project-plan.unload"],"Unload")+" · "+item.name});
      list.append(el("div",{className:"addon-row"},el("strong",{},slot<=9 && el("kbd",{},slot),item.name),
        el("small",{},item.goals.map(goalLabel).join(" · ")),
        blocked.length>0 && el("small",{className:"warning"},
          l(saidGermanCopy["project-plan.unavailable_for_this_medium_"],"Unavailable for this medium · ")+blocked.map(goalLabel).join(" · ")),
        el("div",{className:"row"},apply,unload)));
    }
  }
  async function inspect(file){
    if(!file) return;
    try {
      if(file.size>16384) throw Error();
      const item=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer()));
      if(!root.isConnected) return;
      if(item?.schema!==addonSchema || Object.keys(item).sort().join(",")!=="goals,id,name,schema" ||
         typeof item.id!=="string" || !/^[a-z0-9][a-z0-9._-]{0,63}$/.test(item.id) ||
         !validName(item.name) || !Array.isArray(item.goals) || !item.goals.length ||
         !item.goals.every(k=>options.some(([key])=>key===k)) || new Set(item.goals).size!==item.goals.length ||
         (item.goals.includes("sync") && !item.goals.includes("subtitles"))) throw Error();
      if(loaded.has(item.id)){
        note.textContent=l(saidGermanCopy["project-plan.id_already_loaded_unload_the_previous_preset_first_"],"ID already loaded. Unload the previous preset first.");
        return;
      }
      if(loaded.size>=12){
        note.textContent=l(saidGermanCopy["project-plan.12_presets_loaded_unload_a_preset_first_"],"12 presets loaded. Unload a preset first.");
        return;
      }
      loaded.set(item.id,item);
      draw();
      note.textContent=l(saidGermanCopy["project-plan.preview_no_changes_yet"],"Preview · No changes yet");
    } catch {
      note.textContent=l(saidGermanCopy["project-plan.invalid_add_on_use_a_said_goals_json_preset_up_to_16"],
        "Invalid add-on. Use a SAID goals JSON preset up to 16 KiB.");
    }
  }
  const load=button([icon("projects"),()=>l(saidGermanCopy["project-plan.open_json"],"Open JSON")],()=>{
    const picker=el("input",{type:"file",accept:".json",onchange:()=>inspect(picker.files[0])});
    picker.click();
  });
  const save=button(()=>l(saidGermanCopy["project-plan.export_goals"],"Export goals"),()=>{
    if(!validName(name.value)){name.focus();note.textContent=l(saidGermanCopy["project-plan.enter_a_name_"],"Enter a name.");return;}
    const goals=read();
    if(!goals.length){note.textContent=l(saidGermanCopy["project-plan.choose_at_least_one_goal_"],"Choose at least one goal.");return;}
    const id=crypto.randomUUID();
    downloadJSON("said-goals.json",JSON.stringify({schema:addonSchema,id,name:name.value.trim(),goals},null,2));
    note.textContent=l(saidGermanCopy["project-plan.exported_goals_only_no_project_data_"],"Exported goals only. No project data.");
  });
  function shortcut(event){
    if(!root.open || event.repeat || event.isComposing || event.altKey || event.ctrlKey || event.metaKey ||
       event.shiftKey || !/^[1-9]$/.test(event.key) || !event.target.matches("button,summary") ||
       !document.getElementById("shortcut-toggle")?.checked) return;
    const target=list.children[Number(event.key)-1]?.querySelector("button");
    if(!target || target.disabled) return;
    event.preventDefault();
    target.click();
  }
  const root=el("details",{className:"goal-addons",ontoggle:draw,onkeydown:shortcut},
    el("summary",{},icon("layers"),()=>l(saidGermanCopy["project-plan.project_goal_add_ons"],"Project goal add-ons")),
    el("div",{className:"stack"},el("small",{},()=>l(
      saidGermanCopy["project-plan.this_tab_only_add_keeps_existing_goals_and_individua"],
      "This tab only. Add keeps existing goals and individual tasks.")),
      el("div",{className:"row"},load),
      el("small",{},()=>l(saidGermanCopy["project-plan.with_shortcuts_enabled_press_1_to_9_here_to_add_"],"With shortcuts enabled, press 1 to 9 here to add.")),
      note,list,
      el("details",{},el("summary",{},()=>l(saidGermanCopy["project-plan.save_a_preset"],"Save a preset")),
        el("div",{className:"row"},name,save))));
  return {root,draw};
}

export function questionnaire(session, initial = {}, preset, workspace) {
  let defaults;
  let screen=!!workspace?.sandbox?.screen || ["film","episode","series"].includes(workspace?.start?.medium);
  let gameVideo=workspace?.start?.medium==="game";
  const allowed=k=>allowedGoal(k,screen);
  let chosen=!!workspace?.plan || !!initial.goals?.length && !workspace?.sandbox;
  const active=k=>allowed(k) && boxes[k].checked;
  const boxes = {};
  const shortcuts=Object.keys(presets).map(key =>
      button([icon({dub:"brand",captions:"text",sync:"text",voice:"voice_repair",frames:"texture",menus:"text",text:"layers"}[key]),()=>presetLabel(key)],
        ()=>choose(key),{name:key}));
  const summary = el("small", {role:"status"});
  const only=button(()=>l(saidGermanCopy["project-plan.tasks_only"],"Tasks only"),()=>{
    for(const box of Object.values(boxes)) box.checked=false;
    overall.open=false;
    update();
  });
  const tasks=taskList(initial.tasks || [],update);
  const overall=el("details",{className:"overall"});
  function update() {
    boxes.sync.disabled = !boxes.subtitles.checked;
    if (boxes.sync.disabled) boxes.sync.checked = false;
    const names=options.filter(([key])=>active(key)).map(([, ,de,en])=>l(de,en));
    defaults?.draw();
    for(const button of shortcuts){
      const goals=presets[button.name];
      button.setAttribute("aria-pressed",String(names.length===goals.length && goals.every(active)));
    }
    only.hidden=!names.length || !tasks.items.length;
    summary.textContent=names.length ? l(saidGermanCopy["project-plan.whole_project"],"Whole project")+" · "+names.join(" · ") :
      tasks.items.length ? l(saidGermanCopy["project-plan.only_the_tasks_below"],"Only the tasks below") :
      defaults?.read().defaults ? l(saidGermanCopy["project-plan.defaults_only"],"Defaults only") :
      l(saidGermanCopy["project-plan.choose_at_least_one_goal_"],"Choose at least one goal.");
    summary.dispatchEvent(new Event("goalchange",{bubbles:true}));
  }
  function choose(key) {
    const goals=typeof key==="string"?presets[key]:key?.goals;
    if(goals && !goals.every(allowed)) return;
    if(key?.chain) {
      defaults.node.open=true;
      defaults.set(...key.chain);
      return;
    }
    if(goals){
      for(const [id,box] of Object.entries(boxes)) box.checked=goals.includes(id);
      chosen=true;
      overall.open=true;
    } else if(key?.methods && tasks.items.length<32){
      if(!chosen) for(const box of Object.values(boxes)) box.checked=false;
      overall.open=chosen;
      tasks.add(key);
    } else if(key?.methods) tasks.add(key);
    else overall.open=true;
    update();
    if(goals && overall.isConnected) showGoals();
  }
  function showGoals(){
    const goal=Object.values(boxes).find(box=>active(box.value));
    if(!goal) return;
    goal.focus({preventScroll:true});
    goal.closest("label").scrollIntoView({block:"center"});
  }
  function collection(key,label) {
    const input=el("input",{className:"group-"+key,value:initial[key] || "",maxLength:100,autocomplete:"off",
      placeholder:()=>l(saidGermanCopy["project-plan.custom_name_or_leave_empty"],"Custom name or leave empty")});
    const choices=el("div",{className:"collection-choices"});
    let manual=false;
    function draw() {
      const names=new Map();
      for(const ws of session.workspaces) {
        if(!!ws.sandbox!==!!workspace?.sandbox) continue;
        const plan=planOf(ws);
        if(key==="series" && franchise.value && plan.franchise!==franchise.value.trim()) continue;
        if(plan[key] && (!names.has(plan[key]) || ws.cover)) names.set(plan[key],ws);
      }
      choices.replaceChildren();
      const query=input.value.trim().toLowerCase();
      for(const [name,ws] of names) {
        if (query && !name.toLowerCase().includes(query)) continue;
        const art=ws.cover || ws.steam_app_id ? el("img",{alt:"",src:"/api/workspaces/"+ws.id+"/title-icon",
          onerror:e=>e.target.replaceWith(icon("layers"))}) :
          ws.sandbox ? el("span",{className:"mini-art "+(ws.sandbox.screen?"night":"coast"),"aria-hidden":"true"},
            el("span",{className:"sky"},el("i",{}),el("i",{}),el("i",{}))) :
          icon(key==="franchise"?"layers":"chapters");
        choices.append(button([art,el("span",{},name)],()=>{
          input.value=name;
          input.dispatchEvent(new Event("input"));
          choices.querySelector('[aria-pressed="true"]')?.focus();
        },{"aria-pressed":String(input.value===name)}));
        if(choices.childElementCount>=6) break;
      }
    }
    input.oninput=()=>{
      manual=true;
      draw();
      if(key==="franchise") {seriesChoice.suggest("");seriesChoice.draw();}
      defaults?.draw();
    };
    function suggest(value) {
      if(manual || value?.length>100) return;
      input.value=value || "";
      draw();
    }
    return {input,draw,suggest,node:el("div",{className:"stack"},field(label,input),choices)};
  }
  const franchiseChoice=collection("franchise","Franchise"),franchise=franchiseChoice.input;
  const seriesChoice=collection("series",()=>l(saidGermanCopy["project-plan.series"],"Series")),series=seriesChoice.input;
  franchiseChoice.draw(); seriesChoice.draw();
  const origin=el("small",{className:"plan-origin"});
  function suggest(row) {
    franchiseChoice.suggest(row?.franchise_name);
    seriesChoice.suggest(row?.medium==="series" && franchise.value===row.franchise_name ? row.title : "");
    defaults?.draw();
    origin.textContent=row ? l(saidGermanCopy["project-plan.profile_suggestion"],"Profile suggestion")+" · "+row.franchise_name+
      (row.medium==="series" ? " / "+row.title:"") : "";
  }
  const grid = el("div",{className:"goal-grid"},options.map(([key,symbol,de,en]) => {
    boxes[key] = el("input",{type:"checkbox",value:key,checked:(initial.goals || presets.dub).includes(key),onchange:()=>{chosen=true;update();}});
    return el("label",{className:"inline"},boxes[key],icon(symbol),()=>l(de,en));
  }));
  const collectionNames=()=>({franchise:franchise.value.trim(),series:series.value.trim()});
  const peers=peersFor(session,workspace);
  defaults=voiceDefaults(initial,peers,collectionNames,tasks,update);
  tasks.load();
  overall.open=!!workspace && !tasks.items.length;
  overall.append(el("summary",{},icon("layers"),()=>workspace?l(saidGermanCopy["project-plan.project_wide_goals"],"Project-wide goals"):
    l(saidGermanCopy["project-plan.customize_individual_goals"],"Customize individual goals")),grid);
  if(preset?.append) tasks.add(preset);
  else if (preset) choose(preset);
  update();
  const add=button([icon("layers"),()=>l(saidGermanCopy["project-plan.add_task"],"Add task")],()=>tasks.add());
  function check() {
    if(!defaults.check()) return false;
    if(!tasks.items.length && !defaults.read().defaults && !Object.keys(boxes).some(active)) {
      overall.open=true;
      boxes.dub.focus();
      return false;
    }
    const seen=new Map();
    for(const [index,item] of tasks.items.entries()){
      if(!item.check())return false;
      const key=taskKey(item.read());
      if(seen.has(key))return item.duplicate(seen.get(key));
      seen.set(key,index+1);
    }
    return true;
  }
  const goalLabel = id => {
    const row=options.find(([key])=>key===id);
    return row ? l(row[2],row[3]) : id;
  };
  const addons=goalExtensions(session,{
    allowed,goalLabel,read:()=>Object.keys(boxes).filter(active),
    add:goals=>choose({goals:[...new Set([...Object.keys(boxes).filter(active),...goals])]})
  });
  const node = el("section",{className:"plan stack"},
    el("h3",{},icon("layers"),()=>l(saidGermanCopy["project-plan.what_do_you_want_to_do_"],"What do you want to do?")),
    el("div",{className:"row plan-shortcuts"},[
      ["people",()=>l(saidGermanCopy["project-plan.swap_voice"],"Swap voice"),[]],
      ["takes",()=>l(saidGermanCopy["project-plan.own_takes"],"Own takes"),["import"]],
      ["depunch",()=>l(saidGermanCopy["project-plan.edit_segment"],"Edit segment"),["infill"]]
    ].map(([symbol,title,methods])=>button([icon(symbol),title],()=>choose({methods})))),
    el("small",{},()=>l(saidGermanCopy["project-plan.presets_replace_project_wide_checkmarks_individual_t"],
      "Presets replace project-wide checkmarks. Individual tasks are kept.")),
    el("div",{className:"row plan-shortcuts"},shortcuts),overall,summary,only,addons.root,defaults.node,tasks.list,add,
    el("small",{},()=>l(saidGermanCopy["project-plan.tasks_are_drafts_no_speaker_binding_recording_or_pro"],
      "Tasks are drafts. No speaker binding, recording or processing starts here.")),
    el("div",{className:"goal-grid"},franchiseChoice.node,seriesChoice.node),origin,
    el("small",{},()=>l(saidGermanCopy["project-plan.optional_library_grouping_planning_leaves_files_iden"],
      "Optional library grouping. Planning leaves files, identity and Bible intact.")));
  function setMedium(medium) {
    if(medium!==undefined)gameVideo=medium==="game";
    if(medium!==undefined) screen=["film","episode","series"].includes(medium);
    for(const [key,box] of Object.entries(boxes)) box.closest("label").hidden=!allowed(key);
    for(const b of node.querySelectorAll("button[name]")) if(presets[b.name]) b.hidden=(b.name==="captions"&&!screen&&!gameVideo)||!presets[b.name].every(allowed);
    for(const item of tasks.items)item.relabel();
    addons.draw();
    update();
  }
  setMedium();
  return {node,choose,check,suggest,setMedium,goalLabel,showGoals,read:()=>({...defaults.read(),...(tasks.items.length?{tasks:tasks.items.map(item=>item.read())}:{}),...collectionNames(),
    goals:Object.keys(boxes).filter(active)})};
}

// A revision conflict never writes a new plan. Keep collection
// and defaults together because inheritance depends on the collection names.
function comparePlans(base,mine,current,goalLabel,accept,back) {
  const panel=el("section",{className:"plan-review stack",tabIndex:-1},
    el("strong",{},l(saidGermanCopy["project-plan.goals_changed_elsewhere"],"Goals changed elsewhere")),
    el("small",{},l(saidGermanCopy["project-plan.compare_edits_only_apply_selection_saves_the_resulti"],
      "Compare edits. Only Apply selection saves the resulting plan.")));
  const next=button(l(saidGermanCopy["project-plan.review_draft"],"Review draft"),()=>accept(combined),{className:"plan-continue"});
  const combined={...mine};
  const normalize=(_,value)=>value && typeof value==="object" && !Array.isArray(value) ?
    Object.fromEntries(Object.keys(value).sort().map(key=>[key,value[key]])) : value;
  const pending=new Set();
  const labels=[l(saidGermanCopy["project-plan.my_draft"],"My draft"),l(saidGermanCopy["project-plan.in_the_project"],"In the project")];
  const empty=l(saidGermanCopy["project-plan.none"],"None");
  const groups=[
    [l(saidGermanCopy["project-plan.goals"],"Goals"),["goals"],p=>(p.goals??presets.dub).map(goalLabel)],
    [l(saidGermanCopy["project-plan.tasks"],"Tasks"),["tasks"],p=>(p.tasks||[]).map(taskLabel)],
    [l(saidGermanCopy["project-plan.collection_and_voice_defaults"],"Collection and voice defaults"),["franchise","series","defaults"],p=>{
      const rows=[p.franchise && "Franchise · "+p.franchise,p.series && l(saidGermanCopy["project-plan.series_"],"Series · ")+p.series];
      for(const [key,title] of [["franchise","Franchise"],["series",l(saidGermanCopy["project-plan.series_2"],"Series")],["project",l(saidGermanCopy["project-plan.project"],"Project")]]){
        const chain=p.defaults?.[key];
        if(!chain)continue;
        rows.push(title+" · "+[chain.source,chain.conversion].map(method=>{
          const row=methods.find(([id])=>id===method);
          return row?l(row[2],row[3]):l(saidGermanCopy["project-plan.inherit"],"Inherit");
        }).join(" → "));
      }
      return rows.filter(Boolean);
    }]
  ];
  for (const [title,keys,describe] of groups) {
    const value=p=>JSON.stringify(keys.map(key=>p[key]),normalize);
    const same=(a,b)=>value(a)===value(b);
    if(same(current,mine)) continue;
    const use=p=>{
      for(const k of keys) {
        if(p[k]===undefined)delete combined[k];
        else combined[k]=p[k];
      }
      pending.delete(title);
      next.disabled=!!pending.size;
    };
    const part=el("fieldset",{className:"stack"},el("legend",{},title));
    if(same(base,current) || same(base,mine)){
      const choice=same(base,current)?mine:current;
      use(choice);
      part.append(el("small",{},labels[choice===mine?0:1]),el("span",{},describe(choice).join(" · ")||empty));
    }else{
      pending.add(title);
      for(const [i,p] of [mine,current].entries()){
        const radio=el("input",{type:"radio",name:keys[0],value:i?"current":"mine",onchange:()=>use(p)});
        part.append(el("label",{},radio,el("span",{},el("strong",{},labels[i])," · ",describe(p).join(" · ")||empty)));
      }
    }
    panel.append(part);
  }
  next.disabled=!!pending.size;
  panel.append(el("div",{className:"row"},button(l(saidGermanCopy["project-plan.back"],"Back"),back),
    button(l(saidGermanCopy["project-plan.save_draft_copy"],"Save draft copy"),()=>downloadJSON("said-goals.json",JSON.stringify(mine,null,2))),next));
  return panel;
}

// An interrupted editor belongs to this tab and workspace object. Keep its
// base revision for the regular comparison if another tab saved meanwhile.
const interruptedPlans=new WeakMap();

export function editPlan(ws,session,request,after,preset) {
  let base={franchise:"",series:"",goals:presets.dub,...planOf(ws)};
  const existing=preset?.append ? (base.tasks||[]).findIndex(row=>taskKey(row)===taskKey(preset)) : -1;
  let plan = questionnaire(session,base,existing<0?preset:null,ws);
  let version = ws.plan?.version || 0;
  let original=JSON.stringify(plan.read()), resumed=false, pending=false, applied=false, parked;
  const previous=interruptedPlans.get(ws);
  const resume=button([icon("undo"),l(saidGermanCopy["project-plan.resume_unsaved_draft"],"Resume unsaved draft")],()=>{
    if(!previous || pending)return;
    if(((preset && existing<0) || JSON.stringify(plan.read())!==original) &&
       !confirm(l(saidGermanCopy["project-plan.replace_your_current_selection_with_the_unsaved_draf"],
                  "Replace your current selection with the unsaved draft?")))return;
    const next=questionnaire(session,previous.value,undefined,ws);
    plan.node.replaceWith(next.node);
    plan=next;
    version=previous.version;
    base=previous.base;
    resumed=true;
    recovery.remove();
    plan.node.addEventListener("goalchange",describe);
    describe();
    feedback.textContent=l(saidGermanCopy["project-plan.draft_restored_check_your_choices_before_saving_"],
      "Draft restored. Check your choices before saving.");
    feedback.focus({preventScroll:true});
    feedback.scrollIntoView({block:"center"});
  });
  const recovery=el("div",{className:"row plan-recovery",hidden:!previous},resume,
    el("small",{},l(saidGermanCopy["project-plan.in_this_tab_until_reload"],"In this tab until reload")));
  function keep(){
    if(applied)return;
    const value=plan.read();
    if(resumed || JSON.stringify(value)!==original)
      interruptedPlans.set(ws,parked={value,base,version});
  }
  if (!ws.plan && ws.start && session.browser_projects) {
    matchingProfile(request,ws.start.work,ws.start.medium).then(row=>{
      if(row && dialog.open && !save.disabled && !resumed) {
        const untouched=JSON.stringify(plan.read())===original;
        plan.suggest(row);
        if(untouched)original=JSON.stringify(plan.read());
      }
    });
  }
  const feedback = el("small",{role:"alert",tabIndex:-1});
  let freshPlan;
  const route=location.hash;
  const dialog = el("dialog",{className:"plan-dialog",
    "aria-label":l(saidGermanCopy["project-plan.project_goals"],"Project goals")+" · "+ws.label,onclose:()=>{
    if(dialog.returnValue!=="cancel")keep();
    dialog.remove();
    if(freshPlan && (ws.plan?.version||0)<freshPlan.version) {
      ws.plan=freshPlan;
      if(location.hash===route)after();
    }
  }});
  const save = button(l(saidGermanCopy["project-plan.apply_selection"],"Apply selection"), async()=>{
    if(location.hash!==route || !plan.check())return;
    const value = plan.read();
    if(existing>=0 && !resumed && JSON.stringify(value)===original){dialog.close();return;}
    pending=save.disabled=plan.node.inert=recovery.inert=true;
    try {
      ws.plan = ws.sandbox ? value : await request("/api/project-plan",{workspace:ws.id,version,plan:value});
      applied=true;
      if(interruptedPlans.get(ws)===(parked || previous))interruptedPlans.delete(ws);
      dialog.close();
      after();
    } catch (e) {
      if(e.status===409 && e.message==="plan_changed"){
        const latest=await request("/api/session").catch(()=>null);
        const row=latest?.workspaces.find(candidate=>candidate.id===ws.id);
        if(!dialog.open)return;
        if(row && row.kind===ws.kind && !row.read_only && !row.sandbox && !row.plan_error &&
           row.plan?.version>version && row.label===ws.label){
          feedback.textContent="";
          freshPlan=row.plan;
          const footer=dialog.querySelector(".plan-actions");
          const back=()=>{
            pending=recovery.inert=false;
            recovery.hidden=!previous;
            review.remove();
            footer.hidden=false;
            plan.node.hidden=plan.node.inert=save.disabled=false;
            save.focus();
          };
          const review=comparePlans(base,value,row.plan,plan.goalLabel,merged=>{
            const next=questionnaire(session,merged,undefined,ws);
            base=row.plan;
            resumed=true;
            recovery.remove();
            version=base.version;
            plan.node.replaceWith(next.node);
            plan=next;
            plan.node.addEventListener("goalchange",describe);
            describe();
            back();
            feedback.textContent=l(saidGermanCopy["project-plan.draft_updated_review_before_saving_"],
              "Draft updated. Review before saving.");
            feedback.focus();
            feedback.scrollIntoView({block:"center"});
          },back);
          footer.hidden=plan.node.hidden=recovery.hidden=true;
          plan.node.after(review);
          review.focus({preventScroll:true});
          dialog.scrollTop=0;
          return;
        }
        feedback.textContent=row?.plan?.version>version ?
          l(saidGermanCopy["project-plan.project_changed_check_title_and_edition_before_savin"],
            "Project changed. Check title and edition before saving.") :
          l(saidGermanCopy["project-plan.project_unavailable_or_locked_your_draft_is_still_he"],
            "Project unavailable or locked. Your draft is still here. Try again.");
      }else feedback.textContent=l(saidGermanCopy["project-plan.could_not_save_your_selection_"],"Could not save your selection.");
      pending=recovery.inert=save.disabled=plan.node.inert=false;
      feedback.focus();
      feedback.scrollIntoView({block:"center"});
    }
  },{className:"primary"});
  const letters=Array.from(ws.label);
  const title=letters.length>54?letters.slice(0,22).join("")+"…"+letters.slice(-16).join(""):ws.label;
  const context=el("small",{className:"plan-context"});
  const more=el("details",{className:"plan-details"},el("summary",{},context),el("small"));
  function describe(){
    const value=plan.read();
    const parts=[ws.label,...value.goals.map(plan.goalLabel)];
    if(value.tasks) parts.push(...value.tasks.map(taskLabel));
    context.title=more.lastElementChild.textContent=parts.join(" · ");
    context.textContent=title===ws.label?context.title:
      l(saidGermanCopy["project-plan.show_project_and_goals"],"Show project and goals")+" · "+(parts.length-1);
  }
  describe();
  plan.node.addEventListener("goalchange",describe);
  dialog.append(el("div",{className:"stack"},el("h2",{title:ws.label,"aria-label":ws.label},title),recovery,plan.node,
    ws.sandbox && el("small",{},"Demo · ",l(saidGermanCopy["project-plan.until_reload"],"Until reload")),
    feedback,el("div",{className:"row plan-actions"},more,button(l(saidGermanCopy["project-plan.cancel"],"Cancel"),()=>dialog.close("cancel")),save)));
  const leave=()=>{if(dialog.open)dialog.close();};
  window.addEventListener("hashchange",leave);
  dialog.addEventListener("close",()=>window.removeEventListener("hashchange",leave),{once:true});
  document.body.append(dialog);
  dialog.showModal();
  if(existing>=0){
    const card=plan.node.querySelectorAll(".task-card")[existing];
    const hint=el("small",{role:"status",className:"plan-duplicate",tabIndex:-1},
      l(saidGermanCopy["project-plan.this_task_is_already_in_your_plan_you_can_edit_it_he"],
        "This task is already in your plan. You can edit it here."));
    card.open=true;
    card.querySelector("summary").after(hint);
    card.addEventListener("input",()=>hint.remove(),{once:true});
    hint.focus({preventScroll:true});
    hint.scrollIntoView({block:"center"});
  }else if(preset?.goals) plan.showGoals();
  else if(preset?.chain) plan.node.querySelector(".project-source").focus();
  else if(preset?.methods) plan.node.querySelector(".task-card:last-child .scope-character")?.focus();
}

export function workPicker({result,query,row,choose}) {
  const title=el("h2",{},row.title);
  const edition=el("select",{},el("option",{value:""},l(saidGermanCopy["project-plan.undecided"],"Undecided")),
    Object.entries(row.editions).map(([id,name])=>el("option",{value:id},name+" · "+id)));
  const dialog=el("dialog",{className:"plan-dialog",
    "aria-label":l(saidGermanCopy["project-plan.choose_edition"],"Choose edition")+" · "+row.title,onclose:()=>dialog.remove()});
  const medium=row.medium==="series"?"episode":row.medium;
  dialog.append(el("section",{className:"stack"},title,
    el("strong",{},[row.franchise_name,row.medium,row.year].filter(Boolean).join(" · ")),
    el("small",{},row.aliases.join(" · ")),field(l(saidGermanCopy["project-plan.edition"],"Edition"),edition),
    el("small",{},l(saidGermanCopy["project-plan.language_and_continuity_remain_unset_"],"Language and continuity remain unset.")),
    el("details",{},el("summary",{},l(saidGermanCopy["project-plan.evidence"],"Evidence")),el("code",{},row.pack+" · "+result.release)),
    el("div",{className:"row"},button(l(saidGermanCopy["project-plan.back"],"Back"),()=>dialog.close()),
      button(l(saidGermanCopy["project-plan.prepare_project"],"Prepare project"),()=>{
        dialog.close();
        choose({medium,work:row.title,edition:edition.value,profile:row,
          ref:{query,release:result.release,pack:row.pack}});
      },{className:"primary",disabled:!["game","film","episode"].includes(medium)}))));
  document.body.append(dialog);
  dialog.showModal();
}

// Only an opaque key goes into browser history. Search text stays in this tab's memory.
const shelfVisits=new Map();
export function mediaChoices(entries,label,choose){
  return el("div",{className:"shelf-types",role:"group","aria-label":label},
    entries.map(([id,name])=>button(name,()=>choose(id),{value:id})));
}
export const searchText=value=>value.toLocaleLowerCase().normalize("NFD").replace(/\p{M}/gu,"");
export function projectMatcher(query){
  const words=searchText(query).trim().split(/\s+/);
  return text=>{
    const value=searchText(text);
    return words.every(word=>value.includes(word));
  };
}
export function library({session,route,cover,art,link,label,edit,request,choose,resumeSection,shelfProgress,draftCount}) {
  const title = l(saidGermanCopy["project-plan.library"],"Library");
  const path = route.path;
  const go = parts => "#/library" + parts.map(part=>"/"+encodeURIComponent(part)).join("");
  const crumb = el("nav",{className:"row"},el("a",{href:go([])},icon("layers"),title),
    path.map((name,i)=>!name && path.length>1 ? null : [icon("chevron"),el("a",{href:go(path.slice(0,i+1))},name || l(saidGermanCopy["project-plan.unassigned"],"Unassigned"))]));
  const restored=shelfVisits.get(history.state?.shelf);
  const edited=new Set(path.length?[]:session.workspaces.filter(ws=>draftCount(ws)>0));
  let all=restored?.all??false;
  let draftsOnly=!!restored?.draftsOnly && edited.size>0;
  const grid = el("div",{className:"shelves"});
  const resume=!path.length && resumeSection && session.workspaces.includes(resumeSection.workspace)
    ? el("a",{className:"continue-project",href:resumeSection.href},
        icon(resumeSection.symbol),el("div",{},el("small",{},l(saidGermanCopy["project-plan.continue_working"],"Continue working")),
          el("strong",{},label(resumeSection.workspace)," · ",resumeSection.title)),icon("arrow"))
    : null;
  const catalogue=el("section",{className:"stack works"});
  const books=!path.length && session.browser_projects;
  const media={"":l(saidGermanCopy["project-plan.all"],"All"),game:l(saidGermanCopy["project-plan.games"],"Games"),film:l(saidGermanCopy["project-plan.films"],"Films"),
    episode:l(saidGermanCopy["project-plan.series_3"],"Series"),audiobook:l(saidGermanCopy["project-plan.audiobooks"],"Audiobooks"),book:l(saidGermanCopy["project-plan.books"],"Books"),
    picturebook:l(saidGermanCopy["project-plan.picture_books"],"Picture books"),comic:"Comics",manga:"Manga"};
  let type=!path.length && Object.hasOwn(media,restored?.type)?restored.type:"";
  let volumes=[],failed=false;
  const types=!path.length && mediaChoices(Object.entries(media).filter(([id])=>books ||
    ["","game","film","episode"].includes(id)),l(saidGermanCopy["project-plan.content"],"Content"),
    id=>{type=id;draftsOnly=false;draw();remember(null);});
  const matchesType=kind=>!type || type===(kind==="series"?"episode":kind);
  const workspaceType=ws=>ws.start?.medium || (ws.sandbox?.screen?
      ws.sandbox.screen.episode?"episode":"film":ws.disc || ws.sandbox || ws.kind==="game"?"game":"");
  const printOnly=()=>["comic","manga","book","picturebook"].includes(type);
  function renderBooks(){
    if(!books)return;
    grid.querySelectorAll(".print-shelf,.print-failed").forEach(node=>node.remove());
    const matches=projectMatcher(search.value);
    const hits=draftsOnly?[]:volumes.filter(item=>matchesType(item.medium) && matches(item.name));
    for(const item of hits){
      const cover=el("a",{className:"shelf-cover tone-"+(item.name.charCodeAt(0)%4),href:"#/print/"+item.id},
        el("span",{className:"shelf-caption"},icon("print"),media[item.medium]),
        el("b",{"aria-hidden":"true"},item.name.slice(0,2).toUpperCase()),el("strong",{},item.name));
      grid.append(el("article",{className:"stack print-shelf"},cover));
      if(restored?.href===cover.hash && document.activeElement===search)cover.focus({preventScroll:true});
    }
    const empty=grid.querySelector(".no-local");
    if(empty)empty.hidden=!!hits.length;
    if(failed && (!type || printOnly()))grid.append(el("a",{className:"print-failed",href:"#/print"},
      l(saidGermanCopy["project-plan.reload_book_and_comic_drafts_in_the_editor"],"Reload book and comic drafts in the editor")));
  }
  let delay,revision=0;
  const filters = el("div",{className:"row"},[l(saidGermanCopy["project-plan.collections"],"Collections"),path.length?l(saidGermanCopy["project-plan.titles_here"],"Titles here"):l(saidGermanCopy["project-plan.all_titles"],"All titles")].map((name,i)=>
    button([icon(i ? "projects":"layers"),name],()=>{all=!!i;draftsOnly=false;draw();})));
  if(edited.size) filters.append(button([icon("takes"),l(saidGermanCopy["project-plan.with_drafts"],"With drafts")+" · "+edited.size+l(saidGermanCopy["project-plan._tab_only"]," · Tab only")],
    ()=>{draftsOnly=true;draw();}));
  const hint=l(saidGermanCopy["project-plan.title_series_or_file_name"],"Title, series or file name");
  const search = el("input",{type:"search",value:restored?.query??"",placeholder:hint,"aria-label":hint,oninput:draw});
  const clear=button(l(saidGermanCopy["project-plan.clear_search"],"Clear search"),()=>{search.value="";draw();search.focus()});
  grid.addEventListener("click",event=>{
    const tile=event.target.closest("a") || event.target.closest(".plan-open,.draft-list")?.closest("article")?.querySelector(".shelf-cover");
    if(!tile || event.ctrlKey || event.metaKey || event.shiftKey) return;
    remember(tile.hash);
  });
  function remember(href){
    const shelf=history.state?.shelf || crypto.randomUUID();
    history.replaceState({...history.state,shelf},"");
    shelfVisits.set(shelf,{query:search.value,all,draftsOnly,type,href});
    if(shelfVisits.size>32) shelfVisits.delete(shelfVisits.keys().next().value);
  }
  function searchLibrary(){
    remember(null);
    const query=search.value;
    location.hash=go([]);
    const shelf=crypto.randomUUID();
    history.replaceState({...history.state,shelf},"");
    shelfVisits.set(shelf,{query,all:true,draftsOnly:false});
  }
  function draw() {
    [...filters.children].forEach((node,i)=>node.setAttribute("aria-pressed",String(draftsOnly?i===2:i===Number(all))));
    const q = search.value.trim().toLowerCase();
    if(types)for(const item of types.children)item.setAttribute("aria-pressed",String(item.value===type));
    if(type && edited.size){
      filters.children[0].hidden=true;
      filters.children[1].setAttribute("aria-pressed",String(!draftsOnly));
    }else filters.children[0].hidden=false;
    start.href=printOnly()?"#/print/new/"+type:"#/projects";
    filters.hidden=printOnly() || !path.length && !edited.size && (!!type || !session.workspaces.some(ws=>{
      const plan=planOf(ws);
      return plan.franchise || plan.series;
    }));
    const matches=projectMatcher(q);
    clear.hidden=!q;
    if(resume) resume.hidden=!!q || draftsOnly || !matchesType(workspaceType(resumeSection.workspace));
    const groups = new Map();
    const ticket=++revision;
    clearTimeout(delay);
    catalogue.replaceChildren();
    if (!draftsOnly && !printOnly() && session.browser_projects && !path.length && q.length>=2 && q.length<=160) {
      delay=setTimeout(async()=>{
        try {
          const result=await request("/api/works?q="+encodeURIComponent(q));
          if (!catalogue.isConnected || ticket!==revision || !result.total) return;
          result.works=result.works.filter(row=>matchesType(row.medium));
          if(!result.works.length)return;
          if(type)result.total=result.works.length;
          catalogue.append(el("h2",{},icon("bible"),l(saidGermanCopy["project-plan.work_catalogue"],"Work catalogue")+" · "+result.works.length+" / "+result.total),
            el("div",{className:"goal-grid"},result.works.map(row=>button([icon("bible"),
              [row.title,row.year,row.franchise_name,row.medium].filter(Boolean).join(" · ")],
              ()=>workPicker({result,query:q,row,choose})))));
        } catch { if (ticket===revision) catalogue.textContent=l(saidGermanCopy["project-plan.catalogue_unavailable_"],"Catalogue unavailable."); }
      },220);
    }
    for (const ws of session.workspaces) {
      if(!matchesType(workspaceType(ws)) || draftsOnly && !edited.has(ws)) continue;
      const plan = planOf(ws);
      const parts = [plan.franchise || "",plan.series || ""];
      if(!path.every((name,i)=>parts[i]===name))continue;
      const terms=[...parts,ws.label,ws.start?.work,ws.start?.edition,ws.source_name,ws.sandbox?.screen?.file,
        ws.media?.name,ws.disc?.name,ws.disc?.platform].filter(Boolean).join(" ");
      const byId=!matches(terms);
      if(byId && !searchText(q).split(/\s+/).every(word=>searchText(terms).includes(word)
        || (word.length>=3 && searchText(ws.id).startsWith(word))))continue;
      const exact=!!q && [ws.start?.work,ws.label,ws.sandbox?.screen?.work].some(value=>value && searchText(value)===searchText(q));
      const group = !type && !draftsOnly && !all && !q && path.length < 2 && (parts[path.length] || (!path.length && parts[1]));
      const level = !path.length && !parts[0] && parts[1] ? 1 : path.length;
      const key = group ? "group:"+level+":"+parts[level] : ws.id;
      if (!groups.has(key)) groups.set(key,{ws,parts,group,level,count:0,byId,exact});
      groups.get(key).count++;
    }
    grid.replaceChildren();
    const results=[...groups.values()];
    if(q)results.sort((a,b)=>Number(b.exact)-Number(a.exact)||Number(a.byId)-Number(b.byId));
    for (const {ws,parts,group,level,count,byId} of results) {
      const platform=!group && ws.disc?.platform;
      const name = group ? parts[level] || l(saidGermanCopy["project-plan.no_franchise"],"No franchise") : label(ws,!platform);
      const screen = ws.sandbox?.screen;
      const caption = screen && !group ? (screen.episode ? l(saidGermanCopy["project-plan.episode"],"Episode") : l(saidGermanCopy["project-plan.movie"],"Movie"))+" · Demo" : group ? (level ? l(saidGermanCopy["project-plan.series_4"],"Series") : "Franchise")+" · "+count :
        parts.filter(Boolean).join(" / ") || l(saidGermanCopy["project-plan.standalone"],"Standalone");
      const tile = el("a",{className:"shelf-cover",href:group ? go(parts.slice(0,level+1)) : link(ws.kind==="review"?"inbox":"progress",ws.id)},
        cover(ws,"shelf-art"),!ws.artwork?.includes("cover") && art(ws,"logo","shelf-logo"),el("span",{className:"shelf-caption"},icon(group ? "layers":platform?"games":"projects"),platform||caption),
        el("b",{"aria-hidden":"true"},screen ? (screen.episode ? "N"+(group?"":screen.episode) : "LL") : ws.sandbox ? "VI" : name.slice(0,2).toUpperCase()),el("strong",{},name));
      tile.classList.add("tone-"+(name.charCodeAt(0)%4));
      if (ws.sandbox && !ws.sandbox.scan) {
        const scene = screen ? screen.episode ? "night" : "light" : "coast";
        tile.classList.add("poster",scene);
        tile.prepend(el("div",{className:"sky","aria-hidden":"true"},el("i",{}),el("i",{}),el("i",{})));
      }
      const file=[ws.sandbox?.screen?.file,ws.media?.name,ws.disc?.name,ws.source_name]
        .find(name=>q && name && searchText(q).split(/\s+/).some(word=>searchText(name).includes(word)));
      if(file) tile.append(el("span",{},file));
      if(byId)tile.append(el("small",{},"ID · "+ws.id));
      grid.append(el("article",{className:"stack"},tile,!group && shelfProgress(ws,l),!group && el("div",{className:"row"},
        (ws.source_name || ws.sandbox) && el("a",{href:link("bible",ws.id)},icon("bible"),"Bible"),
        edit(ws))));
    }
    if (!groups.size && path.length && q){
      grid.append(el("div",{className:"stack shelf-missing"},
        el("p",{},l(saidGermanCopy["project-plan.no_matches_in_"],"No matches in ")+path.filter(Boolean).join(" / ")),
        button([icon("search"),l(saidGermanCopy["project-plan.search_entire_library"],"Search entire library")],searchLibrary)));
    }else if(!groups.size)grid.append(el("p",{className:"no-local"},q?l(saidGermanCopy["project-plan.no_matching_titles_"],"No matching titles."):type?l(saidGermanCopy["project-plan.no_projects_in_this_category_yet_"],"No projects in this category yet."):l(saidGermanCopy["project-plan.no_local_projects_found_"],"No local projects found.")));
    if (!groups.size && path.length && !q) grid.append(el("a",{href:go([])},icon("layers"),title));
    renderBooks();
  }
  const start=el("a",{onclick:event=>{
    if(type && !printOnly() && books && !event.ctrlKey && !event.metaKey && !event.shiftKey){
      event.preventDefault();choose({medium:type,startOnly:true});
    }
  }},icon("projects"),l(saidGermanCopy["project-plan.start_project"],"Start project"));
  draw();
  if(books)import("./print-studio.js").then(({printRequest})=>printRequest(request,{action:"list"}))
    .then(({items})=>{if(grid.isConnected){volumes=items;renderBooks();}})
    .catch(()=>{failed=true;renderBooks();});
  if(restored) queueMicrotask(()=>{
    if(!grid.isConnected) return;
    const target=[...grid.querySelectorAll("a")].find(node=>node.hash===restored.href);
    (target??search).focus({preventScroll:true});
    target?.scrollIntoView({block:"nearest"});
  });
  return el("section",{className:"stack"},el("div",{className:"section-head"},el("h1",{},title),
    (!session.workspaces.length || !session.workspaces.every(w=>w.sandbox)) &&
      start),path.length>0 && crumb,
    types,el("div",{className:"shelf-tools"},filters,search,clear),resume,grid,catalogue);
}

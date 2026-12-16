import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button,el,field,icon} from "./dom.js";

const l=(de,en)=>document.documentElement.lang==="de"?de:en;
const steps={
  source:{original:[saidGermanCopy["voice-plan.original"],"Original"],render:["Drama 3 TTS"],infill:["Drama 3 Infill"],
    record:[saidGermanCopy["voice-plan.microphone"],"Microphone"],import:[saidGermanCopy["voice-plan.recording"],"Recording"]},
  conversion:{rvc:["RVC"],seed_vc:["Seed-VC"],bypass:[saidGermanCopy["voice-plan.no_conversion"],"No conversion"]}
};
function name(step,key) {
  const [de,en]=steps[step][key];
  return l(de,en||de);
}
const scopeName=key=>({franchise:"Franchise",series:l(saidGermanCopy["voice-plan.series"],"Series"),project:l(saidGermanCopy["voice-plan.title_project"],"Title / project")})[key];
const stageName=step=>step==="source"?l(saidGermanCopy["voice-plan.1_speech"],"1 · Speech"):l(saidGermanCopy["voice-plan.2_voice"],"2 · Voice");
const id=value=>String(value||"").normalize("NFC").trim();

// Resolve each step separately. A tie is a choice, never an arbitrary last writer.
export function resolveVoice(plan,others=[],target={}) {
  const levels=[];
  for(const scope of ["franchise","series","project"]) {
    const rows=scope==="project"?[plan]:[plan,...others].filter(p=>id(plan[scope]) &&
      id(p[scope])===id(plan[scope]) && (scope!=="series" || id(p.franchise)===id(plan.franchise)));
    levels.push([scopeName(scope),rows.map(p=>p.defaults?.[scope]).filter(Boolean)]);
  }
  const scoped=new Map();
  for(const task of plan.tasks||[]) {
    if(["character","chapter","take"].some(k=>task[k] && id(task[k])!==id(target[k]))) continue;
    if(task.range_ms && (!target.range_ms || task.range_ms[0]>target.range_ms[0] || task.range_ms[1]<target.range_ms[1])) continue;
    const rank=(task.character?2:0)+(task.chapter?1:0)+(task.take?4:0)+(task.range_ms?8:0);
    if(!scoped.has(rank)) scoped.set(rank,[]);
    const rows=scoped.get(rank);
    for(const method of task.methods) {
      for(const step of Object.keys(steps)) if(Object.hasOwn(steps[step],method)) rows.push({[step]:method});
    }
  }
  for(const rank of [...scoped.keys()].sort((a,b)=>a-b)) {
    const scope=rank>=8?l(saidGermanCopy["voice-plan.segment"],"Segment"):rank>=4?"Take":rank>=2?l(saidGermanCopy["voice-plan.character"],"Character"):
      rank?l(saidGermanCopy["voice-plan.scene"],"Scene"):l(saidGermanCopy["voice-plan.all_takes"],"All takes");
    levels.push([scope,scoped.get(rank)]);
  }
  return Object.keys(steps).map(step=>{
    for(const [scope,rows] of [...levels].reverse()) {
      const keys=[...new Set(rows.map(row=>row[step]).filter(Boolean))];
      if(keys.length) return {scope,value:keys.map(key=>name(step,key)).join(" / "),conflict:keys.length>1};
    }
    return {scope:stageName(step),value:l(saidGermanCopy["voice-plan.open"],"Open")};
  });
}

function display(node,values) {
  node.replaceChildren(...values.flatMap(({scope,value,conflict},i)=>[...(i===1 ? [icon("arrow")]:[]),
    el("div",{},el("strong",{},value),el("small",{},scope,conflict?l(saidGermanCopy["voice-plan._review_alternatives"]," · Review alternatives"):""))]));
}

export function voiceDefaults(initial,others,collection,tasks,update) {
  const inspector=el("div",{className:"chain-preview","aria-live":"polite"});
  const query={};
  const checkScope=el("details",{className:"inspect-chain"},
    el("summary",{},icon("search")," ",()=>l(saidGermanCopy["voice-plan.which_default_applies_"],"Which default applies?")),
    el("div",{className:"stack"},el("div",{className:"goal-grid"},
      [["character",()=>l(saidGermanCopy["voice-plan.character"],"Character")],["chapter",()=>l(saidGermanCopy["voice-plan.chapter_scene"],"Chapter / scene")],["take","Take"],
        ["time",()=>l(saidGermanCopy["voice-plan.position_in_take_s_"],"Position in take (s)")]].map(([key,title])=>{
          query[key]=el("input",{type:key==="time"?"number":"text",className:"inspect-"+key,maxLength:160,
            placeholder:()=>l("Optional","Optional"),oninput:draw,...(key==="time"?{min:0,max:86400,step:.001}: {})});
          return field(title,query[key]);
        })),inspector,
      el("small",{},()=>l(saidGermanCopy["voice-plan.values_must_match_exactly_leave_fields_blank_to_chec"],
        "Values must match exactly. Leave fields blank to check the default."))));
  const controls={}, preview=el("div",{className:"chain-preview","aria-live":"polite"});
  const notice=el("small",{role:"alert"});
  const summary=el("summary",{});
  function scope(key) {
    const pair={};
    controls[key]=pair;
    const selects=Object.keys(steps).map(step=>{
      const select=el("select",{className:key+"-"+step,"aria-label":()=>scopeName(key)+" · "+stageName(step),
        onchange:update},el("option",{value:""},()=>l(saidGermanCopy["voice-plan.inherit"],"Inherit")),
        Object.keys(steps[step]).map(id=>el("option",{value:id},()=>name(step,id))));
      select.value=initial.defaults?.[key]?.[step]||"";
      pair[step]=select;
      return field(()=>stageName(step),select);
    });
    return el("section",{className:"stack"},el("strong",{},()=>scopeName(key)),el("div",{className:"goal-grid"},selects));
  }
  function read() {
    const defaults={};
    for(const [key,pair] of Object.entries(controls)) {
      if(pair.source.value || pair.conversion.value)
        defaults[key]={source:pair.source.value,conversion:pair.conversion.value};
    }
    return Object.keys(defaults).length?{defaults}:{};
  }
  function set(source,conversion) {
    controls.project.source.value=source;
    controls.project.conversion.value=conversion;
    update();
  }
  const shared=el("details",{className:"shared-defaults"},
    el("summary",{},()=>l(saidGermanCopy["voice-plan.set_for_franchise_or_series"],"Set for franchise or series")),
    el("small",{},()=>l(saidGermanCopy["voice-plan.applies_to_matching_projects_in_this_library_use_onl"],
      "Applies to matching projects in this library. Use only for shared defaults.")),scope("franchise"),scope("series"));
  const node=el("details",{className:"voice-defaults"},summary,
    el("div",{className:"stack"},el("div",{className:"row"},
      button("Drama 3 → RVC",()=>set("render","rvc")),
      button("Drama 3 → Seed-VC",()=>set("render","seed_vc")),
      button(()=>l(saidGermanCopy["voice-plan.original_rvc"],"Original → RVC"),()=>set("original","rvc")),
      button(()=>l(saidGermanCopy["voice-plan.inherit_both"],"Inherit both"),()=>set("",""))),
      scope("project"),preview,checkScope,el("small",{},()=>l(saidGermanCopy["voice-plan.inherit_uses_the_previous_level_tasks_replace_only_t"],
      "Inherit uses the previous level. Tasks replace only the steps you select.")),shared,notice));
  function draw() {
    const plan={...collection(),...read(),tasks:tasks.items.map(item=>item.read())};
    const values=resolveVoice(plan,others);
    summary.replaceChildren(icon("brand")," ",l(saidGermanCopy["voice-plan.voice_defaults"],"Voice defaults")," · ",values.map(row=>row.value).join(" → "));
    display(preview,values);
    const target=Object.fromEntries(Object.entries(query).map(([k,node])=>[k,node.value.trim()]));
    const ms=Math.round(query.time.valueAsNumber*1000);
    if(target.take && Number.isFinite(ms)) target.range_ms=[ms,ms+1];
    display(inspector,resolveVoice(plan,others,target));
    for(const item of tasks.items) display(item.preview,resolveVoice(plan,others,item.read()));
    notice.textContent="";
  }
  function check() {
    for(const key of ["franchise","series"]) {
      if(read().defaults?.[key] && !collection()[key]) {
        node.open=shared.open=true;
        notice.textContent=l(saidGermanCopy["voice-plan.enter_a_name_first_for_"],"Enter a name first for ")+scopeName(key);
        notice.tabIndex=-1;
        notice.focus();
        return false;
      }
    }
    return true;
  }
  return {node,draw,read,check,set};
}

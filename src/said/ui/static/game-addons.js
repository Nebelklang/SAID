import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, downloadJSON, el, field, icon} from "./dom.js";

const l=(de,en)=>document.documentElement.lang==="de"?de:en;
const schema="said.game-tools.v1";
const fields=["id","scene","speaker","section","text","category","kind","voiced","ambiguous"];
const formats={
  dialogue:[saidGermanCopy["game-addons.dialogue_json"],"Dialogue JSON"],
  outline:[saidGermanCopy["game-addons.chapter_draft"],"Chapter draft"],
  report:[saidGermanCopy["game-addons.report"],"Report"]
};
const sources={videos:[saidGermanCopy["game-addons.video_index"],"Video index"],lines:[saidGermanCopy["game-addons.scan_lines"],"Scan lines"],file:[saidGermanCopy["game-addons.local_text_file"],"Local text file"]};
const codeId=s=>typeof s==="string" && /^[a-z][a-z0-9_-]{0,47}$/.test(s);
const own=(o,key)=>typeof key==="string" && Object.hasOwn(o,key);
function requireValue(ok,why=l(saidGermanCopy["game-addons.invalid_tool_file_"],"Invalid tool file.")){
  if(!ok) throw new RangeError(why);
}
function shape(o,keys){
  requireValue(o && typeof o==="object" && !Array.isArray(o) &&
    Object.keys(o).length===keys.length && keys.every(k=>own(o,k)));
}
function label(s){
  requireValue(typeof s==="string" && s.trim() && s.length<=80 && !/[\p{C}\p{Zl}\p{Zp}]/u.test(s));
}
function bounded(value){
  requireValue(typeof value==="string" && value.length<=8192,l(saidGermanCopy["game-addons.line_too_long_"],"Line too long."));
  return value;
}

// A finite expression tree. No property traversal, regular expressions, scripts or host callbacks.
function compile(action){
  const hint=action && own(action,"hint");
  shape(action,["id","name","source","params","where","output","columns",...(hint?["hint"]:[])]);
  if(hint) label(action.hint);
  label(action.name);
  requireValue(codeId(action.id) && own(sources,action.source) && own(formats,action.output));
  const params=new Set();
  requireValue(Array.isArray(action.params) && action.params.length<=6);
  for(const param of action.params){
    shape(param,["id","name","value"]);
    label(param.name);
    requireValue(codeId(param.id) && !params.has(param.id) && typeof param.value==="string" && param.value.length<=160);
    params.add(param.id);
  }
  let nodes=0;
  function expr(value,depth=0){
    requireValue(++nodes<=96 && depth<=10);
    if(typeof value==="string" && value.length<=256) return ()=>value;
    requireValue(Array.isArray(value));
    const [op,...args]=value;
    if(op==="get" || op==="param"){
      const [key]=args;
      const available=action.source==="file"?["text","number"]:action.source==="videos"?["name","preview","tracks","linked"]:fields;
      requireValue(args.length===1 && (op==="param"?params.has(key):available.includes(key)));
      return (row,input)=>String((op==="param"?input:row)[key]??"");
    }
    const sub=x=>expr(x,depth+1);
    if(op==="part"){
      const [source,separator,n]=args;
      requireValue(args.length===3 && typeof separator==="string" && separator.length && separator.length<=32 &&
        Number.isInteger(n) && n>=0 && n<=64);
      const get=sub(source);
      return (...ctx)=>get(...ctx).split(separator,n+1)[n]??"";
    }
    const parts=args.map(sub);
    const [a,b,c]=parts;
    switch(op){
      case "trim": requireValue(parts.length===1);return (...ctx)=>a(...ctx).trim();
      case "lower": requireValue(parts.length===1);return (...ctx)=>bounded(a(...ctx).toLowerCase());
      case "join": requireValue(parts.length>0);return (...ctx)=>bounded(parts.map(fn=>fn(...ctx)).join(""));
      case "eq": requireValue(parts.length===2);return (...ctx)=>a(...ctx)===b(...ctx)?"1":"";
      case "contains": requireValue(parts.length===2);return (...ctx)=>a(...ctx).includes(b(...ctx))?"1":"";
      case "if": requireValue(parts.length===3);return (...ctx)=>a(...ctx)?b(...ctx):c(...ctx);
      case "after": {
        requireValue(parts.length===2);
        return (...ctx)=>{
          const s=a(...ctx), separator=b(...ctx), start=s.indexOf(separator);
          return separator && start>=0?s.slice(start+separator.length):"";
        };
      }
      case "replace": {
        requireValue(parts.length===3);
        return (...ctx)=>{
          const s=a(...ctx), from=b(...ctx), to=c(...ctx);
          requireValue(from.length>0);
          const slices=s.split(from);
          requireValue((slices.length-1)*to.length<=8192);
          return bounded(slices.join(to));
        };
      }
      default: throw new RangeError(l(saidGermanCopy["game-addons.unknown_operation_"],"Unknown operation."));
    }
  }
  const include=expr(action.where);
  const names=Object.keys(action.columns??{});
  if(action.output==="report") requireValue(names.length && names.length<=10 && names.every(codeId));
  else shape(action.columns,action.output==="outline"?["title","place"]:["id","text"]);
  const columns=Object.entries(action.columns).map(([name,value])=>[name,expr(value)]);
  return {action,run(row,input){
    if(!include(row,input)) return null;
    return Object.fromEntries(columns.map(([key,get])=>[key,get(row,input)]));
  }};
}

function parseAddon(data,meta){
  shape(data,["schema","id","name","target","actions"]);
  requireValue(data.schema===schema && codeId(data.id));
  label(data.name);
  requireValue(data.target && typeof data.target==="object");
  const key=own(data.target,"workspace")?"workspace":own(data.target,"game")?"game":"profile";
  shape(data.target,[key]);
  requireValue(typeof data.target[key]==="string" && data.target[key] && data.target[key]===meta[key],
    l(saidGermanCopy["game-addons.wrong_game_or_no_unique_profile_"],"Wrong game or no unique profile."));
  requireValue(Array.isArray(data.actions) && data.actions.length>0 && data.actions.length<=6);
  const tools=data.actions.map(compile);
  requireValue(data.actions.every(a=>a.source==="file" || (a.source==="lines" && meta.game) ||
    (a.source==="videos" && meta.videos)),l(saidGermanCopy["game-addons.data_source_unavailable_in_this_view_"],"Data source unavailable in this view."));
  requireValue(new Set(tools.map(t=>t.action.id)).size===tools.length);
  return {data,tools};
}

function example({game,workspace,videos}){
  const actions=[
    {id:"chapters",name:l(saidGermanCopy["game-addons.group_scenes_into_chapters"],"Group scenes into chapters"),source:"lines",
      params:[{id:"prefix",name:l(saidGermanCopy["game-addons.chapter_prefix"],"Chapter prefix"),value:l(saidGermanCopy["game-addons.place_"],"Place · ")}],
      where:["get","scene"],output:"outline",columns:{
        title:["join",["param","prefix"],["part",["get","scene"],"_",0]],place:["get","scene"]}},
    {id:"pipe",name:l(saidGermanCopy["game-addons.convert_dialogue_table"],"Convert dialogue table"),source:"file",params:[],
      hint:l(saidGermanCopy["game-addons.format_id_dialogue_text"],"Format · ID|Dialogue text"),
      where:["trim",["get","text"]],output:"dialogue",columns:{
        id:["trim",["part",["get","text"],"|",0]],text:["trim",["after",["get","text"],"|"]]}}
  ];
  if(!game) actions.shift();
  if(videos) actions.unshift({id:"tracks",name:l(saidGermanCopy["game-addons.inspect_videos_by_track_count"],"Inspect videos by track count"),
    source:"videos",params:[{id:"tracks",name:l(saidGermanCopy["game-addons.audio_track_count"],"Audio track count"),value:"2"}],
    where:["eq",["get","tracks"],["param","tracks"]],output:"report",
    columns:{video:["get","name"],preview:["get","preview"],tracks:["get","tracks"]}});
  return {schema,id:"scene-tools",name:l(saidGermanCopy["game-addons.scene_tools"],"Scene tools"),target:game?{game}:{workspace},actions};
}

function aggregate(output){
  const report=[],dialogue=new Map(),chapters=new Map();
  let size=0;
  return {push(row,number){
    size+=JSON.stringify(row).length;
    requireValue(size<=4000000,l(saidGermanCopy["game-addons.output_too_large_narrow_the_filter_"],"Output too large. Narrow the filter."));
    if(output==="report") report.push(row);
    if(output==="dialogue"){
      requireValue(row.id.trim() && row.text.trim() && !dialogue.has(row.id) && row.id.length<=160,
        l(saidGermanCopy["game-addons.empty_field_or_duplicate_id_at_line_"],"Empty field or duplicate ID at line ")+number);
      dialogue.set(row.id,row.text);
    }
    if(output==="outline"){
      const title=row.title.trim(), place=row.place.trim();
      requireValue(title && title.length<=500 && place && place.length<=200,l(saidGermanCopy["game-addons.invalid_chapter_or_place_"],"Invalid chapter or place."));
      if(!chapters.has(title)) chapters.set(title,new Set());
      chapters.get(title).add(place);
      requireValue(chapters.size<=500 && chapters.get(title).size<=200,l(saidGermanCopy["game-addons.too_many_chapters_or_places_"],"Too many chapters or places."));
    }
  },finish(){
    const value=output==="dialogue"?null:output==="report"?report:
      {chapters:Array.from(chapters,([title,places])=>({title,places:[...places]}))};
    const count=report.length+dialogue.size+chapters.size;
    // Object enumeration sorts numeric IDs. Preserve the actual cue order for the project importer.
    const text=output==="dialogue"
      ? "{\n"+[...dialogue].map(([id,line])=>"  "+JSON.stringify(id)+": "+JSON.stringify(line)).join(",\n")+"\n}"
      : JSON.stringify(value,null,2);
    const limit=output==="dialogue"?120*1024:output==="outline"?128*1024:4*1024*1024;
    requireValue(new Blob([text]).size<=limit,l(saidGermanCopy["game-addons.output_too_large_narrow_the_filter__2"],"Output too large. Narrow the filter."));
    return {text,count,examples:output==="outline"?value.chapters.slice(0,6).map(c=>[c.title,c.places.join(", ")]):
      output==="report"?report.slice(0,6).map(r=>Object.entries(r).map(([k,v])=>k+" · "+v)):
      [...dialogue].slice(0,6)};
  }};
}

const byGame=new Map();
let activeSession;
export function gameAddons({session,id,request,alive,plan,canEdit,workspace,showVideo}){
  if(activeSession!==session.token){activeSession=session.token;byGame.clear();}
  const context=workspace?JSON.stringify([id,workspace.start??workspace.label]):id;
  if(!byGame.has(context)) byGame.set(context,new Map());
  const loaded=byGame.get(context);
  const title=workspace?.label??session.games.find(row=>row.id===id).name;
  const endpoint="/api/games/"+id+"/addon-source";
  const list=el("div",{className:"stack"});
  const notice=el("small",{role:"status"});
  const count=el("small",{});
  const scope=el("code",{},id);
  const stale=l(saidGermanCopy["game-addons.game_session_or_scan_changed_reopen_this_view_"],"Game, session or scan changed. Reopen this view.");
  const fail=(node,error)=>{node.textContent=error instanceof RangeError?error.message:stale;};
  let pending;
  async function snapshot(){
    const current=await request("/api/session");
    if(workspace){
      const ws=current.workspaces.find(w=>w.id===id);
      requireValue(ws && alive() && JSON.stringify([ws.id,ws.start??ws.label])===context,stale);
      return {workspace:id,videos:ws.sandbox?.index?.video||0};
    }
    const result=await request(endpoint);
    requireValue(alive() && result.game===id,stale);
    scope.textContent=[id,result.profile].filter(Boolean).join(" · ");
    return result;
  }
  async function verify(meta){
    const fresh=await snapshot();
    requireValue(meta.scan===fresh.scan && meta.profile===fresh.profile && meta.videos===fresh.videos,stale);
  }
  const install=button(l(saidGermanCopy["game-addons.load_for_this_game"],"Load for this game"),async()=>{
    const chosen=pending;
    if(!chosen) return;
    install.disabled=true;
    try{
      await verify(chosen.meta);
      if(chosen!==pending) return;
      requireValue(!loaded.has(chosen.data.id) && loaded.size<8,l(saidGermanCopy["game-addons.id_already_loaded_or_eight_add_ons_active_"],"ID already loaded or eight add-ons active."));
      chosen.settings=new Map();
      loaded.set(chosen.data.id,chosen);
      cancel();
      show(chosen);
      notice.textContent=chosen.data.name+" · "+l(saidGermanCopy["game-addons.loaded"],"Loaded");
    }catch(error){fail(notice,error);}
    finally{install.disabled=false;}
  },{className:"primary"});
  const preview=el("div",{className:"stack addon-description",hidden:true});
  let serial=0;
  function cancel(){
    serial++;
    pending=null;
    preview.hidden=true;
    preview.replaceChildren();
    notice.textContent="";
  }
  async function inspect(file){
    cancel();
    const current=serial;
    try{
      requireValue(!file || file.size<=32768,l(saidGermanCopy["game-addons.maximum_32_kib_"],"Maximum 32 KiB."));
      const meta=await snapshot();
      let data=example(meta);
      if(file){
        try{data=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer()));}
        catch{throw new RangeError(l(saidGermanCopy["game-addons.invalid_utf_8_json_file_"],"Invalid UTF-8 JSON file."));}
      }
      if(serial!==current || !alive()) return;
      pending={...parseAddon(data,meta),meta};
      preview.replaceChildren(el("strong",{},data.name+" · "+data.id),el("small",{},title+" · "+Object.values(data.target)[0]),
        ...data.actions.map(a=>el("div",{},a.name+" · "+l(...sources[a.source])+" → "+l(...formats[a.output]))),
        el("details",{},el("summary",{},l(saidGermanCopy["game-addons.view_rules"],"View rules")),el("pre",{},JSON.stringify(data,null,2))),
        el("div",{className:"row"},install,button(l(saidGermanCopy["game-addons.cancel"],"Cancel"),cancel),
          !file && button(l(saidGermanCopy["game-addons.save_template"],"Save template"),()=>downloadJSON("said-tools.json",JSON.stringify(data,null,2)))));
      preview.hidden=false;
      install.focus();
    }catch(error){if(serial===current) fail(notice,error);}
  }
  const open=button([icon("projects"),l(saidGermanCopy["game-addons.open_add_on"],"Open add-on")],()=>{
    const picker=el("input",{type:"file",accept:".json",onchange:()=>picker.files[0] && inspect(picker.files[0])});
    picker.click();
  });
  const panel=el("details",{className:"game-addons"},
    el("summary",{},icon("layers"),l(saidGermanCopy["game-addons.game_tools"],"Game tools"),count),
    el("div",{className:"stack"},el("strong",{},title),scope,
      el("small",{},l(saidGermanCopy["game-addons.this_tab_only_previews_stay_local_game_files_stay_un"],
        "This tab only. Previews stay local. Game files stay untouched.")),
      el("div",{className:"row"},open,button(l(saidGermanCopy["game-addons.try_example"],"Try example"),()=>inspect())),
      notice,preview,list));
  function refresh(){
    count.textContent=" · "+loaded.size;
    [...list.querySelectorAll(".tool-key")].forEach((key,i)=>{
      key.hidden=i>=9 || !document.getElementById("shortcut-toggle")?.checked;
      key.textContent=String(i+1);
    });
  }
  panel.ontoggle=refresh;
  panel.onkeydown=event=>{
    if(!panel.open || event.repeat || event.isComposing || event.altKey || event.ctrlKey || event.metaKey ||
        event.shiftKey || !/^[1-9]$/.test(event.key) || !event.target.matches("button,summary") ||
        !document.getElementById("shortcut-toggle")?.checked) return;
    const target=list.querySelectorAll(".addon-block>details")[Number(event.key)-1];
    if(!target) return;
    event.preventDefault();
    target.open=true;
    target.querySelector("input:not([type=checkbox]),button").focus();
  };
  function show(entry){
    const {data,tools}=entry;
    const block=el("section",{className:"stack addon-block"});
    const unload=button(l(saidGermanCopy["game-addons.unload"],"Unload"),()=>{
      loaded.delete(data.id);block.remove();refresh();open.focus();
      notice.textContent=data.name+" · "+l(saidGermanCopy["game-addons.unload"],"Unloaded");
    });
    block.append(el("div",{className:"section-head"},el("strong",{},data.name),unload));
    list.append(block);
    for(const tool of tools) block.append(actionView(tool,entry));
    refresh();
  }
  function actionView(tool,entry){
    const {action:a}=tool;
    const file=a.source==="file"?el("input",{type:"file",accept:".txt,.tsv,.csv,text/plain"}):null;
    const settings=entry.settings.get(a.id)??{values:a.params.map(p=>p.value),auto:false};
    entry.settings.set(a.id,settings);
    const controls=a.params.map((p,i)=>el("input",{type:"text",value:settings.values[i],maxLength:160}));
    const auto=el("input",{type:"checkbox",checked:settings.auto,onchange:()=>{
      settings.auto=auto.checked;
      if(settings.auto){
        for(const other of list.querySelectorAll(".tool-auto input")) if(other!==auto && other.checked){
          other.checked=false;
          other.dispatchEvent(new Event("change"));
        }
      }
    }});
    const form=el("div",{className:"stack"},file && field(l(saidGermanCopy["game-addons.utf_8_one_entry_per_line"],"UTF-8 · one entry per line"),file),
      a.hint && el("small",{},a.hint),
      controls.map((input,i)=>field(a.params[i].name,input)));
    const state=el("small",{role:"status"});
    const result=el("div",{className:"stack"});
    let ticket=0;
    function reset(){
      ticket++;
      result.replaceChildren();
      state.textContent="";
      run.disabled=false;
      stop.hidden=true;
    }
    form.oninput=()=>{
      reset();
      settings.values=controls.map(c=>c.value);
    };
    if(file) file.onchange=reset;
    const stop=button(l(saidGermanCopy["game-addons.stop"],"Stop"),reset,{hidden:true});
    const run=button([icon("play"),l(saidGermanCopy["game-addons.preview"],"Preview")],async()=>{
      reset();
      const seq=ticket;
      const valid=()=>alive() && seq===ticket && form.isConnected;
      run.disabled=true;
      stop.hidden=false;
      try{
        const chosen=file?.files[0];
        requireValue(!file || (chosen && chosen.size<=1024*1024),l(saidGermanCopy["game-addons.choose_a_text_file_up_to_1_mib_"],"Choose a text file up to 1 MiB."));
        const input=Object.fromEntries(a.params.map((p,i)=>[p.id,controls[i].value]));
        const meta=await snapshot();
        parseAddon(entry.data,meta);
        const sink=aggregate(a.output), matches=[];
        let source;
        if(file){
          try{source=new TextDecoder("utf-8",{fatal:true}).decode(await chosen.arrayBuffer()).split(/\r\n?|\n/);}
          catch{throw new RangeError(l(saidGermanCopy["game-addons.file_is_not_valid_utf_8_"],"File is not valid UTF-8."));}
        }
        const videos=a.source==="videos"?await request("/api/workspaces/"+id+"/sandbox-names/video"):null;
        if(videos) requireValue(videos.length===meta.videos,stale);
        const total=file?source.length:videos?meta.videos:meta.total;
        requireValue(total<=250000,l(saidGermanCopy["game-addons.maximum_250_000_rows_"],"Maximum 250,000 rows."));
        const meter=el("progress",{max:Math.max(total,1),value:0,"aria-label":a.name});
        if(!valid()) return;
        result.append(meter);
        let offset=0;
        while(offset<total){
          if(!valid()) return;
          const page=file||videos?null:await request(endpoint+"?offset="+offset);
          if(!valid()) return;
          if(page) requireValue(page.game===id && page.scan===meta.scan && page.profile===meta.profile && page.rows.length>0,stale);
          const rows=file?source.slice(offset,offset+512).map((text,i)=>({text,number:offset+i+1})):
            videos?videos.slice(offset,offset+512).map(([name,preview,tracks,link])=>({name,preview,tracks,linked:!!link})):page.rows;
          let checkpoint=performance.now();
          for(const row of rows){
            if(performance.now()-checkpoint>15){
              await new Promise(resolve=>setTimeout(resolve,0));
              if(!valid()) return;
              checkpoint=performance.now();
            }
            offset++;
            const transformed=tool.run(row,input);
            if(transformed){
              if(videos && matches.length<6) matches.push(row.name);
              sink.push(transformed,offset);
            }
          }
          meter.value=offset;
          state.textContent=offset+" / "+total;
          await new Promise(resolve=>setTimeout(resolve,0));
        }
        await verify(meta);
        if(!valid()) return;
        const {text,count,examples}=sink.finish();
        result.replaceChildren();
        state.textContent=l(saidGermanCopy["game-addons.rows_checked_"],"Rows checked · ")+total+l(saidGermanCopy["game-addons._results_"]," · Results · ")+count;
        if(!count) return;
        const use=fn=>async()=>{
          try{await verify(meta);if(valid()) fn();}
          catch(error){if(valid()){reset();fail(state,error);}}
        };
        const save=button(l(saidGermanCopy["game-addons.save_json"],"Save JSON"),use(()=>downloadJSON("said-"+entry.data.id+"-"+a.id+".json",text)));
        const transfer=a.output==="outline" && canEdit && button(l(saidGermanCopy["game-addons.copy_to_outline_draft"],"Copy to outline draft"),use(()=>{
          const outline=plan.querySelector(".games-outline"),box=outline.querySelector("textarea");
          requireValue(!box.value && !box.disabled,l(saidGermanCopy["game-addons.draft_occupied_save_and_clear_your_input_first_"],"Draft occupied. Save and clear your input first."));
          plan.open=outline.open=true;
          box.value=text;
          box.dispatchEvent(new Event("input",{bubbles:true}));
          box.focus();
          box.scrollIntoView({block:"center"});
        }));
        const display=el("div",{className:"tool-samples"},examples.map((row,n)=>
          el("div",{},row.map((cell,i)=>el(i?"small":"strong",{},cell.slice(0,180)+(cell.length>180?"…":""))),
            matches[n] && a.output==="report" && button([icon("search"),l(saidGermanCopy["game-addons.show_in_index"],"Show in index")],
              use(()=>showVideo(matches[n])),{title:matches[n]}))));
        if(count>examples.length) state.textContent+=l(saidGermanCopy["game-addons._showing_first_six"]," · Showing first six");
        result.replaceChildren(el("div",{className:"stack"},display,
          el("details",{},el("summary",{},l(saidGermanCopy["game-addons.show_complete_json"],"Show complete JSON")),
            el("textarea",{readOnly:true,rows:6,value:text,"aria-label":a.name})),
          el("div",{className:"row"},save,transfer),
          a.output==="dialogue" && el("small",{},l(saidGermanCopy["game-addons.choose_this_json_during_project_setup_"],"Choose this JSON during project setup."))));
      }catch(error){
        if(valid()){result.replaceChildren();fail(state,error);}
      }finally{if(valid()){run.disabled=false;stop.hidden=true;}}
    });
    if(!file && settings.auto){
      panel.open=true;
      setTimeout(()=>{if(alive() && form.isConnected && settings.auto) run.click();},0);
    }
    return el("details",{open:settings.auto},el("summary",{},el("kbd",{className:"tool-key","aria-hidden":"true"}),el("span",{},a.name)),el("div",{className:"stack"},
      el("small",{},l(...sources[a.source])+" → "+l(...formats[a.output])),form,
      !file && el("label",{className:"inline tool-auto"},auto,
        l(saidGermanCopy["game-addons.preview_on_game_open_one_tool_"],"Preview on game open (one tool)")),
      el("div",{className:"row"},run,stop),state,result));
  }
  for(const entry of loaded.values()) show(entry);
  refresh();
  return panel;
}

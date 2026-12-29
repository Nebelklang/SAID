import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
const translations = new WeakMap();

// Only a session-scoped busy signal crosses tabs. Draft contents stay in the editor.
const pendingEditors=new Set();
let draftLockName, releaseDraftLock;
export function bindDraftSession(scope){
  draftLockName=scope?"said-drafts-"+scope:null;
}
export function flagDraft(editor,pending){
  if(pending)pendingEditors.add(editor);else pendingEditors.delete(editor);
  if(!pendingEditors.size){
    releaseDraftLock?.();
    releaseDraftLock=null;
  }else if(!releaseDraftLock&&draftLockName&&navigator.locks){
    const held=new Promise(resolve=>{releaseDraftLock=resolve;});
    navigator.locks.request(draftLockName,{mode:"shared"},()=>held).catch(()=>{releaseDraftLock=null;});
  }
}
export async function draftsPending(){
  if(pendingEditors.size)return true;
  if(!draftLockName||!navigator.locks)return false;
  return navigator.locks.request(draftLockName,{ifAvailable:true},lock=>!lock||pendingEditors.size>0);
}

// Only preferences live here. Never persist audio, names or project paths.
const voicePrefs=new Map();
export function voicePreference(key="auto"){
  const id="said.voice."+key;
  try{return (localStorage.getItem(id)??(key==="auto"?"1":"0"))==="1";}
  catch{return voicePrefs.get(id)??(key==="auto");}
}

export function voiceToggle(key,title){
  const check=el("input",{type:"checkbox",name:"voice-"+key.split(".")[0],checked:voicePreference(key)});
  check.onchange=()=>{
    const id="said.voice."+key;
    voicePrefs.set(id,check.checked);
    try{localStorage.setItem(id,check.checked?"1":"0");}
    catch{check.dataset.temporary="true";}
  };
  return el("label",{className:"inline"},check,title);
}

export function bindTranslation(node, render, write) {
  const update = () => write(render());
  let updates = translations.get(node);
  if (!updates) translations.set(node, updates = []);
  updates.push(update);
  update();
}

export const copyFor = t => key => () => t(key);

export function formatBytes(bytes){
  const units=["B","KiB","MiB","GiB","TiB"];
  let i=0;
  while(bytes>=1024 && i<units.length-1){bytes/=1024;i++;}
  return bytes.toLocaleString(document.documentElement.lang || "en",{maximumFractionDigits:2})+" "+units[i];
}

export function downloadJSON(name,text) {
  downloadBlob(name,new Blob([text],{type:"application/json"}));
}

export function downloadBlob(name,blob){
  const url=URL.createObjectURL(blob);
  el("a",{href:url,download:name}).click();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}

export function languageName(code) {
  try { return new Intl.DisplayNames([document.documentElement.lang || "en"], {type: "language"}).of(code); }
  catch { return code; }
}

export function localize(root) {
  const nodes = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  for (let node = root; node; node = nodes.nextNode()) {
    translations.get(node)?.forEach(update => update());
  }
}

export function el(tag, props = {}, ...items) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else {
      const assign = key.startsWith("aria-") ? label => node.setAttribute(key, label) : next => { node[key] = next; };
      if (typeof value === "function") bindTranslation(node, value, assign);
      else assign(value);
    }
  }
  for (const item of items.flat(Infinity)) {
    if (typeof item === "function") {
      const text = document.createTextNode("");
      bindTranslation(text, item, value => { if (text.data !== value) text.data = value; });
      node.append(text);
    } else if (item !== null && item !== undefined && typeof item !== "boolean") node.append(item);
  }
  return node;
}

export function speechDevice(l,id){
  return el("select",{id,"aria-label":l("Gerät","Device")},
    el("option",{value:"cpu"},"CPU"),el("option",{value:"vulkan"},"GPU · Vulkan"));
}
export const button = (text, click, props) => el("button", {type: "button", ...props, onclick: click}, text);
export const field = (text, input) => el("label", {className: "field"}, el("small", {}, text), input);
export const section = (name, ...items) => el("section", {className: "stack"}, el("h3", {}, name), ...items);

// Reuse the primary controls so cursor and offset paging stay in their respective owners.
export function pageTail(header,previous,next){
  const de=document.documentElement.lang==="de";
  const up=de?saidGermanCopy["dom.back_to_page_start"]:"Back to page start";
  header.tabIndex=-1;
  header.classList.add("page-head");
  function go(control){
    control?.click();
    header.focus({preventScroll:true});
    header.scrollIntoView({block:"start"});
  }
  const back=button(icon("arrow"),()=>go(previous),{"aria-label":de?saidGermanCopy["dom.previous_results"]:"Previous results"});
  const label=el("span");
  const top=button([icon("arrow"),label],()=>go(),{title:up,"aria-label":up});
  const more=button(icon("arrow"),()=>go(next),{"aria-label":de?saidGermanCopy["dom.next_results"]:"Next results"});
  const footer=el("div",{className:"page-tail",hidden:true,role:"group","aria-label":de?saidGermanCopy["dom.pagination"]:"Pagination"},
    back,top,more);
  footer.update=(page,total)=>{
    footer.hidden=header.hidden || (previous.disabled && next.disabled);
    back.disabled=previous.disabled;
    more.disabled=next.disabled;
    const value=(de?saidGermanCopy["dom.page_"]:"Page ")+page+(total?" / "+total:"");
    if(label.textContent!==value) label.textContent=value;
  };
  return footer;
}

// Span the expanded second row across all columns without moving the selected card.
export function spanRow(active) {
    if(!active?.isConnected) return;
    const rect=active.getBoundingClientRect(),rail=active.parentNode.getBoundingClientRect();
    active.style.setProperty("--inset-left",rect.left-rail.left+"px");
    active.style.setProperty("--inset-right",rail.right-rect.right+"px");
}

const glyphs = {
  undo:"M9 5 3 11l6 6M3 11h11a6 6 0 0 1 6 6v2",
  tiles:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  lines:"M3 5h18 M3 12h18 M3 19h18",
  reviewed: "M3 12l6 6L21 5",
  arrow: "M4 12h16m-7-7 7 7-7 7",
  people: "M5 8a4 4 0 1 1 8 0 4 4 0 0 1-8 0 M2 21v-2a7 5 0 0 1 14 0v2m1-17q6 4 0 8m1 3q4 1 4 6",
  text: "M4 7V4h16v3M12 4v16m-4 0h8",
  texture: "M3 4h18v16H3z M3 17l6-6 4 4 3-3 5 5 M16 8a1 1 0 1 0 2 0 1 1 0 1 0-2 0",
  radio: "M5 5q-7 7 0 14M19 5q7 7 0 14M8 8q-4 4 0 8m8-8q4 4 0 8M12 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2",
  rerender: "M20 6v6h-6m6 0a8 8 0 1 0-2 6",
  depunch: "M2 12h4l2-8 4 16 3-10 2 2h5",
  dewhistle: "M2 12q3-14 6 0t6 0l2-3 3 6 3-3",
  derobot: "M4 7h16v13H4z M12 7V3M8 12v1m8-1v1m-7 4h6",
  despur: "M3 16h5l4-11 4 11h5M4 4l16 16",
  levelmatch: "M4 6h16M4 18h16M6 3v6m12 6v6M4 12h16m-8-3v6",
  truepeak: "M2 5h20M3 19l5-9 4 6 4-6 5 9",
  voice_repair: "M8 4a4 4 0 0 1 8 0v7a4 4 0 0 1-8 0z M5 10v1a7 7 0 0 0 14 0v-1m-7 8v4m-4 0h8",
  volume: "M3 9h4l5-4v14l-5-4H3z M16 9q3 3 0 6 M19 5q6 7 0 14",
  mute: "M3 9h4l5-4v14l-5-4H3z M16 10l5 5m0-5-5 5",
  chevron: "M6 9l6 6 6-6",
  inventory: "M3 5h18v14H3z M6 12h3l2-4 3 8 2-4h2",
  assistant: "M4 3h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-9l-6 4v-4H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z M7 10h.2m4.7 0h.2m4.7 0h.2",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6",
  swap: "M3 7h17l-4-4M21 17H4l4 4",
  brand: "M2 10v4m4-8v12m4-15v18m4-14v10m4-12v14m4-9v4",
  progress: "M3 13h4l3-9 4 16 3-10 2 3h3",
  inbox: "M3 14l3-9h12l3 9v5H3z M3 14h5l2 3h4l2-3h5",
  bible: "M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14",
  projects: "M3 5h7l2 3h9v12H3z M3 10h18",
  models: "M5 5h14v14H5z M9 9h6v6H9z M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
  games: "M8 6h8q4 0 5 6l1 5q0 4-4 1l-3-3H9l-3 3q-4 3-4-1l1-5q1-6 5-6 M6 11h4m-2-2v4m8-1h.1m2-2h.1",
  queue: "M3 6h2m4 0h12M3 12h2m4 0h12M3 18h2m4 0h8",
  chapters: "M3 10h18v10H3z M3 10l-1-4 18-4 1 4z M7 5l3 3m4-5 3 3",
  takes: "M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0z M5 10v2a7 7 0 0 0 14 0v-2m-7 9v3m-4 0h8",
  play: "M6 4l13 8-13 8z", stop: "M5 5h14v14H5z", done: "M4 13l5 5L20 6",
  lock: "M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3m-4 5v2",
  warning: "M12 3L2 20h20z M12 9v4m0 3v.2",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l3 2",
  empty: "M3 6h18v13H3z M8 12h8",
  library: "M3 4v16M7 4v16M11 4v16M15 5l5 14 2-1-5-14z",
  layers: "M2 7l10-5 10 5-10 5z M2 12l10 5 10-5M2 17l10 5 10-5"
};

function svgNode(tag, attrs) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

export function icon(name) {
  const svg = svgNode("svg", {class: "glyph", "aria-hidden": true, viewBox: "0 0 24 24", fill: "none",
    stroke: "currentColor", "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round"});
  svg.append(svgNode("path", {d: Object.hasOwn(glyphs, name) ? glyphs[name] : glyphs.layers}));
  return svg;
}

// Decorative linework, independent of user audio and playback.
export function soundRibbon() {
  const svg = svgNode("svg", {class: "sound-ribbon", "aria-hidden": true,
    viewBox: "0 0 640 160", preserveAspectRatio: "none", fill: "none"});
  for (let i = 0; i < 32; i++) {
    svg.append(svgNode("path", {d: "M0 85 C110 85 120 " + (18 + i * 4) + " 230 86 S365 " +
      (195 - i * 7) + " 440 78 S530 " + (-65 + i * 9) + " 660 90",
      stroke: i < 16 ? "#50e4cd" : "#7f9bff", opacity: 0.62 - i * 0.012}));
  }
  return svg;
}

import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {translationSetup,translationRepair} from "./texture-models.js";
import {outline, adjustRegion, colorDialog, lineDialog} from "./print-region.js";
import {flagDraft, el, button, downloadBlob, downloadJSON, bindTranslation} from "./dom.js";

// Bind UI copy only. Document text, file names and metadata always stay literal.
const tr=(de,en)=>document.documentElement.lang==="de"?de:en;
const copy=(de,en)=>()=>tr(de,en);
const read=value=>typeof value==="function"?value():value;
function showError(node,error){
  message(node,()=>tr(error.message,error.body?.error_en||error.message));
}
function message(node,render){
  const text=document.createTextNode("");
  bindTranslation(text,render,value=>{text.data=value;});
  node.replaceChildren(text);
}

const option=(value,label)=>el("option",{value},label);
const translationLanguages=()=>el("select",{},
  option("en",copy(saidGermanCopy["print-studio.english"],"English")),option("ja",copy(saidGermanCopy["print-studio.japanese"],"Japanese")),
  option("fr",copy(saidGermanCopy["print-studio.french"],"French")),option("ko",copy(saidGermanCopy["print-studio.korean"],"Korean")),
  option("zh-Hans",copy(saidGermanCopy["print-studio.chinese_simplified"],"Chinese · Simplified")),
  option("zh-Hant",copy(saidGermanCopy["print-studio.chinese_traditional"],"Chinese · Traditional")));
const field=(label,node)=>{
  if(node.tagName==="SELECT"&&!node.hasAttribute("aria-label"))bindTranslation(node,()=>read(label),value=>node.setAttribute("aria-label",value));
  return el("label",{},label,node);
};
const flows=()=>el("select",{},option("ltr",copy(saidGermanCopy["print-studio.left_to_right"],"Left to right")),option("rtl",copy(saidGermanCopy["print-studio.right_to_left"],"Right to left")),
  option("vertical",copy(saidGermanCopy["print-studio.vertical_rightmost_column_first"],"Vertical · rightmost column first")));
const bar=(...items)=>el("div",{className:"print-bar"},items);
function resetLetters(row){
  delete row.trace;
  delete row.turns;
  delete row.tracking;
}
function letteringChange(row,target){
  const letters=[...target.normalize("NFC")];
  const word=row.flow==="ltr" && letters.length>=2 && letters.length<=16 &&
    /^[\p{Script=Latin}0-9!?.,…–'’-]+$/u.test(letters.join(""));
  const drop=[];
  if(row.turns && (!word || row.turns.length!==letters.length))drop.push("turns");
  if(row.tracking && !word)drop.push("tracking");
  return drop;
}
const drafts=new Map();
const timers=new WeakMap();
const trials=new Set();
addEventListener("beforeunload",event=>{
  if(!trials.size&&!drafts.size)return;
  event.preventDefault();
  event.returnValue="";
});
let printQueue=Promise.resolve();

async function encodeFile(file){
      if(!file || file.size>12582912) throw Error(tr(saidGermanCopy["print-studio.choose_a_background_image_up_to_12_mib_"],"Choose a background image up to 12 MiB."));
      const bytes=new Uint8Array(await file.arrayBuffer());
      let raw="";
      for(let i=0;i<bytes.length;i+=32768) raw+=String.fromCharCode(...bytes.subarray(i,i+32768));
      return btoa(raw);
}

export function printRequest(request,data,medium,locationId){
  const snapshot=data.action==="save"?structuredClone(data):data;
  const task=printQueue.then(()=>request("/api/print",snapshot,medium,locationId));
  printQueue=task.then(()=>{},()=>{});
  return task;
}

export function printStudio(session,request,initial,kind,types) {
  function dispatch(data){
    return printRequest(request,data,data instanceof File?kind:null);
  }
  const api=(action,data={})=>dispatch({action,...data});
  const status=el("p",{role:"status",className:"print-status"}), editor=el("section"), library=el("select",{"aria-label":copy(saidGermanCopy["print-studio.draft"],"Draft")});
  const picker=el("input",{type:"file",accept:types?.[kind]?.[2]||".cbz,.png,.jpg,.jpeg,.txt,.epub,.saidbook,.saidcomic,.saidprint"});
  const root=el("section",{className:"print-studio"},
    el("a",{href:"#/library"},copy(saidGermanCopy["print-studio.back_to_library"],"Back to library")),
    el("h1",{},kind?copy(types[kind][0],types[kind][1]):copy(saidGermanCopy["print-studio.comics_and_books"],"Comics and books")),
    kind==="manga"&&el("p",{},copy(saidGermanCopy["print-studio.new_image_pages_start_right_to_left_epub_reading_dir"],"New image pages start right to left. EPUB reading direction is preserved.")),
    el("p",{},copy(saidGermanCopy["print-studio.open_a_said_book_comic_or_page_project_png_jpeg_cbz_"],"Open a SAID book, comic or page project, PNG, JPEG, CBZ or UTF-8 text up to 32 MiB. Export DRM-free EPUB books as EPUB or TXT.")),
    bar(field(copy(saidGermanCopy["print-studio.local_file"],"Local file"),picker),button(copy(saidGermanCopy["print-studio.import"],"Import"),()=>run(async()=>{
      const file=picker.files[0];
      if(!file||!file.size||file.size>33554432) throw Error(tr(saidGermanCopy["print-studio.choose_a_file_up_to_32_mib_"],"Choose a file up to 32 MiB."));
      await save();
      const next=await dispatch(file);
      // The write succeeded. Preserve the returned document even if the
      // optional library refresh fails, without replaying the import.
      let refreshed=true,publish;
      try{publish=await prepareList(next.id);}
      catch(error){
        if(error.status===403)throw error;
        refreshed=false;
        versions.set(next.id,next.version);
        publish=()=>{
          library.add(option(next.id,next.name+" · "+next.id.slice(0,6)));
          library.value=next.id;
        };
      }
      // A selected draft must not announce an export while its page is
      // decoding. Keep the saved entry selectable even on a failed decode.
      try{await open(next);}finally{publish();}
      if(!refreshed){
        status.classList.add("warning");
        message(status,copy(saidGermanCopy["print-studio.file_imported_draft_list_incomplete_reopen_the_print"],
          "File imported. Draft list incomplete. Reopen the print studio to refresh it."));
      }
    }))),
    bar(library,button(copy(saidGermanCopy["print-studio.open"],"Open"),()=>run(async()=>{
      const id=library.value;
      if(!id) throw Error(tr(saidGermanCopy["print-studio.import_a_file_first_"],"Import a file first."));
      if(doc?.id!==id) await save();
      else if(dirty && !confirm(tr(saidGermanCopy["print-studio.replace_unsaved_changes_with_the_saved_version_"],"Replace unsaved changes with the saved version?"))) return;
      const next=await api("open",{id});
      if(doc?.id===id){
        clearTimeout(timers.get(doc));
        drafts.delete(id);
        flagDraft(drafts,drafts.size>0);
      }
      await open(drafts.get(id)||next);
    }))),status,el("div",{className:"pending-trials",hidden:true}),editor);
  let currentHash=location.hash;
  let doc,dirty=false,busy=false,selected=0,image,canvas,controls,proof,refs;
  const pending=root.querySelector(".pending-trials");
  let jumpTrial;
  const trialKey=r=>JSON.stringify([r.source,r.target,r.x,r.y,r.w,r.h]);
  function trialIndex(entry){
    const list=doc.edits[entry.page]||[];
    const index=list.indexOf(entry.row);
    if(index>=0){
      entry.list=list;
      entry.index=index;
      entry.key=trialKey(entry.row);
      return index;
    }
    // A deleted region may have a visually identical neighbour. Never
    // transfer its trial to the neighbour occupying the vacated index.
    if(entry.list===list){entry.detached=true;entry.list=entry.row=null;}
    if(entry.detached)return -1;
    const candidate=list[entry.index];
    if(!candidate||trialKey(candidate)!==entry.key||list.filter(r=>trialKey(r)===entry.key).length!==1){
      entry.detached=true;
      entry.list=entry.row=null;
      return -1;
    }
    entry.list=list;
    entry.row=candidate;
    return entry.index;
  }
  function locateTrial(entry){
    const first=trialIndex(entry);
    if(entry.partner && trialIndex(entry.partner)<0)return -1;
    return first;
  }
  const trialStore=(id=doc.id)=>session.draft_scope && "said-print-trials-v1:"+JSON.stringify([session.draft_scope,id]);
  function readTrials(cached){
    const fail=()=>{throw Error(tr("Ungültige Probensicherung. Die bisherigen Texte bleiben erhalten.",
      "Invalid trial backup. Your existing text is unchanged."));};
    const valid=r=>r && Number.isInteger(r.page) && r.page>=0 && r.page<doc.pages.length &&
      Number.isInteger(r.index) && r.index>=0 && typeof r.key==="string" && r.key.length<=8192 &&
      (r.detached===undefined || typeof r.detached==="boolean");
    if(!Array.isArray(cached?.entries) || !Number.isSafeInteger(cached.version))fail();
    const seen=new Set();
    return cached.entries.map(saved=>{
      if(!valid(saved) || typeof saved.text!=="string" || saved.text.length>256 ||
          [saved.custom,saved.title,saved.cover,saved.full,saved.touched].some(v=>v!==undefined && typeof v!=="boolean") ||
          [saved.tail,saved.protectedWord].some(v=>v!==undefined && (typeof v!=="string" || v.length>256)) ||
          saved.title && saved.custom || saved.partner && (!saved.custom || !valid(saved.partner) ||
          saved.partner.page!==saved.page || saved.partner.index===saved.index || typeof saved.tail!=="string"))fail();
      const {page,index,key,text,partner,tail,custom,cover,full,touched,title,protectedWord}=saved;
      const identity=JSON.stringify([page,index,!!custom,!!title,partner?.index,key]);
      const detached=!!saved.detached || cached.version!==doc.version || seen.has(identity);
      seen.add(identity);
      return {id:doc.id,page,index,key,text,tail,custom,cover,full,touched,title,protectedWord,detached,stale:saved.stale===true,
        partner:partner?{page:partner.page,index:partner.index,key:partner.key,detached:detached||partner.detached}:null};
    });
  }
  const unreadableTrials=new Set();
  function restoreTrials(){
    if(!trialStore() || [...trials].some(t=>t.id===doc.id))return;
    try{
      const cached=JSON.parse(sessionStorage.getItem(trialStore()));
      if(cached){
        const stale=cached.checked && sessionStorage.getItem(trialStore()+":ready")!=="1";
        for(const entry of readTrials(cached)){
          if(stale)entry.stale=entry.detached=true;
          trials.add(entry);
        }
      }
    }catch{unreadableTrials.add(doc.id);}
  }
  function trialData(entries){
      const ref=({page,index,key,detached,stale})=>({page,index,key,detached,stale});
      const data=entries.map(t=>({...ref(t),text:t.text,title:t.title,protectedWord:t.protectedWord,
        custom:t.custom,tail:t.tail,partner:t.partner?ref(t.partner):null,cover:t.cover,full:t.full,touched:t.touched}));
      return {version:doc.version,entries:data};
  }
  const trialFile=el("input",{type:"file",accept:".json",hidden:true});
  const restoreButton=button(copy("Proben laden","Load trials"),()=>trialFile.click());
  pending.before(trialFile,restoreButton);
  restoreButton.hidden=true;
  const trialFormat="said.print-trials.v1";
  const maxBackup=8*1024*1024;
  const trialList=()=>[...trials].filter(t=>t.id===doc.id);
  trialFile.onchange=()=>{
    const file=trialFile.files[0],owner=doc;
    trialFile.value="";
    if(!file)return;
    run(async()=>{
      if(file.size>maxBackup)throw Error(tr("Probensicherung zu groß (maximal 8 MiB).","Trial backup exceeds 8 MiB."));
      let data;
      try{data=JSON.parse(await file.text());}catch{throw Error(tr("Ungültige JSON-Datei.","Invalid JSON file."));}
      if(doc!==owner || !root.isConnected)return;
      if(data?.schema!==trialFormat || data.id!==doc.id || data.sha256!==doc.sha256)
        throw Error(tr("Bitte die Probensicherung dieses Projekts wählen.","Choose a trial backup from this project."));
      const entries=readTrials(data);
      if(trialList().length)throw Error(tr("Erst die offenen Proben übernehmen oder verwerfen.","Apply or discard the pending trials first."));
      for(const entry of entries)trials.add(entry);
      fields();
      message(status,()=>tr("Proben geladen. Vor der Übernahme prüfen.","Trials loaded. Review before applying."));
    });
  };
  function cacheTrials(entries){
    if(!trialStore())return;
    if(unreadableTrials.has(doc.id)){
      pending.hidden=false;
      pending.append(el("strong",{role:"alert"},tr("Die Sicherung im Tab ist nicht lesbar. Neue Proben vor dem Neuladen als Datei sichern.",
        "The tab backup is unreadable. Save new trials to a file before reloading.")));
      return;
    }
    try{
      const key=trialStore();
      // Removing the marker still works at quota. A failed write must never
      // make the previous text look like the last edit after a reload.
      sessionStorage.removeItem(key+":ready");
      if(!entries.length){sessionStorage.removeItem(key);return;}
      sessionStorage.setItem(key,JSON.stringify({...trialData(entries),checked:true}));
      sessionStorage.setItem(key+":ready","1");
    }catch{
      pending.prepend(el("strong",{role:"alert"},tr("Tab-Speicherung fehlgeschlagen. Vor dem Neuladen „Proben sichern“ wählen.",
        "Tab storage failed. Choose Save trials before reloading.")));
    }
  }
  function showTrials(){
    flagDraft(trials,trials.size>0);
    restoreButton.hidden=!doc.pages.length;
    const entries=trialList();
    pending.hidden=!entries.length;
    pending.replaceChildren(...entries.map(entry=>{
      const index=locateTrial(entry);
      const title=(entry.title?tr("Titelprobe · Seite ","Title trial · Page "):tr("Offene Probe · Seite ","Pending trial · Page "))+(entry.page+1);
      const discard=button(copy("Probe verwerfen","Discard trial"),()=>{
        trials.delete(entry);
        if(doc.cursor===entry.page && selected===index)fields();
        showTrials();
      });
      return bar(index<0?el("strong",{},title+(entry.stale?tr(" · ältere Sicherung. Vor dem Kopieren prüfen."," · Older backup. Review before copying."):tr(" · Bereich geändert. Text bei Bedarf kopieren."," · Region changed. Copy the text if needed."))):button(title+" · "+(index+1)+(entry.partner?" + "+(entry.partner.index+1):""),()=>{
        if(entry.custom){trials.delete(entry);trials.add(entry);}
        jumpTrial(entry.page+1,0,index);
      }),
        el("span",{dir:"auto",style:"overflow-wrap:anywhere"},entry.partner?entry.text+" / "+entry.tail:entry.text),
        entry.title&&entry.protectedWord?el("small",{},tr("Geschützt · ","Protected · ")+entry.protectedWord):null,discard);
    }));
    if(entries.length)pending.append(bar(button(copy("Proben sichern","Save trials"),()=>run(async()=>{
      const backup={schema:trialFormat,id:doc.id,sha256:doc.sha256,...trialData(trialList())};
      readTrials(backup);
      const raw=JSON.stringify(backup);
      if(new Blob([raw]).size>maxBackup)throw Error(tr("Über 8 MiB. Bitte zuerst einige Proben abschließen.","Over 8 MiB. Finish some trials first."));
      downloadJSON("SAID-"+doc.id.slice(0,8)+"-trials.json",raw);
    })),el("small",{},copy("Private Datei mit Originaltext und Proben, ohne Bilder. Im selben Projekt wieder laden.",
      "Private file containing original text and trials, without images. Load in the same project."))));
    cacheTrials(entries);
  }
  let revision=0, saving=null, points=null,localMT=false,sourceLanguage="en";
  const identity=()=>({id:doc.id,version:doc.version});
  let revealStatus=false;
  async function run(fn){
    if(busy) return;
    busy=true; revealStatus=false;
    status.classList.remove("warning");
    const focus=document.activeElement;
    root.setAttribute("aria-busy","true");
    root.inert=true;
    try{message(status,()=>tr(saidGermanCopy["print-studio.working_"],"Working …")); if(saving) await saving; await fn(); if(status.textContent===tr(saidGermanCopy["print-studio.working_"],"Working …")) message(status,()=>tr(saidGermanCopy["print-studio.ready"],"Ready"));}
    catch(error){if(!translationRepair(status,error,session,copy))showError(status,error); status.classList.add("warning");}
    finally{
      root.inert=false; busy=false;
      root.removeAttribute("aria-busy");
      if(focus?.isConnected) focus.focus({preventScroll:true});
      if(status.classList.contains("warning") || revealStatus){
        const rect=status.getBoundingClientRect();
        if(![rect.top+2,rect.bottom-2].every(y=>document.elementFromPoint(rect.left+10,y)===status))
          status.scrollIntoView({block:"center",behavior:"instant"});
      }
    }
  }
  let extraFonts={},fontOptions={},fontRevision="";
  const versions=new Map();
  async function list(id){(await prepareList(id))();}
  async function prepareList(id){
    const {items,local_mt,fonts,font_options,font_revision,unavailable}=await api("list");
    const rescue=root.querySelector(".print-backup-library");
    if(rescue){
      rescue.querySelector(".shelf-warning")?.remove();
      if(unavailable){
        rescue.open=true;
        rescue.querySelector("summary").after(el("p",{className:"shelf-warning",role:"alert"},
          copy("Eine Bibliothek ist beschädigt. Andere Werke bleiben verfügbar.","A library is damaged. Other works are still available.")));
      }
    }
    fontOptions=font_options||{};fontRevision=font_revision;
    extraFonts=fonts||{};
    localMT=local_mt;
    for(const entry of items)versions.set(entry.id,entry.version);
    return ()=>{
      library.replaceChildren(...items.map(d=>option(d.id,d.name+" · "+d.id.slice(0,6))));
      if(id) library.value=id;
    };
  }
  function change(){
    revision++;
    controls?.querySelectorAll(".back-comparison,.print-trial-result").forEach(n=>n.replaceChildren());
    editor.querySelector(".print-search")?.refreshCounts();
    dirty=true;
    drafts.set(doc.id,doc);
    flagDraft(drafts,true);
    status.classList.remove("warning");
    controls?.querySelector(".print-edit-error")?.replaceChildren();
    message(status,()=>tr(saidGermanCopy["print-studio.unsaved"],"Unsaved"));
    clearTimeout(timers.get(doc));
    scheduleSave();
    if(proof){proof.hidden=true;proof.release?.();proof.replaceChildren();}
  }
  function scheduleSave(){
    const current=doc;
    timers.set(current,setTimeout(()=>{
      if(current!==doc || drafts.get(current.id)!==current)return;
      if(busy){scheduleSave();return;}
      save().catch(error=>{
        if(busy)return;
        showError(status,error);
        const hint=controls?.querySelector(".print-edit-error");
        if(hint)showError(hint,error);
      });
    },1300));
  }
  function persist(edits){
    return api("save",{...identity(),edits,cursor:doc.cursor,direction:doc.direction,bible:doc.bible,resume:doc.resume});
  }
  async function applyReviewed(edits,acceptedTrial){
    // Leave the active draft untouched until the server accepts its revision.
    const saved=await persist(edits);
    if(acceptedTrial)trials.delete(acceptedTrial);
    if(acceptedTrial?.custom){
      // A paired edit changes lettering, never row order. Keep an alternative
      // ending attached only if its first word is the one just accepted.
      const first=edits[acceptedTrial.page][acceptedTrial.index];
      for(const entry of trials){
        if(entry.custom && entry.row===acceptedTrial.row && entry.text===first.target){
          entry.row=first;
        }
      }
    }
    doc.edits=edits;
    doc.version=saved.version;
    revision++;
    if(proof){proof.hidden=true;proof.release?.();proof.replaceChildren();}
    if(doc.pages.length)fields();else book();
  }
  async function save(){
    clearTimeout(timers.get(doc));
    if(saving) await saving;
    if(!dirty) return;
    if(doc.pages.length)for(const rows of Object.values(doc.edits))for(const row of rows){
      if(row.flow!=="vertical"||!row.target)continue;
      const columns=row.target.split("\n");
      if(columns.length>8)throw Error(tr(saidGermanCopy["print-studio.use_at_most_eight_columns_"],"Use at most eight columns."));
      if(columns.some(column=>!column.trim()))throw Error(tr(saidGermanCopy["print-studio.fill_the_empty_column_or_remove_the_line_break_"],"Fill the empty column or remove the line break."));
      if([...row.target].length>64)throw Error(tr(saidGermanCopy["print-studio.vertical_text_allows_up_to_64_characters_including_l"],"Vertical text allows up to 64 characters including line breaks."));
    }
    const sent=revision;
    saving=persist(doc.edits).then(
      result=>{doc.version=result.version;},
      error=>{if(sent===revision || error.status!==422)throw error;}
    );
    try{await saving;}
    finally{saving=null;}
    if(sent!==revision || drafts.get(doc.id)!==doc) return;
    dirty=false;
    if(doc.pages.length)showTrials();
    rememberPosition();
    drafts.delete(doc.id);
    flagDraft(drafts,drafts.size>0);
    message(status,()=>tr(saidGermanCopy["print-studio.saved_version_"],"Saved · Version ")+doc.version);
  }
  function confirmApplied(toBook=false){
    const children=new Set(Object.values(doc.children||{}));
    let pendingImage=[...trials].some(t=>children.has(t.id));
    if(!pendingImage && session.draft_scope){
      try{
        for(const id of children){
          if(sessionStorage.getItem(trialStore(id))!==null){pendingImage=true;break;}
        }
      }catch{pendingImage=children.size>0;}
    }
    if(pendingImage)return confirm(tr(
      "Offene Proben in Buchbildern sind möglicherweise noch nicht übernommen. Nur den gespeicherten Buchstand exportieren?",
      "Book images may have pending trials. Export only the saved book version?"));
    if(!trialList().length)return true;
    return confirm(toBook?tr(
      "Offene Proben fehlen im Buch. Nur die übernommenen Texte ins Buch übertragen?",
      "Pending trials will be missing from the book. Apply only accepted text to the book?"):tr(
      "Offene Proben sind nicht enthalten. Nur die übernommenen Texte exportieren?",
      "Pending trials are excluded. Export only applied text?"));
  }
  async function output(action="export"){
    if(action!=="txt" && !confirmApplied())return;
    await save();
    if(action==="export"&&Object.keys(doc.pending||{}).length)throw Error(tr(saidGermanCopy["print-studio.review_pending_formatting_first_"],"Review pending formatting first."));
    const res=await api(action,identity());
    downloadBlob("SAID-"+doc.id.slice(0,8)+"-v"+doc.version+"."+res.extension,res.blob);
    revealStatus=true;
    if(res.report?.stage==="epub-reimport"){
      status.classList.toggle("warning",!res.report.readable);
      message(status,()=>res.report.readable?
        tr(saidGermanCopy["print-studio.epub_reopened_in_said_download_requested"],"EPUB reopened in SAID · Download requested"):
        tr(saidGermanCopy["print-studio.epub_download_requested_the_text_is_too_long_to_reim"],"EPUB download requested. The text is too long to reimport. Save the book project separately."));
      return;
    }
    message(status,()=>res.report?.stage==="decoded-svg"?tr(saidGermanCopy["print-studio.svg_checked_locally_"],"SVG checked locally · ")+res.report.lettering_layers+tr(saidGermanCopy["print-studio._lettering_and_effect_layers_"]," lettering and effect layers · ")+res.report.outside+tr(saidGermanCopy["print-studio._outside_masks_download_requested"]," outside masks · Download requested"):tr(saidGermanCopy["print-studio.requested_"],"Requested ")+res.extension.toUpperCase()+tr(saidGermanCopy["print-studio._export"]," export"));
  }
  let textSlots=null;
  const numberOf=cursor=>textSlots?textSlots.indexOf(cursor)+1:cursor+1;
  function syncChapter(chapters){
    const current=doc.epub?.[doc.cursor];
    if(current)chapters.selectedIndex=Array.from(chapters.options).findIndex(o=>o.textContent===current.path);
  }
  function updateCopies(){
    const choices=el("div",{className:"stack"});
    return el("details",{className:"print-update-copies"},
      el("summary",{},copy("Sicherungen vor Updates","Pre-update backups")),
      el("small",{},copy("Eine Kopie öffnet das ganze Werk mit seinen gespeicherten Bildern. Dein aktuelles Werk bleibt erhalten.",
        "Open a separate copy of the complete work with its saved images. Your current work stays intact.")),
      button(copy("Sicherungen anzeigen","List backups"),()=>run(async()=>{
        await save();
        const {items}=await api("backup_list",identity());
        choices.replaceChildren();
        if(!items.length)choices.append(el("small",{},copy("Für dieses Werk gibt es noch keine Update-Sicherung.","No pre-update backup yet for this work.")));
        for(const {pin,time} of items){
          const date=new Date(time*1000).toLocaleString(document.documentElement.lang);
          choices.append(bar(date,button(copy("Als Kopie öffnen","Open as copy"),()=>run(async()=>{
            if(!confirm(tr("Eine eigene Kopie in dieser Bibliothek anlegen? Dafür wird zusätzlicher Speicher benötigt.",
              "Create a separate copy in this library? This uses additional storage.")))return;
            await save();
            const next=await api("backup_copy",{...identity(),pin});
            if(root.isConnected)location.hash="#/print/"+next.id;
          }))));
        }
      })),choices);
  }
  function historyPanel(pages){
    const entries=el("div");
    return el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.draft_history"],"Draft history")),
      el("p",{},copy(saidGermanCopy["print-studio.up_to_twelve_previous_versions_of_text_regions_style"],"Up to twelve previous versions of text, regions, style, reading direction and project links. Source images and images already placed in the book stay unchanged.")),
      button(copy(saidGermanCopy["print-studio.show_versions"],"Show versions"),()=>run(async()=>{
        await save();
        const {items}=await api("history",identity());
        const current=doc.version;
        entries.replaceChildren(el("p",{},()=>items.length?tr(saidGermanCopy["print-studio.current_version_"],"Current version ")+current:tr(saidGermanCopy["print-studio.no_earlier_versions_yet_"],"No earlier versions yet.")));
        for(const item of items){
          const label="Version "+item.version;
          const restore=button(()=>tr(label+saidGermanCopy["print-studio.label"],"Restore version "+item.version),()=>run(async()=>{
            if(dirty||doc.version!==current) throw Error(tr(saidGermanCopy["print-studio.the_draft_changed_reload_the_versions_"],"The draft changed. Reload the versions."));
            if(!confirm(tr(label+saidGermanCopy["print-studio.label_2"],"Restore version "+item.version+" for the entire draft? The current version stays in the history.")))return;
            await open(await api("restore",{...identity(),previous:item.version}));
            const saved=doc.version;
            message(status,()=>tr(label+saidGermanCopy["print-studio.label_3"]+saved,"Restored version "+item.version+" · Saved as version "+saved));
          }));
          entries.append(bar(()=>(pages?tr(saidGermanCopy["print-studio.page_"],"Page "):doc.epub?tr(saidGermanCopy["print-studio.passage_"],"Passage "):tr(saidGermanCopy["print-studio.line_"],"Line "))+numberOf(item.cursor),item.available?restore:()=>label+tr(saidGermanCopy["print-studio._different_source_image"]," · different source image")));
        }
      })),entries);
  }
  function letteringPanel(){
    const current=doc, panel=el("details",{className:"print-fonts"});
    const missing=new Map();
    for(const [page,regions] of Object.entries(doc.edits||{})){
      for(const {font} of regions){
        if(!Object.hasOwn(fontOptions,font)||Object.hasOwn(extraFonts,font))continue;
        if(!missing.has(font))missing.set(font,new Set());
        missing.get(font).add(Number(page)+1);
      }
    }
    const summary=el("summary",{});
    const label=()=>summary.textContent=missing.size?
      tr("Fehlende Schriften","Missing fonts")+" ("+missing.size+")":tr("Weitere Schriften","More fonts");
    label();
    panel.open=missing.size>0;
    panel.append(summary,el("small",{},copy("Google Fonts · SIL Open Font License · Nur die gewählte Schrift wird geladen.","Google Fonts · SIL Open Font License · Only the selected font will download.")));
    const offer=(key)=>{
      const {name,bytes}=fontOptions[key], pages=missing.get(key);
      const note=el("span",{role:"status"});
      const item=el("div",{className:"bar"},el("span",{},name+" · "+Math.ceil(bytes/1024)+" KiB"+
        (pages?" · "+tr("Seiten ","Pages ")+[...pages].join(", "):"")));
      const start=button(copy("Schrift laden","Download font"),async()=>{
        start.disabled=true;
        try{
          const entry={font:key,revision:fontRevision};
          const {ticket,conflict}=await request("/api/lifecycle",{action:"offer_font",...entry});
          if(conflict){
            note.textContent=tr("Lokale Schriftdatei oder Lizenz weicht ab. Sie bleibt unverändert. Andere Schrift wählen.","Local font or license differs. Files kept. Select another font.");
            start.disabled=false;
            return;
          }
          if(!confirm(tr("Von Google Fonts über GitHub auf diesen PC laden? ","Download from Google Fonts via GitHub to this PC? ")+name+" · "+Math.ceil(bytes/1024)+" KiB")){
            start.disabled=false;
            return;
          }
          await request("/api/lifecycle",{action:"install_font",...entry,ticket});
          while(panel.isConnected&&doc===current){
            const {dependencies}=await request("/api/lifecycle",{action:"dependencies"});
            const state=dependencies["font:"+key];
            if(state==="ready")break;
            if(!["queued","installing"].includes(state))throw Error();
            note.textContent=state==="queued"?tr("Wartet","Queued"):tr("Lädt …","Downloading …");
            await new Promise(resolve=>setTimeout(resolve,900));
          }
          if(!panel.isConnected||doc!==current)return;
          const {fonts}=await api("list");
          if(!fonts[key]||doc!==current)throw Error();
          extraFonts=fonts;
          for(const select of root.querySelectorAll("select.print-face")){
            const found=Array.from(select.options).find(o=>o.value===key);
            if(found)found.textContent=name;else select.append(option(key,name));
          }
          missing.delete(key);label();start.remove();
          note.textContent=tr("Bereit","Ready");
        }catch{
          note.textContent=tr("Schrift fehlt weiterhin. Offline-Modus und Verbindung prüfen.","Font unavailable. Check offline mode and connection.");
          start.disabled=false;
        }
      });
      const unavailable=session.paired_device?copy("Am SAID-PC einrichten","Install on the SAID PC"):
        session.font_setup==="offline"?copy("Offline-Modus","Offline mode"):
        session.font_setup!=="online"?copy("Installation hier nicht verfügbar","Installation unavailable here"):null;
      item.append(unavailable?el("small",{},unavailable):start,note);
      panel.append(item);
    };
    for(const key of missing.keys())offer(key);
    for(const key of Object.keys(fontOptions))if(!missing.has(key)&&!extraFonts[key])offer(key);
    return panel.children.length>2?panel:null;
  }
  function rememberPosition(opened=false){
    if(!root.isConnected || location.hash!==currentHash || !/^#\/print(?:\/|$)/.test(currentHash))return;
    const destination="#/print/"+doc.id;
    if(!opened && (currentHash!==destination || dirty))return;
    const position=doc.pages.length?[doc.id,doc.version,doc.cursor,selected].join("/"):null;
    if(currentHash===destination && history.state?.printPosition===position)return;
    try{
      history.replaceState({...history.state,printPosition:position},"",destination);
      currentHash=destination;
    }catch{
      // History throttling must never turn a successful save into a failed one.
    }
  }
  async function open(next){
    proof?.release?.();
    image?.close();
    image=null;
    doc=next;
    restoreTrials();
    dirty=drafts.get(doc.id)===doc;
    if(dirty){
      clearTimeout(timers.get(doc));
      scheduleSave();
    }
    selected=0;
    const pages=doc.pages.length>0;
    if(pages && typeof history.state?.printPosition==="string"){
      const [id,version,cursor,index]=history.state.printPosition.split("/");
      if(id===doc.id && version===String(doc.version) && cursor===String(doc.cursor) &&
         Number.isInteger(Number(index)) && rows()[Number(index)]) selected=Number(index);
    }
    const pictorial=doc.epub&&!Object.keys(doc.epub).length;
    // EPUB keys retain paragraph gaps for exact round trips. Only editable
    // positions participate in navigation and in suggestion labels.
    textSlots=doc.epub?Object.keys(doc.epub).map(Number):null;
    const count=textSlots?textSlots.length:pages?doc.pages.length:(doc.lines.length+1)/2;
    const direction=flows();
    direction.value=doc.direction;
    direction.onchange=()=>{
      doc.direction=direction.value; change();
      controls.querySelectorAll(".print-suggestions").forEach(node=>node.replaceChildren());
      if(!pages&&!pictorial) book();
    };
    const position=el("input",{type:"number",min:1,max:count,value:numberOf(doc.cursor),"aria-label":"Position"});
    const go=async (number,slot=0,region=0,review=false)=>{
      try{
        await run(async()=>{
          if(!Number.isInteger(number)||number<1||number>count)
            throw Error(tr(saidGermanCopy["print-studio.position_outside_the_document_enter_a_number_between"],"Position outside the document. Enter a number between 1 and ")+count+tr(saidGermanCopy["print-studio._"],"."));
          const previous=doc.cursor,previousResume=doc.resume;
          doc.cursor=textSlots?textSlots[number-1]:number-1;
          if(doc.epub)doc.resume=[slot,previous===doc.cursor?(previousResume?.[1]||0):0];
          change();
          try{await save();}
          catch(error){doc.cursor=previous;doc.resume=previousResume; throw error;}
          selected=region;
          editor.querySelector(".print-review")?.replaceWith(batchReview());
          await show();
          if(review){
            const panel=controls.querySelector(".print-translation");
            if(panel){panel.open=true;panel.scrollIntoView({block:"center"});}
          }
        });
      }finally{
        position.value=numberOf(doc.cursor);
        syncChapter(chapters);
      }
    };
    jumpTrial=go;
    showTrials();
    const chapters=el("select",{className:"book-chapters","aria-label":copy(saidGermanCopy["print-studio.chapter"],"Chapter")});
    if(doc.epub){
      let last="";
      for(const [key,line] of Object.entries(doc.epub)){
        if(line.path!==last)chapters.append(option(key,line.path));
        last=line.path;
      }
      chapters.onchange=()=>go(numberOf(Number(chapters.value)));
    }
    controls=el("div");
    proof=el("div",{hidden:true});
    refs=el("div");
    const bible=el("select",{},option("",copy(saidGermanCopy["print-studio.no_linked_project"],"No linked project")),session.workspaces.filter(w=>w.kind==="project"&&!w.sandbox)
      .map(w=>option(w.id,w.label||w.id)));
    bible.value=doc.bible;
    bible.onchange=()=>{
      doc.bible=bible.value;refs.replaceChildren();
      controls.querySelectorAll(".source-terms,.source-choices").forEach(node=>node.replaceChildren());
      change();
    };
    const term=el("input",{type:"search",placeholder:copy(saidGermanCopy["print-studio.name_or_term"],"Name or term"),"aria-label":copy(saidGermanCopy["print-studio.term"],"Term")});
    editor.hidden=true;
    editor.replaceChildren(...[el("h2",{},doc.name),
      artworkControls(),
      doc.epub&&el("p",{},copy(saidGermanCopy["print-studio.the_book_project_includes_the_original_translations_"],"The book project includes the original, translations, applied images and image drafts. Importing creates a separate copy.")),
      doc.pages.length>1&&el("p",{},copy(saidGermanCopy["print-studio.the_comic_project_includes_all_original_pages_backgr"],"The comic project includes all original pages, background images and drafts.")),
      doc.credit&&el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.image_credit"],"Image credit")),el("p",{},doc.credit)),
      pages&&el("p",{},copy(saidGermanCopy["print-studio.for_painted_backgrounds_link_a_text_free_copy_of_the"],"For painted backgrounds, link a text-free copy of the page. Check lettering and colors in the preview. Each vertical line starts a new column to the left. Use up to eight columns and 64 characters including line breaks.")),
      pictorial&&el("p",{},copy(saidGermanCopy["print-studio.picture_book_choose_a_page_in_the_image_editor_this_"],"Picture book · Choose a page in the image editor. This book has no separate chapter text.")),
      !pages&&!pictorial&&el("p",{},doc.epub?copy(saidGermanCopy["print-studio.epub_preview_shows_text_export_preserves_the_book_la"],"EPUB · Preview shows text. Export preserves the book layout and embedded content. Only open trusted books in your reader."):
        doc.name.toLowerCase().endsWith(".epub")?copy(saidGermanCopy["print-studio.this_older_draft_has_no_source_file_import_the_origi"],"This older draft has no source file. Import the original book again to export EPUB."):copy(saidGermanCopy["print-studio.edit_text_line_by_line_export_as_utf_8_txt_"],"Edit text line by line. Export as UTF-8 TXT.")),
      !doc.epub&&doc.name.toLowerCase().endsWith(".epub")&&button(copy(saidGermanCopy["print-studio.link_original_epub"],"Link original EPUB"),()=>run(async()=>{
        const file=picker.files[0];
        if(!file?.name.toLowerCase().endsWith(".epub")||file.size>33554432)throw Error(tr(saidGermanCopy["print-studio.select_the_original_epub_above_"],"Select the original EPUB above."));
        await save();
        const raw=await file.arrayBuffer();
        const digest=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",raw)),b=>b.toString(16).padStart(2,"0")).join("");
        if(digest!==doc.sha256)throw Error(tr(saidGermanCopy["print-studio.the_selected_book_does_not_match_the_source_"],"The selected book does not match the source."));
        const fresh=await dispatch(file);
        await list(fresh.id);
        const next=await api("recover",{id:fresh.id,version:fresh.version,old:doc.id,oldVersion:doc.version});
        await open(next);
        message(status,()=>tr(saidGermanCopy["print-studio.linked_as_a_new_draft_the_text_draft_is_still_availa"],"Linked as a new draft. The text draft is still available."));
      })),
      Object.keys(doc.pending||{}).length>0&&button(copy(saidGermanCopy["print-studio.review_pending_formatting"],"Review pending formatting"),()=>go(numberOf(Number(Object.keys(doc.pending)[0])))),
      bar(button(copy(saidGermanCopy["print-studio.save"],"Save"),()=>run(async()=>{await save();message(status,()=>tr(saidGermanCopy["print-studio.saved_version_"],"Saved · Version ")+doc.version);})),
        !pictorial&&button(copy(saidGermanCopy["print-studio.preview"],"Preview"),()=>run(preview)),button(doc.epub?copy(saidGermanCopy["print-studio.export_epub"],"Export EPUB"):copy(saidGermanCopy["print-studio.export"],"Export"),()=>run(()=>output())),
        doc.epub&&button(copy(saidGermanCopy["print-studio.save_book_project"],"Save book project"),()=>run(()=>output("book_project"))),
        doc.epub&&button(copy(saidGermanCopy["print-studio.chapter_preview"],"Chapter preview"),()=>run(async()=>{
          await save();
          const {chapterDialog}=await import("./print-reader.js");
          const source=doc.lines[2*doc.cursor]||"";
          const entry=identity();
          chapterDialog(editor,api,entry,source,pictorial?"":translated(doc.cursor,source),tr,async index=>{
            if(entry.id!==doc.id||entry.version!==doc.version||!doc.epub?.[index]){
              message(status,copy(saidGermanCopy["print-studio.the_book_changed_reopen_the_preview_"],"The book changed. Reopen the preview."));return;
            }
            await go(numberOf(index));
            if(doc.cursor===index){
              const target=controls.querySelector("textarea:not([readonly])");
              target?.focus({preventScroll:true});target?.scrollIntoView({block:"center"});
            }
          },numberOf);
        })),
        doc.epub&&!pictorial&&button(copy(saidGermanCopy["print-studio.save_as_txt"],"Save as TXT"),()=>run(()=>output("txt"))),
        doc.pages.length>1&&button(copy(saidGermanCopy["print-studio.save_comic_project"],"Save comic project"),()=>run(()=>output("comic_project"))),
        pages&&button(copy(saidGermanCopy["print-studio.page_project"],"Page project"),()=>run(()=>output("project"))),
        pages&&button(copy(saidGermanCopy["print-studio.page_as_psd"],"Page as PSD"),()=>run(()=>output("psd"))),
        pages&&button(copy(saidGermanCopy["print-studio.page_as_svg"],"Page as SVG"),()=>run(()=>output("svg")))),
      /\.(?:cbz|saidcomic)$/i.test(doc.name) && el("small",{},copy(saidGermanCopy["print-studio.unedited_pages_keep_their_original_data_and_metadata"],"Unedited pages keep their original data and metadata. Edited pages are saved as PNG files.")),
      !pictorial&&bar(field(copy(saidGermanCopy["print-studio.reading_direction"],"Reading direction"),direction),button(copy(saidGermanCopy["print-studio.previous"],"Previous"),()=>go(numberOf(doc.cursor)-1)),
        field(pages?copy(saidGermanCopy["print-studio.page"],"Page"):doc.epub?copy(saidGermanCopy["print-studio.passage"],"Passage"):copy(saidGermanCopy["print-studio.line"],"Line"),position),()=>tr(saidGermanCopy["print-studio.of_"],"of ")+count,button(copy(saidGermanCopy["print-studio.go_to"],"Go to"),()=>go(Number(position.value))),
        button(copy(saidGermanCopy["print-studio.next"],"Next"),()=>go(numberOf(doc.cursor)+1))),
      pages&&letteringPanel(),!doc.parent&&updateCopies(),!pictorial&&historyPanel(pages),!pictorial&&repeatList(go),!pages&&!pictorial&&findText(go),doc.epub&&!pictorial&&headingReview(true),doc.epub&&!pictorial&&field(copy(saidGermanCopy["print-studio.chapter"],"Chapter"),chapters),controls,proof,localMT&&!pictorial&&batchReview(),bookDetails(),chapterLanguages(),
      el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.canon_and_localized_terms"],"Canon and localized terms")),
        bar(field(copy(saidGermanCopy["print-studio.said_project"],"SAID project"),bible),term,button(copy(saidGermanCopy["print-studio.check_sources"],"Check sources"),()=>run(()=>lookup(term.value)))),refs),
      el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.source"],"Source")),"SHA-256 · "+doc.sha256)].filter(Boolean));
    await show();
    editor.hidden=false;
    rememberPosition(true);
    message(status,()=>dirty?tr(saidGermanCopy["print-studio.local_draft_with_unsaved_changes"],"Local draft with unsaved changes"):tr(saidGermanCopy["print-studio.ready_version_"],"Ready · Version ")+doc.version);
  }
  const baseLanguage=code=>code?.toLowerCase().split(/[-_]/)[0];
  function termMatcher(text,language){
    const source=text.normalize("NFC"), folded=source.toLowerCase();
    const word=c=>!!c && /[\p{L}\p{M}\p{N}_]/u.test(c);
    return entry=>{
      const sample=entry.sensitive?source:folded;
      const name=entry.subject.normalize("NFC");
      const term=entry.sensitive?name:name.toLowerCase();
      if(!term)return false;
      for(let at=sample.indexOf(term);at>=0;at=sample.indexOf(term,at+1)){
        if(!["ja","zh-Hans","zh-Hant"].includes(language) && ((word(term[0])&&word(sample[at-1])) ||
            (word(term.at(-1))&&word(sample[at+term.length]))))continue;
        return true;
      }
      return false;
    };
  }
  function glossaryEntries(glossary){
    return (glossary.terms||[]).map(t=>({
      subject:t.source_text,value:t.approved_text,id:t.term_id,scope:{locale:glossary.target_locale,source_locale:glossary.source_locale},
      sensitive:t.case_sensitive,source:{ref:glossary.source_ref,revision:glossary.source_revision}}));
  }
  async function termsForSource(container,text,language){
    container.replaceChildren();
    if(!doc.bible){
      message(container,()=>tr(saidGermanCopy["print-studio.choose_a_said_project_under_canon_and_localized_term"],"Choose a SAID project under “Canon and localized terms”."));
      return;
    }
    const state=await request("/api/workspaces/"+doc.bible+"/bible");
    const glossary=state.snapshot?.glossary;
    if(!glossary){message(container,()=>tr(saidGermanCopy["print-studio.this_project_has_no_glossary_"],"This project has no glossary."));return;}
    const pair=glossary.source_locale+" → "+glossary.target_locale;
    if(baseLanguage(glossary.source_locale)!==language || baseLanguage(glossary.target_locale)!=="de"){
      message(container,()=>tr(saidGermanCopy["print-studio.language_pair_does_not_match_the_glossary_"],"Language pair does not match the glossary · ")+pair);
      return;
    }
    const found=new Map();
    for(const entry of glossaryEntries(glossary).filter(termMatcher(text,language))){
      const name=entry.subject;
      const key=name.normalize("NFC").toLowerCase();
      if(!found.has(key))found.set(key,{name,values:new Set()});
      found.get(key).values.add(entry.value);
    }
    container.append(el("small",{},pair+" · "+glossary.source_ref+" · "+glossary.source_revision+" · Bible v"+state.revision));
    if(!found.size)container.append(el("p",{},copy(saidGermanCopy["print-studio.no_matching_terms_"],"No matching terms.")));
    for(const {name,values} of [...found.values()].slice(0,30))
      container.append(el("p",{},values.size>1?copy(saidGermanCopy["print-studio.possible_conflict_"],"Possible conflict · "):"",name+" → "+[...values].join(" / ")));
    if(found.size>30) container.append(el("p",{},()=>tr(saidGermanCopy["print-studio.first_30_of_"],"First 30 of ")+found.size+tr(saidGermanCopy["print-studio._terms_"]," terms.")));
  }
  async function lookup(query){
    refs.replaceChildren();
    if(!doc.bible||!query.trim()) throw Error(tr(saidGermanCopy["print-studio.choose_a_project_and_term_"],"Choose a project and term."));
    const {entries,snap,state}=await references();
    showMatches(entries,snap,state,query);
  }
  async function references(){
    const state=await request("/api/workspaces/"+doc.bible+"/bible");
    const snap=state.snapshot||{}, glossary=snap.glossary||{};
    const entries=[...(snap.entries||[]),...state.decisions,...glossaryEntries(glossary)];
    return {entries,snap,state};
  }
  async function reviewTerms(language){
    if(!doc.bible)return [];
    try{
      const {entries}=await references();
      return entries.filter(e=>{
        const scope=e.scope||{};
        if(scope.source_locale && baseLanguage(scope.source_locale)!==language)return false;
        if(scope.locale && baseLanguage(scope.locale)!=="de")return false;
        if(scope.locales?.length && !scope.locales.some(code=>baseLanguage(code)==="de"))return false;
        return typeof e.subject==="string" && e.subject.trim() && typeof (e.check?.value??e.value)==="string";
      });
    }catch{return null;}
  }
  function reviewHints(source,target,terms,language,effect=false){
    const norm=s=>s.normalize("NFKC").replace(/\s+/g," ").trim().toLowerCase();
    const a=norm(source),b=norm(target);
    const numbers=s=>(s.match(/\d+/g)||[]).sort().join(" ");
    const warnings=[];
    if(!effect && b && /[\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Han}\p{Script=Hangul}]/u.test(b))
      warnings.push(tr("Originalschrift im deutschen Text prüfen.","Check source script in German text."));
    if(!effect && a===b && a.split(" ").length>=4)
      warnings.push(tr("Gleicher Wortlaut wie im Original. Übersetzung prüfen.","Same wording as original. Check translation."));
    if(numbers(a)!==numbers(b))warnings.push(tr(saidGermanCopy["print-studio.check_numbers"],"Check numbers"));
    const names=source.match(new RegExp(saidGermanCopy["print-studio.reviewhints_pattern"], "gu"))||[];
    const absent=[...new Set(names.filter(n=>!b.includes(norm(n))))];
    if(absent.length)warnings.push((effect?tr(saidGermanCopy["print-studio.check_sound_or_name_"],"Check sound or name · "):tr(saidGermanCopy["print-studio.check_spelling_"],"Check spelling · "))+absent.join(", "));
    if(!terms)warnings.push(tr(saidGermanCopy["print-studio.project_sources_unavailable"],"Project sources unavailable"));
    const groups=new Map(),matches=(terms||[]).filter(termMatcher(source,language));
    for(const entry of matches){
      const key=norm(entry.subject);
      if(!groups.has(key))groups.set(key,new Set());
      groups.get(key).add(norm(entry.check?.value??entry.value));
    }
    for(const entry of matches){
      const group=groups.get(norm(entry.subject));
      const value=entry.check?.value??entry.value;
      if(!group||(group.size===1&&b.includes(norm(value))))continue;
      warnings.push([group.size>1?tr(saidGermanCopy["print-studio.possible_conflict"],"Possible conflict"):tr(saidGermanCopy["print-studio.check_project_term"],"Check project term"),entry.subject+" → "+value,
        entry.source?.ref||entry.id,entry.source?.revision,JSON.stringify(entry.scope||{})].filter(Boolean).join(" · "));
      if(warnings.length>=12)break;
    }
    return warnings.join("\n");
  }
  function showMatches(entries,snap,state,query){
    const matches=entries.filter(e=>[e.subject,e.id,e.check?.value,e.value].some(v=>typeof v==="string"&&v.toLowerCase().includes(query.trim().toLowerCase())));
    refs.append(el("p",{},()=>matches.length+tr(saidGermanCopy["print-studio._matches_showing_up_to_50_"]," matches (showing up to 50) · ")+JSON.stringify(snap.production||{})+tr(" · Revision "," · Revision ")+state.revision));
    const value=e=>e.check?.value??(typeof e.value==="string"?e.value:JSON.stringify(e.value));
    const alternatives=new Map();
    for(const e of matches){
      const k=e.subject||e.id;
      if(!alternatives.has(k)) alternatives.set(k,new Set());
      alternatives.get(k).add(value(e));
    }
    for(const e of matches.slice(0,50)){
      const k=e.subject||e.id;
      refs.append(el("p",{},alternatives.get(k).size>1?copy(saidGermanCopy["print-studio.possible_conflict_"],"Possible conflict · "):"",k," → ",value(e),
        " · ",e.id," · ",JSON.stringify(e.scope||{})," · ",e.source?.ref||copy(saidGermanCopy["print-studio.source_unverified"],"Source unverified")," · ",e.source?.revision||""));
    }
  }
  function translated(i,source){
    const value=doc.edits[i];
    if(!Array.isArray(value))return value??doc.pending?.[i]??source;
    const line=doc.epub[i]??doc.supplement[i];
    return line.parts.map(([before,text,after],j)=>before+(value[j]||text)+after).join("");
  }
  function backCheck(index,language,target,cursor=doc.cursor,boundLanguage=null){
    const comparison=el("div",{className:"back-comparison"});
    const control=button(copy(saidGermanCopy["print-studio.back_translate_locally"],"Back-translate locally"),()=>run(async()=>{
      const text=target().trim();
      if(!text||text.length>800)throw Error(tr(saidGermanCopy["print-studio.enter_a_short_german_draft_of_up_to_800_characters_"],"Enter a short German draft of up to 800 characters."));
      await save();
      message(status,()=>tr(saidGermanCopy["print-studio.back_translating_locally_"],"Back-translating locally …"));
      const result=await api("backtranslate",{...identity(),language:boundLanguage??language.value,target:text,index,cursor,noncommercial:true});
      if(result.document!==doc.id || result.version!==doc.version || result.target!==text ||
          target().trim()!==text || !comparison.isConnected)throw Error(tr(saidGermanCopy["print-studio.draft_changed_check_again_"],"Draft changed. Check again."));
      comparison.replaceChildren(el("p",{},copy("Original · ","Original · "),result.source),
        el("p",{},copy(saidGermanCopy["print-studio.german_"],"German · "),result.target),
        el("p",{},copy(saidGermanCopy["print-studio.back_translation_"],"Back-translation · "),result.comparison),
        el("p",{},copy(saidGermanCopy["print-studio.the_same_model_may_repeat_mistakes_check_the_meaning"],"The same model may repeat mistakes. Check the meaning yourself.")));
      message(status,()=>tr(saidGermanCopy["print-studio.back_translation_ready_for_comparison_"],"Back-translation ready for comparison."));
    }));
    language.addEventListener("change",()=>comparison.replaceChildren());
    return el("div",{},control,comparison);
  }
  function readingContext(item){
    if(!item.reading_context?.length)return null;
    return el("details",{className:"reading-context"},el("summary",{},copy("Wer spricht davor und danach?","Who speaks before and after?")),
      el("small",{},copy("Gespeicherte Texte in geschätzter Lesereihenfolge. Das lokale Modell übersetzt die Stelle einzeln.",
        "Saved lines in estimated reading order. The local model translates each line separately.")),
      item.role_wording&&el("strong",{},tr("Gleiche Rolle und gleicher Ausgangstext · ","Same speaker and source · ")+item.role_wording),
      ...item.reading_context.map(r=>{
        const active=r.page===item.cursor+1&&r.index===item.index;
        return el("div",{},el(active?"strong":"span",{},(active?"▶ ":"")+tr("S. ","p. ")+r.page+" · "+(r.speaker||tr("Rolle offen","Unknown speaker"))+" · "+r.source),
          r.target&&el("div",{},r.target));
      }));
  }
  function sentenceMode(data,number){
    if(!data.sentence_count)return "";
    return number?tr(saidGermanCopy["print-studio.translated_together_check_for_omissions"],"Translated together · Check for omissions"):data.sentence_count+tr(saidGermanCopy["print-studio._sentences_translated_separately_check_context"]," sentences translated separately · Check context");
  }
  function batchReview(){
    const area=el("div");
    const language=translationLanguages();
    language.value=sourceLanguage;
    const panel=el("details",{className:"print-review"},el("summary",{},copy(saidGermanCopy["print-studio.review_multiple_german_drafts"],"Review multiple German drafts")),
      el("p",{},copy(saidGermanCopy["print-studio.up_to_six_blank_passages_nllb_runs_on_the_cpu_for_no"],"Up to six blank passages. NLLB runs on the CPU for noncommercial use only. Only selected rows will be saved.")),
      !doc.pages.length&&el("p",{},copy(saidGermanCopy["print-studio.up_to_800_characters_and_six_short_sentences_per_par"],"Up to 800 characters and six short sentences per paragraph. Check formatting changes separately.")),
      bar(field(copy(saidGermanCopy["print-studio.source_language"],"Source language"),language),button(copy(saidGermanCopy["print-studio.load_local_suggestions"],"Load local suggestions"),()=>loadBatch())),area);
    language.onchange=()=>{sourceLanguage=language.value;area.replaceChildren();};
    function loadBatch(start){
      run(async()=>{
        await save();
        message(status,()=>tr(saidGermanCopy["print-studio.preparing_local_suggestions_"],"Preparing local suggestions …"));
        sourceLanguage=language.value;
        area.replaceChildren();
        const state={...identity(),cursor:doc.cursor,revision,language:language.value};
        const current=()=>panel.isConnected && doc.id===state.id && state.version===doc.version &&
          doc.cursor===state.cursor && state.revision===revision && state.language===language.value;
        const data=await api("batch",{...identity(),language:state.language,noncommercial:true,start});
        const {proposals,next,manual}=data;
        const eligible=item=>{
          if(item.language!==state.language || !Number.isInteger(item.cursor) || item.cursor<0)return false;
          if(doc.pages.length){
            if(item.cursor!==state.cursor || !Number.isInteger(item.index) || item.index<0)return false;
            const row=rows()[item.index];
            return row && !row.target && row.source.trim()===item.source;
          }
          if(item.index!==null || item.cursor<state.cursor || Object.hasOwn(doc.edits,item.cursor) ||
              doc.pending?.[item.cursor] || doc.lines[item.cursor*2]?.trim()!==item.source)return false;
          return !doc.epub || (doc.epub[item.cursor]?.parts.length===1 &&
            doc.epub[item.cursor].path===doc.epub[state.cursor].path);
        };
        if(!current() || data.document!==state.id || data.version!==state.version || proposals.length>6 ||
            proposals.some(item=>!eligible(item)) ||
            new Set(proposals.map(item=>item.index??item.cursor)).size!==proposals.length)
          throw Error(tr(saidGermanCopy["print-studio.passages_changed_reload_suggestions_"],"Passages changed. Reload suggestions."));
        const terms=await reviewTerms(state.language);
        let cards=proposals.map(item=>{
          const mark=el("input",{type:"checkbox",disabled:!item.choices.length});
          const target=el("textarea",{rows:item.segments?8:3,maxLength:doc.pages.length?256:500000,value:item.choices[0]||""});
          const hints=el("p");
          target.oninput=()=>{
            target.closest("fieldset")?.querySelector(".back-comparison")?.replaceChildren();
            hints.textContent=reviewHints(item.source,target.value,terms,state.language);
          };
          target.oninput();
          let active=0;
          const alternatives=item.choices.length>1&&el("select",{onchange:e=>{
            const select=e.target;
            if(target.value!==item.choices[active]&&!confirm(tr(saidGermanCopy["print-studio.replace_your_edit_with_the_other_version_"],"Replace your edit with the other version?"))){
              select.selectedIndex=active;return;
            }
            active=select.selectedIndex;
            target.value=item.choices[active];target.oninput();mark.checked=false;
          }},item.choices.map((t,i)=>option(t,sentenceMode(item,i).split(" · ")[0]||t)));
          const tag=()=>(item.index==null?(doc.epub?tr(saidGermanCopy["print-studio.passage_"],"Passage "):tr(saidGermanCopy["print-studio.line_"],"Line "))+numberOf(item.cursor):tr(saidGermanCopy["print-studio.region_"],"Region ")+(item.index+1));
          const node=el("fieldset",{},el("legend",{},tag),el("p",{},item.source),readingContext(item),el("p",{},item.engine==="effects"?copy(saidGermanCopy["print-studio.editorial_alternatives_check_context"],"Editorial alternatives · check context"):copy(saidGermanCopy["print-studio.local_model_draft_check_meaning"],"Local model draft · check meaning")),
            item.segments&&el("details",{},el("summary",{},()=>item.segments.length+tr(saidGermanCopy["print-studio._sentences_translated_separately_compare"]," sentences translated separately · Compare")),
              el("p",{},copy(saidGermanCopy["print-studio.model_draft_before_your_edits_check_transitions_and_"],"Model draft before your edits. Check transitions and references throughout the paragraph.")),
              ...item.segments.map(([src,dst],i)=>el("div",{},el("strong",{},()=>tr(saidGermanCopy["print-studio.sentence_"],"Sentence ")+(i+1)),el("p",{},src),el("p",{},dst)))),
            item.sentence_count&&el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.compare_both_texts"],"Compare both texts")),
              ...item.choices.map((t,i)=>el("div",{},el("strong",{},sentenceMode(item,i)),el("p",{},t)))),
            alternatives&&field(copy(saidGermanCopy["print-studio.alternative"],"Alternative"),alternatives),field(copy(saidGermanCopy["print-studio.suggestion"],"Suggestion"),target),hints,
            backCheck(item.index,language,()=>target.value,item.cursor,item.language),field(copy(saidGermanCopy["print-studio.apply"],"Apply"),mark));
          return {node,mark,target,item};
        });
        function apply(){
          run(async()=>{
            if(!current())
              throw Error(tr(saidGermanCopy["print-studio.draft_changed_reload_suggestions_"],"Draft changed. Reload suggestions."));
            const picked=cards.filter(f=>f.mark.checked);
            if(!picked.length||picked.some(f=>!f.target.value.trim()))throw Error(tr(saidGermanCopy["print-studio.select_at_least_one_completed_suggestion_"],"Select at least one completed suggestion."));
            if(picked.some(f=>!eligible(f.item)))throw Error(tr(saidGermanCopy["print-studio.passage_already_edited_reload_first_"],"Passage already edited. Reload first."));
            const edits=structuredClone(doc.edits);
            for(const {item,target} of picked){
              if(item.index==null)edits[item.cursor]=doc.epub?[target.value]:target.value;
              else {resetLetters(edits[item.cursor][item.index]);edits[item.cursor][item.index].target=target.value;}
            }
            await applyReviewed(edits);
            state.version=doc.version;
            cards=cards.filter(f=>!f.mark.checked);
            showRemaining();
            state.revision=revision;
            message(status,()=>picked.length+tr(saidGermanCopy["print-studio._suggestions_saved"]," suggestions saved"));
          });
        }
        function showRemaining(){
          const count=cards.length;
          area.replaceChildren(el("p",{},()=>count+(count===1?tr(saidGermanCopy["print-studio._suggestion_"]," suggestion · "):tr(saidGermanCopy["print-studio._suggestions_"]," suggestions · "))+manual+tr(saidGermanCopy["print-studio._passages_require_manual_editing"]," passages require manual editing")),
            ...cards.map(f=>f.node),...(count?[button(copy(saidGermanCopy["print-studio.save_selected"],"Save selected"),apply)]:[]),
            ...(next!==null?[button(copy(saidGermanCopy["print-studio.next_suggestions"],"Next suggestions"),()=>loadBatch(next))]:[]));
        }
        showRemaining();
        message(status,()=>tr(saidGermanCopy["print-studio.suggestions_ready_for_review_"],"Suggestions ready for review."));
      });
    }
    return panel;
  }
  function translation(index,showTarget,compareEffect,clearProof){
    const partners=index===undefined?[]:rows().flatMap((other,i)=>i===index||!other.source.trim()?[]:
      [option(String(i),()=>tr(saidGermanCopy["print-studio.region_"],"Region ")+(i+1)+" · "+other.source.slice(0,40))]);
    const second=el("select",{},partners.length>0&&option("auto",copy(saidGermanCopy["print-studio.find_matching_parts"],"Find matching parts")),option("",copy(saidGermanCopy["print-studio.only_this_region"],"Only this region")),partners);
    const matchFont=el("input",{type:"checkbox"});
    matchFont.onchange=second.onchange=()=>{results.replaceChildren();clearProof?.();};
    function soundProof(){
      compareEffect(second.value==="auto"?"auto":second.value===""?null:Number(second.value),language.value,matchFont.checked);
    }
    const results=el("div",{className:"source-choices"});
    const terms=el("div",{className:"source-terms"});
    const currentText=()=>index===undefined?doc.lines[2*doc.cursor]:(rows()[index]?.source||"");
    const place=()=>JSON.stringify([doc.id,doc.cursor,index,doc.bible,language.value,currentText(),doc.edits[doc.cursor]?.[index]?.speaker]);
    const language=translationLanguages();
    language.value=sourceLanguage;
    language.onchange=()=>{clearProof?.();sourceLanguage=language.value;results.replaceChildren();terms.replaceChildren();};
    function earlier(){
      run(async()=>{
        await save();
        const state={...identity(),cursor:doc.cursor,revision};
        const data=await api("repetitions",{...identity(),index});
        const terms=await reviewTerms(language.value);
        const note=()=>data.variants
          ?data.variants+tr(saidGermanCopy["print-studio._translations_in_this_draft_showing_up_to_12_check_c"]," translations in this draft · showing up to 12. Check context and speaker.")
          :tr(saidGermanCopy["print-studio.no_other_translation_of_this_source_text_in_the_draf"],"No other translation of this source text in the draft.");
        results.replaceChildren(el("p",{},note));
        if(data.conflict)results.append(el("strong",{},copy(saidGermanCopy["print-studio.different_translations_of_the_same_source_text"],"Different translations of the same source text")));
        for(const item of data.matches){
          const position=()=>referenceLabel(item);
          const take=button(copy(saidGermanCopy["print-studio.apply_this_translation"],"Apply this translation"),()=>run(async()=>{
            if(doc.id!==state.id||doc.cursor!==state.cursor||state.revision!==revision||doc.version!==state.version)
              throw Error(tr(saidGermanCopy["print-studio.draft_changed_search_again_for_previous_translations"],"Draft changed. Search again for previous translations."));
            const existing=item.index==null?doc.edits[doc.cursor]:rows()[index].target;
            if(existing&&!confirm(tr(saidGermanCopy["print-studio.replace_the_current_target_text_with_this_translatio"],"Replace the current target text with this translation?")))return;
            const edits=structuredClone(doc.edits);
            if(item.index==null)edits[doc.cursor]=item.value;
            else {resetLetters(edits[doc.cursor][index]);edits[doc.cursor][index].target=item.value;}
            await applyReviewed(edits);
            message(status,()=>tr(saidGermanCopy["print-studio.applied_translation_from_"],"Applied translation from ")+position()+tr(saidGermanCopy["print-studio.__2"],"."));
          }));
          results.append(el("article",{},el("strong",{},()=>item.path+" · "+position()+tr(saidGermanCopy["print-studio._occurrences_"]," · Occurrences ")+item.count),
            el("pre",{},item.text),el("p",{},reviewHints(data.source,item.text,terms,language.value)),
            item.compatible?take:el("p",{},copy(saidGermanCopy["print-studio.formatting_direction_or_assignment_differs_transfer_"],"Formatting, direction or assignment differs. Transfer manually."))));
        }
        message(status,copy(saidGermanCopy["print-studio.previous_translations_checked_nothing_applied_automa"],"Previous translations checked. Nothing applied automatically."));
      });
    }
    function ask(model){
      run(async()=>{
        await save();
        results.replaceChildren();
        const binding=place();
        if(doc.bible)await termsForSource(terms,currentText(),language.value);
        if(binding!==place() || !results.isConnected)return;
        message(status,()=>model?tr(saidGermanCopy["print-studio.local_model_is_checking_this_passage_"],"Local model is checking this passage …"):tr(saidGermanCopy["print-studio.checking_sound_words_"],"Checking sound words …"));
        const data=await api(model?"translate":"suggest",{...identity(),language:language.value,index,noncommercial:model});
        if(binding!==place() || !results.isConnected || data.document!==doc.id ||
            data.version!==doc.version || (data.choices.length && (
            data.cursor!==doc.cursor || data.index!==(index??null) || data.language!==language.value ||
            data.source!==currentText().trim())))throw Error(tr(saidGermanCopy["print-studio.passage_changed_recalculate_"],"Passage changed. Recalculate."));
        const hintsTerms=await reviewTerms(language.value);
        const multi=doc.epub?.[doc.cursor]?.parts.length>1;
        const note=data.engine==="effects"?copy(saidGermanCopy["print-studio.editorial_options_for_shouts_and_sound_effects_check"],"Editorial options for shouts and sound effects · check context"):data.engine==="translation"?
          copy(saidGermanCopy["print-studio.nllb_check_draft_names_and_canon"],"NLLB · check draft, names and canon"):copy(saidGermanCopy["print-studio.no_local_sound_effect_entry_for_this_passage_"],"No local sound effect entry for this passage.");
        results.replaceChildren(el("p",{},note),readingContext(data),...data.choices.map((value,number)=>{
          const accept=button(copy(saidGermanCopy["print-studio.use_as_target_text"],"Use as target text"),()=>{
            if(!results.isConnected || binding!==place()){
              results.replaceChildren(el("p",{},copy(saidGermanCopy["print-studio.source_text_changed_recalculate_"],"Source text changed. Recalculate.")));return;
            }
            const target=showTarget();
            if(target.value&&!confirm(tr(saidGermanCopy["print-studio.replace_existing_target_text_with_this_suggestion_"],"Replace existing target text with this suggestion?")))return;
            target.value=value;
            target.dispatchEvent(new Event("input",{bubbles:true}));
            target.focus();
          });
          const mode=data.sentence_count?()=>sentenceMode(data,number):"";
          return el("div",{},mode&&el("strong",{},mode),el("pre",{},value),el("p",{},reviewHints(data.source,value,hintsTerms,language.value)),multi?
            button(copy(saidGermanCopy["print-studio.map_in_paragraph"],"Map in paragraph"),()=>{
              if(!results.isConnected||binding!==place()){
                results.replaceChildren(el("p",{},copy(saidGermanCopy["print-studio.source_text_changed_recalculate_"],"Source text changed. Recalculate.")));return;
              }
              editParagraph(value);
            }):accept);
        }));
        message(status,()=>tr(saidGermanCopy["print-studio.suggestion_reviewed_no_automatic_changes"],"Suggestion reviewed · no automatic changes"));
      });
    }
    const panel=el("details",{className:"print-translation"},el("summary",{},copy(saidGermanCopy["print-studio.suggest_german_wording"],"Suggest German wording")),
      bar(field(copy(saidGermanCopy["print-studio.source_language_2"],"Source language"),language),button(copy(saidGermanCopy["print-studio.source_terms"],"Source terms"),()=>run(()=>termsForSource(terms,currentText(),language.value)))),terms,
      button(copy(saidGermanCopy["print-studio.find_previous_translations"],"Find previous translations"),earlier),
      button(copy(saidGermanCopy["print-studio.check_target_text"],"Check target text"),()=>run(async()=>{
        const source=index===undefined?doc.lines[2*doc.cursor]:rows()[index].source;
        const target=doc.epub?translated(doc.cursor,source):showTarget().value;
        const hints=reviewHints(source,target,await reviewTerms(language.value),language.value);
        results.replaceChildren(el("p",{},hints||copy(saidGermanCopy["print-studio.no_issues_found_with_numbers_spelling_or_linked_term"],"No issues found with numbers, spelling or linked terms. Check the meaning yourself.")));
      })),
      index!==undefined&&bar(button(copy(saidGermanCopy["print-studio.shouts_and_sound_effects"],"Shouts and sound effects"),()=>ask(false)),
        partners.length>0&&field(copy(saidGermanCopy["print-studio.continuation_of_the_sound"],"Continuation of the sound"),second),
        field(copy(saidGermanCopy["print-studio.compare_a_font_matched_to_the_original"],"Compare a font matched to the original"),matchFont),
        button(copy(saidGermanCopy["print-studio.compare_on_page"],"Compare on page"),soundProof)),
      partners.length>0&&el("p",{},copy(saidGermanCopy["print-studio.search_checks_neighbors_in_reading_order_to_choose_a"],"Search checks neighbors in reading order. To choose another order, open the first part and select its continuation.")),
      localMT?el("div",{},el("p",{},copy(saidGermanCopy["print-studio.nllb_200_local_cpu_cc_by_nc_4_0_noncommercial_drafts"],"NLLB-200 · local CPU · CC BY-NC 4.0. Noncommercial drafts only. Use short sentences.")),
        backCheck(index,language,()=>doc.epub?(doc.edits[doc.cursor]?translated(doc.cursor,doc.lines[2*doc.cursor]):""):showTarget().value),
        bar(button(copy(saidGermanCopy["print-studio.generate_local_draft"],"Generate local draft"),()=>ask(true)),
          button(copy(saidGermanCopy["print-studio.unload_model"],"Unload model"),()=>run(async()=>{await api("unload");message(status,()=>tr(saidGermanCopy["print-studio.model_unloaded"],"Model unloaded"));})))) :
        el("div",{className:"row"},translationSetup(session,copy),
          button(copy("Erneut prüfen","Check again"),()=>run(async()=>{
            await save();
            localMT=(await api("list")).local_mt;
            if(!localMT)throw Error(tr("Kein NLLB-Ordner eingerichtet. Du kannst von Hand übersetzen.",
              "No NLLB folder configured. You can translate manually."));
            if(doc.pages.length)fields();else book();
          }))),results);
    return panel;
  }
  function referenceLabel(row){
    if(row.index!=null)return tr(saidGermanCopy["print-studio.page_"],"Page ")+(row.cursor+1)+tr(saidGermanCopy["print-studio._region_"]," · Region ")+(row.index+1);
    return (doc.epub?tr(saidGermanCopy["print-studio.passage_"],"Passage "):tr(saidGermanCopy["print-studio.line_"],"Line "))+numberOf(row.cursor);
  }
  function repeatList(go){
    const area=el("div");
    const panel=el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.compare_repeated_text"],"Compare repeated text")),
      el("p",{},copy(saidGermanCopy["print-studio.repeated_source_text_with_conflicting_translations_o"],"Repeated source text with conflicting translations or empty fields. The first occurrence of up to twelve variants is shown. Text over 4,096 characters and unresolved older assignments are excluded.")),
      button(copy(saidGermanCopy["print-studio.search_draft"],"Search draft"),()=>scan(0)),area);
    function scan(start){
      run(async()=>{
        await save();
        const generation=revision;
        const {groups,total}=await api("repeat_groups",{...identity(),start});
        area.replaceChildren(el("p",{},()=>total+tr(saidGermanCopy["print-studio._groups_check_each_change_in_context_"]," groups · Check each change in context.")));
        for(const group of groups){
          const summary=el("summary",{},()=>(group.variants>1?tr(saidGermanCopy["print-studio.conflicting_"],"Conflicting · "):tr(saidGermanCopy["print-studio.incomplete_"],"Incomplete · "))+group.source);
          const notes=el("details",{},summary,el("p",{},()=>tr(saidGermanCopy["print-studio.translations_"],"Translations ")+group.variants+tr(saidGermanCopy["print-studio._incomplete_"]," · Incomplete ")+group.missing));
          for(const row of group.rows){
            const label=()=>referenceLabel(row);
            notes.append(el("p",{},row.text||copy(saidGermanCopy["print-studio.missing_or_incomplete"],"Missing or incomplete")," · ",row.path,()=>tr(saidGermanCopy["print-studio._count_"]," · Count ")+row.count),
              button(()=>tr(saidGermanCopy["print-studio.go_to_"],"Go to ")+label(),()=>{
                if(revision!==generation){
                  area.replaceChildren(el("p",{},copy(saidGermanCopy["print-studio.draft_changed_search_again_"],"Draft changed. Search again.")));return;
                }
                panel.open=false;
                area.replaceChildren();
                go(numberOf(row.cursor),0,row.index??0,true);
              }));
          }
          area.append(notes);
        }
        area.append(bar(start>0&&button(copy(saidGermanCopy["print-studio.previous_groups"],"Previous groups"),()=>scan(start-12)),
          start+groups.length<total&&button(copy(saidGermanCopy["print-studio.more_groups"],"More groups"),()=>scan(start+12))));
      });
    }
    return panel;
  }
  function findText(go){
    const query=el("input",{type:"text",maxLength:200,placeholder:copy(saidGermanCopy["print-studio.word_or_sentence"],"Word or sentence")});
    const onlyOpen=el("input",{type:"checkbox",checked:true});
    const result=el("p",{"aria-live":"polite"});
    const scope=doc.epub?el("select",{},option("",copy(saidGermanCopy["print-studio.all_chapters"],"All chapters"))):null;
    const mixed=doc.epub?el("input",{type:"checkbox"}):null;
    const titles=doc.headings?el("input",{type:"checkbox"}):null;
    const normalize=s=>s.normalize("NFKC").toLowerCase().replace(/\s+/gu," ").trim();
    function scan(step){
      const needle=normalize(query.value);
      const chapters=new Map(),path=scope?.value;
      let incomplete=0;
      let total=0,empty=0,hits=0,first=null,last=null,next=null,prev=null;
      for(let pos=0;pos*2<doc.lines.length;pos++){
        const source=doc.lines[pos*2];
        if(!source.trim())continue;
        const line=doc.epub?.[pos];
        if(doc.epub&&!line)continue;
        const values=doc.edits[pos];
        const fields=line?.parts||[["",source]];
        const partial=Array.isArray(values)?values:[values];
        let open=-1,matched=-1,count=0,missing=0;
        for(let i=0;i<fields.length;i++){
          const text=fields[i][1],value=partial[i]||"";
          if(!/[\p{L}\p{N}]/u.test(text))continue;
          count++;
          if(!value.trim()){
            missing++;
            if(open<0)open=i;
          }
          if(needle&&matched<0&&(normalize(text).includes(needle)||normalize(value).includes(needle)))matched=i;
        }
        const split=missing>0&&missing<count;
        if(line){
          const stats=chapters.get(line.path)||{count:0,missing:0,split:0,title:source.trim().replace(/\s+/gu," ").slice(0,40)};
          chapters.set(line.path,stats);
          if(titles?.checked&&!doc.headings[pos])continue;
          stats.count+=count;stats.missing+=missing;
          if(split)stats.split++;
          if(path&&line.path!==path)continue;
        }
        total+=count;empty+=missing;
        if(split)incomplete++;
        if(mixed?.checked&&!split)continue;
        if(onlyOpen.checked&&open<0)continue;
        if(needle&&matched<0&&!normalize(source).includes(needle)&&!normalize(translated(pos,source)).includes(needle))continue;
        const item={pos,slot:matched>=0?matched:Math.max(0,open)};
        hits++;
        first??=item;
        last=item;
        if(pos>doc.cursor)next??=item;
        if(pos<doc.cursor)prev=item;
      }
      if(scope){
        let n=1;
        for(const [name,stats] of chapters){
          const entry=scope.options[n++]||scope.appendChild(option(name,name));
          entry.textContent=(n-1)+". "+stats.missing+"/"+stats.count+tr(saidGermanCopy["print-studio._blank_"]," blank · ")+stats.split+tr(saidGermanCopy["print-studio._partial_"]," partial · ")+stats.title+" · "+name;
        }
      }
      message(result,()=>(titles?.checked?tr(saidGermanCopy["print-studio.headings_"],"Headings · "):"")+empty+tr(saidGermanCopy["print-studio._of_"]," of ")+total+tr(saidGermanCopy["print-studio._empty_text_fields_"]," empty text fields · ")+(scope?incomplete+tr(saidGermanCopy["print-studio._partially_filled_"]," partially filled · "):"")+hits+tr(saidGermanCopy["print-studio._matching_paragraphs_or_lines_names_left_unchanged_m"]," matching paragraphs or lines. Names left unchanged may be intentionally blank."));
      if(!step||!first)return;
      const chosen=step>0?(next||first):(prev||last);
      go(numberOf(chosen.pos),chosen.slot).then(()=>{
        if(!panel.isConnected||doc.cursor!==chosen.pos)return;
        const input=controls.querySelector('textarea[data-book-slot="'+chosen.slot+'"]');
        if(input){input.focus({preventScroll:true});input.scrollIntoView({block:"center"});}
      });
    }
    const panel=el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.find_text_and_check_unfinished_passages"],"Find text and check unfinished passages")),
      el("p",{},copy(saidGermanCopy["print-studio.search_source_and_target_text_counts_include_main_te"],"Search source and target text. Counts include main text fields with letters or numbers. Review image descriptions, readings and book details separately.")),
      scope&&field(copy(saidGermanCopy["print-studio.search_scope"],"Search scope"),scope),titles&&field(copy(saidGermanCopy["print-studio.headings_only"],"Headings only"),titles),mixed&&field(copy(saidGermanCopy["print-studio.only_partially_filled_paragraphs"],"Only partially filled paragraphs"),mixed),
      bar(field(copy(saidGermanCopy["print-studio.find_in_book"],"Find in book"),query),field(copy(saidGermanCopy["print-studio.only_entries_with_blank_target_fields"],"Only entries with blank target fields"),onlyOpen)),
      bar(button(copy(saidGermanCopy["print-studio.previous_match"],"Previous match"),()=>scan(-1)),button(copy(saidGermanCopy["print-studio.next_match"],"Next match"),()=>scan(1)),button(copy(saidGermanCopy["print-studio.check_progress"],"Check progress"),()=>scan(0))),result);
    if(doc.epub){
      scope.onchange=mixed.onchange=()=>scan(0);
      if(titles)titles.onchange=()=>scan(0);
      const hints=el("div");
      const inspect=(start=0)=>run(async()=>{
        await save();
        const {items,total}=await api("spacing",{...identity(),start});
        hints.replaceChildren(el("p",{},()=>tr(total+(total===1?saidGermanCopy["print-studio.label_4"]:saidGermanCopy["print-studio.label_5"])+saidGermanCopy["print-studio.label_6"],"Possible joined words across formatting boundaries · "+total+". Check paragraph markers. Search again after edits.")));
        for(const item of items){
          hints.append(bar(item.path+" · "+item.left+" | "+item.right,
            button(()=>tr(saidGermanCopy["print-studio.go_to_line_"],"Go to line ")+numberOf(item.cursor)+tr(saidGermanCopy["print-studio._field_"]," · Field ")+(item.slot+1),()=>go(numberOf(item.cursor),0,item.slot))));
        }
        hints.append(bar(start>0&&button(copy(saidGermanCopy["print-studio.previous_suggestions"],"Previous suggestions"),()=>inspect(start-12)),
          start+items.length<total&&button(copy(saidGermanCopy["print-studio.more_suggestions"],"More suggestions"),()=>inspect(start+12))));
      });
      panel.append(button(copy(saidGermanCopy["print-studio.check_word_spacing"],"Check word spacing"),()=>inspect()),hints);
    }
    let refresh;
    panel.classList.add("print-search");
    panel.refreshCounts=()=>{
      if(!panel.open)return;
      clearTimeout(refresh);
      refresh=setTimeout(()=>{if(panel.isConnected&&panel.open)scan(0);},350);
    };
    panel.ontoggle=()=>{if(panel.open)scan(0);};
    onlyOpen.onchange=()=>scan(0);
    query.oninput=()=>{message(result,()=>tr(saidGermanCopy["print-studio.use_previous_match_or_next_match_to_search_"],"Use Previous match or Next match to search."));};
    query.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();scan(e.shiftKey?-1:1);}};
    return panel;
  }
  function pagedFields(items,title,render,group=null){
    const limit=12;
    if(items.length<=limit)return items.flatMap(render);
    const list=el("div");
    const page=el("select",{},Array.from({length:Math.ceil(items.length/limit)},(_,n)=>{
      const first=n*limit,last=Math.min(first+limit,items.length);
      return option(String(first),()=>(first+1)+tr(saidGermanCopy["print-studio._to_"]," to ")+last+tr(saidGermanCopy["print-studio._of_"]," of ")+items.length);
    }));
    function refresh(){
      const offset=Number(page.value);
      list.replaceChildren(...items.slice(offset,offset+limit).flatMap((t,k)=>render(t,offset+k)));
    };
    if(group!==null)page.value=String(Math.floor((doc.resume?.[group]||0)/limit)*limit);
    page.onchange=()=>{
      if(group!==null){
        doc.resume??=[0,0];
        doc.resume[group]=Number(page.value);
        change();
      }
      refresh();
    };
    refresh();
    return [field(title,page),list];
  }
  function bookInputs(i,parts,source,label){
    const saved=doc.edits[i];
    const values=Array.isArray(saved)?saved.slice():parts.map(()=>saved||"");
    const result=el("p",{},translated(i,source));
    const inputs=pagedFields(parts,copy(saidGermanCopy["print-studio.text_sections"],"Text sections"),([,text,,tag],j)=>{
      const input=el("textarea",{rows:Math.min(8,2+Math.floor(text.length/70)),value:values[j],placeholder:text});
      if(typeof i==="number")input.dataset.bookSlot=j;
      if(tag==="document-title")input.maxLength=4096;
      input.oninput=()=>{
        values[j]=input.value;
        if(values.some(Boolean)) doc.edits[i]=values; else delete doc.edits[i];
        result.textContent=translated(i,source);change();
      };
      return field(parts.length===1?label:()=>read(label)+" "+(j+1)+" · "+tag+" · "+text,input);
    },typeof i==="number"?0:null);
    return [...inputs,el("strong",{},copy(saidGermanCopy["print-studio.in_book"],"In book")),result];
  }
  function artworkControls(){
    async function switchTo(next){
      await list(next.id);
      await open(next);
    }
    if(doc.parent){
      const bookVersion=versions.get(doc.parent);
      const panel=el("div",{className:"print-image-uses"});
      let scope=null;
      async function loadUses(){
        const info=await api("image_uses",{id:doc.parent,version:bookVersion,path:doc.resource});
        const mode=el("select",{},option("all",info.jpeg?copy(saidGermanCopy["print-studio.all_direct_references"],"All direct references"):copy(saidGermanCopy["print-studio.replace_image_file_everywhere"],"Replace image file everywhere")));
        const marks=[];
        if(info.items.length)mode.append(option("selected",copy(saidGermanCopy["print-studio.selected_references_only"],"Selected references only")));
        const list=el("div");
        const counts=new Map();
        for(const item of info.items){
          const n=(counts.get(item.chapter)||0)+1;
          counts.set(item.chapter,n);
          const box=el("input",{type:"checkbox",checked:!!info.selected?.includes(item.id)});
          marks.push([item.id,box]);
          list.append(field(()=>item.chapter+tr(saidGermanCopy["print-studio._occurrence_"]," · Occurrence ")+n,box));
          if(item.description)list.append(el("p",{},"Original · "+item.description));
        }
        // Replacing a PNG resource can also change covers and CSS backgrounds.
        const chooseScope=!info.jpeg||info.total>1;
        if(chooseScope&&!info.selected)mode.prepend(option("",copy(saidGermanCopy["print-studio.choose_where_to_apply"],"Choose where to apply")));
        mode.value=info.selected?"selected":chooseScope?"":"all";
        const cover=el("input",{type:"checkbox",checked:info.cover_selected});
        const coverField=el("div",{},field(copy(saidGermanCopy["print-studio.also_use_as_library_cover"],"Also use as library cover"),cover));
        mode.onchange=()=>{
          list.hidden=mode.value!=="selected";
          coverField.hidden=!info.cover||!mode.value||(!info.jpeg&&mode.value==="all");
        };
        mode.onchange();
        panel.replaceChildren(el("p",{},()=>tr(saidGermanCopy["print-studio.direct_image_references_in_chapters_"],"Direct image references in chapters · ")+info.total+". "+
          (info.total>512?tr(saidGermanCopy["print-studio.select_individual_references_up_to_a_total_of_512_"],"Select individual references up to a total of 512. "):"")+
          (info.jpeg?tr(saidGermanCopy["print-studio.jpeg_backgrounds_and_alternative_sources_stay_unchan"],"JPEG backgrounds and alternative sources stay unchanged."):
            tr(saidGermanCopy["print-studio.replacing_the_file_everywhere_also_changes_backgroun"],"Replacing the file everywhere also changes backgrounds and covers that use it."))),
          field(copy(saidGermanCopy["print-studio.apply_image_to"],"Apply image to"),mode),coverField,list);
        scope=()=>{
          if(!mode.value)throw Error(tr(saidGermanCopy["print-studio.choose_where_to_apply_the_image_first_"],"Choose where to apply the image first."));
          const applyCover=!coverField.hidden&&cover.checked;
          if(mode.value==="all")return {uses:null,cover:applyCover};
          const chosen=marks.filter(([,box])=>box.checked).map(([id])=>id);
          if(!chosen.length)throw Error(tr(saidGermanCopy["print-studio.select_at_least_one_image_reference_"],"Select at least one image reference."));
          return {uses:chosen,cover:applyCover};
        };
        return chooseScope||!!info.selected||info.cover;
      }
      return el("div",{},el("p",{},"EPUB · ",doc.resource,copy(saidGermanCopy["print-studio._changes_stay_in_the_image_draft_until_you_apply_the"]," · Changes stay in the image draft until you apply them to the book.")),
        panel,bar(button(copy(saidGermanCopy["print-studio.review_image_references"],"Review image references"),()=>run(async()=>{
          if(!scope)await loadUses();
          panel.scrollIntoView({block:"center"});
        })),button(copy(saidGermanCopy["print-studio.apply_to_book"],"Apply to book"),()=>run(async()=>{
          if(!confirmApplied(true))return;
          await save();
          if(!scope&&await loadUses()){
            panel.scrollIntoView({block:"center"});
            message(status,copy(saidGermanCopy["print-studio.review_the_references_and_apply_the_image_again_"],"Review the references and apply the image again."));
            return;
          }
          const book=await api("use_image",{...identity(),bookVersion,...scope()});
          await switchTo(book);
          message(status,()=>tr(saidGermanCopy["print-studio.image_applied_to_epub_export_"],"Image applied to EPUB export."));
        })),button(copy(saidGermanCopy["print-studio.back_to_book"],"Back to book"),()=>run(async()=>{
          await save();
          await switchTo(await api("open",{id:doc.parent}));
        }))));
    }
    const paths=doc.art_order||Object.keys(doc.artwork||{});
    if(!paths.length)return null;
    const select=el("select",{},paths.map(path=>option(path,()=>path+(doc.replacements?.[path]?(doc.replacements[path].version?tr(saidGermanCopy["print-studio._applied_version_"]," · applied · Version ")+doc.replacements[path].version:tr(saidGermanCopy["print-studio._saved_version"]," · saved version"))+(doc.replacements[path].uses?tr(saidGermanCopy["print-studio._selected_references_"]," · selected references ")+doc.replacements[path].uses.length:""):tr(" · Original"," · Original")))));
    const reset=button(copy(saidGermanCopy["print-studio.use_original_in_book"],"Use original in book"),()=>run(async()=>{
      await save();
      await switchTo(await api("original_image",{...identity(),path:select.value}));
    }));
    const view=el("div");
    const inspect=button(copy(saidGermanCopy["print-studio.show_book_image"],"Show book image"),()=>run(async()=>{
      await save();
      const {blob}=await api("book_image",{...identity(),path:select.value});
      const bitmap=await createImageBitmap(blob,{imageOrientation:"none"});
      const canvas=el("canvas",{width:bitmap.width,height:bitmap.height,"aria-label":copy(saidGermanCopy["print-studio.image_in_export"],"Image in export")});
      canvas.getContext("2d").drawImage(bitmap,0,0);
      bitmap.close();
      view.replaceChildren(canvas);
    }));
    select.onchange=()=>{view.replaceChildren();reset.disabled=!doc.replacements?.[select.value];};
    select.onchange();
    return el("details",{open:!Object.keys(doc.epub).length},el("summary",{},()=>tr(saidGermanCopy["print-studio.edit_book_images_"],"Edit book images (")+paths.length+")"),
      el("p",{},copy(saidGermanCopy["print-studio.select_individual_references_in_the_image_draft_this"],"Select individual references in the image draft. This adds a PNG to the book. The image view shows the applied version. Check where it appears in the chapter preview.")),
      bar(field(copy(saidGermanCopy["print-studio.book_image"],"Book image"),select),inspect,button(copy(saidGermanCopy["print-studio.open_image_draft"],"Open image draft"),()=>run(async()=>{
        await save();
        await switchTo(await api("illustration",{...identity(),path:select.value}));
      })),reset),view);
  }
  function chapterLanguages(){
    const items=Object.entries(doc.supplement||{}).filter(([key])=>key.startsWith("lang-"));
    if(!items.length)return null;
    const source=el("select",{},option("",copy(saidGermanCopy["print-studio.all_language_entries"],"All language entries")),
      Array.from(new Set(items.flatMap(([,v])=>v.languages.length?v.languages:["#missing"])),v=>option(v,v==="#missing"?copy(saidGermanCopy["print-studio.no_document_language"],"No document language"):v)));
    const target=el("input",{type:"text",placeholder:"de-DE",maxLength:128});
    const rows=el("div",{className:"chapter-languages"}),note=el("p",{"aria-live":"polite"});
    let shown=[];
    function refresh(){
      shown=[];
      rows.replaceChildren();
      for(const [key,line] of items){
        const tags=Array.from(new Set(line.languages));
        if(source.value&&!(tags.length?tags:["#missing"]).includes(source.value))continue;
        const mark=el("input",{type:"checkbox"});
        const saved=doc.edits[key]?.[0];
        const conflict=tags.length>1;
        const scope=()=>line.scope==="html"?tr(saidGermanCopy["print-studio.document"],"Document"):tr(saidGermanCopy["print-studio.body"],"Body");
        rows.append(el("label",{},mark,()=>line.path+" · "+scope()+" · "+(conflict?tr(saidGermanCopy["print-studio.conflict_"],"Conflict "):"")+(tags.length?tags.join(" / "):tr(saidGermanCopy["print-studio.missing"],"missing"))+(saved?" → "+saved:"")));
        shown.push({mark,key,conflict,saved});
      }
      const count=shown.length; message(note,()=>tr(count===1?saidGermanCopy["print-studio.label_7"]:count+saidGermanCopy["print-studio.label_8"],"Visible entries · "+count));
    }
    function apply(clear){
      const selected=shown.filter(item=>item.mark.checked);
      if(!selected.length){message(note,copy(saidGermanCopy["print-studio.select_the_entries_first_"],"Select the entries first."));return;}
      const tag=target.value.trim();
      if(!clear&&!/^[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*$/.test(tag)){
        message(note,copy(saidGermanCopy["print-studio.enter_a_language_code_such_as_de_or_de_de_"],"Enter a language code such as de or de-DE."));return;
      }
      for(const {key} of selected){
        if(clear)delete doc.edits[key];
        else doc.edits[key]=[tag];
      }
      change();refresh();
      message(note,()=>clear?tr(selected.length===1?saidGermanCopy["print-studio.label_9"]:selected.length+saidGermanCopy["print-studio.label_10"],"Reset entries · "+selected.length):tr((selected.length===1?saidGermanCopy["print-studio.label_11"]:selected.length+saidGermanCopy["print-studio.label_12"])+saidGermanCopy["print-studio.label_13"]+tag+saidGermanCopy["print-studio.label_14"],"Set "+selected.length+" entries to "+tag));
    }
    source.onchange=refresh;
    refresh();
    return el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.chapter_and_navigation_languages"],"Chapter and navigation languages")),
      el("p",{},copy(saidGermanCopy["print-studio.choose_the_source_language_and_select_matching_chapt"],"Choose the source language and select matching chapters. A separate body language takes precedence. Quotes and book language stay unchanged.")),
      bar(field(copy(saidGermanCopy["print-studio.source_language_tag"],"Source language tag"),source),field(copy(saidGermanCopy["print-studio.new_chapter_language"],"New chapter language"),target)),
      button(copy(saidGermanCopy["print-studio.select_matches"],"Select matches"),()=>{
        if(!source.value){message(note,copy(saidGermanCopy["print-studio.select_a_source_language_first_"],"Select a source language first."));return;}
        for(const entry of shown)entry.mark.checked=!entry.conflict&&!entry.saved;
        const n=shown.filter(e=>e.mark.checked).length;
        message(note,()=>tr(n+saidGermanCopy["print-studio.label_15"],n+" selected. Review changed or conflicting entries individually."));
      }),rows,bar(button(copy(saidGermanCopy["print-studio.apply_language_to_selection"],"Apply language to selection"),()=>apply(false)),button(copy(saidGermanCopy["print-studio.reset_selection"],"Reset selection"),()=>apply(true))),note);
  }
  function bookDetails(){
    const attached=new Set(Object.values(doc.epub||{}).flatMap(line=>line.readings||[]));
    const items=Object.entries(doc.supplement||{}).filter(([key])=>!attached.has(key)&&!key.startsWith("lang-"));
    if(!items.length)return null;
    const panel=el("div");
    const source=parts=>parts.map(p=>p.slice(0,3).join("")).join("");
    const label=(key,parts)=>key.startsWith("metadata-")?(parts[0][3]==="language"?copy(saidGermanCopy["print-studio.book_language"],"Book language"):copy(saidGermanCopy["print-studio.book_title"],"Book title")):
      key.startsWith("document-title-")?copy(saidGermanCopy["print-studio.document_title"],"Document title"):key.startsWith("alt-")?copy(saidGermanCopy["print-studio.image_description"],"Image description"):key.startsWith("ruby-")?copy(saidGermanCopy["print-studio.reading_aid"],"Reading aid"):key.startsWith("ncx-")?"NCX":key.startsWith("graphic-")?copy(saidGermanCopy["print-studio.svg_lettering"],"SVG lettering"):copy("Navigation","Navigation");
    const choices=el("select",{},items.map(([k,line])=>option(k,()=>read(label(k,line.parts))+" · "+source(line.parts).slice(0,80))));
    function update(){
      const key=choices.value;
      const {parts,path}=doc.supplement[key];
      const text=source(parts);
      panel.replaceChildren(el("p",{},path+" · "+text),...bookInputs(key,parts,text,label(key,parts)));
    }
    choices.onchange=update;
    update();
    return el("details",{},el("summary",{},()=>tr(saidGermanCopy["print-studio.book_title_language_and_navigation"],"Book title, language and navigation")+(items.some(([key])=>key.startsWith("graphic-"))?tr(saidGermanCopy["print-studio._and_svg_lettering"]," and SVG lettering"):"")+(items.some(([key])=>key.startsWith("alt-"))?tr(saidGermanCopy["print-studio._image_descriptions"]," · Image descriptions"):"")),
      el("p",{},copy(saidGermanCopy["print-studio.only_edited_fields_will_be_replaced_use_language_cod"],"Only edited fields will be replaced. Use language codes such as de or de-DE. Check chapter languages separately.")),
      field(copy(saidGermanCopy["print-studio.book_detail"],"Book detail"),choices),panel);
  }
  function inlinePreview(parts,values){
    const supported=new Set(["em","strong","i","b","sup","sub","small","u","s"]);
    const preview=el("span");
    parts.forEach(([before,source,after,tag],i)=>{
      const text=values[i]||source;
      const node=el(supported.has(tag)?tag:"span",{title:(i+1)+" · "+tag},text);
      if(tag==="a")node.className="print-link-text";
      preview.append(before,node,after);
    });
    return preview;
  }
  function editParagraph(proposal=""){
    if(typeof proposal!=="string")proposal="";
    run(async()=>{
      await save();
      const entry=identity();
      const content=await api("paragraph",entry);
      const input=el("textarea",{rows:9,value:content.draft,spellcheck:false});
      const preview=el("pre");
      const info=el("p",{role:"status"});
      const gaps=el("div");
      const apply=button(copy(saidGermanCopy["print-studio.save_paragraph"],"Save paragraph"),()=>verify(true),{disabled:true});
      const check=button(copy(saidGermanCopy["print-studio.check_markers"],"Check markers"),()=>verify(false));
      const cancel=button(copy(saidGermanCopy["print-studio.close"],"Close"),()=>dialog.close());
      const split=el("div");
      const sentence=el("textarea",{rows:4,value:proposal});
      const align=button(copy(saidGermanCopy["print-studio.map_sentence"],"Map sentence"),()=>verify(false,true));
      const slots=content.phrases??[];
      const selections=slots.map(()=>null);
      const marked=el("div");
      const range=()=>{
        const {selectionStart:a,selectionEnd:b}=sentence;
        return a===b?null:[a,b].map(n=>[...sentence.value.slice(0,n)].length);
      };
      function describeSlot(index){
        const part=doc.epub[doc.cursor].parts[index];
        const kind={em:tr(saidGermanCopy["print-studio.emphasis"],"Emphasis"),i:tr(saidGermanCopy["print-studio.italic"],"Italic"),strong:tr(saidGermanCopy["print-studio.strong_emphasis"],"Strong emphasis"),b:tr(saidGermanCopy["print-studio.bold"],"Bold"),u:tr(saidGermanCopy["print-studio.underline"],"Underline"),s:tr(saidGermanCopy["print-studio.strikethrough"],"Strikethrough"),a:"Link"};
        return (index+1)+" · "+kind[part[3]]+" · "+part[1];
      }
      function showMarks(){
        const letters=[...sentence.value];
        marked.replaceChildren(...slots.map((index,j)=>{
          const bounds=selections[j];
          const line=el("div",{},el("strong",{},describeSlot(index))," → ");
          if(!bounds)line.append(tr(saidGermanCopy["print-studio.find_matching_text"],"Find matching text"));
          else{
            const [a,b]=bounds;
            line.append(a>18?"…":"",letters.slice(Math.max(0,a-18),a).join(""),
              el("mark",{},letters.slice(a,b).join("")),letters.slice(b,b+18).join(""),letters.length>b+18?"…":"");
          }
          return line;
        }));
      }
      let pick;
      if(slots.length>1){
        pick=el("select",{},slots.map((index,j)=>option(String(j),describeSlot(index))));
        const assign=button(copy(saidGermanCopy["print-studio.assign_selection"],"Assign selection"),()=>{
          if(sentence.disabled)return;
          const bounds=range();
          if(!bounds){message(info,()=>tr(saidGermanCopy["print-studio.select_words_in_the_translation_first_"],"Select words in the translation first."));sentence.focus();return;}
          selections[Number(pick.value)]=bounds;
          input.oninput();showMarks();
          if(pick.selectedIndex+1<slots.length)pick.selectedIndex++;
          sentence.focus({preventScroll:true});
        });
        const clear=button(copy(saidGermanCopy["print-studio.clear_selection"],"Clear selection"),()=>{
          if(sentence.disabled)return;
          selections[Number(pick.value)]=null;
          input.oninput();showMarks();
        });
        split.append(el("p",{},copy(saidGermanCopy["print-studio.choose_a_part_and_assign_the_selected_words_unique_u"],"Choose a part and assign the selected words. Unique unchanged phrases can be found automatically. Editing the sentence clears all selections.")),
          field(copy(saidGermanCopy["print-studio.formatted_part"],"Formatted part"),pick),field(copy(saidGermanCopy["print-studio.translated_sentence_without_numbers"],"Translated sentence without numbers"),sentence),bar(assign,clear),marked,align);
        showMarks();
      }else if(content.phrase!=null){
        const part=doc.epub[doc.cursor].parts[content.phrase];
        split.append(el("p",{},()=>tr(saidGermanCopy["print-studio.label_16"]+part[1]+saidGermanCopy["print-studio.label_17"]+part[3]+saidGermanCopy["print-studio.label_18"],"Select the translation of “"+part[1]+"” ("+part[3]+"). With no selection, SAID looks for unchanged text. Mapping replaces the numbered draft.")),
          field(copy(saidGermanCopy["print-studio.translated_sentence_without_numbers"],"Translated sentence without numbers"),sentence),align);
      }else if(proposal){
        sentence.readOnly=true;
        split.append(field(copy(saidGermanCopy["print-studio.suggested_translation"],"Suggested translation"),sentence));
      }
      const dialog=el("dialog",{"aria-label":copy(saidGermanCopy["print-studio.edit_paragraph"],"Edit paragraph"),className:"print-paragraph"},
        el("h3",{},copy(saidGermanCopy["print-studio.edit_paragraph"],"Edit paragraph")),el("p",{},inlinePreview(doc.epub[doc.cursor].parts,[])),split,
        el("p",{},copy(saidGermanCopy["print-studio.each_number_starts_a_text_field_keep_all_numbers_in_"],"Each number starts a text field. Keep all numbers in order. Original spacing is preserved. Review before saving.")),
        field(copy(saidGermanCopy["print-studio.numbered_paragraph"],"Numbered paragraph"),input),bar(check,apply,cancel),info,preview,gaps);
      let verified=null;
      input.oninput=()=>{verified=null;apply.disabled=true;preview.replaceChildren();gaps.replaceChildren();message(info,()=>tr(saidGermanCopy["print-studio.not_checked_yet_"],"Not checked yet."));};
      sentence.oninput=()=>{input.oninput();if(pick){selections.fill(null);pick.selectedIndex=0;showMarks();}};
      async function verify(commit,fromSentence=false){
        let draft=input.value;
        const request={...entry,draft,apply:commit};
        if(fromSentence){
          delete request.draft;
          request.sentence=sentence.value;
          request.selection=slots.length>1?selections.slice():range();
          input.oninput();
        }
        if(commit&&verified!==draft)return;
        align.disabled=sentence.disabled=check.disabled=cancel.disabled=input.disabled=apply.disabled=true;
        message(info,()=>tr(saidGermanCopy["print-studio.checking_"],"Checking …"));
        try{
          const answer=await api("paragraph",request);
          if(!dialog.isConnected)return;
          if(commit){
            dialog.close();
            await open(answer);
            message(status,()=>tr(saidGermanCopy["print-studio.paragraph_saved_version_"],"Paragraph saved · Version ")+answer.version);
            return;
          }
          if(fromSentence){
            if(answer.preview!==sentence.value)throw Error(tr(saidGermanCopy["print-studio.the_sentence_changed_check_again_"],"The sentence changed. Check again."));
            input.value=draft=answer.draft;
          }
          const formatted=inlinePreview(doc.epub[doc.cursor].parts,answer.values);
          if(formatted.textContent!==answer.preview)throw Error(tr(saidGermanCopy["print-studio.text_comparison_failed_"],"Text comparison failed."));
          preview.replaceChildren(formatted);
          gaps.replaceChildren();
          for(const hint of answer.spacing||[]){
            const marker="⟦"+(hint.boundary+1)+"⟧";
            const insert=button(hint.space===" "?copy(saidGermanCopy["print-studio.suggest_space"],"Suggest space"):copy(saidGermanCopy["print-studio.suggest_non_breaking_space"],"Suggest non-breaking space"),()=>{
              if(input.disabled||input.value!==draft)return;
              const offset=draft.indexOf(marker)+(hint.append?0:marker.length);
              input.setRangeText(hint.space,offset,offset,"end");
              input.oninput();verify(false);
            });
            gaps.append(el("p",{},()=>tr(saidGermanCopy["print-studio.check_spacing_"],"Check spacing · ")+hint.left+" | "+hint.right),insert);
          }
          verified=draft;
          message(info,()=>answer.changed+(answer.changed===1?tr(saidGermanCopy["print-studio._text_segment"]," text segment"):tr(saidGermanCopy["print-studio._text_segments"]," text segments"))+tr(saidGermanCopy["print-studio._changed_check_the_preview_without_markers_"]," changed. Check the preview without markers."));
          apply.disabled=!answer.changed;
        }catch(error){showError(info,error);}
        finally{align.disabled=sentence.disabled=check.disabled=cancel.disabled=input.disabled=false;}
        if(fromSentence)info.scrollIntoView({block:"center"});
      }
      dialog.oncancel=e=>{if(input.disabled)e.preventDefault();};
      dialog.onclose=()=>dialog.remove();
      controls.append(dialog);
      dialog.showModal();
    });
  }
  function headingReview(all=false){
    const area=el("div");
    let marks=[];
    function load(next=0){
      if(all&&marks.some(([box])=>box.checked)&&!confirm(tr(saidGermanCopy["print-studio.discard_the_selections_on_this_page_"],"Discard the selections on this page?")))return;
      return run(async()=>{
        // Keep the selection for a failed read without exposing old checked
        // boxes as if they were the result of the new search.
        const previous=Array.from(area.childNodes);
        const selection=marks;
        area.replaceChildren();
        try{await loadPage(next);}
        catch(error){
          marks=selection;
          area.replaceChildren(...previous);
          throw error;
        }
      });
    }
    async function loadPage(start){
        await save();
        const state=revision;
        const data=await api("navigation_review",{...identity(),start:all?start:undefined});
        if(state!==revision||!area.isConnected)return;
        marks=[];
        area.replaceChildren();
        const groups=all?data.groups:[data];
        if(!groups.length||(!all&&!groups[0].items.length)){
          area.textContent=tr(saidGermanCopy["print-studio.no_matching_differences_found_check_the_translation_"],"No matching differences found. Check the translation and link destinations.");return;
        }
        const labels={edited:tr(saidGermanCopy["print-studio.already_edited"],"Already edited"),different:tr(saidGermanCopy["print-studio.different_source_text"],"Different source text"),format:tr(saidGermanCopy["print-studio.multiple_text_fields"],"Multiple text fields"),pending:tr(saidGermanCopy["print-studio.mapping_pending"],"Mapping pending")};
        if(all)area.append(el("p",{},tr(saidGermanCopy["print-studio.edited_headings_"],"Edited headings ")+(start+1)+tr(saidGermanCopy["print-studio._to_"]," to ")+(start+groups.length)+tr(saidGermanCopy["print-studio._of_"]," of ")+data.total),
          bar(start>0&&button(tr(saidGermanCopy["print-studio.previous_titles"],"Previous titles"),()=>load(Math.max(0,start-12))),
            start+groups.length<data.total&&button(tr(saidGermanCopy["print-studio.more_titles"],"More titles"),()=>load(start+groups.length))));
        const entries=el("div");
        let blocked=0;
        for(const {title,items,lines,original_lines,path,cursor} of groups){
          const group=all?el("details",{},el("summary",{},numberOf(cursor)+" · "+title+tr(saidGermanCopy["print-studio._entries_"]," · Entries ")+items.length),el("p",{},path)):el("div");
          if(!items.length)group.append(el("p",{},tr(saidGermanCopy["print-studio.no_matching_differences_check_other_references_manua"],"No matching differences. Check other references manually.")));
          if(lines>1)group.append(el("p",{},lines+tr(saidGermanCopy["print-studio._heading_lines_unchanged_"]," heading lines · unchanged ")+original_lines+tr(saidGermanCopy["print-studio._chapter_line_breaks_are_preserved_check_the_full_ti"],". Chapter line breaks are preserved. Check the full title.")));
          group.append(el("p",{},tr(saidGermanCopy["print-studio.new_heading_"],"New heading · ")+title));
          for(const item of items){
            const mark=el("input",{type:"checkbox",disabled:!!item.reason});
            const label=item.key.startsWith("document-title-")?tr(saidGermanCopy["print-studio.document_title"],"Document title"):item.table?tr(saidGermanCopy["print-studio.contents_table"],"Contents table"):item.key.startsWith("ncx-")?"NCX":"Navigation";
            group.append(field(label+" · "+item.value,mark),el("p",{},(labels[item.reason]?labels[item.reason]+" · ":"")+item.path+(item.href?" → "+item.href:tr(saidGermanCopy["print-studio._xhtml_head"]," · XHTML head"))));
            if(!item.reason)marks.push([mark,item.cells??[[item.key,title]]]);
            else blocked++;
          }
          entries.append(group);
        }
        const count=el("p",{role:"status"});
        const update=()=>{count.textContent=marks.filter(([box])=>box.checked).length+tr(saidGermanCopy["print-studio._of_"]," of ")+marks.length+tr(saidGermanCopy["print-studio._selected_"]," selected · ")+blocked+tr(saidGermanCopy["print-studio._protected"]," protected");};
        if(all){
          entries.onchange=update;
          update();
          area.append(count,bar(button(tr(saidGermanCopy["print-studio.select_all_matching_entries_on_this_page"],"Select all matching entries on this page"),()=>{for(const [box] of marks)box.checked=true;update();}),
            button(tr(saidGermanCopy["print-studio.clear_selection_2"],"Clear selection"),()=>{for(const [box] of marks)box.checked=false;update();})));
        }
        area.append(entries);
        if(marks.length)area.append(button(copy(saidGermanCopy["print-studio.apply_selected_titles"],"Apply selected titles"),()=>run(async()=>{
          if(state!==revision||!area.isConnected)throw Error(tr(saidGermanCopy["print-studio.draft_changed_find_linked_titles_again_"],"Draft changed. Find linked titles again."));
          const selected=marks.filter(([box])=>box.checked);
          if(!selected.length)throw Error(tr(saidGermanCopy["print-studio.select_a_title_first_"],"Select a title first."));
          const edits=structuredClone(doc.edits);
          const updates=new Map();
          for(const [,cells] of selected)for(const [key,value] of cells){
            if(updates.has(key)&&updates.get(key)!==value)throw Error(tr(saidGermanCopy["print-studio.conflicting_assignments_review_each_title_separately"],"Conflicting assignments. Review each title separately."));
            updates.set(key,value);
          }
          for(const [key,value] of updates)edits[key]=[value];
          await applyReviewed(edits);
          if(all){
            marks=[];
            area.replaceChildren();
            try{await loadPage(start);}
            catch{message(status,copy(saidGermanCopy["print-studio.titles_saved_reload_the_list_"],"Titles saved. Reload the list."));return;}
          }
          message(status,()=>tr(saidGermanCopy["print-studio.contents_titles_saved_"],"Contents titles saved · ")+selected.length);
        })));
    }
    const panel=el("details",{className:all?"print-title-list":"print-heading"},el("summary",{},all?tr(saidGermanCopy["print-studio.review_titles_throughout_the_book"],"Review titles throughout the book"):tr(saidGermanCopy["print-studio.review_heading_in_the_table_of_contents"],"Review heading in the table of contents")),
      el("p",{},(all?tr(saidGermanCopy["print-studio.twelve_edited_headings_per_page_"],"Twelve edited headings per page. "):"")+tr(saidGermanCopy["print-studio.up_to_64_differences_per_heading_across_document_tit"],"Up to 64 differences per heading across document titles, navigation, NCX and two-column contents tables. Only blank translations with matching source text and destinations can be filled.")),
      button(all?tr(saidGermanCopy["print-studio.find_edited_headings"],"Find edited headings"):tr(saidGermanCopy["print-studio.find_linked_titles"],"Find linked titles"),()=>load()),area);
    return panel;
  }
  function book(){
    const i=doc.cursor,s=doc.lines[i*2];
    if(doc.epub){
      const {parts}=doc.epub[i];
      syncChapter(editor.querySelector("select.book-chapters"));
      const source=el("textarea",{readOnly:true,rows:3,value:s});
      controls.replaceChildren(field(copy(saidGermanCopy["print-studio.source_text"],"Source text"),source),...(parts.length>1?[button(copy(saidGermanCopy["print-studio.edit_paragraph"],"Edit paragraph"),editParagraph)]:[]),...bookInputs(i,parts,s,copy(saidGermanCopy["print-studio.target_text"],"Target text")));
      if(doc.headings?doc.headings[i]:parts.some(p=>/^h[1-6]$/.test(p[3])))controls.append(headingReview());
      const notes=doc.epub[i].readings||[];
      if(notes.length){
        const hints=el("details",{},el("summary",{},()=>tr(saidGermanCopy["print-studio.reading_aids_"],"Reading aids · ")+notes.length),
          el("p",{},copy(saidGermanCopy["print-studio.furigana_and_other_readings_are_separate_from_the_ma"],"Furigana and other readings are separate from the main text. Leave fields blank to keep the original.")));
        hints.append(...pagedFields(notes,copy(saidGermanCopy["print-studio.readings"],"Readings"),(key,n)=>{
          const extra=doc.supplement[key],text=extra.parts[0][1];
          return bookInputs(key,extra.parts,text,()=>tr(saidGermanCopy["print-studio.reading_aid_"],"Reading aid ")+(n+1)+" · "+text);
        },1));
        controls.append(hints);
      }
      controls.append(translation(undefined,()=>controls.querySelector("textarea:not([readonly])")));
      if(doc.pending?.[i])controls.prepend(el("div",{},el("p",{},copy(saidGermanCopy["print-studio.distribute_the_earlier_translation_across_fields_"],"Distribute the earlier translation across fields · "),doc.pending[i]),
        button(copy(saidGermanCopy["print-studio.confirm_distribution"],"Confirm distribution"),()=>run(async()=>{
          await save();
          if(!doc.edits[i])throw Error(tr(saidGermanCopy["print-studio.fill_the_formatted_fields_first_"],"Fill the formatted fields first."));
          const updated=await api("confirm",identity());
          await open(updated);
        }))));
      controls.dir=doc.direction==="rtl"?"rtl":"ltr";
      controls.className=doc.direction==="vertical"?"print-vertical":"";
      return;
    }
    const target=el("textarea",{rows:5,value:doc.edits[i]??"",placeholder:copy(saidGermanCopy["print-studio.leave_blank_to_keep_the_source_text_"],"Leave blank to keep the source text.")});
    target.oninput=()=>{if(target.value) doc.edits[i]=target.value; else delete doc.edits[i];change();};
    controls.replaceChildren(field(copy(saidGermanCopy["print-studio.source_text"],"Source text"),el("textarea",{readOnly:true,rows:5,value:s})),field(copy(saidGermanCopy["print-studio.target_text"],"Target text"),target),translation(undefined,()=>target));
    controls.dir=doc.direction==="rtl"?"rtl":"ltr";
    controls.className=doc.direction==="vertical"?"print-vertical":"";
  }
  async function bitmap(action,layer="composite",trial){
    const data=await api(action,{...identity(),page:doc.cursor,layer,...(trial?{trial}:{})});
    return {bitmap:await createImageBitmap(data.blob,{imageOrientation:"from-image"}),report:data.report,blob:data.blob};
  }
  function drawComparison(view,source,overlay,percent,x=0,y=0){
    const ctx=view.getContext("2d");
    const width=Math.round(view.width*percent/100);
    ctx.clearRect(0,0,view.width,view.height);
    ctx.drawImage(source,x,y,view.width,view.height,0,0,view.width,view.height);
    if(width){
      ctx.clearRect(0,0,width,view.height);
      ctx.drawImage(overlay,x,y,width,view.height,0,0,width,view.height);
    }
  }

  function letteringComparison(original,translated){
    const left=translated.querySelector("canvas"),right=original.querySelector("canvas");
    const view=el("canvas",{width:right.width,height:right.height,
      "aria-label":copy(saidGermanCopy["print-studio.lettering_in_place"],"Lettering in place")});
    const slider=el("input",{type:"range",min:0,max:100,value:50});
    const position=el("small");
    function paint(value){
      slider.value=String(value);
      drawComparison(view,right,left,Number(slider.value));
      const text=slider.value+tr(saidGermanCopy["print-studio._translation"],"% translation");
      position.textContent=text;
      slider.setAttribute("aria-valuetext",text);
    }
    // Comparison is a view operation. The editor invalidates a proof on a draft input.
    slider.oninput=event=>{event.stopPropagation();paint(slider.value);};
    paint(50);
    return el("details",{className:"print-wipe"},
      el("summary",{},copy(saidGermanCopy["print-studio.compare_original_and_translation_in_place"],"Compare original and translation in place")),
      el("div",{className:"stack"},view,
        field(copy(saidGermanCopy["print-studio.reveal_translation_from_the_left"],"Reveal translation from the left"),slider),
        bar(button(copy("Original","Original"),()=>paint(0)),
          button(copy(saidGermanCopy["print-studio.half"],"Half"),()=>paint(50)),
          button(copy(saidGermanCopy["print-studio.target_text"],"Translation"),()=>paint(100)),position)));
  }

  async function preview(){
    await save();
    if(doc.pages.length){
      const page=doc.cursor, version=doc.version, draft=doc.id, owner=proof;
      const active=()=>owner===proof && draft===doc.id && version===doc.version && page===doc.cursor && !dirty;
      let {bitmap:result,report,blob}=await bitmap("preview");
      if(!active()){result.close();return;}
      proof.release?.();
      const view=el("canvas",{width:result.width,height:result.height,className:"print-comparison","aria-label":copy(saidGermanCopy["print-studio.comparison"],"Comparison")});
      const slider=el("input",{type:"range",min:0,max:100,value:100});
      const label=el("span");
      const layer=el("select",{},option("composite",copy(saidGermanCopy["print-studio.composite"],"Composite")),option("repair",copy(saidGermanCopy["print-studio.repaired_background"],"Repaired background")),option("lettering",copy(saidGermanCopy["print-studio.lettering_and_effects"],"Lettering and effects")));
      const details=el("p");
      const download=button(copy(saidGermanCopy["print-studio.download_png_layer"],"Download PNG layer"),()=>{
        if(!active()||!blob||report.layer!==layer.value||!download.isConnected||!confirmApplied())return;
        const filename="SAID-"+doc.id.slice(0,8)+"-v"+doc.version+"-p"+(doc.cursor+1)+"-"+report.layer+".png";
        downloadBlob(filename,blob);
        message(status,copy(saidGermanCopy["print-studio.requested_the_full_png_layer"],"Requested the full PNG layer"));
      });
      function updateLayer(){
        const ink=report.layer==="lettering";
        view.classList.toggle("print-alpha",ink);
        download.hidden=report.layer==="composite";
        message(details,()=>report.changed+(ink?tr(saidGermanCopy["print-studio._lettering_pixels_on_transparency"]," lettering pixels on transparency"):tr(saidGermanCopy["print-studio._pixels_changed"]," pixels changed"))+" · "+report.outside+tr(saidGermanCopy["print-studio._outside_masks_png_checked"]," outside masks · PNG checked")+
          (download.hidden?"":tr(saidGermanCopy["print-studio._only_regions_with_target_text_are_edited_the_downlo"]," · Only regions with target text are edited. The download covers the full page.")));
      }
      layer.onchange=()=>run(async()=>{
        const previous=report.layer;
        try{
          const next=await bitmap("preview",layer.value);
          if(!active()||!layer.isConnected){next.bitmap.close();return;}
          result.close();
          ({bitmap:result,report,blob}=next);
          updateLayer();compare();
          message(status,()=>layer.selectedOptions[0].textContent+" · Version "+version);
        }catch(error){layer.value=previous;throw error;}
      });
      const area=el("select",{},option("",copy(saidGermanCopy["print-studio.full_page"],"Full page")),
        rows().map((r,i)=>option(String(i),()=>tr(saidGermanCopy["print-studio.region_"],"Region ")+(i+1)+" · "+(r.target||r.source||"").slice(0,32))));
      let x=0,y=0;
      area.onchange=()=>{
        let right=result.width,bottom=result.height;
        x=y=0;
        if(area.value!==""){
          const r=rows()[Number(area.value)];
          const pad=Math.max(4,Math.round(Math.min(r.w,r.h)*0.2));
          x=Math.max(0,r.x-pad);y=Math.max(0,r.y-pad);
          right=Math.min(right,r.x+r.w+pad);bottom=Math.min(bottom,r.y+r.h+pad);
        }
        view.width=right-x;view.height=bottom-y;
        view.classList.toggle("print-detail",area.value!=="");
        compare();
      };
      function compare(){
        drawComparison(view,image,result,Number(slider.value),x,y);
        message(label,()=>slider.value+tr(saidGermanCopy["print-studio._preview"],"% preview"));
      }
      slider.oninput=compare;
      updateLayer();compare();
      proof.replaceChildren(bar(field(copy(saidGermanCopy["print-studio.preview_layer"],"Preview layer"),layer),field(copy(saidGermanCopy["print-studio.image_area"],"Image area"),area),field(copy(saidGermanCopy["print-studio.original_and_preview"],"Original and preview"),slider),label,download),view,details);
      proof.release=()=>{result.close();blob=null;proof.release=null;};
    }else{
      const text=doc.lines.map((s,i)=>i%2?s:translated(i/2,s)).join("");
      proof.replaceChildren(el("pre",{dir:controls.dir,className:controls.className},text));
    }
    proof.hidden=false;
    proof.scrollIntoView({block:"nearest"});
    message(status,()=>tr(saidGermanCopy["print-studio.preview_version_"],"Preview · Version ")+doc.version);
  }
  const rows=()=>doc.edits[doc.cursor]??=[];
  function paint(box){
    const ctx=canvas.getContext("2d");
    ctx.clearRect(0,0,canvas.width,canvas.height);
    ctx.drawImage(image,0,0);
    ctx.lineWidth=Math.max(2,image.width/350);
    [...rows(),box].forEach((r,i)=>{
      if(!r)return;
      if(i===selected&&r.background==="pattern"){
        const {x,y,w,h,period:p=32,sample="bottom"}=r;
        const band={top:[x,y-p,w,p],bottom:[x,y+h,w,p],left:[x-p,y,p,h],right:[x+w,y,p,h]}[sample];
        ctx.strokeStyle="#00ce8d";ctx.strokeRect(...band);
      }
      ctx.strokeStyle=i===selected?"#ff752e":"#0086c4";
      outline(ctx,r);
    });
    if(points){
      ctx.beginPath();ctx.strokeStyle="#ff5026";ctx.fillStyle="#ff5026";
      for(const [x,y] of points){
        ctx.lineTo(x,y);const d=ctx.lineWidth*2;
        ctx.fillRect(x-d,y-d,2*d,2*d);
      }
      ctx.stroke();
    }
  }
  function region(r){
    if(rows().length>=80){message(status,()=>tr(saidGermanCopy["print-studio.up_to_80_regions_per_page_"],"Up to 80 regions per page."));return;}
    rows().push({source:"",target:"",...(doc.direction==="rtl"?{font:"source"}:{}),flow:doc.direction,ink:"#161616",paper:"#ffffff",...r});
    selected=rows().length-1;change();fields();
  }
  function strokeEditor(row,background){
    const area=el("div");
    const over=el("input",{type:"checkbox",checked:!!row.overprint});
    const start=button(copy(saidGermanCopy["print-studio.select_strokes"],"Select strokes"),()=>requestMask(row.strokes));
    const panel=el("div",{},start,area);
    function requestMask(points,toggle,interior=false){
      run(async()=>{
        await save();
        message(status,()=>tr(saidGermanCopy["print-studio.separating_ink_"],"Separating ink …"));
        const {blob,report}=await api("strokes",{...identity(),index:selected,points,toggle,interior});
        const bmp=await createImageBitmap(blob);
        const view=el("canvas",{width:bmp.width,height:bmp.height,className:"print-strokes","aria-label":copy(saidGermanCopy["print-studio.stroke_selection"],"Stroke selection")});
        view.getContext("2d").drawImage(bmp,0,0);
        bmp.close();
        const next=report.points;
        view.onclick=e=>{
          const rect=view.getBoundingClientRect();
          const x=Math.floor((e.clientX-rect.left)*view.width/rect.width);
          const y=Math.floor((e.clientY-rect.top)*view.height/rect.height);
          if(x>=0&&y>=0&&x<view.width&&y<view.height)requestMask(next,[x,y]);
        };
        const accept=button(copy(saidGermanCopy["print-studio.apply_strokes"],"Apply strokes"),()=>{
          delete row.repair_lines;
          row.strokes=next;
          row.background="strokes";
          row.overprint=over.checked;
          change();fields();
        });
        accept.disabled=!next.length;
        const edgeNote=report.edge_selected?()=>tr(saidGermanCopy["print-studio.selected_edge_components_"],"Selected edge components · ")+report.edge_selected+tr(saidGermanCopy["print-studio._check_for_clipped_artwork_"],". Check for clipped artwork."):report.interior?()=>tr(saidGermanCopy["print-studio.edge_components_excluded_"],"Edge components excluded · ")+report.edge_count+tr(saidGermanCopy["print-studio._connected_letters_may_be_missing_tap_to_add_individ"],". Connected letters may be missing. Tap to add individual parts."):"";
        area.replaceChildren(...(edgeNote?[el("p",{},edgeNote)]:[]),...(report.dense?[el("p",{role:"alert"},copy(saidGermanCopy["print-studio.nearly_the_entire_area_has_contrast_check_the_fill_c"],"Nearly the entire area has contrast. Check the fill color or measure the style. You can select individual parts manually."))]:[]),el("p",{},()=>tr(saidGermanCopy["print-studio.selected_parts_"],"Selected parts · ")+next.length+tr(saidGermanCopy["print-studio._orange_areas_will_be_replaced_by_the_selected_fill_"]," · Orange areas will be replaced by the selected fill color. Tap strokes to toggle them. Check adjacent lines too.")),view,
          field(copy(saidGermanCopy["print-studio.allow_new_lettering_to_overlap_the_remaining_artwork"],"Allow new lettering to overlap the remaining artwork"),over),
          bar(accept,button(copy(saidGermanCopy["print-studio.clear_selection_3"],"Clear selection"),()=>requestMask([])),button(copy(saidGermanCopy["print-studio.detect_again"],"Detect again"),()=>requestMask()),button(copy(saidGermanCopy["print-studio.exclude_edge_components"],"Exclude edge components"),()=>requestMask(undefined,undefined,true)),button(copy(saidGermanCopy["print-studio.cancel"],"Cancel"),()=>area.replaceChildren(...(report.dense?[el("p",{role:"alert"},copy(saidGermanCopy["print-studio.nearly_the_entire_area_has_contrast_check_the_fill_c"],"Nearly the entire area has contrast. Check the fill color or measure the style. You can select individual parts manually."))]:[]),))));
        message(status,()=>tr(saidGermanCopy["print-studio.review_stroke_selection_not_applied_yet"],"Review stroke selection · not applied yet"));
      });
    }
    function clear(){
      area.replaceChildren();
      delete row.repair_lines;delete row.strokes;delete row.overprint;over.checked=false;
      if(row.background==="strokes")row.background=background.value="overlay";
      background.querySelector("option[value=strokes]")?.remove();
    }
    return {panel,clear};
  }
  // Page offsets account for covers and inserts. Remember only during this session.
  const editions=new Map();
  function editionPanel(){
    const saved=editions.get(doc.id);
    const output=el("div"),review=el("div");
    const donor=el("select",{"aria-label":copy(saidGermanCopy["print-studio.german_edition"],"German edition")});
    const page=el("input",{type:"number",min:1,value:Math.max(1,doc.cursor+1+(saved?.offset??0))});
    const source=el("select",{"aria-label":copy(saidGermanCopy["print-studio.text_in_german_edition"],"Text in German edition")},option("source",copy(saidGermanCopy["print-studio.german_source_from_scan"],"German source from scan")),
      option("target",copy(saidGermanCopy["print-studio.german_translation_from_project"],"German translation from project")));
    source.value=saved?.field??"source";
    const mirror=el("input",{type:"checkbox",checked:saved?.mirror??false});
    const wrap=el("input",{type:"checkbox",checked:true});
    const reset=()=>{output.replaceChildren();review.replaceChildren();paint();};
    for(const input of [donor,page,source,mirror,wrap])input.addEventListener("input",reset);
    const refresh=async()=>{
      reset();
      const {items}=await api("list");
      donor.replaceChildren(...items.filter(item=>item.id!==doc.id).map(item=>
        option(item.id,item.name+" · "+item.id.slice(0,6))));
      if(saved&&items.some(item=>item.id===saved.id))donor.value=saved.id;
      if(!donor.value)message(output,copy(saidGermanCopy["print-studio.import_the_other_edition_first_"],"Import the other edition first."));
    };
    const compare=button(copy(saidGermanCopy["print-studio.match_bubbles"],"Match bubbles"),()=>run(async()=>{
      reset();
      await save();
      if(!donor.value||!page.checkValidity()||!page.value)throw Error(tr(saidGermanCopy["print-studio.select_an_edition_and_page_"],"Select an edition and page."));
      const other=await api("open",{id:donor.value});
      const p=Number(page.value)-1;
      if(!Number.isInteger(p)||p<0||p>=other.pages.length)throw Error(tr(saidGermanCopy["print-studio.select_an_image_project_and_a_valid_page_"],"Select an image project and a valid page."));
      if(drafts.has(other.id))throw Error(tr(saidGermanCopy["print-studio.save_the_german_draft_first_"],"Save the German draft first."));
      const args={...identity(),page:doc.cursor,donor:other.id,donorVersion:other.version,
        donorPage:p,field:source.value,mirror:mirror.checked,wrap:wrap.checked};
      const current=revision;
      const valid=()=>panel.isConnected&&doc.id===args.id&&doc.cursor===args.page&&
        doc.version===args.version&&revision===current&&!dirty;
      const stale=()=>Error(tr(saidGermanCopy["print-studio.page_changed_match_again_"],"Page changed. Match again."));
      const match=await api("edition_match",args);
      if(!valid())throw stale();
      if(!match.available.length||!match.texts.some(t=>t.trim())){
        message(output,copy(saidGermanCopy["print-studio.prepare_empty_regions_on_the_color_page_and_german_t"],
          "Prepare empty regions on the color page and German text on the selected page. Check the source or translation field."));
        return;
      }
      editions.set(doc.id,{id:other.id,field:args.field,mirror:args.mirror,offset:p-doc.cursor});
      const data=await api("page",{id:other.id,version:other.version,page:p});
      const sheet=await createImageBitmap(data.blob,{imageOrientation:"from-image"});
      const scale=Math.min(1,900/sheet.width,1200/sheet.height);
      const thumb=el("canvas",{width:Math.max(1,Math.round(sheet.width*scale)),height:Math.max(1,Math.round(sheet.height*scale)),
        className:"print-detail","aria-label":copy(saidGermanCopy["print-studio.german_page"],"German page")});
      const ctx=thumb.getContext("2d");
      try{ctx.drawImage(sheet,0,0,thumb.width,thumb.height);}finally{sheet.close();}
      if(!valid())throw stale();
      const marks=other.edits[p]||[];
      const automatic=new Map(match.pairs);
      const choices=[];
      const closeup=el("div",{className:"print-faces"});
      function detail(bitmap,r,label,ratio){
        const zoom=Math.min(1,540/r.w,360/r.h);
        const tile=el("canvas",{width:Math.max(1,Math.round(zoom*r.w)),height:Math.max(1,Math.round(zoom*r.h)),"aria-label":label});
        tile.getContext("2d").drawImage(bitmap,r.x*ratio,r.y*ratio,r.w*ratio,r.h*ratio,0,0,tile.width,tile.height);
        return el("div",{},tile,label);
      }
      const mark=(i,k)=>{
        paint();
        const active=rows()[i];
        const pageCtx=canvas.getContext("2d");
        pageCtx.strokeStyle="#b31d75";outline(pageCtx,active);
        const r=marks[k];
        closeup.replaceChildren(detail(image,active,copy(saidGermanCopy["print-studio.color_page"],"Color page"),1));
        if(!r)return;
        closeup.append(detail(thumb,r,copy(saidGermanCopy["print-studio.german_edition"],"German edition"),scale));
        const x=r.x*scale,y=r.y*scale;
        ctx.strokeStyle="#ff752e";ctx.lineWidth=3;
        ctx.strokeRect(x,y,r.w*scale,r.h*scale);
      };
      const base=ctx.getImageData(0,0,thumb.width,thumb.height);
      const label=k=>args.field==="source"&&marks[k].confidence!=null?
        " · OCR "+Math.round(marks[k].confidence*100)+" %":"";
      const panelRows=match.available.map(i=>{
        const pick=el("select",{"aria-label":()=>tr(saidGermanCopy["print-studio.german_text_for_region_"],"German text for region ")+(i+1)},
          option("",copy(saidGermanCopy["print-studio.skip"],"Skip")),match.texts.map((t,k)=>t.trim()?
            option(k,(k+1)+label(k)+" · "+t.slice(0,65)):null));
        if(automatic.has(i))pick.value=String(automatic.get(i));
        const full=el("p");
        const inspect=()=>{
          ctx.putImageData(base,0,0);
          mark(i,pick.value);
          full.after(closeup);
          message(full,()=>pick.value===""?"":match.texts[Number(pick.value)]);
        };
        pick.onchange=()=>{review.replaceChildren();inspect();};
        pick.onfocus=inspect;
        if(pick.value!=="")message(full,()=>match.texts[Number(pick.value)]);
        choices.push([i,pick,full]);
        return el("div",{},bar(button(()=>(i+1)+" · "+(rows()[i].source.slice(0,45)||tr(saidGermanCopy["print-studio.color_page"],"Color page")),inspect),pick),full);
      });
      const collect=()=>choices.filter(([,pick])=>pick.value!=="").map(([i,pick])=>[i,Number(pick.value)]);
      const check=button(copy(saidGermanCopy["print-studio.preview_merge"],"Preview merge"),()=>run(async()=>{
        review.replaceChildren();
        if(!valid())throw stale();
        const pairs=collect();
        if(!pairs.length||new Set(pairs.map(pair=>pair[1])).size!==pairs.length)
          throw Error(tr(saidGermanCopy["print-studio.choose_a_pair_and_use_each_german_region_only_once_"],"Choose a pair and use each German region only once."));
        const payload={...args,pairs};
        const preview=await api("edition_preview",payload);
        if(!valid())throw stale();
        const bytes=Uint8Array.from(atob(preview.proof),c=>c.charCodeAt(0));
        const bitmap=await createImageBitmap(new Blob([bytes],{type:"image/png"}));
        const view=el("canvas",{className:"print-detail",width:bitmap.width,height:bitmap.height,"aria-label":copy(saidGermanCopy["print-studio.proof"],"Proof")});
        try{view.getContext("2d").drawImage(bitmap,0,0);}finally{bitmap.close();}
        if(!valid())throw stale();
        const accept=button(copy(saidGermanCopy["print-studio.save_reviewed_text"],"Save reviewed text"),()=>run(async()=>{
          if(!valid()||!accept.isConnected||JSON.stringify(collect())!==JSON.stringify(pairs))throw stale();
          const updated=await api("edition_apply",{...payload,ticket:preview.ticket});
          doc.edits=updated.edits;doc.version=updated.version;revision++;
          if(proof){proof.hidden=true;proof.release?.();proof.replaceChildren();}
          fields();
          editor.querySelector(".print-review")?.replaceWith(batchReview());
          message(status,()=>pairs.length+tr(saidGermanCopy["print-studio._texts_applied_check_the_preview_and_export_"]," texts applied. Check the preview and export."));
        }));
        review.replaceChildren(el("p",{},()=>pairs.length+tr(saidGermanCopy["print-studio._texts_outside_masks_"]," texts · Outside masks ")+preview.outside),
          el("div",{className:"print-faces"},view),bar(accept,button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>review.replaceChildren())));
        review.scrollIntoView({block:"start"});
      }));
      output.replaceChildren(el("p",{},()=>other.pages[p]+tr(saidGermanCopy["print-studio._positions_are_suggestions_verify_each_pair_"]," · Positions are suggestions. Verify each pair.")),
        el("div",{className:"print-faces"},thumb),...panelRows,bar(check,button(copy(saidGermanCopy["print-studio.skip_all"],"Skip all"),()=>{for(const [,pick,full] of choices){pick.value="";message(full,()=>"");}review.replaceChildren();closeup.replaceChildren();ctx.putImageData(base,0,0);paint();})));
    }));
    const panel=el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.match_german_edition"],"Match German edition")),
      el("p",{},copy(saidGermanCopy["print-studio.import_both_editions_separately_detect_or_enter_germ"],
        "Import both editions separately. Detect or enter German bubbles and mark empty destinations on the color page. Only text transfers.")),
      bar(donor,button(copy(saidGermanCopy["print-studio.load_list"],"Load list"),()=>run(refresh))),
      bar(field(copy(saidGermanCopy["print-studio.german_page_2"],"German page"),page),source),
      field(copy(saidGermanCopy["print-studio.mirror_positions"],"Mirror positions"),mirror),
      field(copy(saidGermanCopy["print-studio.fit_lines_to_bubbles"],"Fit lines to bubbles"),wrap),compare,output,review);
    panel.ontoggle=()=>{if(panel.open&&!donor.options.length)run(refresh);};
    return panel;
  }
  function fields(openEffects=false,readingProof=null){
    showTrials();
    rememberPosition();
    const list=rows(), row=list[selected];
    const polygon=bar();
    function drawPoints(){
      polygon.replaceChildren(button(copy(saidGermanCopy["print-studio.freehand_mask"],"Freehand mask"),()=>{
        points=[];paint();
        const finish=button(copy(saidGermanCopy["print-studio.close_mask"],"Close mask"),()=>{
          if(points.length<3){message(status,()=>tr(saidGermanCopy["print-studio.set_at_least_three_points_"],"Set at least three points."));return;}
          const xx=points.map(p=>p[0]),yy=points.map(p=>p[1]);
          const x=Math.min(...xx),y=Math.min(...yy),w=Math.max(...xx)-x,h=Math.max(...yy)-y;
          if(w<4||h<4){message(status,()=>tr(saidGermanCopy["print-studio.mask_too_small_"],"Mask too small."));return;}
          const polygon=points.map(([a,b])=>[1000*(a-x)/w,1000*(b-y)/h]);
          points=null;region({x,y,w,h,shape:"polygon",polygon});
        });
        polygon.replaceChildren(finish,button(copy(saidGermanCopy["print-studio.undo_point"],"Undo point"),()=>{points.pop();paint();}),
          button(copy(saidGermanCopy["print-studio.cancel"],"Cancel"),()=>{points=null;paint();drawPoints();}));
        message(status,()=>tr(saidGermanCopy["print-studio.place_3_to_32_corners_on_the_page_then_close_the_mas"],"Place 3 to 32 corners on the page, then close the mask."));
        canvas.scrollIntoView({block:"center"});
      }));
    }
    points=null;drawPoints();
    const pick=el("select",{"aria-label":copy(saidGermanCopy["print-studio.region"],"Region")},list.map((r,i)=>option(i,
      ()=>tr(saidGermanCopy["print-studio.region_"],"Region ")+(i+1)+(r.source?" · "+r.source.slice(0,35):"")+(r.target?tr(saidGermanCopy["print-studio._filled"]," · filled"):""))));
    pick.value=selected;
    pick.onchange=()=>{selected=Number(pick.value);fields();};
    const edit=el("div");
    const add=()=>region({x:0,y:0,w:Math.min(180,image.width),h:Math.min(70,image.height)});
    const scan=el("div");
    function overlaps(a,b){
      return a.x<b.x+b.w&&a.x+a.w>b.x&&a.y<b.y+b.h&&a.y+a.h>b.y;
    }
    function offer(lines,groups,vertical,singles=[],profile=null){
      const isColumn=item=>vertical || !!profile?.vertical.includes(groups.indexOf(item));
      if(!lines.length&&!groups.length){message(status,()=>tr(saidGermanCopy["print-studio.no_matches_mark_a_region_manually_"],"No matches. Mark a region manually."));return;}
      const candidates=[...groups,...lines];
      const hits=el("select",{"aria-label":copy(saidGermanCopy["print-studio.ocr_results"],"OCR results")},candidates.map((s,i)=>option(i,
        ()=>(isColumn(s)?tr(saidGermanCopy["print-studio.column_"],"Column · "):i<groups.length?tr(saidGermanCopy["print-studio.bubble_"],"Bubble · "):tr(saidGermanCopy["print-studio.line__2"],"Line · "))+s.source+" · "+Math.round(s.confidence*100)+" %")));
      const candidate=()=>candidates[Number(hits.value)];
      const detail=el("p");
      hits.onchange=()=>{
        paint(candidate());
        message(detail,()=>candidate().source+tr(saidGermanCopy["print-studio._check_the_reading_against_the_image"]," · Check the reading against the image"));
      };
      function stage(items){
        const list=rows(),initial=list.length;
        for(const item of items){
          if(list.length>=80||list.some(r=>overlaps(r,item)))continue;
          list.push({...item,recognizer:isColumn(item)?"pp-ocrv6-vertical":"pp-ocrv6"});
        }
        if(list.length===initial){message(status,()=>tr(saidGermanCopy["print-studio.no_space_available_existing_regions_are_unchanged_"],"No space available. Existing regions are unchanged."));return;}
        selected=initial;
        if(vertical && !["ko","zh-Hans","zh-Hant"].includes(sourceLanguage)){
          sourceLanguage="ja";
          editor.querySelector(".print-review")?.replaceWith(batchReview());
        }
        change();fields();
        const pending=lines.filter(line=>!list.some(r=>r.x<=line.x && r.y<=line.y &&
          r.x+r.w>=line.x+line.w && r.y+r.h>=line.y+line.h)).length;
        message(status,()=>(list.length-initial)+tr(saidGermanCopy["print-studio._of_"]," of ")+items.length+
          tr(saidGermanCopy["print-studio._queued_target_text_stays_blank_"]," queued. Target text stays blank.")+
          (pending?tr(saidGermanCopy["print-studio._still_to_review_individually_"]," Still to review individually · ")+pending:""));
      }
      scan.replaceChildren(profile&&el("strong",{className:"page-profile"},
        [profile.color?tr(saidGermanCopy["print-studio.color_page"],"Colour page"):tr(saidGermanCopy["print-studio.mostly_grayscale"],"Mostly grayscale"),
          profile.medium==="picturebook"?tr(saidGermanCopy["print-studio.individual_captions"],"Individual captions"):tr(saidGermanCopy["print-studio.bubbles_and_lines"],"Bubbles and lines"),
          profile.rtl?tr(saidGermanCopy["print-studio.right_to_left_2"],"Right to left"):tr(saidGermanCopy["print-studio.left_to_right_2"],"Left to right"),
          profile.vertical.length?profile.vertical.length+tr(saidGermanCopy["print-studio._vertical_regions"]," vertical regions"):""].filter(Boolean).join(" · ")),
        bar(hits,button(copy(saidGermanCopy["print-studio.apply_region"],"Apply region"),()=>stage([candidate()])),
        groups.length>1&&button(copy(saidGermanCopy["print-studio.queue_bubbles"],"Queue bubbles"),()=>stage(groups)),
        singles.length>0&&button(copy(saidGermanCopy["print-studio.queue_bubbles_and_single_lines_on_light_paper"],"Queue bubbles and single lines on light paper"),
          ()=>stage([...groups,...singles])),
        button(copy(saidGermanCopy["print-studio.close"],"Close"),()=>{scan.replaceChildren();paint();})),detail);
      hits.onchange();
      message(status,()=>groups.length+tr(saidGermanCopy["print-studio._bubbles_"]," bubbles · ")+lines.length+tr(saidGermanCopy["print-studio._single_lines_review_recognition_before_applying_"]," single lines. Review recognition before applying."));
    }
    function recognize(vertical){
      run(async()=>{
        await save();
        message(status,()=>tr(saidGermanCopy["print-studio.pp_ocrv6_is_reading_the_page_locally_on_the_cpu_"],"PP-OCRv6 is reading the page locally on the CPU …"));
        const result=await api(vertical?"bubbles":"ocr",{...identity(),auto:!vertical});
        offer(vertical?[]:result.suggestions,vertical?result.suggestions:result.groups,vertical,result.singles,result.profile);
      });
    }
    const ocr=button(copy(saidGermanCopy["print-studio.recognize_page"],"Recognize page"),()=>recognize(false));
    const manga=button(copy(saidGermanCopy["print-studio.find_vertical_bubbles"],"Find vertical bubbles"),()=>recognize(true));
    const file=el("input",{type:"file",accept:".jpg,.jpeg,.png","aria-label":copy(saidGermanCopy["print-studio.background_image"],"Background image")});
    const plate=el("details",{},el("summary",{},()=>doc.plates?.[doc.cursor]?tr(saidGermanCopy["print-studio.background_image_"],"Background image · ")+doc.plates[doc.cursor].slice(0,12):tr(saidGermanCopy["print-studio.text_free_background"],"Text-free background")),
      el("p",{},copy(saidGermanCopy["print-studio.use_a_perfectly_aligned_text_free_copy_of_the_same_p"],"Use a perfectly aligned, text-free copy of the same page. Select it as the region background.")),
      bar(file,button(copy(saidGermanCopy["print-studio.link_background"],"Link background"),()=>run(async()=>{
        const bytes=await encodeFile(file.files[0]);
        await save();
        Object.assign(doc,await api("plate",{...identity(),bytes}));
        fields();
        message(status,()=>tr(saidGermanCopy["print-studio.background_saved"],"Background saved"));
      }))));
    controls.replaceChildren(el("p",{},()=>doc.pages[doc.cursor]+tr(saidGermanCopy["print-studio._drag_a_rectangle_or_enter_coordinates_only_regions_"]," · Drag a rectangle or enter coordinates. Only regions with target text change.")),
      canvas,polygon,plate,editionPanel(),scan,bar(button(copy(saidGermanCopy["print-studio.add_region"],"Add region"),add),ocr,manga,list.length>0&&pick,button(copy(saidGermanCopy["print-studio.sort_in_reading_order"],"Sort in reading order"),()=>{
        list.sort((a,b)=>doc.direction==="vertical"?b.x-a.x||a.y-b.y:a.y-b.y||(doc.direction==="rtl"?b.x-a.x:a.x-b.x));
        selected=Math.max(0,list.indexOf(row)); change();fields();
      })),edit);
    paint();
    if(!row)return;
    function reviseWord(){
      let entry=[...trials].find(t=>!t.custom && !t.title && t.id===doc.id && t.page===doc.cursor && trialIndex(t)===selected);
      function rememberTrial(){
        if(!entry)entry={id:doc.id,page:doc.cursor,row};
        Object.assign(entry,{text:trial.value,cover:cover.checked,full:full.checked,touched});
        if(trial.value!==row.target || full.checked || eligible && cover.checked!==!!row.cover_ink)trials.add(entry);
        else trials.delete(entry);
        showTrials();
      }
      const trial=el("textarea",{rows:2,maxLength:256,value:row.target,dir:row.flow==="rtl"?"rtl":"auto"});
      const result=el("div",{className:"stack print-trial-result","aria-live":"polite"});
      const eligible=!row.inset&&!row.trace&&!row.lighting&&!row.ink_end&&row.w*row.h<=1000000&&
        ["marks","strokes","restore","color_marks","plate"].includes(row.background);
      const cover=el("input",{type:"checkbox",checked:!!row.cover_ink});
      const repeat=el("div",{className:"print-bar"});
      let touched=false;
      cover.onchange=()=>{edited=true;touched=true;rememberTrial();result.replaceChildren();};
      function suggestRepeat(){
        repeat.replaceChildren();
        const words=row.target.trim().split(/\s+/u),next=trial.value.trim();
        if(words.length<2||words.length>16||!words.every(w=>w===words[0])||!next||/\s/u.test(next))return;
        const phrase=Array(words.length).fill(next).join(" ");
        if(phrase.length>256)return;
        repeat.append(button(()=>next+" × "+words.length+tr(" wie bisher"," as before"),()=>{
          trial.value=phrase;trial.oninput();trial.focus();
        }));
      }
      const panel=el("details",{className:"print-revise"},
        el("summary",{},copy("Übersetzung ausprobieren","Try another translation")),
        field(copy("Neuer Text für diesen Bereich","New text for this region"),trial));
      const full=el("input",{type:"checkbox"});
      if(row.trace||row.inset){
        panel.append(el("label",{className:"print-ink-align"},full,
          copy("Ganzes Wort mit Ersatzschrift testen","Try the whole word with a replacement font")));
        full.onchange=()=>{edited=true;rememberTrial();result.replaceChildren();};
      }
      let edited=false;
      const reset=()=>{full.checked=false;edited=false;touched=false;trial.value=row.target;cover.checked=!!row.cover_ink;repeat.replaceChildren();result.replaceChildren();};
      panel.ontoggle=()=>{if(panel.open&&!edited)reset();};
      trial.oninput=()=>{
        edited=true;result.replaceChildren();
        if(!touched)cover.checked=row.cover_ink??(trial.value!==row.target);
        suggestRepeat();
        rememberTrial();
      };
      if(entry){
        edited=true;
        touched=entry.touched;
        trial.value=entry.text;
        cover.checked=entry.cover;
        full.checked=!!(row.trace||row.inset)&&entry.full;
        suggestRepeat();
        panel.open=true;
      }
      const cancel=button(copy("Verwerfen","Discard"),()=>{trials.delete(entry);showTrials();reset();panel.open=false;panel.querySelector("summary").focus();});
      const test=button(copy("Änderung prüfen","Preview change"),()=>run(async()=>{
        result.replaceChildren();
        const target=trial.value;
        if(!target.trim())throw Error(tr("Gib zuerst einen Text ein.","Enter some text first."));
        if(row.inset && !full.checked && (!/^[A-Z]{3,10}!?$/.test(target) || target.endsWith("!")!==row.source.endsWith("!"))){
          result.append(el("small",{},copy("Nutze 3 bis 10 Großbuchstaben und behalte das Satzzeichen bei. Für andere Texte teste die Ersatzschrift.","Use 3 to 10 capitals and keep the punctuation. Try the replacement font for other text.")));
          return;
        }
        await save();
        const index=selected,page=doc.cursor,version=doc.version,stamp=revision;
        const replace=full.checked;
        const valid=()=>panel.isConnected && full.checked===replace && doc.cursor===page && selected===index &&
          rows()[index]===row && doc.version===version && revision===stamp && trial.value===target;
        const drop=letteringChange(row,target);
        if(replace)drop.push(row.trace?"trace":"inset");
        const options=eligible?{cover_ink:cover.checked}:{};
        const {bitmap:art}=await bitmap("preview","composite",{index,target,drop,...options});
        const canvas=el("canvas",{width:row.w,height:row.h,className:"print-comparison print-detail",
          "aria-label":tr("Vorschau der Änderung","Change preview")});
        try{
          if(!valid())return;
          canvas.getContext("2d").drawImage(art,row.x,row.y,row.w,row.h,0,0,row.w,row.h);
        }finally{art.close();}
        const accept=button(copy("Übernehmen und Seite neu rendern","Apply and render page"),()=>run(async()=>{
          if(!valid())throw Error(tr("Der Entwurf hat sich geändert. Prüfe den Text erneut.","Draft changed. Preview the text again."));
          const edits=structuredClone(doc.edits),draft=edits[page][index];
          draft.target=target;
          if(eligible){
            if(options.cover_ink)draft.cover_ink=true;else delete draft.cover_ink;
          }
          if(drop.includes("inset"))Object.assign(draft,{outline:"#000000",stroke:4});
          for(const k of drop)delete draft[k];
          await applyReviewed(edits,entry);
          await preview();
          const control=proof.querySelector("select");
          if(control)requestAnimationFrame(()=>{if(control.isConnected&&!proof.hidden)control.focus({preventScroll:true});});
        }));
        result.replaceChildren(canvas);
        if(drop.length)result.append(el("small",{role:"status"},tr("Entfällt beim Übernehmen: ","Removed on apply: ")+
          drop.map(k=>k==="trace"||k==="inset"?tr("Originalkonturen","original contours"):k==="turns"?tr("Einzelwinkel","letter angles"):tr("Zeichenabstand","spacing")).join(", ")));
        result.append(accept);
      }));
      panel.append(repeat);
      if(eligible)panel.append(el("label",{className:"print-ink-align"},cover,copy("An Originalstrichen ausrichten","Align with original strokes")));
      panel.append(bar(test,cancel),result);
      panel.tryFullDraft=()=>{
        if(!edited||trial.value===row.target)return false;
        panel.open=true;
        full.checked=true;
        full.onchange();
        trial.focus();
        if(trial.value.trim())test.click();
        return true;
      };
      panel.sync=()=>{result.replaceChildren();if(!edited)reset();};
      return panel;
    }
    const revisionPanel=reviseWord();
    if(row.trace){
      edit.append(el("p",{},()=>tr(saidGermanCopy["print-studio.contours_from_original"],"Contours from original")+" · "+row.source+" → "+row.target),
        el("p",{},copy("Teste den Text mit Originalkonturen. Löse sie, um die Schrift frei zu ändern.",
          "Try a new translation with the original contours. Release them to change the font freely.")),
        revisionPanel,bar(button(copy(saidGermanCopy["print-studio.release_contours"],"Release contours"),()=>{if(revisionPanel.tryFullDraft())return;delete row.trace;change();fields();}),
          button(copy(saidGermanCopy["print-studio.remove_region"],"Remove region"),()=>{list.splice(selected,1);selected=0;change();fields();})));
      return;
    }
    if(row.inset){
      edit.append(el("p",{},()=> (row.background==="plate"?tr(saidGermanCopy["print-studio.letters_on_a_background_plate"],"Letters on a background plate"):tr(saidGermanCopy["print-studio.letters_on_restored_paper"],"Letters on restored paper"))+" · "+row.source+" → "+row.target),
        el("p",{},()=>tr(saidGermanCopy["print-studio.unchanged_letters_stay_intact_edit_the_whole_word_to"],"Unchanged letters stay intact. Edit the whole word to change text or masks. ")+(row.background==="plate"?tr(saidGermanCopy["print-studio.the_textless_plate_is_preserved_"],"The textless plate is preserved."):tr(saidGermanCopy["print-studio.check_the_reconstructed_background_for_missing_lines"],"Check the reconstructed background for missing lines and details."))),
        revisionPanel,bar(button(copy(saidGermanCopy["print-studio.edit_full_word"],"Edit full word"),()=>{if(revisionPanel.tryFullDraft())return;delete row.inset;row.outline="#000000";row.stroke=4;change();fields();}),
          button(copy(saidGermanCopy["print-studio.remove_region"],"Remove region"),()=>{list.splice(selected,1);selected=0;change();fields();})));
      return;
    }
    function invalidateGeometry(anchors){
      repairNote.textContent="";delete row.repair_lines;
      if(anchors)row.strokes=anchors;
      else strokes.clear();
      delete row.confidence;delete row.recognizer;
    }
    const adjust=button(copy(saidGermanCopy["print-studio.adjust_region"],"Adjust region"),()=>run(async()=>{
      await save();
      adjustRegion(editor,image,list,row,(box,inset)=>api("geometry",{...identity(),index:selected,box,inset}),(box,anchors)=>{
        const reset=!!row.strokes;
        invalidateGeometry(anchors);
        Object.assign(row,box);change();fields();
        controls.querySelector(".adjust-region")?.focus();
        message(status,anchors?copy(saidGermanCopy["print-studio.selected_pixels_preserved_check_the_preview_"],"Selected pixels preserved. Check the preview."):reset?copy(saidGermanCopy["print-studio.region_changed_select_strokes_again_"],"Region changed. Select strokes again."):copy(saidGermanCopy["print-studio.region_changed_check_the_preview_"],"Region changed. Check the preview."));
      },tr);
    }));
    adjust.classList.add("adjust-region");
    let before=null;
    const speaker=el("input",{value:row.speaker||"",maxLength:64,oninput:e=>{
      const name=e.target.value.trim();
      if(name)row.speaker=name;else delete row.speaker;
      controls.querySelectorAll(".print-suggestions,.source-choices").forEach(n=>n.replaceChildren());
      change();
    }});
    const input=(key,label,type="text")=>{
      if(type==="text"){
        const node=el("textarea",{rows:3,maxLength:256,value:row[key],dir:row.flow==="rtl"?"rtl":"auto"});
        node.oninput=()=>{row[key]=node.value;if(key==="target"){
          if(!before)before={turns:row.turns,tracking:row.tracking};
          const drop=letteringChange({...row,...before},node.value);
          for(const k of ["turns","tracking"]){
            if(drop.includes(k)||before[k]===undefined)delete row[k];else row[k]=before[k];
          }
          revisionPanel.sync();syncCustom();
          if(anglePanel.open)turnInputs();
        }if(key==="source"){
          delete row.confidence;delete row.recognizer;
          edit.querySelectorAll(".source-terms,.source-choices").forEach(n=>n.replaceChildren());
        }change();};
        return field(label,node);
      }
      const node=el("input",{type,value:row[key],maxLength:256,dir:type==="text"&&row.flow==="rtl"?"rtl":"auto"});
      node.oninput=()=>{if(["x","y","w","h"].includes(key))invalidateGeometry();else if(key==="paper"){repairNote.textContent="";strokes.clear();}row[key]=type==="number"?Number(node.value):node.value; change();paint();};
      return field(label,node);
    };
    const mode=flows();
    mode.value=row.flow;
    mode.onchange=()=>{before=null;resetLetters(row);row.flow=mode.value;if(anglePanel.open)turnInputs();change();edit.querySelectorAll("textarea").forEach(n=>n.dir=row.flow==="rtl"?"rtl":"auto");};
    const shape=el("select",{},option("rect",copy(saidGermanCopy["print-studio.rectangle"],"Rectangle")),option("ellipse",copy("Ellipse","Ellipse")));
    if(row.polygon)shape.append(option("polygon",copy(saidGermanCopy["print-studio.freehand_mask"],"Freehand mask")));
    shape.value=row.shape||"rect";
    shape.onchange=()=>{repairNote.textContent="";strokes.clear();row.shape=shape.value; change();paint();};
    const font=el("select",{},option("source",copy("Schriftstil annähern (Japanisch)","Match source style (Japanese)")),option("auto",copy(saidGermanCopy["print-studio.automatic"],"Automatic")),option("sans","Arial"),option("narrow","Arial Narrow"),option("serif",copy(saidGermanCopy["print-studio.times_bold"],"Times Bold")),option("book",copy(saidGermanCopy["print-studio.georgia_bold"],"Georgia Bold")),option("bold",copy(saidGermanCopy["print-studio.arial_bold"],"Arial Bold")),
      option("comic","Comic Sans"),option("comic-bold",copy(saidGermanCopy["print-studio.comic_bold"],"Comic Bold")),option("comic-italic",copy(saidGermanCopy["print-studio.comic_italic"],"Comic Italic")),option("shout","Impact"),option("hand","Segoe Print"),option("italic",copy(saidGermanCopy["print-studio.arial_italic"],"Arial Italic")),option("japanese","MS Gothic"),option("korean","Malgun Gothic"),option("chinese","JhengHei"));
    font.classList.add("print-face");
    for(const [key,name] of Object.entries(extraFonts))font.append(option(key,name));
    if(row.font&&![...font.options].some(o=>o.value===row.font))
      font.append(option(row.font,row.font+" · "+tr("Schrift fehlt","Font missing")));
    font.value=row.font||"auto";
    font.onchange=()=>{row.font=font.value;change();};
    const background=el("select",{},option("solid",copy(saidGermanCopy["print-studio.solid_fill"],"Solid fill")),option("marks",copy(saidGermanCopy["print-studio.isolated_lettering"],"Isolated lettering")),option("restore",copy(saidGermanCopy["print-studio.reconstruct_paper"],"Reconstruct paper")),option("color_marks",copy(saidGermanCopy["print-studio.repair_coloured_lettering_with_a_light_outline"],"Repair coloured lettering with a light outline")),option("pattern",copy(saidGermanCopy["print-studio.repeat_pattern"],"Repeat pattern")),option("overlay",copy(saidGermanCopy["print-studio.text_only"],"Text only")),option("plate",copy(saidGermanCopy["print-studio.background_image"],"Background image")));
    if(row.strokes)background.append(option("strokes",copy(saidGermanCopy["print-studio.selected_strokes"],"Selected strokes")));
    const strokes=strokeEditor(row,background);
    background.value=row.background||"solid";
    const repairNote=el("small",{},row.repair_lines?row.repair_lines.length+(row.repair_lines.length===1?tr(saidGermanCopy["print-studio._line"]," line"):tr(saidGermanCopy["print-studio._lines"]," lines"))+tr(saidGermanCopy["print-studio._changing_the_fill_strokes_mask_or_region_resets_lin"]," · Changing the fill, strokes, mask or region resets lines."):"");
    const repairLines=button(tr(saidGermanCopy["print-studio.reconnect_lines"],"Reconnect lines"),()=>run(async()=>{
      if(!row.target.trim())throw Error(tr(saidGermanCopy["print-studio.enter_a_translation_first_"],"Enter a translation first."));
      if(!["solid","marks","strokes","restore"].includes(background.value))throw Error(tr(saidGermanCopy["print-studio.for_lines_choose_a_fill_paper_or_strokes_"],"For lines, choose a fill, paper or strokes."));
      if(row.w*row.h>250000||Math.max(row.w,row.h)>1600)throw Error(tr(saidGermanCopy["print-studio.select_up_to_250_000_pixels_with_neither_side_longer"],"Select up to 250,000 pixels with neither side longer than 1,600 pixels."));
      await save();
      lineDialog(editor,image,row,(lines,suggest)=>api("repair_lines",{...identity(),index:selected,lines,suggest}),lines=>{
        if(lines.length)row.repair_lines=lines;else delete row.repair_lines;
        change();fields();message(status,()=>tr(saidGermanCopy["print-studio.repair_updated_check_the_full_page_with_lettering_"],"Repair updated. Check the full page with lettering."));
      },tr);
    }));
    background.onchange=()=>{repairNote.textContent="";delete row.repair_lines;row.background=background.value;change();pattern.hidden=row.background!=="pattern";paint();};
    function tune(k,label,min,max,start){
      const n=el("input",{type:"number",min,max,value:row[k]??start});
      n.oninput=()=>{row[k]=Number(n.value);change();if(k==="period")paint();};
      return field(label,n);
    }
    const samples=el("select",{},option("bottom",copy(saidGermanCopy["print-studio.bottom"],"Bottom")),option("top",copy(saidGermanCopy["print-studio.top"],"Top")),option("left",copy(saidGermanCopy["print-studio.left"],"Left")),option("right",copy(saidGermanCopy["print-studio.right"],"Right")));
    samples.value=row.sample||"bottom";
    const periods=el("div");
    const period=tune("period",copy(saidGermanCopy["print-studio.pattern_width_px_"],"Pattern width (px)"),1,128,32);
    samples.onchange=()=>{row.sample=samples.value;periods.replaceChildren();change();paint();};
    const detect=button(copy(saidGermanCopy["print-studio.measure_pattern"],"Measure pattern"),()=>run(async()=>{
      await save();
      const result=await api("periods",{...identity(),index:selected});
      periods.replaceChildren(...result.periods.map(p=>button(p+" px",()=>{
        const n=period.querySelector("input");
        n.value=p;n.oninput();
      })));
      message(status,()=>result.periods.length?tr(saidGermanCopy["print-studio.check_spacing_and_select_a_width_"],"Check spacing and select a width."):tr(saidGermanCopy["print-studio.no_clear_repeat_set_the_width_manually_"],"No clear repeat. Set the width manually."));
    }));
    const pattern=el("div",{hidden:row.background!=="pattern"},
      el("p",{},copy(saidGermanCopy["print-studio.the_green_marker_shows_the_strip_on_the_original_cho"],"The green marker shows the strip on the original. Choose an area without other lettering or lines.")),
      bar(field(copy(saidGermanCopy["print-studio.sample_beside_text"],"Sample beside text"),samples),period,detect),periods);
    const suggestions=el("div",{className:"print-suggestions"});
    const readLine=button(copy(saidGermanCopy["print-studio.read_line"],"Read line"),()=>run(async()=>{
      await save();
      message(status,copy(saidGermanCopy["print-studio.pp_ocrv6_is_checking_the_line_and_outlines_"],"PP-OCRv6 is checking the line and outlines …"));
      const {choices,effects:wording}=await api("line_readings",{...identity(),index:selected});
      const names=()=>({original:tr(saidGermanCopy["print-studio.crop"],"Crop"),marks:tr(saidGermanCopy["print-studio.strokes"],"Strokes"),inside:tr(saidGermanCopy["print-studio.interiors"],"Interiors"),left:tr(saidGermanCopy["print-studio.interiors_tilted_left"],"Interiors tilted left"),right:tr(saidGermanCopy["print-studio.interiors_tilted_right"],"Interiors tilted right")});
      const state=revision;
      const options=el("div",{className:"print-line-readings"});
      const original=el("canvas",{width:row.w,height:row.h,className:"print-detail","aria-label":copy(saidGermanCopy["print-studio.original_line"],"Original line")});
      original.getContext("2d").drawImage(image,row.x,row.y,row.w,row.h,0,0,row.w,row.h);
      options.append(original);
      options.append(el("p",{},()=>choices.length?tr(saidGermanCopy["print-studio.one_horizontal_line_scores_can_be_misleading_check_t"],"One horizontal line. Scores can be misleading. Check the reading against the image before applying it."):tr(saidGermanCopy["print-studio.no_reading_check_the_crop_fill_and_strokes_or_enter_"],"No reading. Check the crop, fill and strokes or enter the source text.")));
      for(const [number,c] of choices.entries()){
        const suggestion=wording?.[number];
        if(c.view==="repeat"){
          const guide=el("canvas",{width:row.w,height:row.h,className:"print-detail","aria-label":copy(saidGermanCopy["print-studio.detected_groups"],"Detected groups")});
          const ctx=guide.getContext("2d");
          ctx.drawImage(original,0,0);
          const size=Math.max(1,Math.round(row.w/240));
          for(const boundary of c.cuts){
            ctx.fillStyle="#007d94";ctx.fillRect(boundary-size,0,2*size,row.h);
            ctx.fillStyle="#9afbeb";ctx.fillRect(boundary,0,size,row.h);
          }
          if(c.partial){
            ctx.fillStyle="rgba(238,134,0,0.5)";
            ctx.fillRect(c.cuts.at(-1),0,row.w-c.cuts.at(-1),row.h);
          }
          if(c.guard&&c.unselected?.length){
            ctx.fillStyle="#ad2684";
            const tick=Math.max(1,Math.round(row.h/18));
            for(const [,start,stop] of c.unselected){
              ctx.fillRect(start,0,stop-start,tick);
              ctx.fillRect(start,row.h-tick,stop-start,tick);
            }
            const groups=c.unselected.map(([n])=>n).join(", ");
            options.append(el("p",{},()=>tr(saidGermanCopy["print-studio.unselected_ink_in_group_"],"Unselected ink in group ")+groups+
              tr(saidGermanCopy["print-studio._check_the_pink_markers_at_the_top_and_bottom_these_"],". Check the pink markers at the top and bottom. These may be leftover strokes or artwork. The selection is unchanged.")));
          }
          options.append(guide);
        }
        if(c.guard){
          const from=Math.max(0,c.cuts.at(-2)-3);
          const detail=el("canvas",{width:row.w-from,height:row.h,className:"print-detail","aria-label":copy(saidGermanCopy["print-studio.protected_fragment"],"Protected fragment")});
          const ctx=detail.getContext("2d");
          ctx.drawImage(original,-from,0);
          ctx.fillStyle="rgba(238,134,0,0.5)";
          c.edges.forEach((x,y)=>ctx.fillRect(x-from,y,row.w-x,1));
          options.append(detail,el("p",{},copy(saidGermanCopy["print-studio.enlarged_edge_exclude_the_orange_area_to_protect_it_"],"Enlarged edge. Exclude the orange area to protect it from repair and lettering. Applying text alone leaves the mask unchanged.")));
        }
        const take=async(protect,preview=null)=>{
          let accepted=false;
          await run(async()=>{
          if(state!==revision||rows()[selected]!==row||!options.isConnected)
            throw Error(tr(saidGermanCopy["print-studio.region_changed_read_the_line_again_"],"Region changed. Read the line again."));
          if(protect&&row.target&&!confirm(tr(saidGermanCopy["print-studio.change_the_mask_and_selected_strokes_the_existing_tr"],"Change the mask and selected strokes? The existing translation will be laid out again.")))return;
          const edits=structuredClone(doc.edits);
          const next=edits[doc.cursor][selected];
          if(protect)Object.assign(next,c.guard);
          next.source=c.source;
          if(c.view==="repeat"){delete next.confidence;delete next.recognizer;}
          else{next.confidence=c.confidence;next.recognizer="pp-ocrv6";}
          await applyReviewed(edits);
          accepted=true;
          message(status,protect?copy(saidGermanCopy["print-studio.source_saved_and_fragment_excluded_check_the_preview"],"Source saved and fragment excluded. Check the preview."):copy(saidGermanCopy["print-studio.source_saved_translation_unchanged_"],"Source saved. Translation unchanged."));
          });
          if(accepted&&preview)fields(false,preview);
        };
        options.append(el("p",{},()=>c.view==="repeat"?tr(saidGermanCopy["print-studio.possible_repetition_"],"Possible repetition · ")+(c.cuts.length-1)+" × "+c.unit+tr(saidGermanCopy["print-studio._check_each_group_"],". Check each group.")+(c.partial?tr(saidGermanCopy["print-studio._the_suggestion_excludes_the_orange_fragment_"]," The suggestion excludes the orange fragment."):""):names()[c.view]+" · "+Math.round(c.confidence*100)+" %"),
          bar(button(()=>(row.source?tr(saidGermanCopy["print-studio.replace_with_"],"Replace with "):tr(saidGermanCopy["print-studio.apply_"],"Apply · "))+c.source,()=>take(false)),
            c.guard&&button(copy(saidGermanCopy["print-studio.apply_reading_and_exclude_fragment"],"Apply reading and exclude fragment"),()=>take(true))));
        if(suggestion?.words?.length){
          options.append(el("p",{},()=>tr(saidGermanCopy["print-studio.german_sound_words_"],"German sound words · ")+suggestion.words.join(" · ")+(c.partial?tr(saidGermanCopy["print-studio._applies_the_reading_and_excludes_the_fragment_check"],". Applies the reading and excludes the fragment. Check the translation on the image."):tr(saidGermanCopy["print-studio._only_the_source_text_is_confirmed_check_the_transla"],". Only the source text is confirmed. Check the translation on the image."))),
            bar(button(()=>c.partial?tr(saidGermanCopy["print-studio.exclude_fragment_and_check_effects"],"Exclude fragment and check effects"):c.source+tr(saidGermanCopy["print-studio._confirm_and_check_effects"]," · Confirm and check effects"),()=>take(!!c.partial,{mode:"effects"})),
              ...suggestion.inset.map(word=>button(()=>c.source+tr(saidGermanCopy["print-studio._confirm_and_preview_"]," · Confirm and preview ")+word+tr(saidGermanCopy["print-studio._with_partial_lettering"]," with partial lettering"),()=>take(false,{mode:"inset",word})))));
        }
      }
      suggestions.replaceChildren(options,button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>suggestions.replaceChildren()));
      message(status,()=>tr(saidGermanCopy["print-studio.review_readings_"],"Review readings · ")+choices.length);
      options.scrollIntoView({block:"center"});
    }));
    const readVertical=button(copy(saidGermanCopy["print-studio.read_vertically"],"Read vertically"),()=>run(async()=>{
      await save();
      message(status,()=>tr(saidGermanCopy["print-studio.pp_ocrv6_is_reading_columns_from_the_right_"],"PP-OCRv6 is reading columns from the right …"));
      const {columns}=await api("vertical",{...identity(),index:selected});
      const text=columns.map(c=>c.source).join("");
      if(!text)throw Error(tr(saidGermanCopy["print-studio.select_a_smaller_area_with_one_bubble_"],"Select a smaller area with one bubble."));
      const selectedColumns=columns.slice();
      const summary=el("p");
      const apply=button(row.source?copy(saidGermanCopy["print-studio.replace_source_text"],"Replace source text"):copy(saidGermanCopy["print-studio.use_source_text"],"Use source text"),()=>{
          row.source=selectedColumns.map(c=>c.source).join("");row.recognizer="pp-ocrv6-vertical";
          row.confidence=Math.min(...selectedColumns.map(c=>c.confidence));
          change();fields();
      });
      const label=c=>c.source+" ("+Math.round(c.confidence*100)+" %)";
      const refresh=()=>{
        apply.disabled=selectedColumns.map(c=>c.source).join("").length>256;
        summary.textContent=apply.disabled?tr(saidGermanCopy["print-studio.over_256_characters_choose_a_shorter_reading_or_a_sm"],"Over 256 characters. Choose a shorter reading or a smaller region."):selectedColumns.map(label).join(" · ");
      };
      const alternatives=[];
      columns.forEach((column,i)=>{
        if(!column.alternate)return;
        const pick=el("select",{},option("rotated",label(column)),option("upright",label(column.alternate)));
        pick.oninput=event=>event.stopPropagation();
        pick.onchange=()=>{selectedColumns[i]=pick.value==="upright"?column.alternate:column;refresh();};
        alternatives.push(field(()=>tr(saidGermanCopy["print-studio.label_19"]+(i+1)+saidGermanCopy["print-studio.label_20"],"Reading for column "+(i+1)+" from the right"),pick));
      });
      refresh();
      suggestions.replaceChildren(summary,...(alternatives.length?[el("p",{},copy(saidGermanCopy["print-studio.long_vowel_mark_or_letter_compare_both_readings_with"],"Long vowel mark or letter? Compare both readings with the original.")),...alternatives]:[]),
        apply,button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>suggestions.replaceChildren()));
      message(status,()=>tr(saidGermanCopy["print-studio.review_the_column_suggestion_target_text_is_unchange"],"Review the column suggestion. Target text is unchanged."));
    }));
    const donors=[];
    for(const [page,list] of Object.entries(doc.edits)){
      list.forEach((other,i)=>{
        if((Number(page)===doc.cursor&&i===selected)||!other.target.trim())return;
        if(other.w*other.h>250000||Math.max(other.w,other.h)>1600)return;
        donors.push(option(page+"-"+i,()=>tr(saidGermanCopy["print-studio.page_"],"Page ")+(Number(page)+1)+tr(saidGermanCopy["print-studio._region_"]," · Region ")+(i+1)+" · "+other.target.slice(0,40)));
      });
    }
    const donor=el("select",{},donors);
    donor.onchange=()=>suggestions.replaceChildren();
    const transferPanel=el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.style_from_another_region"],"Style from another region")),
      field(copy(saidGermanCopy["print-studio.style_reference"],"Style reference"),donor),button(copy(saidGermanCopy["print-studio.compare_style"],"Compare style"),()=>compare("transfer")));
    const letterControls=el("div");
    const anglePanel=el("details",{},el("summary",{},tr(saidGermanCopy["print-studio.letter_spacing_and_individual_angles"],"Letter spacing and individual angles")),letterControls);
    function turnInputs(){
      const letters=[...row.target.normalize("NFC")];
      if(row.flow!=="ltr"||letters.length<2||letters.length>16||!/^[\p{Script=Latin}0-9!?.,…–'’-]+$/u.test(letters.join(""))){
        letterControls.replaceChildren(el("p",{},tr(saidGermanCopy["print-studio.enter_a_latin_word_of_2_to_16_characters_written_lef"],"Enter a Latin word of 2 to 16 characters, written left to right.")));
        return;
      }
      const space=el("input",{type:"number",min:0,max:40,value:row.tracking??0});
      const inputs=letters.map((c,i)=>el("input",{type:"number",min:-24,max:24,value:row.turns?.[i]??0}));
      letterControls.replaceChildren(el("p",{},tr("Einzelwinkel von −24° bis 24° bleiben bei gleicher Buchstabenzahl und Schreibrichtung erhalten.","Angles from −24° to 24° stay in place for words of the same length and direction.")),
        el("p",{},copy("Mehr Abstand trennt dicke Konturen und kann die Buchstaben verkleinern.","Extra spacing separates thick outlines and can shrink the letters.")),
        bar(field(copy(saidGermanCopy["print-studio.extra_spacing_as_a_percentage_of_font_size"],"Extra spacing as a percentage of font size"),space),button(copy(saidGermanCopy["print-studio.compare_spacing"],"Compare spacing"),()=>{
          if(!space.value||!space.checkValidity()){message(status,copy(saidGermanCopy["print-studio.enter_a_whole_number_from_0_to_40_"],"Enter a whole number from 0 to 40."));return;}
          compare("tracking",Number(space.value));
        }),button(copy(saidGermanCopy["print-studio.reset_spacing"],"Reset spacing"),()=>{delete row.tracking;change();fields();})),
        bar(button(copy(saidGermanCopy["print-studio.suggest_outline_and_spacing"],"Suggest outline and spacing"),()=>compare("inkfit")),copy(saidGermanCopy["print-studio.light_lettering_with_a_dark_outline_and_no_depth_"],"Light lettering with a dark outline and no depth.")),
        button(tr(saidGermanCopy["print-studio.compare_angles"],"Compare angles"),()=>compare("turns")),
        bar(...inputs.map((input,i)=>field((i+1)+" · "+letters[i]+" °",input))),
        bar(button(tr(saidGermanCopy["print-studio.check_individual_angles"],"Check individual angles"),()=>{
          if(inputs.some(n=>!n.value||!n.checkValidity())){status.textContent=tr(saidGermanCopy["print-studio.enter_whole_degrees_from_24_to_24_"],"Enter whole degrees from −24° to 24°.");return;}
          compare("turns",inputs.map(n=>Number(n.value)));
        }),button(tr(saidGermanCopy["print-studio.reset_angles"],"Reset angles"),()=>{delete row.turns;change();fields();})));
    }
    anglePanel.ontoggle=()=>{if(anglePanel.open)turnInputs();};
    let customRevision=0,syncCustom=()=>{},soundTrial,titleTrial;
    function ownSound(){
      const input=()=>el("textarea",{rows:2,maxLength:48});
      const word=input(),tail=input();
      let edited=false;
      const partners=rows().flatMap((r,i)=>i===selected?[]:[option(String(i),()=>tr(saidGermanCopy["print-studio.region_"],"Region ")+(i+1)+" · "+(r.source||r.target||tr(saidGermanCopy["print-studio.no_text"],"no text")).slice(0,40))]);
      const next=el("select",{},option("",copy(saidGermanCopy["print-studio.only_this_region"],"Only this region")),partners);
      const secondField=field(copy(saidGermanCopy["print-studio.custom_second_part"],"Custom second part"),tail);
      const matching=()=>[...trials].filter(t=>t.custom && t.id===doc.id && t.page===doc.cursor && locateTrial(t)===selected);
      const reset=()=>{customRevision++;suggestions.replaceChildren();};
      function restore(entry){
        soundTrial=entry;
        edited=!!entry;
        if(entry){
          word.value=entry.text;
          next.value=entry.partner?String(entry.partner.index):"";
        }
        secondField.hidden=next.value==="";
        tail.value=entry?.tail??(secondField.hidden?"":rows()[Number(next.value)].target);
        reset();
      }
      function rememberSound(){
        const partner=next.value===""?null:rows()[Number(next.value)];
        if(soundTrial)trials.delete(soundTrial);
        soundTrial=null;
        if(word.value!==row.target || partner && tail.value!==partner.target){
          soundTrial={custom:true,id:doc.id,page:doc.cursor,row,text:word.value,
            partner:partner?{page:doc.cursor,row:partner}:null,tail:tail.value};
          trials.add(soundTrial);
        }
        edited=!!soundTrial;
        showTrials();
        reset();
      }
      next.onchange=()=>{
        const other=next.value===""?null:rows()[Number(next.value)];
        const prior=matching().find(t=>(t.partner?.row??null)===other);
        if(!prior && other && soundTrial && !soundTrial.partner)trials.delete(soundTrial);
        restore(prior);
        rememberSound();
      };
      word.oninput=tail.oninput=rememberSound;
      const initialSound=matching().at(-1);
      restore(initialSound);
      const panel=el("details",{open:!!initialSound},el("summary",{},copy(saidGermanCopy["print-studio.try_custom_lettering"],"Try custom lettering")),
        el("p",{},copy(saidGermanCopy["print-studio.no_source_text_required_use_up_to_48_characters_in_f"],"No source text required. Use up to 48 characters in four lines per region. Line breaks are preserved. Trials stay in this tab until applied or discarded.")),
        field(copy(saidGermanCopy["print-studio.custom_lettering"],"Custom lettering"),word),partners.length>0&&field(copy(saidGermanCopy["print-studio.second_region_for_custom_text"],"Second region for custom text"),next),secondField,
        button(copy(saidGermanCopy["print-studio.preview_custom_text"],"Preview custom text"),()=>{
          const other=next.value===""?null:Number(next.value);
          const custom=other===null?[word.value]:[word.value,tail.value];
          if(custom.some(t=>!t.trim()||[...t].length>48||t.split("\n").length>4)){
            message(status,copy(saidGermanCopy["print-studio.fill_each_part_with_up_to_48_characters_in_four_line"],"Fill each part with up to 48 characters in four lines."));return;
          }
          compare("effects",undefined,other,undefined,undefined,true,custom);
        }));
      syncCustom=()=>{if(!edited)word.value=row.target;reset();};
      panel.ontoggle=()=>{if(panel.open&&!edited)word.value=row.target;};
      return panel;
    }
    function letterPanel(){
      const text=el("input",{type:"text",maxLength:40,value:row.target||row.source});
      titleTrial=[...trials].find(t=>t.title && t.id===doc.id && t.page===doc.cursor && trialIndex(t)===selected);
      if(titleTrial)text.value=titleTrial.text;
      function rememberTitle(){
        if(titleTrial)trials.delete(titleTrial);
        titleTrial=null;
        if(text.value!==(row.target||row.source) || protect.value){
          titleTrial={title:true,id:doc.id,page:doc.cursor,row,text:text.value,protectedWord:protect.value};
          trials.add(titleTrial);
        }
        showTrials();
      }
      text.oninput=()=>{customRevision++;suggestions.replaceChildren();proposals.replaceChildren();rememberTitle();};
      const protect=el("select");
      const proposals=el("div",{className:"print-title-model"});
      let previous=null;
      function updateWords(){
        if(previous===row.source)return;
        if(!row.target&&text.value===previous)text.value=row.source;
        previous=row.source;
        proposals.replaceChildren();
        const words=[...new Set(row.source.split(/\s+/u).filter(Boolean))];
        protect.replaceChildren(option("",copy(saidGermanCopy["print-studio.no_protected_word"],"No protected word")),...words.map(s=>option(s,s)));
      }
      updateWords();
      edit.addEventListener("input",updateWords);
      if(titleTrial?.protectedWord)protect.value=titleTrial.protectedWord;
      protect.onchange=()=>{customRevision++;proposals.replaceChildren();suggestions.replaceChildren();rememberTitle();};
      const preview=mode=>compare(mode,undefined,undefined,undefined,undefined,false,text.value,protect.value||null);
      const translate=button(copy(saidGermanCopy["print-studio.translate_english_title_locally"],"Translate English title locally"),()=>run(async()=>{
        if(row.source.length>40||!/^[A-Z0-9]+(?: [A-Z0-9]+){1,7}$/.test(row.source))
          throw Error(tr(saidGermanCopy["print-studio.check_the_english_source_use_two_to_eight_uppercase_"],"Check the English source. Use two to eight uppercase words separated by single spaces."));
        proposals.replaceChildren();suggestions.replaceChildren();
        await save();
        message(status,copy(saidGermanCopy["print-studio.checking_capitalization_locally_"],"Checking capitalization locally …"));
        const fixed=protect.value, index=selected, current=revision, editVersion=customRevision;
        const validTitle=data=>edit.isConnected&&rows()[index]===row&&selected===index&&
          data.document===doc.id&&data.version===doc.version&&data.source===row.source&&
          current===revision&&editVersion===customRevision&&protect.value===fixed;
        const data=await api("translate_title",{...identity(),index:selected,noncommercial:true,protect:fixed||null});
        const terms=await reviewTerms("en");
        if(!validTitle(data))return;
        const reasons={unchanged:tr(saidGermanCopy["print-studio.unchanged"],"Unchanged"),name:tr(saidGermanCopy["print-studio.protected_word_missing_or_changed"],"Protected word missing or changed"),numbers:tr(saidGermanCopy["print-studio.numbers_differ"],"Numbers differ"),manual:tr(saidGermanCopy["print-studio.check_the_region_and_wording_manually"],"Check the region and wording manually")};
        const seen=new Set();
        for(const item of data.choices){
          const duplicate=seen.has(item.title);
          seen.add(item.title);
          const show=button(()=>tr(saidGermanCopy["print-studio.preview_title_"],"Preview title · ")+item.title,()=>{
            if(!validTitle(data)){proposals.replaceChildren();return;}
            suggestions.replaceChildren();
            text.value=item.title;
            rememberTitle();
            preview(item.mode);
          });
          proposals.append(el("p",{},item.reading+" → "+item.raw),el("strong",{},()=>tr(saidGermanCopy["print-studio.lettering_"],"Lettering · ")+item.title),
            el("p",{},reviewHints(data.source,item.title,terms,"en")),
            el("div",{},duplicate?tr(saidGermanCopy["print-studio.same_lettering_as_above"],"Same lettering as above"):item.reason?reasons[item.reason]:show));
        }
        message(status,copy(saidGermanCopy["print-studio.review_title_suggestions_translation_unchanged_"],"Review title suggestions. Translation unchanged."));
        proposals.scrollIntoView({block:"center"});
      }));
      return el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.change_letters_or_words"],"Change letters or words")),
        el("p",{},copy(saidGermanCopy["print-studio.german_help"],
          saidGermanCopy["print-studio.english_help"])),
        field(copy(saidGermanCopy["print-studio.protect_original_word"],"Protect original word"),protect),
        localMT&&el("div",{},el("p",{},copy(saidGermanCopy["print-studio.nllb_200_local_cpu_cc_by_nc_4_0_noncommercial_drafts_2"],"NLLB-200 · local CPU · CC BY-NC 4.0. Noncommercial drafts only. Compare the original with title case. Uppercase lettering omits a single final period.")),
          bar(translate,button(copy(saidGermanCopy["print-studio.unload_title_model"],"Unload title model"),()=>run(async()=>{await api("unload");message(status,copy(saidGermanCopy["print-studio.model_unloaded"],"Model unloaded"));}))),proposals),
        field(copy(saidGermanCopy["print-studio.new_title_line"],"New title line"),text),
        el("p",{},copy(saidGermanCopy["print-studio.white_lettering_with_a_dark_outline_use_three_to_ten"],"White lettering with a dark outline. Use three to ten uppercase letters of matching length. Choose a background plate or paper reconstruction.")),
        button(copy(saidGermanCopy["print-studio.preserve_original_letters"],"Preserve original letters"),()=>preview("inset")),bar(
          button(copy(saidGermanCopy["print-studio.compare_letters"],"Compare letters"),()=>preview("letters")),
          button(copy(saidGermanCopy["print-studio.compare_word_group"],"Compare word group"),()=>preview("words"))));
    }
    async function card(data,title,action){
      const blob=new Blob([Uint8Array.from(atob(data),c=>c.charCodeAt(0))],{type:"image/png"});
      const bmp=await createImageBitmap(blob);
      const view=el("canvas",{width:bmp.width,height:bmp.height,"aria-label":title});
      view.getContext("2d").drawImage(bmp,0,0);
      bmp.close();
      return el("div",{},view,action);
    }
    function compare(mode,angles,second,pair,language,matchFont=false,custom,protect){
      const sound=mode==="effects";
      const requestRevision=customRevision;
      const inset=mode==="inset";
      const letters=mode==="letters"||mode==="words"||inset;
      const tracking=mode==="tracking";
      const fit=mode==="inkfit";
      const turns=mode==="turns"||tracking,weight=mode==="outline"||fit;
      const lines=mode==="lines",heights=mode==="heights",transfer=mode==="transfer";
      return run(async()=>{
        if(heights&&(row.flow==="vertical"||row.target.includes("\n")))throw Error(tr(saidGermanCopy["print-studio.enter_one_horizontal_line_to_compare_heights_"],"Enter one horizontal line to compare heights."));
        if((lines||transfer)&&!row.target.trim())throw Error(tr(saidGermanCopy["print-studio.enter_a_translation_first_"],"Enter a translation first."));
        if(sound&&!custom&&!row.source.trim())throw Error(tr(saidGermanCopy["print-studio.enter_source_text_first_"],"Enter source text first."));
        if(letters&&(!row.source.trim()||!custom?.trim()))throw Error(tr(saidGermanCopy["print-studio.enter_the_source_text_and_a_new_title_line_"],"Enter the source text and a new title line."));
        if(!letters&&!sound&&!lines&&!transfer&&(!row.target.trim()||[...row.target].length>48||row.target.split("\n").length>4))
          throw Error(tr(saidGermanCopy["print-studio.use_up_to_48_characters_across_at_most_four_lines_or"],"Use up to 48 characters across at most four lines or columns."));
        if(row.w*row.h>250000||Math.max(row.w,row.h)>1600)
          throw Error(tr(saidGermanCopy["print-studio.select_up_to_250_000_pixels_with_neither_side_longer_2"],"Select up to 250,000 pixels with neither side longer than 1,600 pixels."));
        const target=row.target;
        await save();
        const source=donor.value;
        const state={...identity(),cursor:doc.cursor,revision};
        const valid=()=>requestRevision===customRevision&&doc.id===state.id&&doc.cursor===state.cursor&&revision===state.revision&&doc.version===state.version&&edit.isConnected&&rows()[selected]===row;
        if(sound&&second==="auto"){
          const {pairs}=await api("effect_partners",{...identity(),index:selected});
          if(!valid())return;
          if(pairs.length>1){
            suggestions.replaceChildren(el("p",{},copy(saidGermanCopy["print-studio.several_possible_sounds_check_the_reading_order_and_"],"Several possible sounds. Check the reading order and image.")),
              ...pairs.map(p=>button(()=>tr(saidGermanCopy["print-studio.regions_"],"Regions ")+(p.first+1)+" → "+(p.second+1)+" · "+p.source,()=>{
                if(!valid()){suggestions.replaceChildren();return;}
                compare("effects",undefined,p.second,p,language,matchFont);
              })),button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>suggestions.replaceChildren()));
            suggestions.scrollIntoView({block:"start"});
            message(status,()=>pairs.length+tr(saidGermanCopy["print-studio._possible_pairs_on_this_page_"]," possible pairs on this page."));
            return;
          }
          pair=pairs[0];
          second=pair?.second??null;
        }
        const first=pair?.first??selected;
        const indices=second==null?[first]:[first,second];
        const proof=await api("compare_"+(tracking?"turns":fit?"outline":mode),{
          ...identity(),index:first,fit_spacing:fit,...(tracking?{tracking:angles}:{angles}),second,custom,protect,match_font:matchFont,reference:transfer?source.split("-").map(Number):undefined
        });
        if(letters&&(!valid()||proof.id!==state.id||proof.cursor!==state.cursor||proof.version!==state.version||
            proof.index!==first||proof.target!==custom)){
          suggestions.replaceChildren();
          throw Error(tr(saidGermanCopy["print-studio.title_line_changed_compare_again_"],"Title line changed. Compare again."));
        }
        if(sound&&(!valid()||proof.id!==state.id||proof.version!==state.version||proof.cursor!==state.cursor||
            proof.first!==first||proof.second!==(second??null)||
            (custom&&proof.choices.some(c=>!Array.isArray(c.targets)||c.targets.length!==custom.length||custom.some((t,i)=>c.targets[i]!==t))))){
          suggestions.replaceChildren();
          throw Error(tr(saidGermanCopy["print-studio.passage_changed_recalculate_"],"Passage changed. Recalculate."));
        }
        const {choices,original,current,uncertain,reference,reference_width,baseline,known,source:phrase,conflict,keep}=proof;
        if(sound&&proof.too_large)throw Error(tr("Die beiden Ausschnitte sind zusammen zu groß. Prüfe sie einzeln.","The two crops are too large together. Preview each one separately."));
        if(sound&&conflict)throw Error(tr(saidGermanCopy["print-studio.check_overlapping_masks_"],"Check overlapping masks · ")+conflict.map(i=>i+1).join(", "));
        if(sound&&!choices.length)throw Error(custom?tr(saidGermanCopy["print-studio.text_does_not_fit_check_characters_mask_and_availabl"],"Text does not fit. Check characters, mask and available fonts."):known?tr(saidGermanCopy["print-studio.no_suitable_split_check_masks_font_and_space_"],"No suitable split. Check masks, font and space."):tr(saidGermanCopy["print-studio.no_local_sound_entry_check_text_and_reading_order_"],"No local sound entry. Check text and reading order."));
        const terms=sound||inset?await reviewTerms(language):null;
        const reading=pair?({down:tr(saidGermanCopy["print-studio.top_to_bottom"],"top to bottom"),ltr:tr(saidGermanCopy["print-studio.left_to_right_3"],"left to right"),rtl:tr(saidGermanCopy["print-studio.right_to_left_3"],"right to left")}[pair.axis]):"";
        if(sound&&(!valid()||!indices.includes(selected)||phrase!==indices.map(i=>rows()[i].source.trim()).join("")))return;
      if(inset&&!choices.length)throw Error(tr(saidGermanCopy["print-studio.cannot_isolate_letters_check_the_reading_background_"],"Cannot isolate letters. Check the reading, background and protected word."));
      if(letters&&!choices.length)throw Error(tr(saidGermanCopy["print-studio.no_clear_split_check_the_protected_word_reading_and_"],"No clear split. Check the protected word, reading and selection or set individual regions manually."));
      if(weight&&!choices.length)throw Error(tr(saidGermanCopy["print-studio.no_other_outline_fits_check_the_outline_width_manual"],"No other outline fits. Check the outline width manually."));
      if(turns&&!choices.length)throw Error(tr(saidGermanCopy["print-studio.no_visible_change_choose_other_angles_or_a_larger_re"],"No visible change. Choose other angles or a larger region."));
        if(transfer&&!choices.length)throw Error(tr(saidGermanCopy["print-studio.no_visible_change_choose_another_style_reference_"],"No visible change. Choose another style reference."));
        if(heights&&!choices.length)throw Error(tr(saidGermanCopy["print-studio.no_distinct_height_variation_set_heights_manually_"],"No distinct height variation. Set heights manually."));
        if(lines&&!choices.length)throw Error(tr(saidGermanCopy["print-studio.no_alternative_fits_check_spacing_and_the_mask_"],"No alternative fits. Check spacing and the mask."));
        if(!choices.length)throw Error(tr(saidGermanCopy["print-studio.no_suitable_font_fits_check_the_translation_mask_and"],"No suitable font fits. Check the translation, mask and available fonts."));
        const cards=original?[await card(original,lines?tr(saidGermanCopy["print-studio.current_line_breaks"],"Current line breaks"):tr(saidGermanCopy["print-studio.source_lettering"],"Source lettering"),lines?copy(saidGermanCopy["print-studio.current_line_breaks"],"Current line breaks"):"Original")]:[];
      if(sound&&proof.compact)cards.push(el("p",{},copy("Zwei Ausschnitte in Wortreihenfolge. Auf der Seite bleibt jeder Teil an seinem Platz.","Two crops in word order. Each part keeps its position on the page.")));
      if(letters){
        const parts=choices[0].regions;
        const summary=parts.map(r=>r.source+" → "+r.target).join(" · ");
        const originalView=cards[0].querySelector("canvas");
        const ctx=originalView.getContext("2d");
        ctx.strokeStyle="#00ab90";
        ctx.lineWidth=Math.max(1,Math.round(row.w/400));
        if(!inset)for(const r of parts)ctx.strokeRect(r.x-row.x,r.y-row.y,r.w,r.h);
        for(const choice of choices){
          const face=Array.from(font.options).find(o=>o.value===choice.font)?.textContent||choice.font;
          const use=button(()=>inset?tr(saidGermanCopy["print-studio.label_21"]+face+saidGermanCopy["print-studio.label_22"],"Set effect in "+face):mode==="words"?tr(saidGermanCopy["print-studio.label_21"]+face+saidGermanCopy["print-studio.label_23"],"Set words in "+face):tr(saidGermanCopy["print-studio.label_21"]+face+saidGermanCopy["print-studio.label_24"],"Split using "+face),()=>run(async()=>{
            if(!valid()||selected!==first||!use.isConnected)
              throw Error(tr(saidGermanCopy["print-studio.draft_changed_check_the_lettering_again_"],"Draft changed. Check the lettering again."));
            if(row.target&&!confirm(tr(saidGermanCopy["print-studio.replace_the_current_translation_and_region_with_the_"],"Replace the current translation and region with the selected changes?")))return;
            const edits=structuredClone(doc.edits);
            edits[state.cursor].splice(first,1,...choice.regions);
            await applyReviewed(edits,titleTrial?.text===custom?titleTrial:undefined);
            message(status,()=>(inset?tr(saidGermanCopy["print-studio.effect_saved_"],"Effect saved · "):mode==="words"?tr(saidGermanCopy["print-studio.word_group_saved_"],"Word group saved · "):tr(saidGermanCopy["print-studio.letters_saved_"],"Letters saved · "))+summary+tr(saidGermanCopy["print-studio._check_the_full_page_"],". Check the full page."));
          }));
          cards.push(await card(choice.image,custom+" · "+face,bar(()=>face+(choice.regions[0].hollow?tr(saidGermanCopy["print-studio._open_interiors"]," · Open interiors"):""),use)));
        }
        if(!valid())return;
        suggestions.replaceChildren(el("p",{},row.source+" → "+custom),...(inset?[el("p",{},reviewHints(row.source,custom,terms,language,true))]:[]),el("p",{},inset?()=> (row.background!=="plate"?tr(saidGermanCopy["print-studio.restored_paper_may_lack_hidden_details_"],"Restored paper may lack hidden details. "):"")+tr(saidGermanCopy["print-studio.matching_letters_come_from_this_line_the_selected_fo"],"Matching letters come from this line. The selected font supplies missing shapes."):summary,
          !inset&&copy(saidGermanCopy["print-studio._only_the_marked_areas_will_change_applying_replaces"],". Only the marked areas will change. Applying replaces the current selection. The previous version is in the history.")),el("div",{className:"print-faces"},cards),button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>suggestions.replaceChildren()));
        suggestions.scrollIntoView({block:"start"});
        message(status,inset?copy(saidGermanCopy["print-studio.check_the_order_and_outlines_before_applying_"],"Check the order and outlines before applying."):mode==="words"?copy(saidGermanCopy["print-studio.check_word_boundaries_against_the_original_"],"Check word boundaries against the original."):copy(saidGermanCopy["print-studio.check_the_letters_against_the_original_"],"Check the letters against the original."));
        return;
      }
        if(reference)cards.push(await card(reference,tr(saidGermanCopy["print-studio.reference_lettering"],"Reference lettering"),copy(saidGermanCopy["print-studio.style_reference"],"Style reference")));
      const px=value=>value.toFixed(1).replace(".",tr(saidGermanCopy["print-studio.__3"],"."))+" px";
      const inkDifference=item=>{
        const color=item.color_delta;
        if(!color)return "";
        const signed=v=>(v>0?"+":"")+v;
        return tr(saidGermanCopy["print-studio._outline_core_rgb_difference_"]," · Outline core RGB difference ")+color.rgb.map(signed).join("/")+
          tr(saidGermanCopy["print-studio._luma_"]," · Luma ")+signed(color.luma);
      };
      const contourProfile=item=>{
        const p=item.profile;
        if(!p)return "";
        const signed=v=>(v>0?"+":"")+px(v);
        return (item.profile_choice?tr(saidGermanCopy["print-studio._closer_line_profile"]," · Closer line profile"):"")+
          tr(saidGermanCopy["print-studio._top_"]," · Top ")+signed(p.top)+tr(saidGermanCopy["print-studio._bottom_"]," · Bottom ")+signed(p.bottom)+
          tr(saidGermanCopy["print-studio._right_vs_left_"]," · Right vs left ")+signed(p.rise)+
          tr(saidGermanCopy["print-studio._bow_centre_"]," · Bow centre ")+signed(p.bow)+
          tr(saidGermanCopy["print-studio._largest_deviation_"]," · Largest deviation ")+px(p.peak);
      };
      const outlineInfo=item=>tr(saidGermanCopy["print-studio.measured_"],"Measured ")+px(item.measured)+(fit?tr(saidGermanCopy["print-studio._separate_shapes_"]," · Separate shapes ")+item.separated:tr(saidGermanCopy["print-studio._outline_components_"]," · Outline components ")+item.groups)+contourProfile(item)+inkDifference(item);
      let weightNote="";
      if(fit){
        const top=choices[0];
        weightNote=(uncertain?tr(saidGermanCopy["print-studio.uncertain_measurement_check_edges_and_strokes_"],"Uncertain measurement. Check edges and strokes. "):"")+tr(saidGermanCopy["print-studio.original_about_"],"Original about ")+px(reference_width)+". "+
          (keep?tr(saidGermanCopy["print-studio.no_better_option_measured_"],"No better option measured."):tr(saidGermanCopy["print-studio.preview_suggestion_"],"Preview suggestion · ")+top.stroke+tr(saidGermanCopy["print-studio._px_outline_and_"]," px outline and ")+top.tracking+tr(saidGermanCopy["print-studio._extra_spacing_"],"% extra spacing."))+
          tr(saidGermanCopy["print-studio.for_similar_outlines_separate_shapes_are_preferred_d"],"For similar outlines, separate shapes are preferred. Dots and accents may count separately. Check size and legibility.");
      }else if(weight){
        const best=[...choices, ...(baseline?[baseline]:[])].sort((a,b)=>Math.abs(a.measured-reference_width)-Math.abs(b.measured-reference_width))[0];
        weightNote=(uncertain?tr(saidGermanCopy["print-studio.uncertain_measurement_check_edges_and_strokes_"],"Uncertain measurement. Check the edge and stroke selection. "):"")+tr(saidGermanCopy["print-studio.original_about_"],"Original about ")+px(reference_width)+". "+
          (best===baseline?tr(saidGermanCopy["print-studio.the_current_outline_is_closest_"],"The current outline is closest."):tr(saidGermanCopy["print-studio.closest_measurement_at_"],"Closest measurement at ")+best.stroke+tr(saidGermanCopy["print-studio._px_outline_"]," px outline."))+
          tr(saidGermanCopy["print-studio._fewer_separate_outline_components_may_mean_letters_"]," Fewer separate outline components may mean letters are touching.");
      }
      if(weight&&(baseline?.color_delta||choices.some(item=>item.color_delta))){
        weightNote+=tr(saidGermanCopy["print-studio._visible_outline_minus_original_using_0_to_255_chann"],
          " Visible outline minus original, using 0 to 255 channel values. Positive luma means lighter ink.");
      }
      if(weight&&(baseline?.profile||choices.some(item=>item.profile))){
        weightNote+=tr(saidGermanCopy["print-studio._five_samples_along_the_line_top_and_bottom_show_med"],
          " Five samples along the line. Top and bottom show median offsets from the original. Positive means down. Bow centre is relative to the line between the ends. Different letter shapes can affect these values.");
      }
      if(current)cards.push(await card(current,heights?tr(saidGermanCopy["print-studio.current_heights"],"Current heights"):tr(saidGermanCopy["print-studio.current_lettering"],"Current lettering"),weight?
        el("p",{},tr(saidGermanCopy["print-studio.current_"],"Current ")+baseline.stroke+" px · "+(fit?baseline.tracking+tr(saidGermanCopy["print-studio._extra_spacing__2"],"% extra spacing · "):"")+outlineInfo(baseline)):tr(saidGermanCopy["print-studio.current_lettering"],"Current lettering")));
      for(const choice of choices){
        if(sound){
          const text=choice.targets.join(" · ");
          const face=choice.font&&Array.from(font.options).find(o=>o.value===choice.font)?.textContent;
          const verify=()=>{
            if(!valid()||choice.targets.length!==indices.length)
              throw Error(tr(saidGermanCopy["print-studio.draft_changed_compare_the_sounds_again_"],"Draft changed. Compare the sounds again."));
          };
          const narrow=choice.narrow;
          const accept=settings=>button(narrow?()=>tr(saidGermanCopy["print-studio.label_21"]+narrow.width+saidGermanCopy["print-studio.label_25"],"Apply at "+narrow.width+"% width"):settings?copy(saidGermanCopy["print-studio.apply_with_outline_and_spacing"],"Apply with outline and spacing"):face?()=>tr(saidGermanCopy["print-studio.label_21"]+face+saidGermanCopy["print-studio.label_26"],"Apply with "+face):second==null?copy(saidGermanCopy["print-studio.apply_word"],"Apply word"):copy(saidGermanCopy["print-studio.apply_both_parts"],"Apply both parts"),()=>run(async()=>{
            verify();
            if(indices.some((id,i)=>rows()[id].target&&rows()[id].target!==choice.targets[i])&&!confirm(tr(saidGermanCopy["print-studio.replace_translations_in_the_selected_regions_"],"Replace translations in the selected regions?")))return;
            const edits=structuredClone(doc.edits);
            indices.forEach((id,i)=>{
              const r=edits[state.cursor][id];
              if(r.target!==choice.targets[i])resetLetters(r);
              if(narrow)r.width=narrow.width;
              r.target=choice.targets[i];
              if(face)r.font=choice.font;
              if(settings?.[i].stroke!=null){
                r.stroke=settings[i].stroke;
                if(settings[i].tracking)r.tracking=settings[i].tracking;else delete r.tracking;
              }
            });
            await applyReviewed(edits,custom?soundTrial:undefined);
            message(status,()=>tr(saidGermanCopy["print-studio.sound_saved_check_the_full_page_"],"Sound saved. Check the full page."));
          }));
          const extra=el("div");
          const eligible=choice.targets.every((t,i)=>rows()[indices[i]].flow==="ltr"&&/^[\p{Script=Latin}0-9!?.,…–'’-]{2,16}$/u.test(t.normalize("NFC")));
          const refine=eligible&&button(copy(saidGermanCopy["print-studio.check_outline_and_spacing"],"Check outline and spacing"),()=>run(async()=>{
            verify();
            extra.replaceChildren();
            message(status,copy(saidGermanCopy["print-studio.checking_against_the_original_"],"Checking against the original …"));
            const result=await api("compare_effects",{...identity(),index:first,second,custom:choice.targets,fit_spacing:true,proof_font:choice.font});
            verify();
            const fitted=result.choices.find(c=>c.settings);
            if(result.id!==state.id||result.version!==state.version||result.cursor!==state.cursor||
                result.first!==first||result.second!==(second??null)||result.source!==phrase||
                (fitted&&((fitted.font??null)!==(choice.font??null)||
                  fitted.targets.length!==indices.length||fitted.settings.length!==indices.length||
                  indices.some((id,i)=>{
                    const s=fitted.settings[i];
                    return fitted.targets[i]!==choice.targets[i]||!s||Object.keys(s).length!==0&&
                      !(Number.isInteger(s.stroke)&&s.stroke>=0&&s.stroke<=20&&
                        Number.isInteger(s.tracking)&&s.tracking>=0&&s.tracking<=40);
                  })))){
              throw Error(tr(saidGermanCopy["print-studio.passage_changed_recalculate_"],"Passage changed. Recalculate."));
            }
            if(!fitted){
              extra.replaceChildren(el("p",{},result.fit_status==="unchanged"?tr(saidGermanCopy["print-studio.no_improvement_measured_"],"No improvement measured."):tr(saidGermanCopy["print-studio.a_light_fill_and_dark_outline_without_depth_are_requ"],"A light fill and dark outline without depth are required. Check each region.")));
            }else{
              const notes=fitted.settings.map((s,i)=>el("p",{},tr(saidGermanCopy["print-studio.region_"],"Region ")+(indices[i]+1)+" · "+choice.targets[i]+" · "+(s.stroke==null?tr(saidGermanCopy["print-studio.keep_settings"],"Keep settings"):s.stroke+tr(saidGermanCopy["print-studio._px_outline__2"]," px outline · ")+s.tracking+tr(saidGermanCopy["print-studio._spacing"],"% spacing"))));
              extra.replaceChildren(await card(fitted.image,text+tr(saidGermanCopy["print-studio._outline_and_spacing"]," · Outline and spacing"),el("div",{},
                result.uncertain&&el("strong",{},copy(saidGermanCopy["print-studio.uncertain_measurement_check_edges_and_strokes__2"],"Uncertain measurement. Check edges and strokes.")),...notes,accept(fitted.settings))));
            }
            extra.scrollIntoView({block:"center"});
            message(status,fitted?copy(saidGermanCopy["print-studio.preview_ready_draft_unchanged_"],"Preview ready. Draft unchanged."):copy(saidGermanCopy["print-studio.no_additional_preview_draft_unchanged_"],"No additional preview. Draft unchanged."));
          }));
          cards.push(await card(choice.image,narrow?text+tr(saidGermanCopy["print-studio._narrow"]," · narrow"):face?text+" · "+face:text,el("div",{},el("pre",{},text),narrow?el("p",{},()=>tr(saidGermanCopy["print-studio.label_27"]+narrow.before+saidGermanCopy["print-studio.label_28"]+narrow.after+saidGermanCopy["print-studio.label_29"]+narrow.original+saidGermanCopy["print-studio.label_30"],"Letter height "+narrow.before+" → "+narrow.after+" px · selected strokes "+narrow.original+" px. Check readability.")):matchFont&&el("strong",{},face||copy(saidGermanCopy["print-studio.current_font"],"Current font")),el("p",{},reviewHints(phrase,choice.targets.join(" "),terms,language,true)),accept(),refine,extra)));
          continue;
        }
        if(weight){
          const label=choice.stroke+tr(saidGermanCopy["print-studio._px_outline"]," px outline")+(fit?" · "+choice.tracking+tr(saidGermanCopy["print-studio._spacing"],"% spacing"):"");
          cards.push(await card(choice.image,label,bar(button(tr(label+saidGermanCopy["print-studio.label_26"],"Apply "+label),()=>{
            row.stroke=choice.stroke;
            if(fit){if(choice.tracking)row.tracking=choice.tracking;else delete row.tracking;}
            change();fields();
          }),outlineInfo(choice))));
          continue;
        }
        if(tracking){
          const label=choice.tracking?choice.tracking+tr(saidGermanCopy["print-studio._extra_spacing"],"% extra spacing"):tr(saidGermanCopy["print-studio.no_extra_spacing"],"No extra spacing");
          cards.push(await card(choice.image,label,button(tr(label+saidGermanCopy["print-studio.label_26"],"Apply "+label),()=>{
            if(choice.tracking)row.tracking=choice.tracking;else delete row.tracking;
            change();fields();
          })));
          continue;
        }
        if(turns){
          const label={fan:tr(saidGermanCopy["print-studio.fan"],"Fan"),reverse:tr(saidGermanCopy["print-studio.reverse_fan"],"Reverse fan"),swing:tr(saidGermanCopy["print-studio.alternating_angles"],"Alternating angles"),manual:tr(saidGermanCopy["print-studio.individual_angles"],"Individual angles")}[choice.variant];
          cards.push(await card(choice.image,label,bar(button(tr(label+saidGermanCopy["print-studio.label_26"],"Apply "+label),()=>{
            if(choice.turns.some(Boolean))row.turns=choice.turns;else delete row.turns;
            change();fields();
          }),choice.turns.join("° · ")+"°")));
          continue;
        }
          if(transfer){
            const name={face:[saidGermanCopy["print-studio.font"],"Font"],paint:[saidGermanCopy["print-studio.font_and_colors"],"Font and colors"],
              warp:[saidGermanCopy["print-studio.with_distortion"],"With distortion"],scaled:[saidGermanCopy["print-studio.with_distortion_and_scaled_outline"],"With distortion and scaled outline"]}[choice.variant];
            cards.push(await card(choice.image,tr(...name),button(()=>tr(name[0]+saidGermanCopy["print-studio.label_26"],"Apply "+name[1]),()=>{
              if(donor.value!==source||row.target!==target)return;
              if(choice.style.ink&&!choice.style.ink_end)delete row.ink_end;
              if(choice.style.ink&&!choice.style.ink_split)delete row.ink_split;
              Object.assign(row,choice.style);change();fields();
            })));
            continue;
          }
          if(heights){
            const label=()=>tr(choice.strength+saidGermanCopy["print-studio.label_31"],"Apply "+choice.strength+"% of height variation");
            cards.push(await card(choice.image,label(),bar(button(label,()=>{
              Object.assign(row,choice.heights);change();fields();
            }),Object.values(choice.heights).join(" · "))));
            continue;
          }
          if(lines){
            const n=choice.target.split("\n").length;
            const label=()=>row.flow==="vertical"
              ?tr(n===1?saidGermanCopy["print-studio.use_one_column"]:n+saidGermanCopy["print-studio.label_32"],n===1?"Use one column":"Use "+n+" columns")
              :tr(n===1?saidGermanCopy["print-studio.use_one_line"]:n+saidGermanCopy["print-studio.label_33"],n===1?"Use one line":"Use "+n+" lines");
            cards.push(await card(choice.image,choice.target,button(label,()=>{
              delete row.turns;row.target=choice.target;change();fields();
            })));
            continue;
          }
          const title=Array.from(font.options).find(o=>o.value===choice.font).textContent;
          cards.push(await card(choice.image,tr(saidGermanCopy["print-studio.font_sample_"],"Font sample ")+title,button(()=>tr(title+saidGermanCopy["print-studio.label_26"],"Use "+title),()=>{
            row.font=choice.font;change();fields();
          })));
        }
        if(row.target!==target || !edit.isConnected || (transfer&&source!==donor.value))return;
        if(sound&&!valid())return;
        suggestions.replaceChildren(el("p",{},sound?()=>(
          (custom?tr(saidGermanCopy["print-studio.custom_lettering"],"Custom lettering"):(pair?tr(saidGermanCopy["print-studio.suggested_pair_"],"Suggested pair · ")+reading+" · ":tr(saidGermanCopy["print-studio.sound_"],"Sound · "))+phrase)+" · "+tr(saidGermanCopy["print-studio.region_"],"Region ")+indices.map(i=>i+1).join(" → ")+tr(saidGermanCopy["print-studio._check_on_the_page_"],". Check on the page.")+(matchFont?(choices.some(c=>c.font)?(uncertain?tr(saidGermanCopy["print-studio._uncertain_stroke_selection_"]," Uncertain stroke selection."):"")+tr(saidGermanCopy["print-studio._each_region_keeps_its_outline_and_shape_"]," Each region keeps its outline and shape."):tr(saidGermanCopy["print-studio._no_alternative_font_available_"]," No alternative font available.")):"")):weight?weightNote:tracking?copy(saidGermanCopy["print-studio.check_spacing_and_outline_individual_angles_are_pres"],"Check spacing and outline. Individual angles are preserved."):turns?copy(saidGermanCopy["print-studio.check_angles_on_the_translated_word_"],"Check angles on the translated word."):transfer?copy(
          saidGermanCopy["print-studio.the_scaled_option_adjusts_outline_and_depth_to_the_s"],
          "The scaled option adjusts outline and depth to the shorter side. Text, mask and background stay unchanged."):heights?()=>(
          (uncertain?tr(saidGermanCopy["print-studio.uncertain_outline_check_edges_and_punctuation_"],"Uncertain outline. Check edges and punctuation. "):"")+
          tr(saidGermanCopy["print-studio.only_the_five_heights_from_left_to_right_will_change"],"Only the five heights from left to right will change.")):lines?copy(saidGermanCopy["print-studio.check_the_crop_applying_this_option_replaces_existin"],"Check the crop. Applying this option replaces existing line breaks."):copy(saidGermanCopy["print-studio.samples_match_stroke_weight_and_placement_check_the_"],"Samples match stroke weight and placement. Check the letters and readability. Only the font changes.")),
          el("div",{className:"print-faces"},cards),button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>suggestions.replaceChildren()));
        suggestions.scrollIntoView({block:"start"});
        message(status,()=>choices.length+(sound?tr(saidGermanCopy["print-studio._sound_options"]," sound options"):weight?tr(saidGermanCopy["print-studio._outline_options"]," outline options"):tracking?tr(saidGermanCopy["print-studio._spacing_options"]," spacing options"):turns?tr(saidGermanCopy["print-studio._angle_options"]," angle options"):transfer?tr(saidGermanCopy["print-studio._style_options"]," style options"):heights?tr(saidGermanCopy["print-studio._height_options"]," height options"):lines?tr(saidGermanCopy["print-studio._line_break_options"]," line break options"):tr(saidGermanCopy["print-studio._local_font_samples"]," local font samples")));
      });
    }
    const pipette=button(copy(saidGermanCopy["print-studio.pick_color"],"Pick color"),()=>run(async()=>{
      await save();
      colorDialog(editor,image,row,point=>api("sample_color",{...identity(),index:selected,point}),(key,value)=>{
        if(row[key]?.toLowerCase()===value){pipette.focus();return;}
        const reset=key==="paper"&&row.strokes;
        if(key==="paper")strokes.clear();
        row[key]=value;change();fields();
        controls.querySelector(".pick-color")?.focus();
        message(status,()=>tr(saidGermanCopy["print-studio.label_34"]+value+saidGermanCopy["print-studio.__2"],"Applied color "+value+".")+(reset?tr(saidGermanCopy["print-studio._select_strokes_again_"]," Select strokes again."):""));
      },tr);
    }),{className:"pick-color"});
    const analyze=button(copy(saidGermanCopy["print-studio.measure_style"],"Measure style"),()=>run(async()=>{
      await save();
      const result=await api("measure",{...identity(),index:selected});
      const style=result.style;
      const names=()=>({font:tr(saidGermanCopy["print-studio.font"],"Font"),scale:tr(saidGermanCopy["print-studio.size_"],"Size %"),width:tr(saidGermanCopy["print-studio.width_"],"Width %"),skew:tr(saidGermanCopy["print-studio.slant_"],"Slant %"),bow:tr(saidGermanCopy["print-studio.arc_"],"Arc %"),ink:tr(saidGermanCopy["print-studio.ink"],"Ink"),paper:tr(saidGermanCopy["print-studio.fill"],"Fill"),angle:tr(saidGermanCopy["print-studio.rotation_"],"Rotation °"),stroke:tr(saidGermanCopy["print-studio.outline_px_"],"Outline (px)"),taper:tr(saidGermanCopy["print-studio.taper_"],"Taper %"),outline:tr(saidGermanCopy["print-studio.outline_color"],"Outline color"),background:tr(saidGermanCopy["print-studio.background"],"Background")});
      const values=()=>({solid:tr(saidGermanCopy["print-studio.solid_fill"],"Solid fill"),plate:tr(saidGermanCopy["print-studio.background_image"],"Background image")});
      suggestions.replaceChildren(el("p",{},result.picked?copy(saidGermanCopy["print-studio.selected_strokes_"],"Selected strokes · "):"",result.uncertain?copy(saidGermanCopy["print-studio.uncertain_shape_or_edge_contact_check_before_applyin"],"Uncertain shape or edge contact. Check before applying. "):copy(saidGermanCopy["print-studio.measured_suggestion_"],"Measured suggestion · "),
        ()=>{const keys=names(),options=values();return Object.entries(style).map(([k,v])=>keys[k]+" "+(options[v]??v)).join(" · ");}),
        style.paper&&button(copy(saidGermanCopy["print-studio.apply_fill_color_only"],"Apply fill color only"),()=>{
          if(row.paper!==style.paper){
            strokes.clear();row.paper=style.paper;change();fields();
          }else suggestions.replaceChildren();
          message(status,copy(saidGermanCopy["print-studio.fill_color_checked_select_strokes_"],"Fill color checked. Select strokes."));
        }),
        button(copy(saidGermanCopy["print-studio.apply_style"],"Apply style"),()=>{
          const keep=row.background==="strokes"?{paper:row.paper,background:row.background}:{};
          if(!keep.paper&&(row.strokes||row.repair_lines))strokes.clear();
          Object.assign(row,style,keep);change();fields();
        }),
        button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>suggestions.replaceChildren()));
      message(status,()=>result.pixels+tr(saidGermanCopy["print-studio._contrast_pixels_checked"]," contrast pixels checked")+(result.match!==null?tr(saidGermanCopy["print-studio._shape_match_"]," · Shape match ")+Math.round(result.match*100)+tr(saidGermanCopy["print-studio._out_of_100"]," out of 100"):""));
    }));
    edit.addEventListener("input",()=>suggestions.replaceChildren());
    const hollow=el("input",{type:"checkbox",checked:!!row.hollow});
    hollow.disabled=!!row.ink_end;
    hollow.onchange=()=>{row.hollow=hollow.checked;change();};
    function gradient(end,split){
      if(split)row.ink_split=split;else delete row.ink_split;
      if(end){row.ink_end=end;row.hollow=false;}else delete row.ink_end;
      change();fields(true);
      const panel=controls.querySelector(".print-ink-controls");
      panel.querySelector(".print-ink-focus").focus();
    }
    const autoFit=button(copy(saidGermanCopy["print-studio.auto_fit_lettering"],"Auto-fit lettering"),()=>run(async()=>{
      message(status,copy(saidGermanCopy["print-studio.comparing_the_reconstructed_source_text_with_the_ori"],"Comparing the reconstructed source text with the original …"));
      const {fit,valid}=await measureInk("auto_fit");
      if(!valid())return;
      const metrics=values=>()=>{
        const value=n=>n.toFixed(1).replace(".",tr(saidGermanCopy["print-studio.__3"],"."));
        return tr(saidGermanCopy["print-studio.overlap_"],"Overlap ")+value(100*values[0])+
          tr(saidGermanCopy["print-studio._color_error_"],"% · Color error ")+value(values[1])+
          tr(saidGermanCopy["print-studio._of_255_weakest_section_"]," of 255 · Weakest section ")+value(100*values[2])+" %";
      };
      const panels=[
        await card(fit.original,tr("Original","Original"),copy("Original","Original")),
        ...(fit.trace?.label?[]:[await card(fit.previous,tr(saidGermanCopy["print-studio.source_before"],"Source before"),el("div",{},copy(saidGermanCopy["print-studio.before"],"Before"),el("p",{},metrics(fit.before)))),
        await card(fit.proof,tr(saidGermanCopy["print-studio.best_source_trial"],"Best source trial"),el("div",{},copy(saidGermanCopy["print-studio.trial"],"Trial"),el("p",{},metrics(fit.after))))])
      ];
      if(fit.current_target)panels.push(await card(fit.current_target,tr(saidGermanCopy["print-studio.current_translation"],"Current translation"),copy(saidGermanCopy["print-studio.current_translation_2"],"Current translation")));
      if(fit.target)panels.push(await card(fit.target,tr(saidGermanCopy["print-studio.translation_after_fitting"],"Translation after fitting"),copy(saidGermanCopy["print-studio.check_target_text"],"Check translation")));
      if(!valid())return;
      if(fit.trace){
        const trace=fit.trace;
        const replay=await card(trace.source,tr(saidGermanCopy["print-studio.contour_proof"],"Contour proof"),el("div",{},
          copy(saidGermanCopy["print-studio.traced_source"],"Traced source"),el("p",{},metrics(trace.score))));
        const translation=await card(trace.target,tr(saidGermanCopy["print-studio.translation_using_contours"],"Translation using contours"),row.target);
        if(!valid())return;
        const takeTrace=button(copy(saidGermanCopy["print-studio.apply_contour_proof"],"Apply contour proof"),()=>run(async()=>{
          if(!valid()||!takeTrace.isConnected)throw Error(tr(saidGermanCopy["print-studio.region_changed_check_again_"],"Region changed. Check again."));
          const edits=structuredClone(doc.edits);
          edits[doc.cursor][selected]=trace.plan;
          await applyReviewed(edits);
          message(status,copy(saidGermanCopy["print-studio.contours_saved_review_the_translation_in_the_preview"],"Contours saved. Review the translation in the preview."));
        }));
        suggestions.replaceChildren(
          el("p",{},copy(saidGermanCopy["print-studio.scores_compare_the_traced_source_with_the_original_r"],
            "Scores compare the traced source with the original. Review the translation separately.")),
          ...(trace.coarse?[el("small",{className:"print-trace-gain"},()=>
            tr(saidGermanCopy["print-studio.finer_source_outline_selected_first_pass_"],"Finer source outline selected. First pass · ")+metrics(trace.coarse)())]:[]),
          el("div",{className:"print-faces"},panels[0],replay,translation),
          trace.label?el("p",{},copy(saidGermanCopy["print-studio.translation_typeset_by_colour_size_and_ink_coverage_"],
            "Translation typeset by colour, size and ink coverage. Check letters and shadows.")):
          el("p",{},()=>tr(saidGermanCopy["print-studio.source_shapes_reused_"],"Source shapes reused: ")+trace.reused+
            (trace.missing?tr(saidGermanCopy["print-studio._newly_typeset_"]," · Newly typeset: ")+Array.from(trace.missing).join(", "):"")),
          letteringComparison(panels[0],translation),
          bar(takeTrace,button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>{suggestions.replaceChildren();autoFit.focus();})),
          ...(trace.label?[]:[el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.show_font_comparison"],"Show font comparison")),el("div",{className:"print-faces"},panels.slice(1)))]));
        message(status,copy(saidGermanCopy["print-studio.contour_proof_ready_not_yet_applied_"],"Contour proof ready. Not yet applied."));
        suggestions.scrollIntoView({block:"start"});return;
      }
      const names={font:[saidGermanCopy["print-studio.ink"],"Font"],angle:[saidGermanCopy["print-studio.rotation"],"Rotation"],scale:[saidGermanCopy["print-studio.size"],"Size"],width:[saidGermanCopy["print-studio.width"],"Width"],
        skew:[saidGermanCopy["print-studio.slant"],"Slant"],bow:[saidGermanCopy["print-studio.bow"],"Bow"],taper:[saidGermanCopy["print-studio.taper"],"Taper"],stroke:[saidGermanCopy["print-studio.outline_width"],"Outline width"],
        ink:[saidGermanCopy["print-studio.ink_2"],"Ink"],outline:[saidGermanCopy["print-studio.outline_color_2"],"Outline color"]};
      const changes=Object.entries(fit.changes);
      const accepted=!!fit.target&&changes.length>0;
      const discard=button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>{suggestions.replaceChildren();autoFit.focus();});
      const take=accepted&&button(copy(saidGermanCopy["print-studio.apply_correction"],"Apply correction"),()=>run(async()=>{
        if(!valid()||!take.isConnected)throw Error(tr(saidGermanCopy["print-studio.region_changed_run_the_comparison_again_"],"Region changed. Run the comparison again."));
        const edits=structuredClone(doc.edits);
        Object.assign(edits[doc.cursor][selected],fit.changes);
        await applyReviewed(edits);
        message(status,copy(saidGermanCopy["print-studio.correction_saved_check_the_translation_on_the_page_"],"Correction saved. Check the translation on the page."));
      }));
      suggestions.replaceChildren(
        el("p",{},()=>fit.attempts+tr(saidGermanCopy["print-studio._settings_tested_on_the_source_only_line_geometry_is"]," settings tested on the source. Only line geometry is compared for the translation.")),
        el("div",{className:"print-faces"},panels),
        ...(fit.line&&accepted?[el("p",{},()=>tr(saidGermanCopy["print-studio.mean_translation_edge_error_before_and_after_height_"],"Mean translation edge error before and after height fitting ")+
          fit.line.before.mean+" → "+fit.line.after.mean+" px")]:[]),
        ...(accepted?[el("p",{},()=>changes.map(([key,value])=>tr(...names[key])+" "+(row[key]??tr(saidGermanCopy["print-studio.default"],"default"))+" → "+value).join(" · "))]:
          [el("p",{},fit.target_failed?copy(saidGermanCopy["print-studio.cannot_render_the_translation_with_this_font_choose_"],"Cannot render the translation with this font. Choose another."):
            copy(saidGermanCopy["print-studio.no_reliable_improvement_current_settings_are_preserv"],"No reliable improvement. Current settings are preserved."))]),
        bar(...(accepted?[take]:[]),discard));
      message(status,accepted?copy(saidGermanCopy["print-studio.check_every_letter_before_applying_"],"Check every letter before applying."):
        copy(saidGermanCopy["print-studio.comparison_complete_draft_unchanged_"],"Comparison complete. Draft unchanged."));
      suggestions.scrollIntoView({block:"start"});
    }));
    const checkForm=button(copy(saidGermanCopy["print-studio.check_letter_shapes"],"Check letter shapes"),()=>run(async()=>{
      const {fit,valid}=await measureInk("compare_color_shape");
      if(!valid())return;
      const cards=[await card(fit.original,tr(saidGermanCopy["print-studio.original_crop"],"Original crop"),"Original"),
        await card(fit.proof,tr(saidGermanCopy["print-studio.reconstructed_source"],"Reconstructed source"),copy(saidGermanCopy["print-studio.source_in_said"],"Source in SAID"))];
      if(fit.target)cards.push(await card(fit.target,tr(saidGermanCopy["print-studio.translation_in_matched_style"],"Translation in matched style"),copy(saidGermanCopy["print-studio.target_text"],"Translation")));
      if(!valid())return;
      const s=fit.style;
      const discard=button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>{suggestions.replaceChildren();checkForm.focus();});
      const accept=s&&button(copy(saidGermanCopy["print-studio.apply_matched_lettering"],"Apply matched lettering"),()=>{
        if(!valid()){
          suggestions.replaceChildren();
          message(status,copy(saidGermanCopy["print-studio.region_changed_check_the_lettering_again_"],"Region changed. Check the lettering again."));
          return;
        }
        Object.assign(row,s);change();fields(true);
        controls.querySelector(".print-check-shape").focus();
      });
      suggestions.replaceChildren(
        el("p",{},()=>tr(saidGermanCopy["print-studio.colored_lettering_"],"Colored lettering · ")+(fit.overlap*100).toFixed(1)+
          tr(saidGermanCopy["print-studio._overlap_mean_foreground_error_per_color_channel_"],"% overlap. Mean foreground error per color channel ")+fit.error+tr(saidGermanCopy["print-studio._out_of_255_"]," out of 255.")),
        el("div",{className:"print-faces"},cards),
        el("p",{},()=>s?tr(saidGermanCopy["print-studio.arc__2"],"Arc ")+s.bow+tr(saidGermanCopy["print-studio._slant_"],"% · Slant ")+s.skew+tr(saidGermanCopy["print-studio._width_"],"% · Width ")+s.width+
          tr(saidGermanCopy["print-studio._check_the_wording_and_letter_shapes_"],"%. Check the wording and letter shapes."):
          tr(saidGermanCopy["print-studio.poor_match_check_the_source_text_colors_and_depth_or"],"Poor match. Check the source text, colors and depth or set the lettering manually.")),
        ...(accept?[accept]:[]),discard);
      suggestions.scrollIntoView({block:"start"});
      requestAnimationFrame(()=>{if(valid()&&discard.isConnected)(accept||discard).focus({preventScroll:true});});
    }));
    checkForm.classList.add("print-check-shape");
    async function measureInk(action,extra={}){
      await save();
      const index=selected, current=revision;
      const fit=await api(action,{...identity(),index,...extra});
      const valid=()=>edit.isConnected&&rows()[index]===row&&selected===index&&revision===current&&
        fit.id===doc.id&&fit.version===doc.version&&fit.cursor===doc.cursor&&fit.index===index;
      return {fit,valid};
    }
    const relief=button(copy(saidGermanCopy["print-studio.measure_depth"],"Measure depth"),()=>run(async()=>{
      const {fit,valid}=await measureInk("measure_relief");
      if(!valid())return;
      const s=fit.style;
      const apply=button(copy(saidGermanCopy["print-studio.apply_outline_and_depth"],"Apply outline and depth"),()=>{
        if(!valid()){suggestions.replaceChildren();return;}
        Object.assign(row,s);
        change();fields(true);
        const next=controls.querySelector(".print-relief");
        next.focus();
      });
      suggestions.replaceChildren(
        el("p",{},()=>tr(saidGermanCopy["print-studio.outline_"],"Outline ")+s.stroke+" px · "+s.outline+tr(saidGermanCopy["print-studio._depth_x_"]," · Depth X ")+s.depth_x+" px · Y "+s.depth_y+" px · "+s.edge),
        el("p",{},()=>tr(saidGermanCopy["print-studio.match_with_original_outline_"],"Match with original · Outline ")+Math.round(fit.ring*100)+tr(saidGermanCopy["print-studio._side_"],"% · Side ")+Math.round(fit.edge*100)+tr(saidGermanCopy["print-studio._check_letter_shapes_and_colors_separately_"],"%. Check letter shapes and colors separately.")),
        apply,button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>{suggestions.replaceChildren();relief.focus();}));
      requestAnimationFrame(()=>{if(valid()&&apply.isConnected)apply.focus();});
    }));
    relief.classList.add("print-relief");
    const splitInput=el("input",{className:"print-ink-focus",type:"number",min:1,max:99,step:0.1,value:(row.ink_split??500)/10});
    splitInput.onchange=()=>{
      const next=Math.round(splitInput.valueAsNumber*10);
      if(!splitInput.value||!splitInput.validity.valid||row.h*Math.min(next,1000-next)<=500){
        splitInput.value=row.ink_split/10;
        message(status,copy(saidGermanCopy["print-studio.the_edge_must_be_inside_the_letters_previous_positio"],"The edge must be inside the letters. Previous position kept."));
        return;
      }
      row.ink_split=next;change();
    };
    const ramp=split=>button(split?copy(saidGermanCopy["print-studio.measure_color_edge"],"Measure color edge"):copy(saidGermanCopy["print-studio.measure_gradient"],"Measure gradient"),()=>run(async()=>{
      const {fit,valid}=await measureInk("measure_gradient",{split});
      if(!valid())return;
      const swatch=el("div",{});swatch.style.height="4rem";
      const stop=split?fit.ink_split/10+"%":"";
      swatch.style.background="linear-gradient("+fit.ink+" "+stop+","+fit.ink_end+" "+stop+")";
      const apply=button(split?copy(saidGermanCopy["print-studio.apply_color_edge"],"Apply color edge"):copy(saidGermanCopy["print-studio.apply_gradient"],"Apply gradient"),()=>{
        if(!valid()){suggestions.replaceChildren();return;}
        row.ink=fit.ink;gradient(fit.ink_end,fit.ink_split);
      });
      suggestions.replaceChildren(el("p",{},()=>tr(
        saidGermanCopy["print-studio.label_35"]+fit.ink+saidGermanCopy["print-studio._to_"]+fit.ink_end+(split?saidGermanCopy["print-studio.label_36"]+stop:"")+saidGermanCopy["print-studio.label_37"]+fit.count+saidGermanCopy["print-studio.label_38"]+fit.error+saidGermanCopy["print-studio.label_39"]+fit.solid+saidGermanCopy["print-studio.label_40"],
        "Colors from "+fit.ink+" to "+fit.ink_end+(split?" · Edge at "+stop:"")+" · "+fit.count+" test pixels. Mean channel error (0 to 255) with two colors "+fit.error+", solid "+fit.solid+". Check shape and outline separately.")),swatch,
        apply,button(copy(saidGermanCopy["print-studio.discard"],"Discard"),()=>suggestions.replaceChildren()));
      requestAnimationFrame(()=>{if(valid()&&apply.isConnected)apply.focus();});
    }));
    const toggle=button(!row.ink_end?copy(saidGermanCopy["print-studio.add_end_color"],"Add end color"):row.ink_split?copy(saidGermanCopy["print-studio.smooth_gradient"],"Smooth gradient"):copy(saidGermanCopy["print-studio.hard_color_edge"],"Hard color edge"),
      ()=>gradient(row.ink_end||row.ink,row.ink_end&&!row.ink_split?500:null));
    if(!row.ink_split)toggle.classList.add("print-ink-focus");
    const light=el("input",{type:"checkbox",checked:!!row.lighting});
    light.onchange=()=>{row.lighting=light.checked;change();};
    const effects=el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.display_lettering_and_outline"],"Display lettering and outline")),anglePanel,
      el("details",{},el("summary",{},copy(saidGermanCopy["print-studio.letter_height_profile"],"Letter height profile")),
        el("p",{},copy(saidGermanCopy["print-studio.adjust_rotation_and_slant_first_set_heights_from_lef"],"Adjust rotation and slant first. Set heights from left to right. At 100% the shape stays unchanged.")),
        bar(...[saidGermanCopy["print-studio.left"],saidGermanCopy["print-studio.position"],saidGermanCopy["print-studio.position_2"],saidGermanCopy["print-studio.position_3"],saidGermanCopy["print-studio.right"]].map((name,i)=>tune("height_"+i,copy(name+saidGermanCopy["print-studio.label_41"],["Left","Left of center","Center","Right of center","Right"][i]+" %"),50,160,100))),
        bar(button(copy(saidGermanCopy["print-studio.compare_heights"],"Compare heights"),()=>compare("heights")),button(copy(saidGermanCopy["print-studio.reset_heights"],"Reset heights"),()=>{
          for(let i=0;i<5;i++)delete row["height_"+i];
          change();fields();
        }))),
      bar(button(tr(saidGermanCopy["print-studio.compare_outline"],"Compare outline"),()=>compare("outline")),tr(saidGermanCopy["print-studio.for_light_letters_with_a_dark_outline_and_no_depth_"],"For light letters with a dark outline and no depth.")),
      field(copy(saidGermanCopy["print-studio.leave_interiors_open_use_an_outline_of_at_least_1_px"],"Leave interiors open · use an outline of at least 1 px"),hollow),
      bar(relief,copy(saidGermanCopy["print-studio.for_colored_lettering_with_a_dark_outline_and_gray_s"],"For colored lettering with a dark outline and gray sides on a light background.")),
      bar(autoFit,copy(saidGermanCopy["print-studio.enter_a_latin_line_2_24_characters_or_japanese_title"],
        "Enter a Latin line (2–24 characters) or Japanese title (2–16) and a translation. Leave a small margin on a solid or restored rectangular background.")),
      bar(checkForm,copy(saidGermanCopy["print-studio.set_colors_and_depth_first_check_a_short_line_of_lat"],"Set colors and depth first. Check a short line of Latin lettering on a solid rectangular background.")),
      el("p",{},copy(saidGermanCopy["print-studio.select_vivid_letters_on_a_neutral_background_color_r"],"Select vivid letters on a neutral background. Color runs from top to bottom and fills open interiors.")),
      el("div",{className:"print-bar print-ink-controls"},ramp(false),ramp(true),
        row.ink_end&&input("ink_end",copy(saidGermanCopy["print-studio.end_color"],"End color"),"color"),toggle,
        !!row.ink_split&&field(copy(saidGermanCopy["print-studio.edge_position_"],"Edge position %"),splitInput),
        row.ink_end&&button(copy(saidGermanCopy["print-studio.use_solid_color"],"Use solid color"),()=>gradient(null))),
      field(copy(saidGermanCopy["print-studio.match_the_original_lettering_s_lighting"],"Match the original lettering’s lighting"),light),
      el("p",{},copy(saidGermanCopy["print-studio.for_high_contrast_lettering_on_a_uniform_background_"],"For high-contrast lettering on a uniform background. Match ink and fill colors to the original and check readability.")),
      bar(tune("angle",copy(saidGermanCopy["print-studio.rotation_"],"Rotation °"),-90,90,0),tune("skew",copy(saidGermanCopy["print-studio.slant_"],"Slant %"),-60,60,0),tune("bow",copy(saidGermanCopy["print-studio.arc_"],"Arc %"),-60,60,0),
          tune("taper",copy(saidGermanCopy["print-studio.taper_"],"Taper %"),-60,60,0),tune("width",copy(saidGermanCopy["print-studio.text_width_"],"Text width %"),35,200,100),tune("scale",copy(saidGermanCopy["print-studio.size_"],"Size %"),20,100,100),
          tune("opacity",copy(saidGermanCopy["print-studio.opacity_"],"Opacity %"),10,100,100),tune("stroke",copy(saidGermanCopy["print-studio.outline_px_"],"Outline (px)"),0,20,0),input("outline",copy(saidGermanCopy["print-studio.outline_color"],"Outline color"),"color"),
          tune("depth_x",copy(saidGermanCopy["print-studio.depth_x_px_"],"Depth X (px)"),-64,64,0),tune("depth_y",copy(saidGermanCopy["print-studio.depth_y_px_"],"Depth Y (px)"),-64,64,0),input("edge",copy(saidGermanCopy["print-studio.side_color"],"Side color"),"color")));
    effects.open=openEffects===true;
    edit.append(bar(adjust,...["x","y","w","h"].map((k,i)=>input(k,["X","Y",copy(saidGermanCopy["print-studio.width"],"Width"),copy(saidGermanCopy["print-studio.height"],"Height")][i],"number"))),
      el("div",{className:"print-edit-error",role:"alert"}),
      field(copy("Wer spricht? (optional)","Speaker (optional)"),speaker),
      bar(input("source",copy(saidGermanCopy["print-studio.source_text"],"Source text")),input("target",copy(saidGermanCopy["print-studio.target_text"],"Target text")),field(copy(saidGermanCopy["print-studio.text_direction"],"Text direction"),mode)),
      revisionPanel,button(copy("Seite neu rendern","Render page again"),()=>run(preview)),
      bar(analyze,pipette,button(copy(saidGermanCopy["print-studio.compare_fonts"],"Compare fonts"),()=>compare("faces")),button(copy(saidGermanCopy["print-studio.compare_line_breaks"],"Compare line breaks"),()=>compare("lines")),readLine,readVertical),...(donors.length?[transferPanel]:[]),translation(selected,()=>edit.querySelectorAll("textarea")[1],(second,language,match)=>compare("effects",undefined,second,null,language,match),()=>suggestions.replaceChildren()),letterPanel(),ownSound(),suggestions,effects,strokes.panel,repairNote,bar(repairLines,field(copy(saidGermanCopy["print-studio.background_2"],"Background"),background),field(copy(saidGermanCopy["print-studio.mask"],"Mask"),shape),field(copy(saidGermanCopy["print-studio.font"],"Font"),font),input("paper",copy(saidGermanCopy["print-studio.fill"],"Fill"),"color"),input("ink",copy(saidGermanCopy["print-studio.ink"],"Ink"),"color"),
        button(copy(saidGermanCopy["print-studio.remove_region"],"Remove region"),()=>{list.splice(selected,1);selected=0;change();fields();})),pattern);
    if(readingProof)compare(readingProof.mode,undefined,undefined,undefined,readingProof.mode==="inset"?"en":"ja",false,readingProof.word);
  }
  async function show(){
    proof.hidden=true;
    if(doc.epub&&!Object.keys(doc.epub).length)return;
    if(!doc.pages.length)return book();
    controls.className="";controls.dir="ltr";
    controls.replaceChildren();
    image?.close();
    image=(await bitmap("page")).bitmap;
    canvas=el("canvas",{width:image.width,height:image.height,"aria-label":copy(saidGermanCopy["print-studio.original_page"],"Original page")});
    let start;
    const point=e=>{
      const b=canvas.getBoundingClientRect();
      return [Math.max(0,Math.min(image.width,Math.round((e.clientX-b.left)*image.width/b.width))),
              Math.max(0,Math.min(image.height,Math.round((e.clientY-b.top)*image.height/b.height)))];
    };
    const box=e=>{
      const [x,y]=point(e);
      return {x:Math.min(start[0],x),y:Math.min(start[1],y),w:Math.abs(start[0]-x),h:Math.abs(start[1]-y)};
    };
    canvas.onpointerdown=e=>{
      if(points){
        if(points.length<32)points.push(point(e));
        paint();message(status,()=>points.length+tr(saidGermanCopy["print-studio._of_32_points_set_"]," of 32 points set."));return;
      }
      canvas.setPointerCapture(e.pointerId);start=point(e);
    };
    canvas.onpointermove=e=>{if(start)paint(box(e));};
    canvas.onpointercancel=()=>{start=null;paint();};
    canvas.onpointerup=e=>{
      if(!start)return;
      const r=box(e);start=null;
      if(r.w>=4&&r.h>=4)region(r);else paint();
    };
    fields();
  }
  // The library may be slow. Only the draft picker depends on its response.
  // Import still queues behind list() in dispatch, so writes never overlap.
  function backupLibrary(){
    const choices=el("div",{className:"stack"});
    const available=(session.locations?.roots||[{id:"home",name:"SAID"}]).filter(r=>!r.offline);
    const select=()=>el("select",{},available.map(r=>option(r.id,r.name)));
    const from=select(),to=select();
    from.onchange=()=>{to.value=from.value;choices.replaceChildren();};
    function browse(offset){
      return run(async()=>{
        const library=from.value;
        const {items,more,failed}=await api("backup_catalog",{library,offset});
        choices.replaceChildren();
        if(failed)choices.append(el("small",{role:"alert"},copy("Einige Sicherungen sind nicht lesbar.","Some backups could not be read.")));
        if(!items.length&&!failed)choices.append(el("small",{},copy("Keine Sicherungen gefunden.","No backups found.")));
        for(const item of items){
          const date=new Date(item.time*1000).toLocaleString(document.documentElement.lang);
          choices.append(bar(el("strong",{},item.name),date,
            button(copy("Kopie wiederherstellen","Recover a copy"),()=>run(async()=>{
              if(!confirm(tr("Eine zusätzliche Kopie in der Zielbibliothek anlegen?","Create an additional copy in the destination library?")))return;
              await save();
              const next=await api("backup_recover",{library,destination:to.value,key:item.key,pin:item.pin});
              if(root.isConnected)location.hash="#/print/"+next.id;
            }))));
        }
        if(offset)choices.append(button(copy("Zurück","Previous"),()=>browse(offset-25)));
        if(more)choices.append(button(copy("Weiter","Next"),()=>browse(offset+25)));
      });
    }
    return el("details",{className:"print-backup-library"},
      el("summary",{},copy("Werk aus Sicherung retten","Recover a backed-up work")),
      el("small",{},copy("Auch ohne das ursprüngliche Werk. Bei einer beschädigten Bibliothek wähle ein anderes Ziel.",
        "Works even if the original is gone. For a damaged library, choose another destination.")),
      available.length>1&&bar(field(copy("Sicherungen aus","Backups from"),from),field(copy("Kopie speichern in","Save copy in"),to)),
      button(copy("Sicherungen suchen","Find backups"),()=>browse(0)),choices);
  }
  const draftBar=library.parentElement;
  draftBar.after(backupLibrary());
  draftBar.inert=true;
  message(status,copy(saidGermanCopy["print-studio.loading_drafts_you_can_already_choose_a_file_"],"Loading drafts. You can already choose a file."));
  list(initial).then(async()=>{
    if(initial && root.isConnected && !busy && !doc){
      await run(async()=>{
        const next=drafts.get(initial)||await api("open",{id:initial});
        if(next.parent)library.value=next.parent;
        if(!library.value || library.value!==(next.parent||initial))
          throw Error(tr(saidGermanCopy["print-studio.draft_not_found_"],"Draft not found."));
        await open(next);
      });
      return;
    }
    if(!busy&&!doc)message(status,library.value?copy(saidGermanCopy["print-studio.drafts_loaded_"],"Drafts loaded."):
      copy(saidGermanCopy["print-studio.no_drafts_yet_select_a_file_and_import_it_"],"No drafts yet. Select a file and import it."));
  }).catch(error=>{
    if(!busy&&!doc)showError(status,error);
  }).finally(()=>{draftBar.inert=false;});
  return root;
}

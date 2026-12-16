import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, el, icon, localize, spanRow} from "./dom.js";

const positions=new WeakMap();

export function takesSection({workspace,endpoint, plan, chaptersEndpoint, request, t, copy, queuePager, player, collection}) {
  // Retain display choices per workspace, never confirmation, playback or
  // request state. A rebuilt view must still verify each tool against the host.
  const position=collection?.position || positions.get(workspace) || {};
  if(workspace && !collection)positions.set(workspace,position);
  const buttons = new Map();
  const choice = position.choice ??= new Map();
  const applied = new Map();
  let revision, readOnly = true, tools = [], chaptersRead = false;
  let armed = null, armTimer, applying = null, wanted = null, playing = null, note = "";
  const status = el("small", {role: "status"}, () => note ? t(note) : "");
  position.cursors ??= [null];
  let chapter = collection?.chapter || position.chapter || null, search = position.search || "";
  function resetPage() {
    sound.stop();
    disarm();
    if (speakers) localize(speakers);
    position.selected = null;
    position.cursors = [null];
    position.search = search;
    const next = makePager();
    pager.section.replaceWith(next.section);
    pager = next;
    place();
    refresh();
  }
  const filter = el("select", {onchange: event => {
    chapter = position.chapter = event.target.value || null;
    resetPage();
  }}, el("option", {value: ""}, copy("takesAllChapters")));
  const searchLabel=collection?.indexed ? "ID · Stream · Wave · Label" : t("catalogSearch");
  const input = el("input", {type: "search", value: search, maxLength: 80, placeholder: searchLabel,
    "aria-label": searchLabel, oninput: () => {
      if (!input.value && search) { search = ""; resetPage(); }
    }});
  const searchForm = el("form", {className: "take-search", onsubmit: event => {
    event.preventDefault();
    search = input.value.trim();
    resetPage();
  }}, input, el("button", {type: "submit"}, copy("catalogFind")));
  const de=()=>document.documentElement.lang==="de";
  const layout=button([],()=>{
    position.list=!position.list;
    paintLayout();
  },{className:"take-layout"});
  function paintLayout(){
    wrapper.classList.toggle("take-lines",!!position.list);
    layout.setAttribute("aria-pressed",String(!!position.list));
    layout.replaceChildren(icon(position.list?"tiles":"lines"),
      position.list?(de()?saidGermanCopy["takes.grid"]:"Grid"):(de()?saidGermanCopy["takes.list"]:"List"));
    align();
  }
  if(collection) searchForm.append(layout);
  if(collection && !collection.indexed){
    searchForm.append(collection.draftList);
    if(position.beforeDraft) searchForm.append(button([icon("arrow"),de()?saidGermanCopy["takes.restore_list"]:"Restore list"],
      collection.restoreList,{className:"restore-takes"}));
  }
  // The expanded second subgrid row spans the full rail without moving the card.
  function align(){
    const active=wrapper.querySelector(".take-row.is-open");
    if(!active) return;
    spanRow(active);
  }
  function select(card,focus=false){
    disarm();
    const previous=wrapper.querySelector(".take-row.is-open");
    const paint=(node,open)=>{
      node.classList.toggle("is-open",open);
      node.querySelector(".take-expand").setAttribute("aria-expanded",String(open));
      node.querySelector(".take-inspector").hidden=!open;
    };
    if(previous) paint(previous,false);
    position.selected=card?.dataset.take;
    if(!card) {
      previous?.querySelector(".take-expand").focus({preventScroll:true});
      return;
    }
    paint(card,true);
    align();
    if(focus) card.querySelector(".take-expand").focus({preventScroll:true});
    const area=card.getBoundingClientRect();
    const top=(document.querySelector(".project-bar")?.offsetHeight||0)+12;
    const shell=document.querySelector(".shell");
    const viewport=shell && shell.scrollHeight>shell.clientHeight ? shell : window;
    const bounds=viewport===shell ? shell.getBoundingClientRect() : {top:0,bottom:innerHeight};
    if(area.top<bounds.top+top || area.bottom>bounds.bottom-12)
      viewport.scrollBy(0,area.top-bounds.top-top);
  }
  const speakers = collection?.speakers?.length ? el("div", {className: "row speaker-picks"},
    collection.speakers.map(name => button(name, () => {
      input.value = search === name ? "" : name;
      searchForm.requestSubmit();
    }, {"aria-pressed": () => String(search === name)}))) : null;
  const filterRow = el("label", {className: "row", hidden: true}, el("small", {}, copy("takesChapterFilter")), filter, !collection && layout);
  const sound = player((state, loading) => {
    playing = loading ? wanted : state?.playing ? state.label : null;
    localize(wrapper);
  });
  const phase = take => applying === take ? "takesApplying" : armed === take ? "takesConfirm" : "takesApply";
  const stateOf = item => applied.get(item.take) === item.generation + ":" + item.repairs ? "working" : item.state;

  function sync() {
    // Rows are only rebuilt when a page changes, so stale buttons are dropped here, not on every poll.
    for (const [take, node] of buttons) if (!node.isConnected) buttons.delete(take);
    for (const node of buttons.values()) node.disabled = applying !== null;
    localize(wrapper);
  }
  function disarm() {
    clearTimeout(armTimer);
    if (armed !== null) {
      armed = null;
      sync();
    }
  }
  async function apply(item,tool) {
    clearTimeout(armTimer);
    applying = item.take;
    armed = null;
    note = "";
    sync();
    try {
      await request(endpoint + "/" + item.take + "/apply",
        {revision, tool, request_id: crypto.randomUUID()});
      applied.set(item.take, item.generation + ":" + item.repairs);
      note = "takesApplied";
    } catch (error) {
      const reason = "takesBlocked_" + error.body?.reason;
      note = error.body?.error === "takeBlocked" && t(reason) !== reason ? reason
        : error.body?.error === "takesUnavailable" ? "takesUnavailable" : "takesFailed";
    } finally {
      applying = null;
      if (wrapper.isConnected) {
        sync();
        refresh();
      }
    }
  }
  function press(item,tool) {
    if (applying !== null) return;
    if(readOnly || !tool){
      armed=null;
      note="takesBlocked_tool_unavailable";
      sync();
      return;
    }
    if (armed === item.take) {
      apply(item,tool);
      return;
    }
    clearTimeout(armTimer);
    armed = item.take;
    armTimer = setTimeout(disarm, 5000);
    note = "";
    sync();
  }
  function toggle(item) {
    if (playing === item.take) {
      sound.stop();
      return;
    }
    wanted = item.take;
    note = "";
    sound.play(item.take, async label => ({
      url: endpoint + "/" + label + "/audio?generation=" + item.generation,
      range: {start_s: 0, end_s: 3600, loop: false, gain_db: 0}
    })).catch(() => {
      note = "takesUnavailable";
      localize(wrapper);
    });
  }
  function hint(item) {
    const node=el("small",{className:"take-plan-hint"});
    function paint() {
      node.textContent=plan.hint({take:collection?item.text.slice(0,7):item.take,
        chapter:item.chapter || "",character:item.speaker || ""});
      node.hidden=!node.textContent;
    }
    node.addEventListener("planchange",paint);
    paint();
    return node;
  }
  function draft(item,flag) {
    const drafts = collection.drafts;
    const marker = el("small", {className: "draft-mark", hidden: !drafts.get(item.take)}, icon("done"));
    const field = el("textarea", {rows: 2, maxLength: 400, value: drafts.get(item.take)?.value || "",
      "aria-label": copy("translation"), oninput: () => {
        if(field.value) drafts.set(item.take,{value:field.value,card:collection.card,title:collection.title,
          number:item.text.slice(0,7),speaker:item.speaker});
        else drafts.delete(item.take);
        marker.hidden=flag.hidden=!field.value;
        collection.draftList.refresh();
      }});
    return el("details", {className: "take-draft",open:true}, el("summary", {}, copy("translation"), marker),
      field, button([icon("assistant"), copy("agentSuggest")], () => collection.openAgent({input: field, source: item.text})),
      el("small", {}, copy("catalogDrafts")));
  }
  function currentTool(item){
    return tools.find(tool=>tool.tool===choice.get(item.take)) || tools[0];
  }
  function toolPicker(item) {
    const current = () => currentTool(item);
    const label = tool => {
      const key = "takesTool_" + tool.tool;
      return t(key) === key ? tool.title : t(key);
    };
    function parts(tool) {
      return [icon(tool.tool), el("span", {}, () => label(tool)),
        tool.needs_gpu && el("small", {className:"gpu-badge"}, copy("takesGpu"))];
    }
    const picker = button([], () => {
      disarm();
      const dialog = el("dialog", {className:"tool-picker", "aria-label":copy("takesTool"),
        onclose: () => { picker.setAttribute("aria-expanded", "false"); dialog.remove(); }},
        el("div", {className:"section-head"}, el("strong", {}, icon("layers"), copy("takesTool")),
          button(copy("close"), () => dialog.close())));
      const options = tools.map(tool => button(parts(tool), () => {
        choice.set(item.take, tool.tool);
        render();
        dialog.close();
      }, {className:"tool-choice", "aria-pressed":String(tool === current())}));
      dialog.append(el("small", {}, item.text), el("div", {className:"tool-grid"}, options));
      dialog.onkeydown = event => {
        const i = options.indexOf(event.target);
        if (i < 0 || !["ArrowDown","ArrowUp","ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return;
        event.preventDefault();
        const step = ["ArrowDown","ArrowUp"].includes(event.key) &&
          options[1]?.offsetTop === options[0].offsetTop ? 2 : 1;
        const next = i + (["ArrowUp","ArrowLeft"].includes(event.key) ? -step : step);
        options[event.key === "Home" ? 0 : event.key === "End" ? options.length - 1 :
          (next + options.length) % options.length].focus();
      };
      dialog.onclick = event => {
        if (event.target === dialog && !dialog.matches(":hover")) dialog.close();
      };
      picker.after(dialog);
      picker.setAttribute("aria-expanded", "true");
      dialog.showModal();
      options[tools.indexOf(current())].focus();
    }, {className:"tool-trigger", "aria-haspopup":"dialog", "aria-expanded":"false"});
    function render() {
      // A host may offer a different tool set after navigation. Do not silently
      // substitute the first tool, which might start GPU processing.
      if(choice.has(item.take) && current().tool!==choice.get(item.take)){
        picker.tool=null;
        picker.title=t("takesBlocked_tool_unavailable");
        picker.replaceChildren(icon("warning"),el("span",{},picker.title),icon("chevron"));
        return;
      }
      picker.replaceChildren(...parts(current()).filter(Boolean), icon("chevron"));
      picker.title = label(current());
      picker.tool = current().tool;
    }
    render();
    return picker;
  }
  function row(item) {
    let action = null, picker = null;
    if (!readOnly && tools.length) {
      picker = toolPicker(item);
      // All labels share one grid cell, so arming never changes the button width.
      action = button(["takesApply", "takesConfirm", "takesApplying"].map(key =>
        el("span", {className: () => phase(item.take) === key ? "" : "chapter-ghost"}, copy(key))),
      () => press(item,picker.tool), {className: "chapter-action", "aria-live": "polite", onblur: () => {
        if (action.isConnected) disarm();
      }});
      action.disabled = applying !== null;
      buttons.set(item.take, action);
    }
    const active=position.selected===item.take;
    const flag=el("small",{className:"take-flag",hidden:!collection?.drafts.get(item.take),title:copy("translation")},icon("done"));
    const label=collection ? item.text.slice(0,7) : "";
    const text=collection ? item.text.replace(/^#\d+ · /,"") : item.text;
    const panelId="take-panel-"+crypto.randomUUID();
    const open=button([
      el("span",{className:"take-heading"},el("strong",{},item.speaker||"–"),
        el("small",{className:()=>"take-state state-"+stateOf(item)},()=>collection?.indexed?"Index":t("takesState_"+stateOf(item)))),
      el("span",{className:"take-excerpt"},text),
      el("span",{className:"take-stamp"},el("small",{},label),flag,
        el("small",{},item.seconds===null?"":item.seconds.toFixed(1)+" s"),icon("chevron"))
    ],()=>select(card.classList.contains("is-open")?null:card),{className:"take-expand",
      "aria-controls":panelId,"aria-expanded":String(active),title:item.text});
    const card=el("li",{className:"take-row"+(active?" is-open":""),onkeydown:event=>{
      if(event.target.closest("dialog")) return;
      if(event.key==="Escape" && card.classList.contains("is-open")) {
        event.preventDefault();select(null);
      } else if(event.target===open && ["ArrowRight","ArrowLeft"].includes(event.key)){
        const sibling=event.key==="ArrowRight"?card.nextElementSibling:card.previousElementSibling;
        if(sibling) {event.preventDefault();select(sibling,true);}
      }
    }},
      el("div",{className:"take-head"},
        item.audio && button([icon("play"),icon("stop"),
          el("span",{className:"sr-only"},()=>t(playing===item.take?"takesStop":"takesPlay"))],
          ()=>toggle(item),{className:"take-play","aria-pressed":()=>String(playing===item.take),
            title:()=>t(playing===item.take?"takesStop":"takesPlay")}),open),
      el("div",{className:"take-inspector",id:panelId,hidden:!active},
        el("div",{className:"stack take-full"},
          el("div",{className:"row"},el("strong",{},item.speaker),el("small",{},label),
            button(copy("close"),()=>select(null),{className:"take-close"})),
          el("span",{},text),
          collection?.indexed ? el("small",{},de()?saidGermanCopy["takes.index_entry_no_audio_bound"]:"Index entry · No audio bound") : el("small",{},()=>t("takesDetails").replace("{generation}",item.generation)
            .replace("{seconds}",item.seconds===null?"–":item.seconds.toFixed(1)+" s")
            .replace("{repairs}",item.repairs)),plan && hint(item),
          el("div",{className:"row"},collection?.editor && el("a",{className:"edit-take",href:collection.editor(item.take),
            onclick:event=>{position.returnTo=event.currentTarget.hash;}},icon("brand"),"Editor"),
            plan && button([icon("layers"),de()?saidGermanCopy["takes.plan"]:"Plan"],()=>plan.add({
              take:collection?label:item.take,chapter:item.chapter||"",methods:["edit"]
            }),{className:"plan-take"}))),
        collection && !collection.indexed && stateOf(item)==="failed" &&
          el("small",{className:"warning"},de()?saidGermanCopy["takes.simulated_failure_no_real_render_repair_or_gpu_job_r"]:"Simulated failure. No real render, repair or GPU job runs in this demo."),
        collection && !collection.indexed && draft(item,flag),
        picker && el("div",{className:"take-tools"},picker,action)));
    card.dataset.take=item.take;
    if(active) queueMicrotask(align);
    return card;
  }
  async function readTools() {
    if (tools.length) return;
    try {
      tools = (await request(endpoint + "/tools")).tools;
    } catch {
      tools = [];
    }
  }
  async function readChapters() {
    chaptersRead = true;
    try {
      const {items} = await request(chaptersEndpoint);
      filter.append(...items.map(item => el("option", {value: item.chapter}, item.title)));
      filterRow.hidden = !items.length;
      if(chapter && items.some(item=>item.chapter===chapter))filter.value=chapter;
      else if(chapter && wrapper.isConnected){
        chapter=position.chapter=null;
        resetPage();
      }
    } catch {
      filterRow.hidden = true;
    }
  }
  function makePager() {
    const limit = 30;
    return queuePager({
      pageSize: collection && limit, cursors: position.cursors,
      title: collection?.indexed ? "sceneUnit_catalogue_lines" : "takesTitle", empty: collection?.indexed?"quickEmpty":"takesEmpty", unavailable: "takesUnavailable",
      newerLabel: collection?.indexed?"previousPage":"takesNewer", olderLabel: collection?.indexed?"nextPage":"takesOlder", optional: true,
      async readPage(after) {
        const query = new URLSearchParams({limit: String(limit)});
        if (chapter) query.set("chapter", chapter);
        if (collection?.group) query.set("group", collection.group);
        if (search) query.set("search", search);
        if (after) query.set("after", after);
        const page = await request(endpoint + "?" + query);
        revision = page.revision;
        readOnly = page.read_only;
        if(!collection?.indexed) await readTools();
        return {items: page.items, cursor: page.next_cursor};
      },
      renderRow: row
    });
  }
  let pager = makePager();
  // The filter sits directly under the section title, which the pager puts first.
  const place = () => !collection && pager.section.insertBefore(filterRow, pager.section.children[1] || null);
  place();
  const wrapper = el("section", {className: "stack takes", hidden: true, "aria-label": copy("takesTitle")},
    collection && searchForm, speakers, status, pager.section);
  paintLayout();
  const resize=new ResizeObserver(align);
  resize.observe(wrapper);
  async function refresh() {
    const current = pager;
    await current.refresh();
    if (current !== pager) return;
    wrapper.hidden = pager.section.hidden;
    if(position.focusFailure && !wrapper.hidden && wrapper.isConnected){
      position.focusFailure=false;
      wrapper.querySelector(".take-expand")?.focus();
    }
    if(position.focusDraft && !wrapper.hidden && wrapper.isConnected){
      const row=[...wrapper.querySelectorAll(".take-row")].find(node=>node.dataset.take===position.focusDraft);
      if(row){
        position.focusDraft=null;
        select(row);
        row.querySelector("textarea")?.focus();
      }
    }
    if (position.returnTo && !wrapper.hidden && wrapper.isConnected) {
      const match = [...wrapper.querySelectorAll(".edit-take")].find(a => a.hash === position.returnTo);
      if (document.activeElement === document.body || document.activeElement.tagName === "H2") match?.focus();
      position.returnTo = null;
    }
    if (!collection && !wrapper.hidden && !chaptersRead && wrapper.isConnected) readChapters();
  }
  const away = event => {
    if (!wrapper.isConnected) document.removeEventListener("click", away);
    else if (armed !== null && event.target.closest?.("button") !== buttons.get(armed)) disarm();
  };
  document.addEventListener("click", away);
  return {section: wrapper, refresh, stop() {
    resize.disconnect();
    document.removeEventListener("click", away);
    sound.stop();
  }};
}

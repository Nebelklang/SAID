import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {goalSuggestion} from "./project-plan.js";
import {button, el, field, icon} from "./dom.js";

import {videoFilters,videoReadout,projectReadout} from "./progress.js";

const drafts=new WeakMap();

// Provider context is isolated from other titles and from the project assistant.
export async function agentLinks({t, request, target, addon, docked,dockControl,bubble,workspace,destinations, offer, view, link, models, search, plan, openDrafts, filterVideos, videoPosition, benchmark, openPort}) {
  const de = document.documentElement.lang === "de";
  const l = (a, b) => de ? a : b;
  const hash=location.hash;
  const memory=docked ? drafts.get(workspace)??{
    provider:"SAID",text:new Map(),active:new Map(),unsent:new Map()
  } : null;
  if(memory && workspace) drafts.set(workspace,memory);
  let currentName;
  const persist=workspace && workspace.kind==="project" && !workspace.sandbox && !workspace.read_only;
  const key="said-chat:"+workspace?.id;
  let records=[], storageError=false;
  try {
    if(persist) records=await request("/api/workspaces/"+workspace.id+"/web-chat");
    else if(workspace) records=JSON.parse(sessionStorage.getItem(key)||"[]");
    if(!Array.isArray(records)) throw new Error();
  } catch {records=[];storageError=true;}
  if(hash!==location.hash || document.querySelector("dialog[open]")) return;
  const tabs = el("select", {className:"agent-provider", "aria-label":l(saidGermanCopy["agent-links.choose_mode"],"Choose mode"),
    onchange:()=>show(tabs.value)});
  const body = el("section", {className: "stack agent-body"});
  const feedback = el("small", {role: "status"});
  const dialog = el("dialog", {className: "agent-dialog"+(docked?" docked-chat":""), "aria-label": t("agentLinks"),
    onclose: () => dialog.remove()}, el("div", {className: "section-head"},
      el("h2", {}, icon("assistant"), docked ? (workspace?l(saidGermanCopy["agent-links.project_chat"],"Project chat"):l(saidGermanCopy["agent-links.said_help"],"SAID help")):t("agentLinks")),
      docked && dockControl?.(),
      button(docked && workspace?l(saidGermanCopy["agent-links.minimize"],"Minimize"):t("close"), () => dialog.close())),
    !workspace ? el("div",{className:"chat-scope"},
      el("strong",{},l(saidGermanCopy["agent-links.no_project"],"No project")),
      el("small",{},l(saidGermanCopy["agent-links.history_lasts_until_you_close_this_window_open_a_tit"],
        "History lasts until you close this window. Open a title for project chat.")),
      el("a",{href:link("library"),onclick:()=>dialog.close()},icon("projects"),l(saidGermanCopy["agent-links.choose_title"],"Choose title"))) :
    el("div",{className:"chat-scope"},el("strong",{},workspace.label),
      el("small",{},storageError?l(saidGermanCopy["agent-links.history_unavailable"],"History unavailable"):persist?l(saidGermanCopy["agent-links.saved_in_project"],"Saved in project"):l(saidGermanCopy["agent-links.tab_history_only"],"Tab history only"))),
    el("div",{className:"agent-choice"},el("span",{},l(saidGermanCopy["agent-links.mode"],"Mode")),tabs),body,feedback);
  const note = text => el("small", {className: "muted"}, text);
  const copy = node => button([icon("layers"), l(saidGermanCopy["agent-links.copy"], "Copy")], async () => {
    try {
      await navigator.clipboard.writeText(node.value);
      feedback.textContent = l(saidGermanCopy["agent-links.copied_to_clipboard_"], "Copied to clipboard.");
    } catch {
      node.select();
      feedback.textContent = l(saidGermanCopy["agent-links.selected_copy_manually_"], "Selected. Copy manually.");
    }
  });
  const external = (name, href) => el("a", {href, target: "_blank", rel: "noopener noreferrer"}, name, " ↗");
  const prompt = el("textarea", {rows: 3, maxLength: 8192, "aria-label": t("assistantPrompt"),
    placeholder: l(saidGermanCopy["agent-links.what_would_you_like_to_do_"], "What would you like to do?")});
  const original = target?.input.value;
  const rememberDraft=()=>{if(memory && currentName) memory.text.set(currentName,prompt.value);};
  prompt.addEventListener("input",rememberDraft);
  dialog.addEventListener("close",rememberDraft);
  const answer = el("textarea", {rows: 2, placeholder: l(saidGermanCopy["agent-links.paste_only_the_proposed_text"], "Paste only the proposed text")});
  const apply = button(l(saidGermanCopy["agent-links.use_as_draft"], "Use as draft"), () => {
    const {input, dry} = target;
    if (!input.isConnected || input.disabled || input.readOnly || input.value !== original) {
      feedback.textContent = l(saidGermanCopy["agent-links.the_entry_changed_reopen_it_"], "The entry changed. Reopen it.");
      return;
    }
    input.value = answer.value;
    input.dispatchEvent(new Event("input", {bubbles: true}));
    dialog.close();
    input.focus();
    dry?.();
  }, {disabled: true, className: "primary"});
  const length = el("small", {});
  if (target) {
    prompt.value = l(saidGermanCopy["agent-links.suggest_a_more_natural_version_preserve_placeholders"],
      "Suggest a more natural version. Preserve placeholders and meaning. Return the text only.");
    answer.oninput = () => {
      const limit = target.limit ?? target.input.maxLength;
      const count = target.limit ? Array.from(answer.value).length : answer.value.length;
      apply.disabled = !answer.value.trim() || count > limit ||
        (target.input.tagName === "INPUT" && /[\r\n]/.test(answer.value));
      length.textContent = count + " / " + limit;
    };
    answer.oninput();
  }
  const include = button(l(saidGermanCopy["agent-links.include_line"], "Include line"), () => {
    prompt.value += "\n" + t("source") + "\n" + target.source + "\n" + t("translation") + "\n" + original;
    include.disabled = true;
  });
  const local = el("section", {className: "stack"});
  const hints = {
    models: saidGermanCopy["agent-links.search_models"],
    inventory: saidGermanCopy["agent-links.search_inventory"],
    bible: saidGermanCopy["agent-links.search_bible"],
    brand: saidGermanCopy["agent-links.search_brand"],
    texture: saidGermanCopy["agent-links.search_texture"],
    text: saidGermanCopy["agent-links.search_text"],
    inbox: saidGermanCopy["agent-links.search_inbox"],
    progress: saidGermanCopy["agent-links.search_progress"],
    projects: saidGermanCopy["agent-links.search_projects"]
  };
  const jump = el("div", {className: "agent-matches"});
  function modelDestination(text) {
    if(!/modell|model|drama|whisper|parakeet|\basr\b|\bq[234]\b/i.test(text)) return null;
    const wantsSetup=/herunterladen|installieren|einrichten|download|setup|\binstall\b/i.test(text);
    const wantsInventory=new RegExp(saidGermanCopy["agent-links.modeldestination_pattern"], "i").test(text);
    return wantsSetup ? "models" : wantsInventory ? "inventory" : null;
  }
  function progressQuestion(text){
    return workspace && new RegExp(saidGermanCopy["agent-links.progressquestion_pattern"], "i").test(text);
  }
  function reviewSuggestion(text){
    if(benchmark && /benchmark|autojustierung|auto[ -]?tuning|threadvergleich|thread comparison/i.test(text))
      return ["levelmatch",l(saidGermanCopy["agent-links.open_benchmark"],"Open benchmark"),benchmark];
    if(/projektziel|modell|model|infill|seed[ -]?vc|rvc|project goal/i.test(text)) return null;
    if(openDrafts && new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern"], "i").test(text))
      return ["layers",l(saidGermanCopy["agent-links.open_drafts"],"Open drafts"),openDrafts];
    if(!filterVideos || !new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_2"], "i").test(text)) return null;
    const tracks=new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_3"], "i").test(text)?"multi":
      new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_4"], "i").test(text)?"silent":
      new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_5"], "i").test(text)?"sound":"";
    const mode=new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_6"], "i").test(text)?"missing":
      new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_7"], "i").test(text)?"linked":
      new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_8"], "i").test(text)?"without":
      new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_9"], "i").test(text)?"pending":
      new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_10"], "i").test(text)?"short":
      new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_11"], "i").test(text)?"ok":
      new RegExp(saidGermanCopy["agent-links.reviewsuggestion_pattern_12"], "i").test(text)?"with":"all";
    if(!tracks && mode==="all") return null;
    const labels=videoFilters(l);
    return ["chapters",["Videos",mode!=="all" && labels.modes[mode],tracks && labels.tracks[tracks]].filter(Boolean).join(" · "),
      ()=>filterVideos(mode,tracks),{mode,tracks}];
  }
  function matches() {
    const words = prompt.value.toLowerCase().split(/[^\p{L}\d]+/u).filter(word => word.length > 2);
    jump.hidden=docked && !words.length;
    const examplesPanel=body.querySelector(".chat-examples");
    if(examplesPanel) examplesPanel.hidden=!!prompt.value.trim();
    const suggested=currentName==="SAID" && reviewSuggestion(prompt.value);
    if(suggested){
      const [symbol,title,go]=suggested;
      jump.replaceChildren(button([icon(symbol),title],()=>{dialog.close();go();},{className:"review-suggestion"}));
      return;
    }
    const preferred=modelDestination(prompt.value);
    const rows = destinations.map(([href, name, symbol, select]) => {
      const labels = name.toLowerCase().split(/[^\p{L}\d]+/u);
      const tags = (hints[symbol] || "").split(" ");
      const score = words.reduce((sum, word) => sum + (labels.includes(word) ? 4 :
        labels.some(token => token.includes(word)) ? 2 : tags.includes(word) ? 1 : 0), 0);
      return [href, name, symbol, score+(preferred===symbol?12:0), select];
    }).filter(row => !words.length || row[3]).sort((a,b) => b[3] - a[3]);
    jump.replaceChildren(...rows.slice(0, 8).map(([href, name, symbol, , select]) =>
      el("a", {href, onclick:event=>{if(location.hash===href)event.preventDefault();dialog.close();select?.();}}, icon(symbol), name)));
    if (!rows.length) jump.append(note(l(saidGermanCopy["agent-links.no_matching_section_nothing_was_run_"],
      "No matching section. Nothing was run.")));
  }
  prompt.addEventListener("input", matches);
  matches();
  local.append(el("strong", {}, t("assistantTitle")));
  if (view?.panel.isConnected && offer?.providers?.length) {
    local.append(note(offer.providers.map(p => p.label).join(" · ")),
      button(t("bibleAsk"), () => {
        if (prompt.value.trim() && !view.draft(prompt.value)) {
          feedback.textContent = t("bibleDraftBusy");
          return;
        }
        dialog.close();
        view.panel.querySelector("textarea")?.focus();
      }));
  } else if (offer?.workspace) {
    local.append(el("a", {href: link("progress", offer.workspace), onclick: () => dialog.close()},
      l(saidGermanCopy["agent-links.open_project_with_local_chat"], "Open project with local chat")));
  } else {
    local.append(note(l(saidGermanCopy["agent-links.no_local_chat_connected_search_opens_existing_views_"],
      "No local chat connected. Search opens existing views without starting a model.")),
      el("details", {}, el("summary", {}, l(saidGermanCopy["agent-links.set_up_local_chat"], "Set up local chat")),
        note(l(saidGermanCopy["agent-links.set_a_registered_project_and_a_running_local_chat_se"],
          "Set a registered project and a running local chat server. Replace placeholders. Text replies only.")),
        el("pre", {}, 'said ui serve --project "<PROJECT>" --assistant-config "<FILE.json>"\n' +
          JSON.stringify({project:"<PROJECT>",providers:[{id:"local",label:"Local",origin:"http://127.0.0.1:<PORT>",model:"<MODEL>"}]}, null, 2))));
  }
  if (!target) local.append(prompt, el("strong", {}, t("quickAccess")), jump);
  const transfer = () => el("div", {className: "stack handoff"}, prompt,
    el("div", {className: "row"}, target && include, copy(prompt)),
    note(l(saidGermanCopy["agent-links.only_share_text_you_choose_no_automatic_transfer_or_"],
      "Only share text you choose. No automatic transfer or sign-in.")));
  let tools, launcher;
  const path = el("input", {spellcheck:false, autocomplete:"off", placeholder:"D:\\…"});
  const executable = el("input", {spellcheck:false, autocomplete:"off", value:"said"});
  const scope = el("select", {}, el("option", {value:"game"}, l(saidGermanCopy["agent-links.game_analysis_read"], "Game analysis · Read")),
    el("option", {value:"inbox"}, l(saidGermanCopy["agent-links.project_inbox_write_access"], "Project inbox · Write access")));
  const accept = el("input", {type:"checkbox"});
  function client(name) {
    const config = el("textarea", {readOnly:true, rows:6, "aria-label":"MCP"});
    const save = copy(config);
    const useCurrent = button([icon("models"), l(saidGermanCopy["agent-links.use_this_installation"], "Use this installation")], async () => {
      useCurrent.disabled = true;
      try {
        const picked = await request("/api/agent-launcher");
        if (!useCurrent.isConnected) return;
        launcher = picked;
        executable.value = launcher.command;
        accept.checked = false;
        refresh();
      } catch { feedback.textContent = t("assistantUnavailable"); }
      finally { useCurrent.disabled = false; }
    });
    const list = el("div", {className:"tool-names"});
    const warning = el("p", {className:"agent-warning"});
    const permission = el("label", {className:"inline"}, accept,
      l(saidGermanCopy["agent-links.prepare_a_configuration_with_write_access_"], "Prepare a configuration with write access."));
    const folder = field("", path);
    const fullPath=el("code",{className:"full-path"});
    const absolute = value => /^(?:[a-zA-Z]:[\\/]|\/(?!\/)).+/.test(value) &&
      !/[\u0000-\u001f"<>|*?]/.test(value) && !value.split(/[\\/]/).some(part => part === "." || part === "..");
    function refresh() {
      const game = scope.value === "game";
      folder.firstChild.textContent = game ? l(saidGermanCopy["agent-links.game_folder"], "Game folder") : l(saidGermanCopy["agent-links.project_folder"], "Project folder");
      permission.hidden = game;
      warning.textContent = game ?
        l(saidGermanCopy["agent-links.read_only_the_game_folder_is_restricted_supplied_out"],
          "Read only. The game folder is restricted. Supplied outline files may be outside it.") :
        l(saidGermanCopy["agent-links.an_agent_can_create_requests_and_save_confirmed_deci"],
          "An agent can create requests and save confirmed decisions. Use trusted clients only.");
      const command = executable.value.trim(), root = path.value.trim();
      fullPath.hidden=!root;
      fullPath.textContent=root;
      const args = [...(launcher?.args || []), ...(game ? ["mcp","serve","--root",root] : ["inbox","mcp","--project",root])];
      const id = "said_" + scope.value;
      const ready = absolute(root) && (command === "said" || absolute(command)) && (game || accept.checked);
      config.value = !ready ? "" : name === "Codex" ?
        "[mcp_servers." + id + "]\ncommand = " + JSON.stringify(command) + "\nargs = " + JSON.stringify(args) :
        JSON.stringify({mcpServers:{[id]:{...launcher,command,args}}}, null, 2);
      if (ready && launcher && name === "Codex") config.value += "\n[mcp_servers." + id + ".env]\nPYTHONPATH = " + JSON.stringify(launcher.env.PYTHONPATH);
      config.hidden = save.hidden = !ready;
      list.replaceChildren(...(tools?.[scope.value] || []).map(tool => el("code", {}, tool)));
    }
    scope.onchange = () => { path.value = ""; accept.checked = false; refresh(); };
    path.oninput = () => { accept.checked = false; refresh(); };
    executable.oninput = () => { launcher = undefined; path.oninput(); };
    accept.onchange = refresh;
    refresh();
    const [format, docs] = {
      "Claude Code":[".mcp.json","https://code.claude.com/docs/en/mcp"],
      "Codex":["config.toml","https://developers.openai.com/codex/mcp/"],
      "Antigravity":["mcp_config.json","https://antigravity.google/docs/mcp/"]
    }[name];
    body.append(el("div", {className:"section-head"}, el("strong", {}, name + " · MCP · stdio"), external(format, docs)),
      note(l(saidGermanCopy["agent-links.template_for_the_local_client_merge_into_existing_se"],
        "Template for the local client. Merge into existing settings. The client may send results to its provider.")),
      scope, warning, list, folder, fullPath, useCurrent, el("details", {}, el("summary", {}, l(saidGermanCopy["agent-links.said_on_path_or_absolute_path"], "SAID on PATH or absolute path")), executable),
      permission, config, save);
    if (!tools) request("/api/agent-tools").then(data => { tools = data; if (list.isConnected) refresh(); })
      .catch(() => { list.textContent = t("assistantUnavailable"); });
  }
  const clouds = {
    ChatGPT:["openai","OpenAI","SAID_OPENAI_MODEL","OPENAI_API_KEY"],
    Claude:["anthropic","Anthropic","SAID_ANTHROPIC_MODEL","ANTHROPIC_API_KEY"],
    Gemini:["google","Google","SAID_GOOGLE_MODEL","GEMINI_API_KEY"]
  };
  const threads = new Map();
  function actions(text,localRequest=false) {
    const row = el("div",{className:"row"});
    const act = (symbol,title,fn) => row.append(button([icon(symbol),title],()=>{dialog.close(); fn();}));
    const review=localRequest && reviewSuggestion(text);
    if(review){
      row.dataset.preview="true";
      row.videoFilter=review[3];
      act(...review);
      return row;
    }
    if(localRequest && progressQuestion(text)){
      act("progress",l(saidGermanCopy["agent-links.show_project_progress"],"Show project progress"),()=>{
        const meter=document.querySelector(".project-meter:not([hidden])");
        if(meter){
          meter.open=true;
          meter.querySelector("summary").focus({preventScroll:true});
          meter.scrollIntoView({block:"start"});
        }else location.hash=link("progress",workspace.id);
      });
      return row;
    }
    const find = text.match(/(?:suche|finde|search|find)\s+([^\n]{1,80})/i);
    if (find) act("search",find[1],()=>search(find[1]));
    const tools=[[/seed[ -]?vc/i,"seed_vc"],[/\brvc\b/i,"rvc"],[/infill|unzensier/i,"infill"],
      [new RegExp(saidGermanCopy["agent-links.actions_pattern"], "i"),"record"],[new RegExp(saidGermanCopy["agent-links.actions_pattern_2"], "i"),"import"]]
      .filter(([pattern])=>pattern.test(text)).map(([,id])=>id);
    if(!modelDestination(text) && !tools.includes("infill") && /drama[ -]?3|\btts\b/i.test(text)) tools.push("render");
    const speech=tools.filter(key=>["render","infill","record","import"].includes(key));
    const converters=tools.filter(key=>["seed_vc","rvc"].includes(key));
    if(plan && new RegExp(saidGermanCopy["agent-links.actions_pattern_3"], "i").test(text) &&
       speech.length===1 && converters.length===1) {
      const label={render:"Drama 3 TTS",infill:"Drama 3 Infill",record:l(saidGermanCopy["agent-links.microphone"],"Microphone"),import:l(saidGermanCopy["agent-links.file"],"File")};
      act("brand",l(saidGermanCopy["agent-links.review_default"],"Review default")+" · "+label[speech[0]]+" → "+(converters[0]==="rvc"?"RVC":"Seed-VC"),
        ()=>plan({chain:[speech[0],converters[0]]}));
    }
    if(plan && tools.length) {
      act("layers",l(saidGermanCopy["agent-links.review_task"],"Review task"),()=>plan({methods:tools}));
    } else if (plan) {
      const screen=!!workspace?.sandbox?.screen || ["film","episode","series"].includes(
        document.querySelector(".browser-start select[name=medium]")?.value || workspace?.start?.medium);
      const suggestion=goalSuggestion(text,screen);
      if(suggestion) act("layers",[l(saidGermanCopy["agent-links.review_goals"],"Review goals"),suggestion.label].filter(Boolean).join(" · "),
        ()=>plan(suggestion));
    }
    if(openPort && new RegExp(saidGermanCopy["agent-links.actions_pattern_4"], "i").test(text))
      act("layers",l(saidGermanCopy["agent-links.port_a_mod"],"Port a mod"),()=>openPort(text));
    const preferred=modelDestination(text);
    const route = destinations.find(([, ,symbol])=>symbol===preferred) ||
      destinations.find(([,name])=>name.length>3 && text.toLowerCase().includes(name.toLowerCase()));
    if (route) act(route[2],route[1],()=>{if(location.hash!==route[0])location.hash=route[0];route[3]?.();});
    return row;
  }
  function conversation(name) {
    if (!threads.has(name)) {
      const turns=records.filter(row=>row.provider===name);
      const threadId=memory?.active.get(name) || turns.at(-1)?.thread || crypto.randomUUID();
      const history=el("div",{className:"conversation",role:"log"});
      const messages=[];
      for(const row of turns.filter(r=>r.thread===threadId)) {
        messages.push(row.question,row.answer);
        history.append(el("p",{className:"question"},row.question),el("p",{},row.answer),actions(name==="SAID"?row.question:row.question+"\n"+row.answer,name==="SAID"));
      }
      threads.set(name,{messages,history,threadId});
      requestAnimationFrame(()=>{history.scrollTop=history.scrollHeight;});
    }
    const thread = threads.get(name);
    const {messages,history} = thread;
    thread.version=(thread.version || 0)+1;
    const version=thread.version;
    const [provider,company,setting,secret] = clouds[name] || [];
    const model = models[provider];
    const consent = el("input",{type:"checkbox"});
    const status = el("small",{role:"status"});
    const preview = el("pre",{});
    const payload = ()=>[...messages.slice(-8),prompt.value.trim()];
    const restore=button([icon("undo"),l(saidGermanCopy["agent-links.restore_unsent_text"],"Restore unsent text")],()=>{
      if(prompt.value || !memory?.unsent.has(name)) return;
      prompt.value=memory.unsent.get(name);
      memory.unsent.delete(name);
      prompt.dispatchEvent(new Event("input",{bubbles:true}));
      prompt.focus();
    },{className:"restore-chat",hidden:true});
    const review = ()=>{
      preview.textContent=JSON.stringify(payload(),null,2);
      consent.checked=false;
      restore.hidden=!!prompt.value || !memory?.unsent.has(name);
    };
    const send = button([icon("arrow"),company ? l(saidGermanCopy["agent-links.label"]+company+saidGermanCopy["agent-links.label_2"],"Send to "+company) : l(saidGermanCopy["agent-links.check_locally"],"Check locally")], async()=>{
      const question = prompt.value.trim();
      if (!question || thread.busy) return;
      if (question.length>8192 || payload().join("").length>24000) {
        status.textContent=l(saidGermanCopy["agent-links.shorten_the_message_or_start_a_new_chat_"],"Shorten the message or start a new chat.");
        return;
      }
      if (company && (!consent.checked || !model)) {
        status.textContent = l(saidGermanCopy["agent-links.review_and_confirm_sending_"],"Review and confirm sending.");
        return;
      }
      thread.busy = send.disabled = true;
      status.replaceChildren(el("progress",{"aria-label":name}),l(saidGermanCopy["agent-links.waiting_for_reply_"],"Waiting for reply …"));
      const outgoing = payload();
      consent.checked = false;
      try {
        const suggestions=company ? null : actions(question,true);
        const choices=suggestions && [...suggestions.children].map(node=>node.textContent);
        const links=!company && !choices.length && !jump.hidden ? [...jump.querySelectorAll("a")].slice(0,3) : [];
        const response = company ? (await request("/api/chat",{provider,model,confirm:true,messages:outgoing})).text :
          suggestions.videoFilter ? videoReadout(videoPosition?.(),suggestions.videoFilter.mode,suggestions.videoFilter.tracks,l) :
          progressQuestion(question)?
            projectReadout(workspace,l) :
          suggestions.dataset.preview ? l(saidGermanCopy["agent-links.open_the_selection_with_the_button_below_files_stay_"],"Open the selection with the button below. Files stay unchanged.") :
          choices.length ? l(saidGermanCopy["agent-links.you_can_adjust_the_suggestion_before_applying_it_"],"You can adjust the suggestion before applying it.") :
          jump.querySelector("a") ? l(saidGermanCopy["agent-links.matching_area"],"Matching area")+" · "+jump.querySelector("a").textContent :
          l(saidGermanCopy["agent-links.no_match_try_find_with_a_name_or_dub_"],"No match. Try “Find” with a name or “Dub”.");
        const record={thread:thread.threadId,turn:crypto.randomUUID(),provider:name,question,answer:response};
        records.push(record);
        memory?.unsent.delete(name);
        let saved=true;
        try {
          if(persist) await request("/api/web-chat",{workspace:workspace.id,...record});
          else if(workspace) sessionStorage.setItem(key,JSON.stringify(records.slice(-100)));
        } catch {saved=false;}
        messages.push(question,response);
        if (version!==thread.version) thread.refresh();
        history.append(el("p",{className:"question"},question),el("p",{},response),suggestions || actions(question+"\n"+response));
        history.append(...links);
        if (target && company) history.append(button(l(saidGermanCopy["agent-links.review_reply"],"Review reply"),()=>{
          answer.value=response; answer.oninput(); answer.focus();
        }));
        history.scrollTop=history.scrollHeight;
        if (send.isConnected && prompt.value.trim()===question) {prompt.value=""; rememberDraft(); matches();}
        else if(memory?.text.get(name)?.trim()===question) memory.text.delete(name);
        status.textContent=saved?"":l(saidGermanCopy["agent-links.history_could_not_be_saved_"],"History could not be saved.");
        review();
      } catch (e) {
        status.textContent = e.status===422 ? l(saidGermanCopy["agent-links.check_configuration_and_text_length_"],"Check configuration and text length.") :
          l(saidGermanCopy["agent-links.no_usable_reply_check_access_and_model_"],"No usable reply. Check access and model.");
      } finally {thread.busy=send.disabled=false;}
    },{className:"primary",disabled:!!company && !model});
    const section = el("div",{className:"stack"},history);
    const previous=records.filter(row=>row.provider===name && row.thread!==thread.threadId);
    if(previous.length) section.prepend(el("details",{},el("summary",{},l(saidGermanCopy["agent-links.earlier_chats"],"Earlier chats")),
      previous.map(row=>el("p",{},el("strong",{},row.question),el("br",{}),row.answer))));
    if (company) {
      section.append(el("strong",{},company+" API · "+(model || l(saidGermanCopy["agent-links.not_configured"],"Not configured"))),
        note(l(saidGermanCopy["agent-links.separate_api_access_may_incur_charges_only_the_text_"],
          "Separate API access may incur charges. Only the text below and up to four exchanges are sent.")),
        el("details",{open:!model && !docked},el("summary",{},l(saidGermanCopy["agent-links.configure_access"],"Configure access")),
          note(l(saidGermanCopy["agent-links.set_in_server_environment_before_launch_never_enter_"],"Set in server environment before launch. Never enter keys here.")),
          el("pre",{},setting+" + "+secret)),transfer());
      if (model) section.append(el("details",{},el("summary",{},l(saidGermanCopy["agent-links.review_payload"],"Review payload")),preview),
        el("label",{className:"inline"},consent,l(saidGermanCopy["agent-links.send_this_text_and_history"],"Send this text and history")));
    } else section.append(prompt);
    thread.refresh=review;
    prompt.oninput = review;
    include.addEventListener("click",review,{once:true});
    review();
    section.append(el("div",{className:"row"},send,button(l(saidGermanCopy["agent-links.new_chat"],"New chat"),()=>{
      if (thread.busy) return;
      const threadId=crypto.randomUUID();
      if(memory && prompt.value) memory.unsent.set(name,prompt.value);
      memory?.active.set(name,threadId);
      threads.set(name,{threadId,messages:[],history:el("div",{className:"conversation",role:"log"})});
      prompt.value="";
      include.disabled=false;
      show(name);
      prompt.focus();
    }),restore,status));
    return section;
  }
  function examples(){
    const sample=(symbol,label,text)=>button([icon(symbol),label],()=>{
      if(prompt.value.trim()) return;
      prompt.value=text;
      prompt.dispatchEvent(new Event("input",{bubbles:true}));
      prompt.focus();
    });
    const details=el("details",{className:"chat-examples"},
      el("summary",{},l(saidGermanCopy["agent-links.insert_an_example"],"Insert an example")),
      el("div",{className:"row"},
        workspace && sample("progress",l(saidGermanCopy["agent-links.progress"],"Progress"),l(saidGermanCopy["agent-links.how_far_is_the_project_"],"How far is the project?")),
        openDrafts && sample("layers",l(saidGermanCopy["agent-links.drafts"],"Drafts"),l(saidGermanCopy["agent-links.show_my_drafts"],"Show my drafts")),
        filterVideos && sample("chapters",l(saidGermanCopy["agent-links.missing_dubs"],"Missing dubs"),l(saidGermanCopy["agent-links.show_videos_without_a_dub"],"Show videos without a dub")),
        filterVideos && sample("takes",l(saidGermanCopy["agent-links.multiple_tracks"],"Multiple tracks"),l(saidGermanCopy["agent-links.show_multi_track_videos"],"Show multi-track videos")),
        benchmark && sample("levelmatch","Benchmark",l(saidGermanCopy["agent-links.open_benchmark"],"Open benchmark")),
        sample("inventory",l(saidGermanCopy["agent-links.model_status"],"Model status"),l(saidGermanCopy["agent-links.which_models_are_installed_"],"Which models are installed?"))));
    return details;
  }
  function show(name) {
    if(docked) {
      rememberDraft();
      currentName=name;
      if(memory) memory.provider=name;
      prompt.value=memory?.text.get(name)??"";
      if(addon && name!=="SAID" && !prompt.value) prompt.value=l(
        saidGermanCopy["agent-links.help_me_design_a_said_add_on_ask_for_the_game_editio"],
        "Help me design a SAID add-on. Ask for the game, edition, input format and goal first. Use the said.wasm.stream.v1 SDK. No access to original files. My idea: ");
    }
    feedback.textContent = "";
    prompt.onkeydown=null;
    tabs.value=name;
    body.replaceChildren();
    if(name==="SAID" && docked) {
      if(addon)body.append(note(l(saidGermanCopy["agent-links.select_a_configured_provider_above_to_draft_code_loc"],"Select a configured provider above to draft code. Local SAID opens tools. Nothing has been sent.")));
      body.append(note(l(saidGermanCopy["agent-links.local_commands_review_suggestions_before_running"],"Local commands · Review suggestions before running")),
        conversation(name),jump,examples(),
        el("details",{open:!!view?.panel.isConnected},el("summary",{},l(saidGermanCopy["agent-links.local_models_and_setup"],"Local models and setup")),local));
      prompt.onkeydown=e=>{
        if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing) {e.preventDefault();body.querySelector("button.primary")?.click();}
      };
    } else if (name === "SAID") body.append(conversation(name),local);
    else if (clouds[name]) {
      body.append(conversation(name));
      if (name === "ChatGPT") {
      body.append(el("details", {}, el("summary",{}, "ChatGPT · MCP"),
        note(l(saidGermanCopy["agent-links.chatgpt_cannot_directly_use_said_s_local_stdio_tools"],
          "ChatGPT cannot directly use SAID’s local stdio tools here. No remote MCP connection is configured.")),
        el("div", {className:"row"}, external("ChatGPT","https://chatgpt.com/"),
          external("MCP", "https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt"))));
      }
    } else client(name);
    if (target && !clouds[name]) body.append(transfer());
    if (name === "SAID" && !target) matches();
    if (target) body.append(field(t("agentSuggest"), answer), el("div",{className:"row"},apply,length),
      note(l(saidGermanCopy["agent-links.only_this_field_changes_approval_is_separate_"], "Only this field changes. Approval is separate.")));
  }
  tabs.append(el("option",{value:"SAID"},l(saidGermanCopy["agent-links.command_search_without_ai"],"Command search without AI")));
  const providers=el("optgroup",{label:l(saidGermanCopy["agent-links.ai_providers_and_tools"],"AI providers and tools")});
  for (const name of ["ChatGPT","Claude","Gemini","Claude Code","Antigravity","Codex"]) {
    if (!bubble || clouds[name]) providers.append(el("option",{value:name},name));
  }
  if(providers.children.length)tabs.append(providers);
  show(memory?.provider && clouds[memory.provider] ? memory.provider : "SAID");
  document.body.append(dialog);
  const signal=closeSignal(dialog);
  if(docked) {
    const compact=matchMedia("(max-width:860px)");
    // The dock coexists with project navigation even on a phone. Keep Tab
    // inside it while typing without placing the workspace behind a modal.
    dialog.show();
    const opener=document.getElementById("chat-bubble");
    // A wide, modeless chat may still be open when the device rotates.
    const confined=()=>dialog.open && compact.matches && !document.querySelector("dialog:modal:not(.docked-chat)");
    function keepFocus(){
      const focused=document.activeElement;
      if(dialog.contains(focused)){
        requestAnimationFrame(()=>{
          if(!dialog.open || focused!==document.activeElement || focused.closest(".section-head"))return;
          const header=dialog.querySelector(".section-head").getBoundingClientRect();
          const rect=focused.getBoundingClientRect();
          if(rect.top<header.bottom+4)dialog.scrollTop-=header.bottom+4-rect.top;
        });
      }else if(confined() && focused.matches(":focus-visible")){
        const target=prompt.isConnected ? prompt : dialog.querySelector("button");
        target.focus();
      }else if(dialog.open && focused.matches(":focus-visible")){
        // Desktop remains modeless. If keyboard focus moves behind the chat,
        // minimise it without trapping the user or losing the typed question.
        requestAnimationFrame(()=>{
          if(!dialog.open || focused!==document.activeElement)return;
          const rect=focused.getBoundingClientRect();
          const top=document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2);
          if(top && dialog.contains(top))dialog.close();
        });
      }
    }
    compact.addEventListener("change",keepFocus,{signal});
    document.addEventListener("focusin",keepFocus,{signal});
    dialog.addEventListener("keydown",event=>{
      if(event.key!=="Tab" || !confined() || event.altKey || event.ctrlKey || event.metaKey)return;
      const stops=[...dialog.querySelectorAll("button,input,textarea,select,summary,a[href],[tabindex]")]
        .filter(node=>node.tabIndex>=0 && !node.matches(":disabled") && !node.closest("[inert]") && node.checkVisibility());
      if(stops.length && document.activeElement===(event.shiftKey ? stops[0] : stops.at(-1))){
        event.preventDefault();
        (event.shiftKey ? stops.at(-1) : stops[0]).focus();
      }
    });
    opener.setAttribute("aria-expanded","true");
    dialog.addEventListener("close",()=>opener.setAttribute("aria-expanded","false"),{once:true});
    addEventListener("keydown",event=>{
      if(event.key==="Escape" && dialog.open && !document.querySelector("dialog:modal:not(.docked-chat)")) {
        event.preventDefault();
        dialog.close();
        opener.focus({preventScroll:true});
      }
    },{signal});
    prompt.focus({preventScroll:true});
  } else dialog.showModal();
  addEventListener("hashchange",()=>{
    if(!docked || !workspace || !location.hash.startsWith("#/p/"+workspace.id+"/")) dialog.close();
  },{signal});
}

function closeSignal(dialog) {
  const stop = new AbortController();
  dialog.addEventListener("close", () => stop.abort(), {once:true});
  return stop.signal;
}

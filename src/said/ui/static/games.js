import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {wwiseTools} from "./game-wwise.js";
import {ioTools} from "./game-iostore.js";
import {gameAddons} from "./game-addons.js";
import {button, downloadJSON, el, icon, languageName, localize} from "./dom.js";

const FACTS = [["gamesFiles", "files"], ["gamesContainers", "containers"], ["gamesLines", "lines"],
  ["gamesVoiced", "voiced"], ["gamesUnvoiced", "unvoiced"], ["gamesScenes", "scenes"], ["gamesSpeakers", "speakers"]];
const PACK_ERRORS = ["gamePackageExists", "gamePackageUnavailable", "gameWorkDirMissing", "gamePackageBusy",
  "gameArchiveUnavailable", "gameScanning", "gameScanFailed", "gameUnavailable", "gameEmpty"];
const WARNING = "\u26A0";
const POLL_MS = 5000;
// Keep this list identical to TAGS in game/spoken.py.
const MARKUP_TAGS = ["style", "b", "i", "u", "s", "color", "size", "font", "br", "sprite", "mark", "nobr", "align", "alpha",
  "cspace", "indent", "line-height", "margin", "mspace", "pos", "voffset", "width", "sub", "sup", "smallcaps", "lowercase",
  "uppercase", "noparse", "link"];
const MARKUP_BREAK = /<br\s*\/?>/gi;
const MARKUP_TAG = new RegExp("</?(" + MARKUP_TAGS.join("|") + ")(?=[\\s=/>])[^<>]*>", "gi");
// The same control codes as said.game.spoken: ~g~ between tildes, page breaks such as #$e#, and a short code glued to a sentence end.
const plain = text => text.replace(MARKUP_BREAK, " ").replace(MARKUP_TAG, "").replace(/\^[0-9](?![0-9^])/g, "")
  .replace(/~[A-Za-z0-9_]{1,32}~/g, "").replace(/#\$[a-z0-9]{1,3}#/g, " ").replace(/(?<=[^\s$#])\$[a-z0-9]{1,2}(?=$|\s|#)/g, "")
  .split(/\s+/).filter(Boolean).join(" ");
const METHOD_LABELS = {voice_to_voice: "gamesPlanColV2v", text_to_speech: "gamesPlanColTts"};
const LIST_FROM = 8;
const fill = (template, values) => Object.entries(values).reduce(
  (text, [key, value]) => text.replace("{" + key + "}", value), template);

export function gamesView(id, {session, t, copy, request, queuePager, player}) {
  const base = "/api/games/" + id;
  const l=(de,en)=>document.documentElement.lang==="de"?de:en;
  const canEdit = !session.games_read_only;
  const root = el("div", {className: "games stack"});
  const status = el("p", {role: "status", "aria-live": "polite"});
  const head = el("div", {className: "stack"});
  const body = el("div", {className: "stack", hidden: true});
  const state = {scene: null, speaker: "", voiced: "", category: "", plain: true};
  const wordRows = new Map();
  let bodyBuilt = false, timer, round = 0;
  const alive = read => root.isConnected && read === round;
  const say = key => status.replaceChildren(key ? el("span", {}, copy(key)) : "");
  let playing = null, loading = null, wanted = null;
  const sound = player((now, busy) => {
    playing = now?.playing ? now.label : null;
    loading = busy ? wanted : null;
    localize(root);
  });
  const leave = () => {
    if (location.hash.startsWith("#/g/" + id)) return;
    sound.stop();
    window.removeEventListener("hashchange", leave);
  };
  window.addEventListener("hashchange", leave);
  function toggle(asset, url) {
    if (playing === asset || loading === asset) {
      sound.stop();
      return;
    }
    wanted = asset;
    say(null);
    sound.play(asset, async label => ({url: url || base + "/audio/" + label,
      range: {start_s: 0, end_s: 3600, loop: false, gain_db: 0}})).catch(() => {
      loading = null;
      say("gamesAudioUnavailable");
      localize(root);
    });
  }

  const many = session.games.length > LIST_FROM;
  const choose = el("select", {"aria-label": copy("gamesSelect"), hidden: many || session.games.length < 2,
    onchange: event => { location.hash = "#/g/" + event.target.value; }},
  ...session.games.map(game => el("option", {value: game.id, selected: game.id === id}, game.name)));

  // Many games: a filter above a scrollable list. States come from list requests that never start a scan; "Scan all"
  // asks the server for a background overview and polls the same list while it runs.
  const picker = el("div", {className: "games-picker stack", hidden: !many});
  if (many) {
    const states = new Map();
    const overview = {running: false, done: 0, total: 0};
    let names = session.games.map(game => ({...game}));
    const showApps = el("input", {type: "checkbox", id: "games-show-apps-" + id, onchange: () => draw()});
    const filter = el("input", {type: "search", "aria-label": copy("gamesFilter"), autocomplete: "off"});
    const verdicts = ["text_and_voice", "text_only", "voice_only", "unclassified_audio", "unread_formats", "reader_missing", "nothing_found", "failed"];
    const verdictFilter = el("select", {"aria-label": copy("gamesVerdictFilter"), onchange: () => draw()},
      el("option", {value: ""}, copy("gamesVerdictAll")),
      ...verdicts.map(name => el("option", {value: name}, copy("gamesVerdict_" + name))),
      el("option", {value: "none"}, copy("gamesState_idle")));
    const scanAll = button(copy("gamesScanAll"), () => startOverview());
    const stopScan = button(copy("gamesScanStop"), () => stopOverview(), {hidden: true});
    filter.placeholder=t("gamesFilter");
    const count=el("small",{"aria-live":"polite",className:"games-hits"});
    const reset=button([icon("swap"),l(saidGermanCopy["games.reset_filters"],"Reset filters")],()=>{
      filter.value=verdictFilter.value="";
      showApps.checked=false;
      draw();
      filter.focus();
    });
    const meter=el("progress",{"aria-label":copy("gamesScanAll")});
    const progressLine=el("div",{className:"games-meter"},meter,
      el("small",{},()=>l(saidGermanCopy["games.scanned_"],"Scanned · ")+fill(t("gamesScanProgress"),overview)));
    const list = el("ul", {className: "games-list", "aria-label": copy("gamesSelect")});
    const warning = info => info?.state_warning ? t(info.state_warning === "empty" ? "gamesWarnEmpty" : "gamesWarnMissing") : "";
    const label = row => {
      const info = states.get(row.id);
      if (!info) return "";
      const prefix = (info.state_warning ? WARNING + " " + warning(info) + ", " : "")
        + (info.available === false ? t("gamesNotConnected") + ", " : "")
        + (info.kind === "application" ? t("gamesKindApplication") + ", " : "");
      return prefix + stateLabel(info);
    };
    const stateLabel = info => {
      if (info.state === "scanning") return t("gamesState_scanning");
      if (info.verdict === null || info.verdict === undefined) return t("gamesState_" + info.state);
      const counts = info.verdict !== "failed" && info.lines !== null
        ? ", " + fill(t("gamesRowCounts"), {lines: info.lines, voiced: info.voiced ?? 0}) : "";
      return t("gamesVerdict_" + info.verdict) + counts;
    };
    const fits = row => {
      const verdict = states.get(row.id)?.verdict ?? null;
      const wanted = verdictFilter.value;
      return wanted === "" || (wanted === "none" ? verdict === null : verdict === wanted);
    };
    const matches = row => row.name.toLowerCase().includes(filter.value.trim().toLowerCase()) && fits(row)
      && (showApps.checked || row.id === id || states.get(row.id)?.kind !== "application");
    const open = row => { location.hash = "#/g/" + row.id; };
    const mark = async row => {
      const kind = states.get(row.id)?.kind === "application" ? "game" : "application";
      try {
        const info = await request("/api/games/" + row.id + "/kind", {kind});
        states.set(row.id, {...states.get(row.id), ...info});
      } catch (error) { /* the next poll shows the real state */ }
      draw();
    };
    const outside=el("small",{className:"warning selection-outside",role:"status"});
    const draw = () => {
      const shown = names.filter(matches);
      const current=session.games.find(row=>row.id===id);
      outside.hidden=!current || shown.some(row=>row.id===id);
      outside.textContent=outside.hidden?"":l(saidGermanCopy["games.outside_the_filter_actions_below_still_apply_to_"],
        "Outside the filter. Actions below still apply to ")+current.name;
      const top = list.scrollTop;
      count.textContent=l(saidGermanCopy["games.matches_"],"Matches · ")+shown.length;
      reset.hidden=!(filter.value || verdictFilter.value || showApps.checked);
      progressLine.hidden=!overview.total || !(overview.running || overview.done);
      meter.max=overview.total||1;
      meter.value=overview.done||0;
      const active=list.contains(document.activeElement)?document.activeElement:null;
      const focusedId=active?.parentElement.gameId;
      const kind=active?.classList.contains("games-kind");
      list.replaceChildren(...(shown.length ? shown.map(row => {
        const info = states.get(row.id);
        return el("li", {gameId:row.id,className: info?.available === false ? "games-gone" : ""}, el("button", {type: "button",
          "aria-current": row.id === id ? "true" : null, onclick: () => open(row)},
        el("span", {}, row.name), el("small", {}, () => " " + label(row))),
        canEdit && button(info?.kind === "application" ? copy("gamesMarkGame") : copy("gamesMarkApplication"), () => mark(row),
          {className: "games-kind"}));
      }) : [el("li", {}, el("small", {}, copy("gamesNoMatch")))]));
      if(active){
        const row=[...list.children].find(r=>r.gameId===focusedId);
        (row?.querySelector(kind?".games-kind":"button") || filter).focus({preventScroll:true});
      }
      list.scrollTop = top;
      scanAll.disabled = overview.running;
      stopScan.hidden = !overview.running;
      localize(picker);
    };
    let overviewTimer;
    const refresh = async () => {
      const [rows, info] = await Promise.all([request("/api/games"), request("/api/games-overview")]);
      if (!root.isConnected) return false;
      rows.forEach(row => states.set(row.id, row));
      names = rows.map(row => ({id: row.id, name: row.name}));
      Object.assign(overview, info);
      draw();
      return info.running;
    };
    const tick = async () => {
      clearTimeout(overviewTimer);
      let running = false;
      if (!document.hidden) {
        try { running = await refresh(); } catch (error) { running = false; }
      }
      if (root.isConnected) overviewTimer = setTimeout(tick, running ? 2000 : POLL_MS);
    };
    const onVisibility=()=>{if(!document.hidden && root.isConnected) tick();};
    document.addEventListener("visibilitychange",onVisibility);
    window.addEventListener("hashchange",()=>{
      clearTimeout(overviewTimer);
      document.removeEventListener("visibilitychange",onVisibility);
    },{once:true});
    const startOverview = async () => {
      try { await request("/api/games-overview", {}); } catch (error) { /* already running: just watch it */ }
      tick();
    };
    const stopOverview = async () => {
      try { await request("/api/games-overview/stop", {}); } catch (error) { /* the next poll shows the real state */ }
      tick();
    };
    filter.addEventListener("input", draw);
    filter.addEventListener("keydown", event => {
      if (event.key !== "Enter") return;
      const first = names.find(matches);
      if (first) open(first);
    });
    picker.append(el("div", {className: "games-picker-tools"}, filter, verdictFilter, scanAll, stopScan,
      el("label", {className:"inline"}, showApps, " ", copy("gamesShowApplications")),count,reset), progressLine,list,outside);
    draw();
    tick();
  }

  function ioStoreNotice(io) {
    if(io.no_toc) return el("p",{className:"games-warning"},
      l(saidGermanCopy["games.ucas_files_found_without_a_utoc_index_select_the_com"],
        "UCAS files found without a UTOC index. Select the complete game folder to inspect IoStore."));
    const unavailable=io.invalid+io.unsupported;
    const tools=el("div",{});
    let loaded=false;
    const showTools=async event=>{
      if(!event.target.open || loaded || !canEdit)return;
      loaded=true;
      try{
        const {sources}=await request(base+"/iostore",{action:"sources"});
        if(sources.length)tools.replaceChildren(ioTools({sources},base,request,l,session.work_dir));
        else tools.textContent=l(saidGermanCopy["games.no_matching_indexed_container_"],"No matching indexed container.");
      }catch{
        loaded=false;
        tools.textContent=l(saidGermanCopy["games.close_and_reopen_details_to_retry_"],"Close and reopen details to retry.");
      }
    };
    return el("div",{className:"games-iostore"},
      el("strong",{},l("Unreal · IoStore","Unreal · IoStore")),
      io.layout>0 && el("p",{},l(saidGermanCopy["games.container_layout_checked"],"Container layout checked")+" · "+io.layout+"/"+io.containers),
      io.missing_parts>0 && el("p",{className:"warning"},
        l(saidGermanCopy["games.missing_data_parts"],"Missing data parts")+" · "+io.missing_parts+". "+
        l(saidGermanCopy["games.select_the_complete_game_folder_and_rescan_"],"Select the complete game folder and rescan.")),
      io.protected>0 && el("p",{},l(saidGermanCopy["games.protected_containers"],"Protected containers")+" · "+io.protected),
      unavailable>0 && el("p",{className:"warning"},
        l(saidGermanCopy["games.damaged_or_unsupported"],"Damaged or unsupported")+" · "+unavailable),
      el("small",{},l(saidGermanCopy["games.said_cannot_extract_voices_from_these_containers_yet"],
        "SAID cannot extract voices from these containers yet. Other audio files remain available.")),
      io.layout>0 && el("details",{ontoggle:showTools},el("summary",{},l(saidGermanCopy["games.technical_details"],"Technical details")),
        el("small",{},l(saidGermanCopy["games.chunks"],"Chunks")+" · "+io.chunks+" · UTOC v"+io.versions.join(", v")),
        tools));
  }

  function renderHead(info) {
    const engine = info.engine;
    const identity = info.identification;
    head.replaceChildren(...[
      el("h2", {}, info.name),
      identity?.state === "matched" && el("p", {}, () => fill(t("gamesIdentified"),
        {title: identity.display_name || identity.game_id})),
      identity?.state === "ambiguous" && el("p", {}, copy("gamesIdentityAmbiguous")),
      engine && el("p", {}, () => fill(t("gamesEngine"), {family: engine.family, version: engine.version || "",
        status: t("gamesStatus_" + engine.status)})),
      info.totals && el("ul", {className: "row games-facts"},
        FACTS.map(([key, name]) => el("li", {}, () => t(key) + ": " + info.totals[name]))),
      info.iostore && ioStoreNotice(info.iostore),
      info.wwise && canEdit && session.studio_extensions!==false && wwiseTools(base,request,l,session.work_dir),
      session.studio_extensions===false && (info.wwise||engine?.family?.toLowerCase()==="godot") &&
        el("p",{className:"games-warning"},l(saidGermanCopy["games.this_edition_cannot_write_wwise_banks_or_godot_pck_f"],
          "This edition cannot write Wwise banks or Godot PCK files.")),
      info.state_warning && el("p", {className: "games-warning", role: "alert"},
        () => WARNING + " " + t(info.state_warning === "empty" ? "gamesWarnEmpty" : "gamesWarnMissing")),
      info.available === false && !info.state_warning && el("p", {className: "games-warning"}, copy("gamesNotConnected")),
      info.complete === false && el("p", {className: "games-incomplete"}, copy("gamesIncomplete")),
      info.skipped_adapters.map(row => el("p", {className: "row"},
        el("small", {}, () => fill(t("gamesAdapterMissing"), {id: row.id})), el("code", {}, row.install || ""))),
      info.state === "failed" && el("div", {className: "row"},
        el("span", {}, () => t("gamesError_" + info.error)),
        button(copy("gamesRescan"), rescan))].flat().filter(Boolean));
  }

  async function rescan() {
    try {
      sound.stop();
      const info = await request(base + "/rescan", {});
      bodyBuilt = false;
      body.hidden = true;
      body.replaceChildren();
      renderHead(info);
      say("gamesScanning");
      poll();
    } catch (error) {
      say("gamesUnavailable");
    }
  }

  async function poll(delay = 0) {
    clearTimeout(timer);
    const read = ++round;
    await new Promise(resolve => { timer = setTimeout(resolve, delay); });
    if (!alive(read)) return;
    let info;
    try {
      info = await request(base);
    } catch (error) {
      if (alive(read)) say("gamesUnavailable");
      return;
    }
    if (!alive(read)) return;
    renderHead(info);
    if (info.state === "idle" && (info.available === false || info.state_warning)) {
      say(null);
      timer = setTimeout(() => poll(), POLL_MS);
    } else if (info.state === "scanning" || info.state === "idle") {
      say("gamesScanning");
      timer = setTimeout(() => poll(), 1000);
    } else {
      say(null);
      if (info.state === "ready" && !bodyBuilt) await buildBody(read);
    }
  }

  async function buildBody(read) {
    bodyBuilt = true;
    let found;
    try {
      found = await request(base + "/scenes");
    } catch (error) {
      bodyBuilt = false;
      if (alive(read)) say("gamesUnavailable");
      return;
    }
    if (!alive(read)) return;
    state.scene = null;
    state.speaker = state.voiced = state.category = "";
    const slotOf = new Map(found.languages.filter(row => row.language && row.slot !== null).map(row => [row.language, row.slot]));
    const total = found.scenes.reduce((sum, row) => sum + row.lines, 0);
    const voiced = found.scenes.reduce((sum, row) => sum + row.voiced, 0);
    const entries = [[null, copy("gamesAllScenes"), voiced + "/" + total],
      // Dialogue scenes lead, those with audio first; menu and system text tables follow in their original order.
      ...[...found.scenes].sort((a, b) => (a.category === "interface") - (b.category === "interface") || (b.voiced > 0) - (a.voiced > 0))
        .map(row => [row.scene, row.scene, row.voiced + "/" + row.lines, row.category === "interface"])];
    const sceneButtons = entries.map(([scene, label, counts, system]) => {
      const item = button(label, () => pick(scene), {"aria-pressed": "false"});
      item.append(el("small", {}, " " + counts));
      if (system) item.append(el("small", {className: "games-system"}, copy("gamesCategoryInterface")));
      item.dataset.scene = scene ?? "";
      return el("li", {}, item);
    });
    const sceneSelect = el("select", {className: "games-scene-select", "aria-label": copy("gamesSceneList"),
      onchange: event => pick(event.target.value === "" ? null : event.target.value)},
    ...entries.map(([scene, label, counts]) => el("option", {value: scene ?? ""},
      () => (typeof label === "function" ? label() : label) + " (" + counts + ")")));
    const voicedSelect = el("select", {"aria-label": copy("gamesVoicedFilter"), onchange: event => { state.voiced = event.target.value; remount(); }},
      ...[["", "gamesVoicedAll"], ["yes", "gamesVoicedYes"], ["no", "gamesVoicedNo"]]
        .map(([value, key]) => el("option", {value}, copy(key))));
    const categorySelect = el("select", {"aria-label": copy("gamesCategoryFilter"), onchange: event => { state.category = event.target.value; remount(); }},
      ...[["", "gamesCategoryAll"], ["dialogue", "gamesCategoryDialogue"], ["interface", "gamesCategoryInterface"], ["direction", "gamesCategoryDirection"]]
        .map(([value, key]) => el("option", {value}, copy(key))));
    const speakerSelect = el("select", {"aria-label": copy("gamesSpeakerFilter"), onchange: event => { state.speaker = event.target.value; remount(); }},
      el("option", {value: ""}, copy("gamesAllSpeakers")),
      ...found.speakers.map(row => el("option", {value: row.speaker}, row.speaker + " (" + row.lines + ")")));
    const holder = el("div", {className: "stack"});

    function pick(scene) {
      state.scene = scene;
      for (const item of sceneButtons) {
        const target = item.firstChild;
        target.setAttribute("aria-pressed", String(target.dataset.scene === (scene ?? "")));
      }
      sceneSelect.value = scene ?? "";
      remount();
    }

    function remount() {
      wordRows.clear();
      const pager = queuePager({
        title: "gamesLinesTitle", empty: "gamesLinesEmpty", untracked: "gamesLinesEmpty",
        unavailable: "gamesLinesUnavailable", newerLabel: "gamesNewer", olderLabel: "gamesOlder",
        async readPage(after) {
          sound.stop();
          const query = new URLSearchParams({limit: "50"});
          if (state.scene !== null) query.set("scene", state.scene);
          if (state.speaker) query.set("speaker", state.speaker);
          if (state.voiced) query.set("voiced", state.voiced);
          if (state.category) query.set("category", state.category);
          if (after) query.set("after", after);
          const page = await request(base + "/lines?" + query);
          return {items: page.lines, cursor: page.next};
        },
        renderRow(line) {
          const count = line.audio.length;
          let asset = count ? line.audio[0].asset : null;
          let current = line.text;
          const picker = count > 1 && el("select", {className: "game-variant", "aria-label": copy("gamesVariant"),
            onchange: event => {
              if (playing === asset || loading === asset) sound.stop();
              asset = event.target.value;
              // The text follows the chosen audio language when the game carries that translation.
              const spoken = line.audio.find(clip => clip.asset === asset)?.language;
              current = (line.texts && line.texts[slotOf.get(spoken)]) || line.text;
              show();
            }}, line.audio.map((clip, index) => el("option", {value: clip.asset},
              clip.language ? () => languageName(clip.language) : clip.branch || String(index + 1))));
          const words = el("span", {className: "game-text"});
          const missing = line.text_source === "missing";
          if (missing) words.className = "game-text game-text-missing muted";
          const show = () => { words.textContent = missing ? t("gamesNoText") + (line.kind === "clip" && line.order ? " · " + line.order : "") : state.plain ? plain(current) : current; };
          show();
          wordRows.set(words, show);
          // Both labels share one grid cell, so toggling never changes the button width.
          // Some formats can be listed but not played in a browser.
          const silent = () => line.audio.find(clip => clip.asset === asset)?.playable === false;
          const play = count > 0 && button(["gamesPlay", "gamesStop"].map(key =>
            el("span", {className: () => (playing === asset) === (key === "gamesStop") ? "" : "chapter-ghost"}, copy(key))),
          () => toggle(asset), {className: "chapter-action", disabled: () => silent() || (loading === asset && playing !== asset),
            title: () => silent() ? t("gamesAudioUnavailable") : ""});
          return el("li", {className: "game-line"},
            el("strong", {}, line.speaker || "–"),
            words,
            el("small", {}, line.section || ""),
            el("small", {}, line.tags.join(" ")),
            el("small", {}, () => count ? fill(t("gamesAudioVariants"), {count}) : t("gamesNoAudio")),
            el("span", {className: "game-play row"}, picker, play));
        }
      });
      holder.replaceChildren(pager.section);
      pager.refresh(true);
    }

    const plan=planSection(read,found.languages);
    const addons=gameAddons({session,id,request,alive:()=>alive(read),plan,canEdit});
    body.replaceChildren(addons,el("div", {className: "games-body"},
      el("nav", {className: "games-scenes", "aria-label": copy("gamesSceneList")}, el("ul", {className: "stack"}, sceneButtons)),
      sceneSelect,
      el("div", {className: "stack"},
        el("div", {className: "row"},
          el("label", {className: "field"}, el("small", {}, copy("gamesVoicedFilter")), voicedSelect),
          el("label", {className: "field"}, el("small", {}, copy("gamesCategoryFilter")), categorySelect),
          el("label", {className: "field"}, el("small", {}, copy("gamesSpeakerFilter")), speakerSelect)),
        el("label", {className: "row"},
          el("input", {type: "checkbox", checked: state.plain, onchange: event => {
            state.plain = event.target.checked;
            for (const [node, show] of wordRows) {
              if (node.isConnected) show();
              else wordRows.delete(node);
            }
          }}), el("small", {}, copy("gamesHideMarkup"))),
        holder)),
      plan, castSection(read), draftSection(read));
    body.hidden = false;
    pick(null);
  }

  function planSection(read, gameLanguages) {
    const ui = (document.documentElement.lang || "en").split("-")[0].toLowerCase();
    const codes = [...new Set([ui, ...gameLanguages.map(row => row.language)].filter(code => /^[a-z]{2,3}$/.test(code || "")))];
    const target = el("select", {"aria-label": copy("gamesPlanTarget"), onchange: () => load()},
      ...codes.map(code => el("option", {value: code}, () => languageName(code))));
    const mode = el("select", {"aria-label": copy("gamesPlanMode"), onchange: () => load()},
      ...["auto", "replace", "complete"].map(value => el("option", {value}, copy("gamesPlanMode_" + value))));
    const out = el("div", {className: "stack"});
    let loaded = false, latest = 0, packageRead = 0, lastPlan = null;
    const packages = new Map(), working = new Set(), opened = new Set(), takeRows = new Map(), built = new Map();
    const bytesText = count => new Intl.NumberFormat().format(count) + " B";
    const fail = error => say(PACK_ERRORS.includes(error?.body?.error) ? "gamesError_" + error.body.error : "gamesUnavailable");
    const takesUrl = name => base + "/packages/" + name + "/takes";
    const query = (locale, pin) => "?" + new URLSearchParams(pin ? {target: locale, sha256: pin} : {target: locale});
    const current = (mine, locale) => alive(read) && mine === latest && locale === target.value;
    const takeReads = new Map(), invalidPackages = new Set();
    const actionKey = (name, locale = target.value) => locale + ':' + name;
    const columns = [["gamesPlanColChapter", "chapter"], ["gamesPlanColLines", "lines"], ["gamesPlanColProduce", "produce"],
      ["gamesPlanColKeep", "keep"], ["gamesPlanColV2v", "voice_to_voice"], ["gamesPlanColTts", "text_to_speech"],
      ["gamesPlanColTranslation", "needs_translation"], ["gamesPlanColNewAsset", "new_asset"], ["gamesPlanColNoVoice", "without_voice"]];
    async function refreshPackages(mine, locale) {
      if (!current(mine, locale)) return false;
      if (!session.work_dir) return true;
      const reading = ++packageRead;
      const isCurrent = () => current(mine, locale) && reading === packageRead;
      try {
        const listing = await request(base + "/packages" + query(locale));
        if (!isCurrent()) return false;
        packages.clear();
        for (const row of listing.packages) packages.set(row.chapter, row);
        takeRows.clear();
        await Promise.all([...opened].filter(name => listing.packages.some(row => row.name === name))
          .map(name => loadTakes(name, mine, locale)));
      } catch (error) {
        if (!isCurrent()) return false;
        fail(error);
      }
      return isCurrent();
    }
    async function loadTakes(name, mine, locale) {
      const reading = Symbol();
      takeReads.set(name, reading);
      const isCurrent = () => current(mine, locale) && opened.has(name) && takeReads.get(name) === reading;
      try {
        const {takes, summary} = await request(takesUrl(name) + query(locale));
        if (isCurrent()) {
          const pkg = packages.get(summary?.chapter);
          if (pkg && pkg.name === name && summary.name === name) packages.set(pkg.chapter, {...pkg, ...summary});
          takeRows.set(name, takes);
          if (takes.some(take => take.issue==="invalid")) invalidPackages.add(actionKey(name, locale));
          else invalidPackages.delete(actionKey(name, locale));
        }
      } catch (error) {
        if (isCurrent()) fail(error);
      } finally {
        if (takeReads.get(name) === reading) takeReads.delete(name);
      }
    }
    async function exportChapter(chapter) {
      const mine = latest, locale = target.value, key = actionKey(chapter, locale);
      working.add(key);
      draw();
      try {
        say(null);
        await request(base + "/packages", {target: locale, mode: mode.value, chapter});
      } catch (error) {
        if (current(mine, locale)) fail(error);
      }
      working.delete(key);
      if (await refreshPackages(mine, locale)) draw();
    }
    function unityActions(pkg,blocked) {
      const mine=latest, locale=target.value;
      const warn=text=>{
        if(!current(mine,locale)) return;
        status.textContent=text;
        status.scrollIntoView({block:"nearest"});
      };
      async function template(){
        try{
          const {takes}=await request(takesUrl(pkg.name)+query(locale));
          if(!current(mine,locale)) return;
          const addresses=Object.fromEntries(takes.map(take=>[take.line,""]));
          downloadJSON(pkg.name+"-"+locale+"-unity.json",JSON.stringify({
            schema:"said.unity.audio.v1",editor:pkg.editor,platform:"StandaloneWindows64",addresses
          },null,2));
        }catch(error){if(current(mine,locale)) fail(error);}
      }
      const picker=el("input",{type:"file",accept:".json",tabIndex:-1,style:"display:none",
        "aria-label":l(saidGermanCopy["games.unity_mapping"],"Unity mapping"),onchange:async()=>{
          const file=picker.files[0];
          if(!file || !current(mine,locale)) return;
          picker.value="";
          try{
            if(file.size>100*1024) throw Error();
            const text=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
            const data=JSON.parse(text);
            if(!data || data.schema!=="said.unity.audio.v1" || data.editor!==pkg.editor ||
               new Blob([JSON.stringify(text)]).size>240*1024) throw Error();
            if(current(mine,locale)) await buildArchive(pkg,text);
          }catch{warn(l(saidGermanCopy["games.select_a_matching_unity_json_up_to_100_kib_"],"Select a matching Unity JSON up to 100 KiB."));}
        }});
      return [
        el("small",{},"Unity "+pkg.editor+" · Windows"),
        el("small",{},l(saidGermanCopy["games.each_take_needs_its_loader_address_requires_a_game_t"],
          "Each take needs its loader address. Requires a game that supports additional bundles.")),
        button(l(saidGermanCopy["games.save_template"],"Save template"),template),
        picker,
        button(l(saidGermanCopy["games.review_mapping_"],"Review mapping…"),()=>picker.click(),{disabled:blocked}),
        pkg.takes!==pkg.items && el("small",{},l(saidGermanCopy["games.provide_one_wav_for_every_line_"],"Provide one WAV for every line."))
      ];
    }
    async function buildArchive(pkg,unityMap,adapt=false) {
      const mine = latest, locale = target.value, key = actionKey(pkg.name, locale);
      const endpoint=base+"/packages/"+pkg.name+"/archive";
      const body=unityMap===undefined?{target:locale,...(adapt?{adapt_wav:true}:{})}:{target:locale,unity_map:unityMap};
      if(working.has(key)) return;
      working.add(key);
      const finish=async()=>{
        working.delete(key);
        if(await refreshPackages(mine,locale)) draw();
      };
      say(null);
      let preview;
      try {
        ({preview}=await request(endpoint,{...body,preview:true}));
        if(!current(mine,locale)){working.delete(key);return;}
        if(!/^[a-f0-9]{64}$/.test(preview.revision)) throw Error();
      } catch(error) {
        if(current(mine,locale)) {
          if(error?.body?.error==="gameUnityMap" || error?.body?.error==="gameUnityVersion"){
            status.textContent=error.body.error==="gameUnityVersion" ?
              l(saidGermanCopy["games.unity_version_ambiguous_rescan_the_game_"],"Unity version ambiguous. Rescan the game.") :
              l(saidGermanCopy["games.check_mapping_and_takes_each_line_needs_a_unique_add"],
                "Check mapping and takes. Each line needs a unique address and a PCM16 WAV.");
            status.scrollIntoView({block:"nearest"});
          } else if(error?.body?.error==="gameWaveMismatch"){
            status.textContent=l(saidGermanCopy["games.check_wav_encoding_sample_rate_bit_depth_and_channel"],
              "Check WAV encoding, sample rate, bit depth and channel layout against the original.");
            status.scrollIntoView({block:"nearest"});
          } else if(error?.body?.error==="gameUnrealCompanion"){
            status.textContent=l(saidGermanCopy["games.a_signature_or_an_iostore_container_accompanies_this"],
              "A signature or an IoStore container accompanies this PAK. Standalone PAK export is unavailable.");
            status.scrollIntoView({block:"nearest"});
          } else if(error?.body?.error==="gameUnrealUnavailable"){
            status.textContent=l(saidGermanCopy["games.check_the_original_pak_and_wavs_match_channel_count_"],
              "Check the original PAK and WAVs. Match channel count, sample rate and bit depth.");
            status.scrollIntoView({block:"nearest"});
          } else if(error?.body?.error==="gameGodotUnavailable"){
            status.textContent=l(saidGermanCopy["games.no_matching_changes_found_check_the_original_game_an"],
              "No matching changes found. Check the original game and takes.");
            status.scrollIntoView({block:"nearest"});
          } else fail(error);
        }
        return finish();
      }
      const pck=preview.format==="pck", pak=preview.format==="pak", unity=preview.format==="bundle";
      const conversions=(preview.parts||[preview]).flatMap(part=>part.conversions||[]);
      const grid=([tag,bits,rate,channels])=>rate+" Hz "+(channels===1?"Mono":"Stereo")+" "+(tag===3?"Float":"PCM")+bits;
      const partial=!pck && !pak && preview.members<preview.total;
      const title=l(saidGermanCopy["games.review_mod"],"Review mod");
      const dialog=el("dialog",{className:"mod-review","aria-label":title});
      const note=el("p",{role:"alert"});
      let busy=false;
      const cancel=button(l(saidGermanCopy["games.back"],"Back"),()=>dialog.close());
      const confirm=button(preview.parts ? l(saidGermanCopy["games.create_mod_packages"],"Create mod packages") : unity ? l(saidGermanCopy["games.start_unity_and_build"],"Start Unity and build") : pak ? l(saidGermanCopy["games.create_pak"],"Create PAK") : pck ? l(saidGermanCopy["games.create_pck"],"Create PCK") : partial ? l(saidGermanCopy["games.create_partial_archive"],"Create partial archive") :
        l(saidGermanCopy["games.create_mod"],"Create mod"),async()=>{
        if(busy || !current(mine,locale)) return;
        busy=cancel.disabled=confirm.disabled=true;
        try {
          if(unity) note.textContent=l(saidGermanCopy["games.unity_is_building_and_checking_the_bundle_"],"Unity is building and checking the bundle…");
          const {archive}=await request(endpoint,{...body,revision:preview.revision});
          if(current(mine,locale)) built.set(pkg.name,archive);
          dialog.close();
        } catch(error) {
          busy=cancel.disabled=false;
          note.textContent=error?.body?.error==="gameUnrealCompanion" ?
            l(saidGermanCopy["games.signature_or_iostore_file_detected_no_pak_export_"],"Signature or IoStore file detected. No PAK export.") :
            error?.body?.error==="gameUnityBuild" ?
            l(saidGermanCopy["games.unity_could_not_verify_the_bundle_check_the_editor_a"],
              "Unity could not verify the bundle. Check the editor and work folder log.") :
            error?.body?.error==="gameArchiveChanged" ?
            l(saidGermanCopy["games.files_changed_go_back_and_review_again_"],"Files changed. Go back and review again.") :
            l(saidGermanCopy["games.build_unconfirmed_go_back_and_check_the_result_"],"Build unconfirmed. Go back and check the result.");
          cancel.focus();
        }
      },{className:"primary"});
      dialog.addEventListener("cancel",event=>{if(busy) event.preventDefault();});
      dialog.addEventListener("close",()=>{dialog.remove();finish();},{once:true});
      const reasons=[
        ["missing_take",l(saidGermanCopy["games.missing_takes"],"Missing takes")],
        ["needs_conversion",l(saidGermanCopy["games.conversion_needed"],"Conversion needed")],
        ["unresolved",l(saidGermanCopy["games.unresolved_target"],"Unresolved target")],
        ["unchanged",l(saidGermanCopy["games.unchanged"],"Unchanged")]
      ].filter(([key])=>preview.skipped[key]).map(([key,label])=>label+" · "+preview.skipped[key]);
      const game=session.games.find(item=>item.id===id);
      dialog.append(el("h2",{},title),el("strong",{},[game?.name,pkg.chapter,languageName(locale)].filter(Boolean).join(" · ")),
        el("p",{className:partial?"warning":""},(pck || pak) ? l(saidGermanCopy["games.changed_files"],"Changed files") : partial ? l(saidGermanCopy["games.partial_archive"],"Partial archive") : l(saidGermanCopy["games.complete"],"Complete"),
          " · ",preview.members,"/",preview.total," · ",bytesText(preview.payload_bytes)),
        el("div",{},reasons.map(reason=>el("div",{},reason))),
        conversions.length>0?el("div",{},el("strong",{},l(saidGermanCopy["games.wav_adaptations"],"WAV adaptations")+" · "+conversions.length),
          [...new Set(conversions.map(c=>grid(c.source)+" → "+grid(c.target)))].map(s=>el("div",{},s)),
          el("small",{},l(saidGermanCopy["games.masters_stay_unchanged_check_timing_separately_"],"Masters stay unchanged. Check timing separately."))):null,
        unity ? el("div",{},el("strong",{},"Unity "+preview.editor+" · Windows"),
          el("p",{},l(saidGermanCopy["games.creates_an_additional_voice_bundle_the_game_must_loa"],
            "Creates an additional voice bundle. The game must load it.")),
          el("small",{},l(saidGermanCopy["games.unity_keeps_a_separate_project_with_wav_copies_in_th"],
            "Unity keeps a separate project with WAV copies in the work folder. Game files stay untouched."))) :
        preview.parts ? el("div",{className:"stack"},
          el("strong",{},l(saidGermanCopy["games.grouped_by_original_archive"],"Grouped by original archive")),
          preview.parts.map(part=>el("div",{},el("code",{},part.container),
            el("div",{},pak?"Unreal · PAK v"+part.pak_version:"Godot "+part.engine.join(".")+" · PCK v"+part.pck,
              " · ",part.members,"/",part.total," · ",part.output||l(saidGermanCopy["games.unchanged"],"Unchanged")))),
          el("small",{},l(saidGermanCopy["games.packages_are_saved_together_in_the_work_folder_loadi"],
            "Packages are saved together in the work folder. Loading in the game is unverified."))) :
        (pck || pak) ? el("div",{},el("strong",{},pak ?
          "Unreal · PAK v"+preview.pak_version+(preview.pak_version===8?(preview.method_bytes===1?"A":"B"):"") :
          "Godot "+preview.engine.join(".")+" · PCK v"+preview.pck),
          el("div",{},l("Original","Original")+" · ",el("code",{},preview.base_name)),
          el("small",{},l(saidGermanCopy["games.only_changes_go_in_the_work_folder_the_original_stay"],
            "Only changes go in the work folder. The original stays untouched. Loading in the game is unverified."))) :
        el("small",{},l(saidGermanCopy["games.pk3_in_the_work_folder_game_files_stay_untouched_"],
          "PK3 in the work folder. Game files stay untouched.")),
        el("details",{},el("summary",{},l(saidGermanCopy["games.target_files_up_to_five_"],"Target files (up to five)")),
          preview.examples.map(path=>el("div",{},el("code",{},path)))),
        note,el("div",{className:"row"},cancel,confirm));
      root.append(dialog);
      dialog.showModal();
      cancel.focus();
    }
    async function toggleTakes(name) {
      if (opened.delete(name)) {
        takeReads.delete(name);
        takeRows.delete(name);
        sound.stop();
        return draw();
      }
      const mine = latest, locale = target.value;
      opened.add(name);
      draw();
      await loadTakes(name, mine, locale);
      if (current(mine, locale) && opened.has(name)) draw();
    }
    function actions(row) {
      const pkg = packages.get(row.chapter);
      if (!pkg) {
        return el("td", {className:"work-actions",tabIndex:-1}, canEdit && button([icon("layers"),copy("gamesPackExport")], () => exportChapter(row.chapter),
          {disabled: () => working.has(actionKey(row.chapter))}));
      }
      const made = built.get(pkg.name) || pkg.archives.at(-1);
      const invalid = invalidPackages.has(actionKey(pkg.name));
      const adapt=el("input",{type:"checkbox"});
      const matching = pkg.matching ?? pkg.takes;
      const pak = pkg.format==="pak", overlay = pak || pkg.format==="pck", unity = pkg.format==="bundle";
      const invalidFiles=Boolean(pkg.multiple || pkg.invalid_targets || invalid);
      const blocked = invalidFiles || (overlay && (pkg.mixed_base || matching!==pkg.items));
      return el("td", {className: "work-actions",tabIndex:-1},
        pkg.items>0 && el("progress",{max:pkg.items,value:pkg.takes,"aria-label":copy("gamesPackTakes")}),
        el("small", {className:pkg.takes<pkg.items?"games-incomplete":""}, pkg.takes<pkg.items && icon("warning"), () => fill(t("gamesPackTakesCount"), {takes: pkg.takes, items: pkg.items})),
        !unity && pkg.takes>0 && pkg.matching!=null && el("small",{},l(saidGermanCopy["games.matching_extensions"],"Matching extensions")+" · "+matching+"/"+pkg.items),
        !unity && pkg.conversion>0 && el("small",{className:"warning"},l(saidGermanCopy["games.conversion_needed"],"Conversion required")+" · "+pkg.conversion),
        overlay && el("small",{}, pak?"Unreal · PAK":"Godot · PCK"),
        overlay && pkg.base_count>1 && el("small",{},l(saidGermanCopy["games.automatic_grouping"],"Automatic grouping")+" · "+pkg.base_count),
        overlay && pkg.mixed_base && el("small",{className:"warning"},l(saidGermanCopy["games.check_ambiguous_destinations_or_original_files_"],"Check ambiguous destinations or original files.")),
        overlay && !pkg.mixed_base && matching<pkg.items && el("small",{className:"warning"},l(saidGermanCopy["games.matching_takes_are_required_for_every_entry_"],"Matching takes are required for every entry.")),
        invalidFiles && el("small",{className:"warning"},l(saidGermanCopy["games.archive_blocked_reopen_takes_to_check_"],"Archive blocked. Reopen takes to check.")),
        !unity && !overlay && !blocked && matching>0 && (matching<pkg.items || pkg.unresolved>0) && el("small",{className:"warning"},l(saidGermanCopy["games.partial_archive_only_check_the_takes_"],"Partial archive only. Check the takes.")),
        made && made.members==null && el("small",{},l(saidGermanCopy["games.existing_archive_contents_unchecked"],"Existing archive · contents unchecked")),
        !unity && !overlay && made && made.members<pkg.items && el("strong",{className:"warning"},l(saidGermanCopy["games.partial_archive"],"Partial archive")+" · "+made.members+"/"+pkg.items),
        canEdit && unity && unityActions(pkg,blocked || pkg.takes!==pkg.items || working.has(actionKey(pkg.name))),
        canEdit && overlay && el("label",{},adapt," ",l(saidGermanCopy["games.match_wav_to_pcm16_original"],"Match WAV to PCM16 original")),
        canEdit && !unity && button([icon("projects"),pak?l(saidGermanCopy["games.review_unreal_mod"],"Review Unreal mod"):overlay?l(saidGermanCopy["games.review_godot_mod"],"Review Godot mod"):copy("gamesPackBuild")], () => buildArchive(pkg,undefined,adapt.checked), {disabled: () => blocked || matching === 0 || working.has(actionKey(pkg.name))}),
        made && el("small", {}, () => fill(t("gamesPackArchive"), {name: made.name, size: bytesText(made.bytes)})),
        made?.files && el("small",{},made.files.join(" · ")),
        made?.reused && el("small",{},l(saidGermanCopy["games.existing_bundle_rechecked_"],"Existing bundle rechecked.")),
        made?.pcm16_exact && el("small",{role:"status"},l(saidGermanCopy["games.pcm16_verified_exactly_game_test_pending"],"PCM16 verified exactly · game test pending")),
        made?.skipped && el("small", {role:"status"}, () => fill(t("gamesPackContents"),
          {members:made.members, unchanged:0, ...made.skipped})),
        button([icon("takes"),copy("gamesPackTakes")], () => toggleTakes(pkg.name), {"aria-pressed": String(opened.has(pkg.name))}));
    }
    function takesList(pkg, span) {
      const list = takeRows.get(pkg.name);
      const locale = target.value;
      const play = take => {
        const label = ["take", locale, pkg.name, take.line, take.sha256].join(":");
        return button(["gamesPlay", "gamesStop"].map(key =>
          el("span", {className: () => (playing === label) === (key === "gamesStop") ? "" : "chapter-ghost"}, copy(key))),
        () => toggle(label, takesUrl(pkg.name) + "/" + encodeURIComponent(take.line) + "/audio" + query(locale, take.sha256)),
        {className: "chapter-action", disabled: () => loading === label && playing !== label});
      };
      return el("tr", {className: "games-takes"}, el("td", {colSpan: span}, !list ? el("small", {}, copy("gamesPackLoading"))
        : el("ul", {className: "stack"}, list.map(take => el("li", {className: "row"},
          el("code",{},take.line),
          take.issue && el("small",{className:"warning"},({unresolved:l(saidGermanCopy["games.unresolved_archive_destination"],"Unresolved archive destination"),multiple:l(saidGermanCopy["games.multiple_files"],"Multiple files"),
            invalid_target:l(saidGermanCopy["games.invalid_archive_target"],"Invalid archive target"),
            needs_conversion:take.required_extension ? l(saidGermanCopy["games.convert_to_"],"Convert to ")+take.required_extension : l(saidGermanCopy["games.conversion_needed"],"Conversion required"),
            invalid:l(saidGermanCopy["games.unreadable_file"],"Unreadable file"),absent:l(saidGermanCopy["games.no_file"],"No file")})[take.issue]),
          el("strong", {}, take.speaker || "–"), el("span", {}, take.text), el("small", {}, METHOD_LABELS[take.method] ? copy(METHOD_LABELS[take.method]) : take.method || ""),
          el("small", {}, copy(take.present ? "gamesPackTakePresent" : "gamesPackTakeMissing")),
          take.present && take.sha256 && play(take))))));
    }
    function draw() {
      if (!lastPlan) return;
      const active=document.activeElement;
      const previous=out.contains(active) && active.closest(".work-actions");
      const plan = lastPlan, totals = plan.totals, shown = session.work_dir ? [...columns, ["gamesPlanColPackage", null]] : columns;
      out.replaceChildren(
        el("p", {}, () => fill(t("gamesPlanSummary"), {mode: t("gamesPlanMode_" + plan.mode), produce: totals.produce, keep: totals.keep,
          v2v: totals.voice_to_voice, tts: totals.text_to_speech, translation: totals.needs_translation,
          inject: totals.new_asset, silent: totals.speakers_without_voice.length})),
        ...(session.work_dir ? [] : [el("small", {}, copy("gamesPackHint"))]),
        el("table", {className:"chapter-plan"}, el("thead", {}, el("tr", {}, shown.map(([key]) => el("th", {scope: "col"}, copy(key))))),
          el("tbody", {}, plan.chapters.map(row => {
            const cells = columns.map(([key, field]) => el("td", {},
              field === "chapter" ? icon("chapters") : el("small",{className:"column-name","aria-hidden":"true"},copy(key)),
              field === "chapter" && row.story
              ? [el("small", {className: "games-story-label"}, row.story.title), " "] : null, String(row[field])));
            if (!session.work_dir) return el("tr", {}, cells);
            const pkg = packages.get(row.chapter);
            return [el("tr", {chapterId:row.chapter}, cells, actions(row)), pkg && opened.has(pkg.name) && takesList(pkg, shown.length)];
          }).flat().filter(Boolean))));
      localize(root);
      if(previous){
        const chapter=previous.parentElement.chapterId;
        const next=[...out.querySelectorAll(".work-actions")].find(cell=>cell.parentElement.chapterId===chapter);
        const focus=next?.querySelector(active.hasAttribute("aria-pressed")?"[aria-pressed]":"button:enabled");
        (focus || next)?.focus({preventScroll:true});
      }
    }
    async function load() {
      const mine = ++latest, locale = target.value;
      takeReads.clear();
      takeRows.clear();
      lastPlan = null;
      packages.clear();
      built.clear();
      sound.stop();
      out.replaceChildren(el("small", {role: "status"}, copy("gamesPlanLoading")));
      let plan;
      try {
        plan = await request(base + "/plan?" + new URLSearchParams({target: locale, mode: mode.value}));
      } catch (error) {
        if (current(mine, locale)) out.replaceChildren(el("small", {role: "status"}, copy("gamesPlanFailed")));
        return;
      }
      if (!current(mine, locale)) return;
      lastPlan = plan;
      sceneChoices();
      if (await refreshPackages(mine, locale)) draw();
    }
    // The plan uses the applied outline, which can also be loaded from the work folder.
    let outline = null, problem = null, submitting=false, outlineRead=0;
    const chapterTitle=el("input",{type:"text",placeholder:l(saidGermanCopy["games.chapter_title"],"Chapter title"),
      "aria-label":l(saidGermanCopy["games.chapter_title"],"Chapter title")});
    const scene=el("select",{"aria-label":l(saidGermanCopy["games.location_in_game"],"Location in game")});
    function requireChapter(message){
      chapterTitle.focus();
      chapterTitle.setCustomValidity(message);
      chapterTitle.reportValidity();
    }
    chapterTitle.oninput=()=>chapterTitle.setCustomValidity("");
    scene.onchange=chapterTitle.oninput;
    chapterTitle.onkeydown=event=>{
      if(event.key==="Enter" && !event.isComposing){event.preventDefault();appendChapter();}
    };
    function sceneChoices(){
      const previous=scene.value;
      scene.replaceChildren(el("option",{value:""},l(saidGermanCopy["games.choose_location_optional_"],"Choose location (optional)")),
        ...lastPlan.chapters.map(row=>el("option",{value:row.chapter},row.chapter)));
      scene.value=previous;
      if(scene.selectedIndex<0) scene.selectedIndex=0;
    }
    function appendChapter(){
      if(submitting) return;
      const title=chapterTitle.value.trim();
      if(!title) return requireChapter(l(saidGermanCopy["games.enter_a_chapter_title_"],"Enter a chapter title."));
      chapterTitle.setCustomValidity("");
      let draft={chapters:[]};
      if(outlineText.value.trim()){
        try {draft=JSON.parse(outlineText.value);}
        catch {problem={key:"gamesOutlineBadJson"};outlineBox();return;}
        if(!Array.isArray(draft?.chapters)){problem={key:"gamesOutlineHint"};outlineBox();return;}
      }
      draft.chapters.push({title,...(scene.value?{places:[scene.value]}:{})});
      outlineText.value=JSON.stringify(draft,null,2);
      problem=null;
      scene.value=chapterTitle.value="";
      chapterTitle.focus();
      outlineBox();
    }
    const outlineText = el("textarea", {rows: 6, spellcheck: false, "aria-label": copy("gamesOutlineInput")});
    const removeSlot = el("span");
    outlineText.oninput=()=>{if(problem){problem=null;outlineBox();}};
    const outlineStatus = el("small", {className: "games-outline-status", role: "status",tabIndex:-1}, () => {
      if (!outline) return "";
      const totals = outline.totals, open = totals.ambiguous + totals.unassigned;
      return fill(t("gamesOutlineStatus"), {assigned: totals.assigned, scenes: totals.scenes, chapters: totals.chapters})
        + (open ? " (" + fill(t("gamesOutlineUnplaced"), {ambiguous: totals.ambiguous, unassigned: totals.unassigned}) + ")" : "");
    });
    const outlineError = el("small", {className: "games-outline-error", id:"outline-error-"+id, role: "alert", hidden: () => !problem},
      () => problem ? fill(t(problem.key), {message: problem.message ?? ""}) : "");
    async function backupOutline(){
      try {
        const input=await request(base+"/outline-input");
        if(alive(read)) downloadJSON("said-outline.json",JSON.stringify(input,null,2));
      } catch {
        problem={key:"gamesOutlineFailed"};
        outlineBox();
      }
    }
    function approveOutline(clear){
      return !outline || window.confirm([session.games.find(row=>row.id===id)?.name,outlineStatus.textContent,
        clear?l(saidGermanCopy["games.remove_outline_"],"Remove outline?"):l(saidGermanCopy["games.replace_current_outline_"],"Replace current outline?"),
        l(saidGermanCopy["games.keep_a_copy_of_the_previous_json_first_"],"Keep a copy of the previous JSON first.")].join("\n"));
    }
    function outlineBox() {
      removeSlot.replaceChildren(...(canEdit && outline ? [button(l(saidGermanCopy["games.save_active_outline"],"Save active outline"),backupOutline),button(copy("gamesOutlineRemove"), () => approveOutline(true) && changeOutline("/outline/clear", {}),{className:"outline-remove"})] : []));
      localize(outlineHolder);
      outlineText.setAttribute("aria-invalid",String(!!problem));
      outlineText.setAttribute("aria-describedby",outlineError.id);
      if(problem){
        outlineText.focus({preventScroll:true});
        outlineError.scrollIntoView({block:"center"});
      }
    }
    async function changeOutline(route, data) {
      if(submitting) return;
      ++outlineRead;
      submitting=true;
      outlineHolder.setAttribute("aria-busy","true");
      const fields=outlineHolder.querySelectorAll("button,input,textarea,select");
      fields.forEach(node=>node.disabled=true);
      problem = null;
      try {
        outline = (await request(base + route, data)).outline;
      } catch (error) {
        problem = route === "/outline" && error?.body?.error === "invalid_outline"
          ? {key: "gamesOutlineInvalid", message: error.body.message} : {key: "gamesOutlineFailed"};
      } finally {
        submitting=false;
        outlineHolder.removeAttribute("aria-busy");
        fields.forEach(node=>node.disabled=false);
      }
      if(!alive(read)) return;
      outlineBox();
      if(!problem){
        outlineStatus.focus({preventScroll:true});
        await load();
      }
    }
    function applyOutline() {
      if(chapterTitle.value.trim() || scene.value) return requireChapter(
        l(saidGermanCopy["games.add_this_chapter_to_the_draft_or_clear_the_fields_fi"],"Add this chapter to the draft or clear the fields first."));
      let data;
      try { data = JSON.parse(outlineText.value); } catch { data = undefined; }
      problem = data === undefined ? {key: "gamesOutlineBadJson"}
        : data === null || typeof data !== "object" || Array.isArray(data) ? {key: "gamesOutlineHint"} : null;
      if (problem) outlineBox();
      else if(approveOutline(false)) changeOutline("/outline", data);
    }
    const outlineHolder = el("details", {className: "games-outline"}, el("summary", {}, copy("gamesOutlineTitle")),
      canEdit && el("div",{className:"chapter-entry stack"},
        el("small",{},l(saidGermanCopy["games.add_chapters_or_paste_json_applying_replaces_the_cur"],
          "Add chapters or paste JSON. Applying replaces the current outline.")),
        chapterTitle,scene,button([icon("chapters"),l(saidGermanCopy["games.add_to_draft"],"Add to draft")],appendChapter)),
      canEdit && el("small", {}, copy("gamesOutlineHint")), canEdit && outlineText,
      canEdit && el("div", {className: "row"}, button(copy("gamesOutlineApply"), applyOutline,{className:"primary"}), button(l(saidGermanCopy["games.save_input"],"Save input"),()=>downloadJSON("outline-input.json",outlineText.value)), removeSlot),
      outlineStatus, outlineError);
    const box = el("details", {className: "games-draft games-plan", ontoggle: () => {
      if (!box.open || loaded) return;
      loaded = true;
      const pending=++outlineRead;
      request(base + "/outline").then(row => {
        if(pending!==outlineRead || !alive(read)) return;
        outline=row.outline;
        if(!problem) outlineBox();
      }).catch(() => {});
      load();
    }}, el("summary", {}, copy("gamesPlanTitle")),
    el("div", {className: "row"},
      el("label", {className: "field"}, el("small", {}, copy("gamesPlanTarget")), target),
      el("label", {className: "field"}, el("small", {}, copy("gamesPlanMode")), mode),
      session.work_dir && button(copy("gamesPackRefresh"), async () => {
        if (lastPlan && await refreshPackages(latest, target.value)) draw();
      })),
    outlineHolder, out);
    return box;
  }

  function castSection(read) {
    const out = el("div", {className: "stack"});
    const box = el("details", {className: "games-draft games-cast"}, el("summary", {}, copy("gamesCastTitle")), out);
    box.open = true;
    if (!session.voice_models) {
      out.append(el("small", {}, copy("gamesCastHint")));
      return box;
    }
    request(base + "/cast").then(cast => {
      if (!alive(read)) return;
      const totals = cast.totals;
      const badge = text => el("small", {className: "games-system"}, text);
      out.replaceChildren(
        el("p", {}, () => fill(t("gamesCastSummary"), {matched: totals.matched, matchedLines: totals.lines_matched,
          testOnly: totals.test_only, testLines: totals.lines_test_only, none: totals.none, noneLines: totals.lines_none})),
        el("ul", {className: "stack"}, cast.speakers.map(row => {
          const best = row.candidates[0];
          return el("li", {className: "row"},
            el("strong", {}, row.speaker || "–"),
            el("small", {}, () => fill(t("gamesCastLines"), {count: row.lines})),
            best ? el("span", {}, best.model) : el("span", {}, copy("gamesCastNoModel")),
            best?.language && badge(best.language),
            best?.quality === "hq" && badge(copy("gamesCastHq")),
            best?.quality === "test" && badge(copy("gamesCastTest")),
            best?.match === "similar" && badge(copy("gamesCastSimilar")));
        }).filter(Boolean)));
      localize(root);
    }).catch(() => {
      if (alive(read)) out.replaceChildren(el("small", {role: "status"}, copy("gamesCastFailed")));
    });
    return box;
  }

  function draftSection(read) {
    const out = el("div", {className: "stack"});
    let loaded = false;
    const box = el("details", {className: "games-draft", ontoggle: async () => {
      if (!box.open || loaded) return;
      loaded = true;
      out.replaceChildren(el("small", {role: "status"}, copy("gamesDraftLoading")));
      let draft;
      try {
        draft = await request(base + "/profile-draft");
      } catch (error) {
        loaded = false;
        if (alive(read)) out.replaceChildren(el("small", {role: "status"}, copy("gamesDraftFailed")));
        return;
      }
      if (!alive(read)) return;
      const measured = draft.origin.survey;
      const json=JSON.stringify(draft,null,2);
      const text=el("textarea",{readOnly:true,rows:8,value:json,"aria-label":copy("gamesDraftTitle")});
      const preview=el("details",{className:"profile-json"},
        el("summary",{},icon("search"),l(saidGermanCopy["games.inspect_json"],"Inspect JSON")),text);
      const note = el("small", {role: "status"});
      out.replaceChildren(
        el("p", {}, () => fill(t("gamesDraftSummary"), {title: draft.title.display_name,
          engine: draft.engine.family, lines: measured.lines.total, voiced: measured.lines.voiced})),
        preview,button([icon("layers"),copy("gamesDraftCopy")], async () => {
          try {
            await navigator.clipboard.writeText(json);
            note.textContent = t("gamesDraftCopied");
          } catch (error) {
            preview.open=true;
            text.focus();text.select();
            note.textContent=l(saidGermanCopy["games.copy_the_selected_text_manually_"],"Copy the selected text manually.");
          }
        }), note);
    }}, el("summary", {}, copy("gamesDraftTitle")), out);
    return box;
  }

  root.append(choose, picker, head, status, body);
  poll();
  return root;
}

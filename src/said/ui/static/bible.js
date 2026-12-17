import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {flagDraft, button, copyFor, downloadJSON, el, field, icon} from "./dom.js";

const demoBibles = new WeakMap();
// Never persist private notes in shared storage. A server write still needs Submit.
const tabDrafts = new Map();
const snapshotUndo = new Map();
const realDrafts = new Set();

export function bibleDrafts(id, includeEdits=false) {
  // Never include an unedited source snapshot in a draft or search result.
  return Array.from(tabDrafts.get(id)?.values() ?? [], draft =>
    includeEdits && draft.snapshot !== undefined ? {...draft.fields,snapshot:draft.snapshot} : draft.fields);
}

addEventListener("beforeunload", event => {
  if (realDrafts.size) {
    event.preventDefault();
    event.returnValue = true;
  }
});

// Only candidate notes, never speaker identity or verified game facts.
function previewBible({sandbox, label}) {
  if (!demoBibles.has(sandbox)) {
    const work = sandbox.screen?.work ?? label;
    const franchise = sandbox.franchise || "Demo";
    const rows = [
      [saidGermanCopy["bible.example_heading"], "franchise", franchise, "note", saidGermanCopy["bible.example_note"]],
      [saidGermanCopy["bible.example_heading_2"], "characters", "Taxifahrer", "note", saidGermanCopy["bible.example_note_2"]],
      [saidGermanCopy["bible.example_heading_3"], "characters", "Taxifahrer", "register", saidGermanCopy["bible.example_note_3"]],
      [saidGermanCopy["bible.example_heading_4"], "work", work, "pronunciation", saidGermanCopy["bible.example_note_4"]]
    ];
    rows[0][0]+=" · "+franchise;
    if (sandbox.screen) {
      rows[0] = ["Titel · "+sandbox.screen.work,"work",sandbox.screen.work,"note","Ortsnamen beibehalten."];
    }
    if(sandbox.scan) rows.length=0;
    demoBibles.set(sandbox, {capabilities:{save_decision:true}, decisions:[],
      snapshot:{production:sandbox.screen ? {work} : {franchise,work}, entries:rows.map(
        ([subject, scope, name, kind, value], i) => ({id:"demo-" + i, subject, revision:1, status:"candidate",
          kind:"localization_decision", source:{ref:"Demo",revision:"1"}, check:{kind,value},
          scope:{[scope]:scope === "characters" ? [name] : name}}))}});
  }
  return demoBibles.get(sandbox);
}

const scopeChoices = ["franchise", "lines", "work", "edition", "continuities", "episodes", "scenes", "units", "characters"];
const checkKinds = ["note", "exact", "contains", "address_form", "pronunciation", "register"];
const editable = row => row.kind === "localization_decision" && typeof row.check?.value === "string";
const maxSnapshotBytes = 256 * 1024;

function scopeTokens(entry) {
  return scopeChoices.flatMap(key => {
    const values = [entry.scope?.[key]];
    // The Bible resolver records inherited franchise memberships in the plural field.
    if (key === "franchise") values.push(entry.scope?.franchises);
    return [...new Set(values.flat().filter(value => typeof value === "string"))]
      .map(value => [key, value]);
  });
}

function entryText(entry, t) {
  if (entry.predicate === "voice_availability" && entry.value?.scope &&
      entry.scope?.locales?.length === 1 && entry.scope.locales[0] === "de-DE") {
    const {state, scope} = entry.value;
    const label = scope.type === "work"
      ? (state === "present" ? "bibleVoiceWork" : "bibleVoiceUnknown")
      : {present: "bibleVoicePresent", absent: "bibleVoiceAbsent", unknown: "bibleVoiceUnknown"}[state];
    if (label) {
      let edition = [scope.platform, scope.distribution, scope.year].filter(Boolean).join(" · ");
      if (scope.store === "steam" && scope.store_app_id) edition = "Steam · " + scope.store_app_id;
      if (scope.store === "gog" && scope.store_product_slug) {
        const platform = scope.platform === "windows" ? "Windows" : scope.platform;
        edition = ["GOG", platform].filter(Boolean).join(" · ");
      }
      if (scope.store === "playstation" && scope.store_product_id) {
        const platform = {ps4: "PS4", ps5: "PS5", "ps4-ps5": "PS4/PS5"}[scope.platform] ?? scope.platform;
        edition = ["PlayStation", platform].filter(Boolean).join(" · ");
      }
      return [t(label), edition].filter(Boolean).join(" · ");
    }
  }
  return entry.check?.value ?? (typeof entry.value === "string" ? entry.value : JSON.stringify(entry.value) ?? "");
}

function entriesFor(state) {
  return [...new Map([...(state?.snapshot?.entries ?? []), ...(state?.decisions ?? [])]
    .map(entry => [entry.id, entry])).values()];
}

export async function bibleMatches(workspace, request, t, query) {
  const state = workspace.sandbox ? previewBible(workspace) :
    await request("/api/workspaces/" + workspace.id + "/bible");
  return entriesFor(state).filter(entry=>[entry.id,entry.subject,entryText(entry,t),...scopeTokens(entry).map(p=>p[1])]
    .some(part=>String(part??"").toLowerCase().includes(query.toLowerCase()))).slice(0,6);
}

export function bibleView(workspace, t, request, operator, promptDraft, refreshBinding,initial="",focusDraft) {
  const c = copyFor(t);
  const path = "/api/workspaces/" + workspace.id + "/bible";
  const pageSize = 60;
  let state, selectedId, saving = false, offset = 0;
  const demo = workspace.sandbox;
  const say = (de, en) => document.documentElement.lang === "de" ? de : en;
  const drafts = tabDrafts.get(workspace.id) ?? new Map();
  tabDrafts.set(workspace.id, drafts);
  const draftBar = el("div", {className:"row bible-draft", hidden:true});
  function drawDrafts() {
    if (!demo && drafts.size) realDrafts.add(workspace.id);
    else realDrafts.delete(workspace.id);
    flagDraft(realDrafts,realDrafts.size>0);
    document.getElementById("draft-backup")?.refresh();
    draftBar.hidden = !drafts.size || !(canWrite("decision") || canWrite("snapshot"));
    draftBar.replaceChildren(el("small", {}, say(saidGermanCopy["bible.drafts_until_page_reload"], "Drafts until page reload")));
    for (const draft of drafts.values()) {
      draftBar.append(button(draft.fields.subject || draft.fields.id || say(saidGermanCopy["bible.untitled"],"Untitled"), () => {
        if (draft.snapshot !== undefined || draft.fields.production) {
          const field = draft.fields.production && editor.querySelector(".production-binding input");
          if (!field) advanced.open = true;
          const control = field || advanced.querySelector(draft.fields.production ? ".binding-conflict" : "textarea");
          control?.focus({preventScroll:true});
          control?.scrollIntoView({block:"center"});
          return;
        }
        const entry = entries().find(row => row.id === draft.entryId);
        if (draft.entryId && !entry) {
          notice.textContent = say(saidGermanCopy["bible.entry_missing_draft_kept_in_this_tab_"], "Entry missing. Draft kept in this tab.");
          return;
        }
        selectedId = entry?.id;
        search.value = scopeFilter.value = "";
        offset = entry ? Math.floor(entries().findIndex(row => row.id === selectedId) / pageSize) * pageSize : 0;
        drawRows();
        showEntry(entry ?? null, draft.preset);
        editor.querySelector("textarea")?.focus();
      }));
    }
    const raw = drafts.has("snapshot");
    if (drafts.size) draftBar.append(button(raw ? say(saidGermanCopy["bible.back_up_drafts_including_json"],"Back up drafts including JSON") :
      say(saidGermanCopy["bible.back_up_notes"],"Back up notes"), () => {
      downloadJSON("said-bible-notes.json", JSON.stringify({id:workspace.id,label:workspace.label,
        bible:bibleDrafts(workspace.id,true)}, null, 2));
    }, {className:"bible-backup",title:say(saidGermanCopy["bible.readable_json"], "Readable JSON")}));
  }
  const header = el("div", {className: "section-head"}, el("h1", {}, icon("bible"), " ", c("bibleTitle")));
  const production = el("p", {className: "muted"});
  const notice = el("p", {className: "muted", role: "status"}, c("bibleLoading"));
  const search = el("input", {type: "search", placeholder: c("bibleSearch"), "aria-label": c("bibleSearch")});
  search.value = initial;
  const scopeFilter = el("select", {"aria-label": c("bibleScope")});
  const results = el("ul", {className: "bible-results"});
  const pagination = el("div", {className: "row bible-pagination"});
  const editor = el("section", {className: "bible-editor stack", "aria-label": c("bibleEntry")});
  const create = button(c("bibleNewDecision"), () => { selectedId = undefined; showEntry(null); drawRows(); });
  const reload = button(c("bibleReload"), load);
  header.append(reload);
  const filterBar = el("div", {className: "row bible-filter"}, search, scopeFilter, create);
  const advanced = el("details", {className: "production-settings"}, el("summary", {}, c("bibleSnapshot")));
  const recipes = el("div", {className:"row bible-recipes", hidden:true},
    [["layers","bibleScope_franchise","franchise","note"], ["people","bibleScope_characters","characters","note"],
      ["brand","voiceDirection","characters","register"], ["takes","bibleCheck_pronunciation","work","pronunciation"]]
      .map(([symbol,label,area,rule]) => button([icon(symbol), c(label)], () => {
        selectedId = undefined;
        showEntry(null, {area, rule, label});
        drawRows();
      })));
  const panel = el("section", {className: "stack bible-view"}, header, production,
    demo && el("p", {className:"agent-warning"}, "Demo · ", c("catalogDrafts")), notice,
    recipes, draftBar, filterBar, el("div", {className: "bible-layout"}, el("div", {className: "stack"}, results, pagination), editor), advanced);

  const canWrite = operation => (demo || !workspace.read_only) && state?.capabilities?.["save_" + operation];
  function entries() {
    return entriesFor(state);
  }
  function drawRows() {
    const filter = scopeFilter.value;
    const query = search.value.toLowerCase().trim();
    const rows = entries().filter(entry => {
      const scopes = scopeTokens(entry);
      return (!filter || scopes.some(pair => JSON.stringify(pair) === filter))
        && (!query || [entry.id, entry.subject, entryText(entry, t), ...scopes.map(pair => pair[1])]
          .some(part => String(part ?? "").toLowerCase().includes(query)));
    });
    offset = Math.min(offset, Math.max(0, Math.floor((rows.length - 1) / pageSize) * pageSize));
    editor.hidden = !!selectedId && !rows.slice(offset, offset + pageSize).some(entry => entry.id === selectedId);
    results.replaceChildren(...rows.slice(offset, offset + pageSize).map(entry => el("li", {},
      button([el("strong", {}, entry.subject || entry.id),
        el("small", {}, scopeTokens(entry).map(([, value]) => value).join(" · ") || entry.kind)], () => {
        selectedId = entry.id;
        drawRows();
        showEntry(entry);
      }, {"aria-pressed": String(entry.id === selectedId)}))));
    if (!rows.length) results.append(el("li", {className: "muted bible-empty"}, c("bibleEmpty")));
    pagination.hidden = rows.length <= pageSize;
    pagination.replaceChildren(
      button(c("previousPage"), () => { offset -= pageSize; drawRows(); }, {disabled: offset === 0}),
      el("small", {}, `${offset + 1}–${Math.min(offset + pageSize, rows.length)} / ${rows.length}`),
      button(c("nextPage"), () => { offset += pageSize; drawRows(); }, {disabled: offset + pageSize >= rows.length}));
  }

  function showState(result) {
    state = result;
    const model = state.snapshot?.production;
    production.textContent = model ? [model.franchise || model.franchises, model.lines, model.work, model.edition]
      .flat().filter(Boolean).join(" · ") : "";
    recipes.hidden = create.hidden = !canWrite("decision");
    filterBar.hidden = !state.snapshot;
    advanced.hidden = !canWrite("snapshot");
    drawDrafts();
    const old = scopeFilter.value;
    const values = new Map(entries().flatMap(scopeTokens).map(pair => [JSON.stringify(pair), pair]));
    scopeFilter.replaceChildren(el("option", {value: ""}, c("bibleAllScopes")),
      ...[...values.entries()].map(([key, [fieldName, name]]) =>
        el("option", {value: key}, () => t("bibleScope_" + fieldName) + " · " + name)));
    if (values.has(old)) scopeFilter.value = old;
    drawRows();
    showEntry(entries().find(entry => entry.id === selectedId));
    showSnapshot();
  }

  async function load() {
    reload.disabled = true;
    try {
      const result = demo ? previewBible(workspace) : await request(path);
      if (panel.isConnected) {
        showState(result);
        notice.textContent = "";
        if(Number.isInteger(focusDraft)){
          draftBar.querySelectorAll("button:not(.bible-backup)")[focusDraft]?.click();
          focusDraft=undefined;
        }
      }
    } catch (error) {
      if (panel.isConnected) notice.textContent = t(error.body?.error || "bibleUnavailable");
    } finally { reload.disabled = false; }
  }

  async function save(operation, document, by, draftKey) {
    if (saving || !canWrite(operation)) return;
    if (demo) {
      if (operation !== "decision") return;
      const previous = entries().find(row => row.id === document.id);
      if ((previous?.revision || 0) + 1 !== document.revision || !document.id || !document.check.value) {
        notice.textContent = t("bibleSaveFailed");
        return;
      }
      drafts.delete(draftKey);
      state.decisions = [...state.decisions.filter(row => row.id !== document.id), document];
      selectedId = document.id;
      showState(state);
      notice.textContent = "Demo · " + t("bibleSaved");
      return;
    }
    const submitted = drafts.get(draftKey);
    saving = true;
    panel.inert = true;
    try {
      await request(path, {version: state.version, operation, document, ...(by ? {by} : {})});
      if (operation === "snapshot") snapshotUndo.delete(workspace.id);
      if (draftKey && drafts.get(draftKey) === submitted) {
        drafts.delete(draftKey);
        drawDrafts();
      }
      if (operation === "snapshot" && workspace.start) await refreshBinding?.();
      if (by) operator.remember(by);
      if (operation === "decision") selectedId = document.id;
      const result = await request(path);
      if (panel.isConnected) { showState(result); notice.textContent = t("bibleSaved"); }
    } catch (error) {
      if (panel.isConnected) notice.textContent = t(error.body?.error || "bibleSaveFailed");
    } finally { saving = false; panel.inert = false; }
  }

  function showEntry(entry, preset = null) {
    editor.replaceChildren();
    const newEntry = entry === null && canWrite("decision");
    if (!entry && !newEntry) {
      if (state.snapshot) editor.append(el("p", {className: "muted"}, c("bibleSelect")));
      return;
    }
    if (entry) {
      editor.append(el("h2", {}, entry.subject || entry.id), el("p", {className: "bible-value"}, entryText(entry, t)),
        el("p", {className: "muted"}, scopeTokens(entry)
          .map(([key, name]) => t("bibleScope_" + key) + " · " + name).join(" / ")),
        el("p", {className: "muted"}, [entry.source?.ref, entry.source?.revision].filter(Boolean).join(" · ")));
      if (promptDraft) editor.append(button(c("bibleAsk"), () => {
        if (!promptDraft(t("bibleAssistPrompt") + "\n\n" + entryText(entry, t))) notice.textContent = t("bibleDraftBusy");
      }));
      if (!canWrite("decision") || !editable(entry)) return;
    }
    const id = el("input", {type: "text", required: true, readOnly: !!entry, value: entry?.id ?? ""});
    const subject = el("input", {type: "text", value: entry?.subject ?? ""});
    const kind = el("select", {"aria-label": c("bibleCheck")},
      checkKinds.map(name => el("option", {value: name}, c("bibleCheck_" + name))));
    kind.value = entry?.check.kind ?? "note";
    const value = el("textarea", {rows: 3, required: true, value: entry?.check.value ?? ""});
    const status = el("select", {"aria-label": c("bibleStatus")}, el("option", {value: "candidate"}, c("bibleCandidate")),
      el("option", {value: "confirmed"}, c("bibleConfirmed")));
    status.value = entry?.status ?? "candidate";
    if (entry?.status === "confirmed") status.disabled = true;
    const reference = el("input", {type: "text", required: true, value: entry?.source.ref ?? ""});
    const sourceRevision = el("input", {type: "text", required: true, value: entry?.source.revision ?? ""});
    const by = el("input", {type: "text", required: true, maxLength: 100, value: operator.current()});
    const scope = el("select", {"aria-label": c("bibleScope")}, el("option", {value: ""}, c("bibleKeepScope")),
      scopeChoices.map(choice => el("option", {value: choice}, c("bibleScope_" + choice))));
    const scopeValue = el("input", {type: "text"});
    if (demo && !entry) {
      reference.value = "Demo";
      sourceRevision.value = "1";
    }
    if (preset) {
      id.value = "note-" + crypto.randomUUID();
      kind.value = preset.rule;
      scope.value = preset.area;
      scopeValue.required = true;
      subject.required = true;
      subject.placeholder = t(preset.label);
      editor.append(el("h2", {}, c(preset.label)));
      queueMicrotask(() => { if (!draft && subject.isConnected) subject.focus(); });
    }
    const draftKey = JSON.stringify([entry?.id, preset?.label]);
    const controls = {id, subject, kind, value, status, reference, sourceRevision, by, scope, scopeValue};
    const read = () => Object.fromEntries(Object.entries(controls).map(([name,node]) => [name,node.value]));
    const original = JSON.stringify(entry);
    const draft = drafts.get(draftKey);
    const conflict = draft && draft.original !== original;
    if (conflict) {
      editor.append(el("p",{role:"alert"},say(saidGermanCopy["bible.entry_changed_copy_your_old_draft_before_discarding_"],
        "Entry changed. Copy your old draft before discarding it.")),
        el("pre",{className:"bible-conflict"},JSON.stringify(draft.fields,null,2)));
    } else if (draft) {
      for (const [name,node] of Object.entries(controls)) node.value = draft.fields[name];
    }
    const discard = button(say(saidGermanCopy["bible.discard_draft"],"Discard draft"), () => {
      drafts.delete(draftKey);
      drawDrafts();
      showEntry(entry, preset);
      editor.querySelector("textarea")?.focus();
    }, {className:"bible-discard",hidden:!draft});
    const form = el("form", {className: "stack", onsubmit: event => {
      event.preventDefault();
      if (conflict) return;
      const entryScope = {...entry?.scope};
      const target = scopeValue.value.trim();
      if (scope.value) {
        if (target) {
          entryScope[scope.value] = ["franchise", "work", "edition"].includes(scope.value) ? target : [target];
        } else {
          delete entryScope[scope.value];
        }
      }
      const decision = {...entry, id: id.value.trim(), kind: "localization_decision", revision: (entry?.revision ?? 0) + 1,
        status: status.value,
        source: {...entry?.source, ref: reference.value.trim(), revision: sourceRevision.value.trim()},
        scope: entryScope, check: {...entry?.check, kind: kind.value, value: value.value.trim()}};
      if (subject.value.trim()) decision.subject = subject.value.trim();
      else delete decision.subject;
      save("decision", decision, by.value.trim(), draftKey);
    }},
    el("div", {className: "grid-two"}, field(c("bibleId"), id), field(c("bibleSubject"), subject)),
    el("div", {className: "grid-two"}, field(c("bibleCheck"), kind), field(c("bibleStatus"), status)),
    field(c("bibleValue"), value),
    el("div", {className: "grid-two"}, field(c("bibleScope"), scope), field(c("bibleScopeValue"), scopeValue)),
    el("div", {className: "grid-two"}, field(c("source"), reference), field(c("bibleSourceRevision"), sourceRevision)),
    field(c("actor"), by), el("button", {type: "submit", className: "primary"}, c("bibleSave")));
    form.inert = !!conflict;
    form.addEventListener("input", () => {
      drafts.set(draftKey, {fields:read(), entryId:entry?.id, original, preset});
      discard.hidden = false;
      drawDrafts();
    });
    editor.append(form, discard);
  }

  function showSnapshot() {
    if (advanced.hidden) return;
    const initial = state.snapshot ?? {schema: "said.bible.snapshot.v1",
      production: {work: workspace.start?.work || "", edition: workspace.start?.edition || ""}, entries: [], units: {}};
    const binding = drafts.get("production");
    if (!state.snapshot && workspace.start) {
      const {medium, season, episode} = workspace.start;
      Object.assign(initial.production, {medium}, medium === "episode" ? {season, episode} : {});
      const fields = ["work", "edition", ...(medium === "episode" ? ["season", "episode"] : [])];
      const inputs = fields.map(name => el("input", {name, required: true,
        value: binding?.fields.production[name] ?? initial.production[name], maxLength: 160,
        pattern: ["season", "episode"].includes(name) ? "[0-9]{1,4}" : ".*\\S.*"}));
      if(workspace.language_group)editor.append(el("small",{className:"agent-warning"},
        say(saidGermanCopy["bible.only_this_language_changes_different_titles_episodes"],
          "Only this language changes. Different titles, episodes or editions stay separate in the library.")));
      for (const input of inputs) input.oninput = () => {
        const production = Object.fromEntries(inputs.map(node => [node.name, node.value]));
        if (fields.every(key => production[key] === (initial.production[key] ?? ""))) drafts.delete("production");
        else drafts.set("production",{fields:{id:say(saidGermanCopy["bible.work_and_edition"],"Work and edition"),production}});
        drawDrafts();
      };
      editor.replaceChildren(el("form", {className: "stack production-binding", onsubmit: event => {
        event.preventDefault();
        const production = {medium, ...Object.fromEntries(inputs.map(input => [input.name, input.value.trim()]))};
        save("snapshot", {...initial, production}, null, "production");
      }}, ...inputs.map(input => field(c("start" + input.name[0].toUpperCase() + input.name.slice(1)), input)),
      el("button", {type: "submit"}, c("bibleSaveSnapshot"))));
    }
    const {layers, entries, schema, works, ...profile} = initial;
    const base = JSON.stringify(layers?.length ? {profile, layers} : initial, null, 2);
    const draft = drafts.get("snapshot");
    const conflict = draft && draft.original !== base;
    const source = el("textarea", {rows: 12, required: true, value: draft?.snapshot ?? base});
    const backup = button(say(saidGermanCopy["bible.save_json_draft"],"Save JSON draft"), () =>
      downloadJSON("said-bible-draft.json", source.value), {className:"snapshot-backup"});
    function switchDraft(restore){
      if(restore){
        const previous=snapshotUndo.get(workspace.id);
        if(!previous || drafts.has("snapshot"))return;
        drafts.set("snapshot",previous);
        snapshotUndo.delete(workspace.id);
      }else{
        const previous=drafts.get("snapshot");
        if(!previous)return;
        snapshotUndo.set(workspace.id,previous);
        drafts.delete("snapshot");
      }
      drawDrafts();
      showSnapshot();
      advanced.open = true;
      advanced.querySelector("textarea").focus();
    }
    const reset = button(say(saidGermanCopy["bible.use_project_version"],"Use project version"),()=>switchDraft(false),{className:"snapshot-reset"});
    const undo = button([icon("undo"),say(saidGermanCopy["bible.restore_json_draft"],"Restore JSON draft")],
      ()=>switchDraft(true),{className:"snapshot-undo",hidden:!snapshotUndo.has(workspace.id)});
    source.addEventListener("keydown",event=>{
      if(!undo.hidden && !event.isComposing && (event.ctrlKey || event.metaKey) && !event.shiftKey &&
        !event.altKey && event.key.toLowerCase()==="z"){
        event.preventDefault();
        switchDraft(true);
      }
    });
    const track = () => {
      snapshotUndo.delete(workspace.id);
      undo.hidden=true;
      if (source.value === base) drafts.delete("snapshot");
      else drafts.set("snapshot",{fields:{id:"Bible JSON"},snapshot:source.value,original:draft?.original ?? base});
      reset.hidden = backup.hidden = !drafts.has("snapshot");
      drawDrafts();
    };
    reset.hidden = backup.hidden = !draft;
    const choose = el("input", {type: "file", accept: "application/json,.json"});
    choose.onchange = async () => {
      const file = choose.files[0];
      if (!file) return;
      submit.disabled = true;
      source.setAttribute("aria-invalid","true");
      if (file.size > 2 * maxSnapshotBytes) {
        notice.textContent = t("bibleFileTooLarge");
        return;
      }
      try {
        const input = (await file.text()).replace(/^\uFEFF/, "");
        if (!choose.isConnected || choose.files[0] !== file) return;
        JSON.parse(input);
        if (source.value !== base && source.value !== input &&
            !confirm(say(saidGermanCopy["bible.replace_the_open_json_draft_with_the_selected_file_"],
                         "Replace the open JSON draft with the selected file?"))) {
          choose.value = "";
          source.removeAttribute("aria-invalid");
          submit.disabled = false;
          return;
        }
        source.value = input;
        track();
        source.removeAttribute("aria-invalid");
        submit.disabled = false;
        notice.textContent = t("bibleFileReady");
      } catch {
        if (choose.isConnected && choose.files[0] === file) notice.textContent = t("bibleInvalidJson");
      }
    };
    const submit = el("button", {type:"submit"}, c("bibleSaveSnapshot"));
    if (conflict) source.readOnly = submit.disabled = choose.disabled = true;
    source.oninput = () => { choose.value = ""; source.removeAttribute("aria-invalid"); submit.disabled = false; track(); };
    const form = el("form", {className: "stack", onsubmit: event => {
      event.preventDefault();
      if (submit.disabled) return;
      let snapshot;
      try { snapshot = JSON.parse(source.value); }
      catch { notice.textContent = t("bibleInvalidJson"); return; }
      const payload = JSON.stringify({version: state.version, operation: "snapshot", document: snapshot});
      if (new TextEncoder().encode(payload).byteLength > maxSnapshotBytes) {
        notice.textContent = t("bibleFileTooLarge");
        return;
      }
      save("snapshot", snapshot, null, "snapshot");
    }}, field(c("bibleFileChoose"), choose), field(c("bibleSnapshot"), source),
    submit);
    advanced.replaceChildren(el("summary", {}, c("bibleSnapshot")), el("div", {className:"stack"},
      el("small",{},say(saidGermanCopy["bible.this_is_the_project_baseline_individually_saved_deci"],
        "This is the project baseline. Individually saved decisions stay separate.")),
      state.snapshot && binding && el("div",{tabIndex:0,className:"binding-conflict"},
        el("p",{},say(saidGermanCopy["bible.work_already_set_unsaved_fields_"],"Work already set. Unsaved fields:")),
        el("pre",{className:"bible-conflict"},JSON.stringify(binding.fields.production,null,2)),
        button(say(saidGermanCopy["bible.discard_fields"],"Discard fields"),()=>{drafts.delete("production");drawDrafts();showSnapshot();})),
      conflict && el("p",{className:"agent-warning"},say(saidGermanCopy["bible.project_baseline_changed_save_your_draft_before_load"],
        "Project baseline changed. Save your draft before loading the project version.")),
      el("div",{className:"row"},backup,reset,undo),form));
    if (!state.snapshot && !workspace.start) advanced.open = true;
  }
  search.oninput = scopeFilter.onchange = () => { offset = 0; drawRows(); };
  filterBar.hidden = true;
  advanced.hidden = true;
  queueMicrotask(load);
  return panel;
}

import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {button, copyFor, el, field, section} from "./dom.js";
import {player} from "./audio.js";
import {spectrogram} from "./spectrogram.js";

function provenance(row, t) {
  return [t(row.choice), row.by, row.channel, row.created_at].filter(Boolean).join(" · ");
}

export function detailView(card, t, actions) {
  const copy = copyFor(t);
  const panel = el("section", {className: "panel stack", id: "detail", tabIndex: -1});
  const result = el("div", {role: "status", className: "stack"});
  const decision = card.decision || card.previous_decision;
  const canDecide = !card.read_only && !card.detail.playback_only && card.detail.available!==0;
  const typeLabel = card.detail.mix_preview ? "mixPreviewOnly" : card.detail.playback_only ? "playO" :
    card.kind === "listening_ab" && card.detail.blind ? "blindComparison" : card.kind;
  panel.append(el("small", {className: "muted"}, copy(typeLabel)), el("h2", {}, card.title));
  if (decision) panel.append(el("p", {className: card.previous_decision ? "warning" : "muted"}, () => provenance(decision, t)));
  if (card.read_only) panel.append(el("small", {className: "muted"}, copy("readOnly")));
  const actor = el("input", {id: "actor", type: "text", maxLength: 112, value: actions.actor, autocomplete: "name"});
  if (canDecide) {
    actor.addEventListener("input", () => actions.saveActor(actor.value));
  }

  let stale = false;
  const submit = async data => {
    if (stale) return;
    if (!actor.value.trim()) {
      result.replaceChildren(el("span", {}, copy("actorRequired")));
      actor.focus();
      return;
    }
    const send = async (version, supersedes) => {
      panel.setAttribute("aria-busy", "true");
      try {
        const response = await actions.post("decision", {...data, by: "human:" + actor.value.trim(),
          expected_version: version, input_binding: card.binding, supersedes});
        actions.saved(response.card, t(response.status));
      } catch (error) {
        if (error.body?.error === "conflict") {
          const winner = error.body.current_decision;
          const keep = button(copy("keep"), () => actions.reload());
          result.replaceChildren(el("div", {className: "warning stack"},
            el("strong", {}, copy("conflict")), winner && el("p", {}, () => provenance(winner, t)),
            el("div", {className: "row"}, keep,
              error.body.can_supersede && winner && button(copy("supersede"), () => send(error.body.version, winner.id)))));
          keep.focus();
        } else {
          result.replaceChildren(el("span", {}, copy(error.message)));
        }
      } finally {
        panel.removeAttribute("aria-busy");
      }
    };
    if (panel.getAttribute("aria-busy") !== "true") await send(card.version);
  };

  let controls;
  if (card.kind === "listening_ab") controls = listening(card, t, actions, submit, () => stale);
  else if (card.kind === "speaker_uncertain") controls = speaker(card, t, actions, submit);
  else controls = adaptation(card, t, actions, submit, result);
  panel.append(...controls.content);
  if (canDecide) panel.append(field(copy("actor"), actor), controls.decisions);
  panel.append(result);
  const invalidateAudio = controls.invalidate && (() => {
    if (stale) return;
    stale = true;
    const active = document.activeElement;
    controls.invalidate();
    const reload = button(copy("reloadListeningDraft"), actions.reload);
    panel.prepend(el("div", {role: "status", className: "warning stack"},
      el("p", {}, copy("listeningDraftStale")), reload));
    if (panel.contains(active) && active.disabled) reload.focus();
  });
  return {panel, localize: controls.localize, play: controls.play, stop: controls.stop,
    repeat: controls.repeat, verdict: controls.verdict, invalidateAudio,
    updateEvidence: controls.updateEvidence, cardVersion: card.version,
    audioVersion: invalidateAudio && card.detail.version, get stale() { return stale; }};
}

function clock(seconds) {
  const ticks = Math.round(seconds * 100);
  const whole = Math.floor(ticks / 100);
  return Math.floor(whole / 60) + ":" + String(whole % 60).padStart(2, "0") + "." +
    String(ticks % 100).padStart(2, "0");
}

function mixFindingLabel(mix) {
  if (!mix.protected_signal_present) return "qaMixMissing";
  if (mix.changed_frames) return "qaMixChanged";
  if (!mix.ok) return "qaMixDialogue";
  if (mix.evidence_scope === "protected_pcm_residual_and_dialogue_scope") return "qaMixScopedPassed";
  return "qaMixPassed";
}

function listeningEvidence(evidence, t) {
  const copy = copyFor(t);
  const groups = ["A", "B"].map(label => {
    const lines = [];
    const statuses = new Set();
    const notes = new Set();
    for (const row of evidence?.candidates?.[label]?.evidence ?? []) {
      const {pronunciation, wording, slot, mix} = row.findings ?? {};
      if (pronunciation) statuses.add("qaPronunciation");
      if (wording) statuses.add("qaWording_" + wording.status);
      if (slot) statuses.add("qaSlot_" + slot.status);
      if (mix) statuses.add(mixFindingLabel(mix));
      if (row.observation) notes.add(row.observation);
      if (row.findings_stale || row.binding === "pcm-mismatch" || row.binding === "source-unreadable") {
        statuses.add("qaEvidenceChanged");
      }
    }
    for (const key of statuses) lines.push(el("p", {className: key === "qaEvidenceChanged" ? "warning" : ""},
      copy(key)));
    for (const note of notes) lines.push(el("p", {className: "muted"}, note));
    if (lines.length) return el("div", {role: "group", "aria-label": copy("qaTake" + label), className: "stack"},
      el("strong", {}, copy("qaTake" + label)), lines);
  }).filter(Boolean);
  const take = evidence?.take_occurrence;
  if (take) {
    const bound = take.status === "bound";
    const seconds = value => new Intl.NumberFormat(document.documentElement.lang, {
      maximumFractionDigits: 9,
    }).format(value);
    groups.unshift(el("div", {role: "group", "aria-label": copy("qaTakeOccurrence"), className: "stack"},
      el("strong", {}, copy("qaTakeOccurrence")),
      bound ? [
        el("p", {}, take.line_id, " / ", take.occ),
        el("p", {}, () => t("qaTakeState") + " · " + t("qaTakeState_" + take.state)),
        el("p", {}, () => t("qaBankOffset") + " " + seconds(take.bank_offset_s) + " s · " +
          t("qaBankDuration") + " " + seconds(take.slot_duration_s) + " s"),
      ] : el("p", {className: "warning"}, copy("qaTakeUnverified"))));
  }
  return groups.length ? section(copy("qaEvidence"), groups) : null;
}

function listening(card, t, actions, submit, stale) {
  const copy = copyFor(t);
  const d = card.detail;
  const settings = structuredClone(d.settings);
  const labels = d.mix_preview ? ["O", "A"] : d.playback_only ? ["O"] : ["O", "A", "B"];
  const buttons = {};
  const spectrum = spectrogram(t, clock);
  let transport;
  let scrubbing = false;
  const toggle = button(t("pausePlayback"), () => sound.togglePause(), {disabled: true});
  const position = el("input", {type: "range", className: "transport-position", min: "0", max: "0",
    step: "any", disabled: true, "aria-label": copy("playPosition")});
  const time = el("small", {"aria-hidden": "true"}, "0:00.00 / 0:00.00");
  const feedback = el("small", {className: "muted", role: "status"});
  const spokenTime = () => new Intl.NumberFormat(document.documentElement.lang, {
    style: "unit", unit: "second", unitDisplay: "long", maximumFractionDigits: 2,
  });

  let spokenSeconds = spokenTime();
  let loading = false;

  function paintTime(seconds) {
    const text = clock(seconds) + " / " + clock(transport?.end ?? 0);
    if (time.textContent !== text) time.textContent = text;
    const value = spokenSeconds.format(seconds);
    if (position.getAttribute("aria-valuetext") !== value) position.setAttribute("aria-valuetext", value);
  }

  function localizeTransport() {
    const message = loading ? t("loadingAudio") : "";
    if (feedback.textContent !== message) feedback.textContent = message;
    const label = t(transport?.playing || !transport ? "pausePlayback" : "resumePlayback");
    if (toggle.textContent !== label) toggle.textContent = label;
  }

  function paintTransport(state, isLoading) {
    transport = state;
    loading = Boolean(isLoading);
    localizeTransport();
    if (!state) scrubbing = false;
    for (const [source, control] of Object.entries(buttons)) {
      const pressed = String(Boolean(state?.playing && state.label === source));
      if (control.getAttribute("aria-pressed") !== pressed) control.setAttribute("aria-pressed", pressed);
    }
    toggle.disabled = position.disabled = !state;
    spectrum.update(state, scrubbing ? position.valueAsNumber : undefined);
    if (scrubbing) return;
    const min = String(state?.start ?? 0), max = String(state?.end ?? 0);
    if (position.min !== min) position.min = min;
    if (position.max !== max) position.max = max;
    position.valueAsNumber = state?.position ?? 0;
    paintTime(position.valueAsNumber);
  }

  const sound = player(paintTransport);
  position.addEventListener("input", () => {
    scrubbing = true;
    paintTime(position.valueAsNumber);
    spectrum.position(position.valueAsNumber);
  });
  position.addEventListener("change", () => {
    scrubbing = false;
    sound.seek(position.valueAsNumber);
  });
  position.addEventListener("keydown", event => {
    if (!transport || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const backward = event.key === "ArrowLeft" || event.key === "ArrowDown";
    const forward = event.key === "ArrowRight" || event.key === "ArrowUp";
    if (!backward && !forward) return;
    event.preventDefault();
    scrubbing = false;
    // Keep fine keyboard steps without rounding the native slider's endpoints.
    const step = 0.01;
    const boundary = backward ? transport.start : transport.end;
    const current = position.valueAsNumber;
    const tolerance = Number.EPSILON * Math.max(1, boundary);
    const next = Math.abs(boundary - current) <= step + tolerance ? boundary : current + (backward ? -step : step);
    sound.seek(next);
  });
  function cancelScrub() {
    if (!scrubbing) return;
    scrubbing = false;
    paintTransport(transport);
  }
  position.addEventListener("blur", cancelScrub);
  position.addEventListener("pointercancel", cancelScrub);
  const note = el("textarea", {id: "observation", value: settings.note, maxLength: 2000});
  const mode = el("select", {}, el("option", {value: "native"}, copy("native")), el("option", {value: "manual"}, copy("manual")));
  mode.value = settings.level_mode;
  const scope = el("select", {}, el("option", {value: "window"}, copy("window")), el("option", {value: "line"}, copy("line")));
  scope.value = settings.scope;
  const loop = el("input", {type: "checkbox", checked: settings.loop});
  const number = (value, min, max, step) => el("input", {type: "number", value, min, max, step});
  const start = number(settings.window[0], 0, 3600, ".01");
  const end = number(settings.window[1], 0, 3600, ".01");
  const context = number(settings.context_s, 0, 10, ".05");
  const gains = Object.fromEntries(["O", "A", "B"].map(key => [key, number(settings.gains_db[key], -30, 0, 1)]));
  const gainFields = el("div", {className: "fields", hidden: mode.value !== "manual"},
    labels.map(key => field(key + " · dB", gains[key])));
  const windowFields = el("div", {className: "fields", hidden: scope.value !== "window"},
    field(copy("start"), start), field(copy("end"), end), field(copy("contextSeconds"), context));
  mode.addEventListener("change", () => { gainFields.hidden = mode.value !== "manual"; });
  scope.addEventListener("change", () => { windowFields.hidden = scope.value !== "window"; });
  const getSettings = () => ({note: note.value, level_mode: mode.value, scope: scope.value, loop: loop.checked,
    window: [start.valueAsNumber, end.valueAsNumber], context_s: context.valueAsNumber,
    gains_db: Object.fromEntries(Object.entries(gains).map(([key, input]) =>
      [key, mode.value === "manual" ? input.valueAsNumber : 0]))});
  const play = label => {
    if (stale() || d.blocked || !labels.includes(label)) return;
    sound.play(label, async () => {
      const loaded = await actions.post("play", {version: d.version, label, settings: getSettings()});
      return {url: actions.media("audio", label) + "?version=" + d.version, range: loaded.playback};
    }).catch(error => {
      actions.notice(t(error.message));
      if (error.status === 422) actions.recheck();
    });
  };
  for (const key of labels) {
    const label = d.mix_preview && key === "A" ? "playMixPreview" : "play" + key;
    buttons[key] = button(copy(label), () => play(key), {id: "play-" + key, "aria-pressed": "false", disabled: d.blocked});
  }
  const choices = ["A", "B", "equal", "neither", "unsure"];
  const verdict = index => {
    if (!d.blocked && !card.read_only && !d.playback_only && choices[index]) submit({choice: choices[index], settings: getSettings()});
  };
  const evidence = el("div", {hidden: true});
  function updateEvidence(value) {
    const findings = listeningEvidence(value, t);
    evidence.replaceChildren(...(findings ? [findings] : []));
    evidence.hidden = !findings;
  }
  updateEvidence(d.evidence);
  const names = d.key?.mapping || d.names || {};
  const stop = button(copy("stop"), sound.stop);
  const repeat = button(copy("repeat"), () => play(sound.last()));
  const content = [
    (d.blind || d.question) && el("p", {}, d.blind ? (card.read_only ? (document.documentElement.lang==="de"?saidGermanCopy["inbox.listen_only_compare_a_and_b"]:"Listen only · Compare A and B") : copy("blindQuestion")) : d.question),
    (d.blocked || d.warnings.length) && el("p", {className: "warning"}, copy("listenWarning")),
    el("div", {className: "playback"}, Object.values(buttons)),
    evidence,
    el("div", {className: "row"}, toggle, position, time),
    el("div", {className: "row"}, stop, repeat, el("small", {}, "1×"), feedback),
    spectrum.details,
    el("details", {}, el("summary", {}, copy("playSettings")),
      el("div", {className: "stack"}, el("div", {className: "fields"}, field(copy("level"), mode),
        field(copy("scope"), scope), el("label", {className: "inline"}, loop, copy("loop"))), windowFields, gainFields)),
  ].filter(Boolean);
  if (!card.read_only && !d.playback_only) content.push(field(copy("observation"), note));
  if (d.blind && !d.decided && !card.read_only) content.push(el("small", {className: "muted"}, copy("blindLocked")));
  if (d.decided || Object.keys(names).length) content.push(el("details", {open: true},
    el("summary", {}, copy(d.blind ? "blindKey" : "takeNames")),
    el("div", {className: "stack"},
      Object.keys(names).length ? ["A", "B"].map(key => el("p", {}, key + " · " +
        (typeof names[key] === "object" ? JSON.stringify(names[key]) : String(names[key] ?? "—")))) : el("p", {}, copy("unknown")),
      d.history.slice(-12).reverse().map(row => el("small", {}, () => [t(row.choice), row.timestamp, row.current ? t("current") : t("historical")].join(" · "))))));
  const decisions = el("div", {className: "row"}, choices.map((value, index) =>
    button(copy(value), () => verdict(index), {disabled: d.blocked})));
  return {content, decisions, play, stop: sound.stop, repeat: () => play(sound.last()), verdict, updateEvidence,
    invalidate() {
      sound.stop();
      for (const control of [...Object.values(buttons), ...decisions.children, stop, repeat]) {
        control.disabled = true;
      }
    },
    localize() {
      spokenSeconds = spokenTime();
      localizeTransport();
      paintTime(position.valueAsNumber);
    }};
}

function reviewOccurrences(card, actions, t) {
  const d=card.detail;
  const say=(de,en)=>()=>document.documentElement.lang==="de"?de:en;
  const group=d.group;
  const stale=group?.unavailable;
  const entries=group?.entries || [];
  const required=entries.length>1;
  let approved=null, offset=0;
  const agree=el("input",{type:"checkbox",id:"confirm-occurrences"});
  const list=el("div",{className:"stack occurrence-list"});
  const show=el("aside",{className:"stack occurrence-scope"},
    el("strong",{},d.available?say(
      saidGermanCopy["inbox.label"]+d.available+saidGermanCopy["inbox.label_2"]+d.occurrences+saidGermanCopy["inbox.label_3"],
      "Apply the same wording to "+d.available+" of "+d.occurrences+" occurrences"):
      say(saidGermanCopy["inbox.each_occurrence_has_its_own_decision_"],"Each occurrence has its own decision.")),
    stale && el("p",{className:"warning"},say(
      saidGermanCopy["inbox.the_links_are_missing_or_have_changed_check_each_occ"],
      "The links are missing or have changed. Check each occurrence individually.")),
    !entries.length && !card.read_only && actions.openOccurrence && button(
      say(saidGermanCopy["inbox.edit_one_occurrence"],"Edit one occurrence"),()=>actions.openOccurrence(d.entry)));
  const matches={
    id:say(saidGermanCopy["inbox.linked_by_id"],"Linked by ID"),
    time:say(saidGermanCopy["inbox.matched_by_time_only"],"Matched by time only"),
    incomplete:say(saidGermanCopy["inbox.incomplete_link"],"Incomplete link"),
    overlap:say(saidGermanCopy["inbox.overlapping_context"],"Overlapping context"),
    edge:say(saidGermanCopy["inbox.brief_edge_overlap_only"],"Brief edge overlap only")
  };
  if(entries.length){
    show.append(el("small",{},say(
      saidGermanCopy["inbox.previous_translations_from_the_import_a_shared_answe"],
      "Previous translations from the import. A shared answer resolves the question. Check and save each translation in the dialogue editor.")),list);
    const pageSize=8;
    const back=button(say(saidGermanCopy["inbox.previous"],"Previous"),()=>display(offset-pageSize));
    const next=button(say(saidGermanCopy["inbox.next"],"Next"),()=>display(offset+pageSize));
    const count=el("span",{"aria-live":"polite"});
    function display(start){
      offset=start;
      const end=Math.min(entries.length,start+pageSize);
      list.replaceChildren(...entries.slice(start,end).map((row,i)=>{
        const id=offset+i+1;
        const variant=d.proposals[row.variant];
        const time=row.start_ms+"–"+row.end_ms+" ms";
        return el("div",{className:"stack well"},
          el("strong",{id:"occ-role-"+id},id+" · ",row.speaker || say(saidGermanCopy["inbox.unknown_role"],"Unknown role"),row.role && " ("+row.role+")"),
          el("small",{id:"occ-time-"+id},time," · ",matches[row.match],say(saidGermanCopy["inbox._takes_"]," · Takes "),String(row.takes)),
          variant && el("span",{},()=>t("variant")+" "+(row.variant+1)+" · "+variant.text),
          !card.read_only && actions.openOccurrence && button(
            say(saidGermanCopy["inbox.label_4"]+id+saidGermanCopy["inbox.label_5"],"Edit occurrence "+id),
            ()=>actions.openOccurrence(row.id),{className:"edit-occurrence",
              "aria-describedby":"occ-role-"+id+" occ-time-"+id}));
      }));
      back.disabled=!offset;
      next.disabled=end===entries.length;
      count.textContent=(offset+1)+"–"+end+" / "+entries.length;
    }
    display(0);
    if(entries.length>pageSize)show.append(el("div",{className:"row"},back,count,next));
  }
  return {
    show, stale,
    control:required && !card.read_only && el("label",{className:"row"},agree,say(
      saidGermanCopy["inbox.label_6"]+d.available+saidGermanCopy["inbox.label_7"],
      "Confirm this wording for all "+d.available+" open occurrences")),
    bind(input){
      const reset=()=>{approved=null;agree.checked=false;};
      input.addEventListener("input",reset);
      agree.onchange=()=>{approved=agree.checked?input.value:null;};
      return reset;
    },
    confirm(value){
      if(stale)return false;
      if(!required || (agree.checked && approved===value))return true;
      agree.checked=false;
      agree.focus();
      actions.notice(say(saidGermanCopy["inbox.confirm_the_shared_wording_first_"],"Confirm the shared wording first.")());
      return false;
    }
  };
}

function adaptation(card, t, actions, submit, result) {
  const copy = copyFor(t);
  const d = card.detail;
  const first=d.group?.entries?.[0];
  const initial=first?d.proposals[first.variant]:d.proposals[0];
  const input = el("textarea", {id: "proposal", value: initial?.text || "", maxLength: 2000});
  const note = el("input", {id: "rework-note", maxLength: 2000});
  const group=d.occurrences?reviewOccurrences(card,actions,t):null;
  const resetGroup=group?.bind(input);
  const timing = d.timing || {};
  const timings = [
    ["fileTiming", timing.file?.dur_ms ?? timing.file_ms],
    ["speechTiming", timing.aud?.sp?.span_ms ?? timing.speech_ms],
    ["estimatedTiming", timing.estimate_ms ?? timing.ipa_ms],
    ["engineHardTiming", timing.eng?.hard_max_ms ?? timing.engine_hard_ms],
    ["engineSoftTiming", timing.eng?.soft_tgt_ms ?? timing.engine_soft_ms],
    ["subtitleTiming", timing.sub?.win_ms ?? timing.subtitle_ms]
  ];
  const duration = value => Array.isArray(value) && value.length === 2 ? value[1] - value[0] : value;
  const max = Math.max(1, ...timings.map(([, value]) => Number(duration(value)) || 0));
  const dry = async () => {
    try {
      const found = await actions.post("dry-run", {expected_version: card.version, text: input.value});
      result.replaceChildren(el("p", {className: found.ok ? "success" : "warning"}, copy(found.ok ? "valid" : "invalid"),
        ...[...(found.errors || []), ...(found.warnings || [])].map(message => el("small", {}, " · " + message))));
    } catch (error) {
      result.replaceChildren(el("span", {}, copy(error.message)));
    }
  };
  const verdict = index => {
    if (!card.read_only && d.available!==0 && (index === 0 || index === 1)) {
      if(index===0 && group && !group.confirm(input.value))return;
      const evidence=d.group?{occurrence_review:d.group.review}:undefined;
      submit(index === 0 ? {choice: "approve", text: input.value, evidence} : {choice: "rework", reason: note.value});
    }
  };
  const listText = value => Array.isArray(value) ? value.map(row =>
    typeof row === "string" ? row : JSON.stringify(row)).join(" · ") : "";
  const content = [
    group?.show,
    el("div", {className: "grid-two"},
      el("div", {className: "stack"}, el("small", {}, copy("sourceText")), el("p", {className: "well"}, d.source)),
      card.read_only ? el("div", {className: "stack"}, el("small", {}, copy("proposal")), el("p", {className: "well"}, input.value))
        : el("div", {className: "stack"}, field(copy("proposal"), input),
          actions.openAgent && button(copy("agentSuggest"), () => actions.openAgent({input, source: d.source, dry})))),
    d.proposals.length > 1 && el("div", {className: "row"},
      d.proposals.map((proposal, index) => button(() => t("variant") + " " + (index + 1), () => {
        resetGroup?.();
        input.value = proposal.text;
        if (!card.read_only) input.focus();
      }, {hidden: card.read_only}))),
    !d.question && section(copy("timings"), el("div", {className: "timing"},
      timings.map(([key, value]) => el("div", {},
        el("small", {}, copy(key)),
        Number.isFinite(duration(value)) ? el("div", {},
          el("small", {}, (Array.isArray(value) ? value.join("–") : value) + " ms"),
          el("progress", {value: Math.max(0, duration(value)), max, "aria-label": copy(key)}))
          : el("small", {}, copy("unmeasured")))))),
    d.landmarks?.length && el("p", {}, () => t("landmarks") + " · " + listText(d.landmarks)),
    d.pauses?.length && el("p", {}, () => t("pauses") + " · " + listText(d.pauses)),
    d.nonverbal?.length && el("p", {}, () => t("nonverbal") + " · " + listText(d.nonverbal)),
    !card.read_only && field(copy("reworkNote"), note),
    group?.control,
  ].filter(Boolean);
  return {content, decisions: el("div", {className: "row"}, button(copy("validate"), dry),
    button(copy("approve"), () => verdict(0), {className: "primary", disabled: !!group?.stale}), button(copy("rework"), () => verdict(1))), verdict};
}

function speaker(card, t, actions, submit) {
  const copy = copyFor(t);
  const d = card.detail;
  const role = d.roles.length ? el("select", {id: "role"}, el("option", {value: ""}, copy("chooseRole")),
    d.roles.map(name => el("option", {value: name}, name))) : el("input", {id: "role", maxLength: 120});
  const confidence = el("input", {id: "confidence", type: "number", min: ".5", max: "1", step: ".01", value: ".95"});
  const mouth = el("input", {type: "checkbox", id: "mouth-moves"});
  const reason = el("input", {id: "speaker-note", maxLength: 2000});
  const verdict = index => {
    if (card.read_only || ![0, 1].includes(index)) return;
    if (index === 0 && !role.value.trim()) {
      role.focus();
      actions.notice(t("chooseRole"));
      return;
    }
    submit({choice: index === 0 ? "confirm" : "hold", role: role.value, confidence: confidence.valueAsNumber,
      evidence: {mouth_moves: mouth.checked, reason: reason.value}});
  };
  const frames = d.media.filter(k => k.startsWith("frame-"));
  const lines = [...d.scene.before, {text: d.text, current: true}, ...d.scene.after];
  const content = [
    section(copy("frameEvidence"), frames.length ? el("div", {className: "frames"}, frames.map((key, index) =>
      el("img", {src: actions.media("media", key), alt: () => t("frame") + " " + (index + 1)}))) : el("p", {className: "muted"}, copy("unknown")),
      !card.read_only && el("label", {className: "inline"}, mouth, copy("mouth"))),
    section(copy("dialogueEvidence"), d.scene.present.length ? el("small", {}, () => t("cast") + " · " + d.scene.present.join(", ")) : null,
      el("div", {className: "well stack"}, lines.map(row => el(row.current ? "strong" : "small", {},
        () => [row.role, row.text].filter(Boolean).join(" · ") || t("unknown"))))),
    el("div", {className: "grid-two"},
      section(copy("politenessEvidence"), el("p", {}, copy(d.politeness || "unknown")),
        d.original && el("small", {}, d.original)),
      section(copy("similarityEvidence"), d.archive ? el("p", {className: "warning"}, copy("archive")) :
        el("p", {}, () => d.similarity.map(row => row.role + " · " + (row.similarity ?? row.sim ?? row.score ?? row.share)).join(", ") || t("unknown")),
        card.speaker_suggestion && el("p", {className: "muted"}, copy("unsure"), " · ", card.speaker_suggestion.role))),
    d.media.includes("original") && el("audio", {controls: true, preload: "none", src: actions.media("media", "original")}),
    !card.read_only && el("div", {className: "fields"}, field(copy("role"), role), field(copy("confidence"), confidence),
      field(copy("speakerNote"), reason)),
  ].filter(Boolean);
  return {content, decisions: el("div", {className: "row"}, button(copy("confirm"), () => verdict(0), {className: "primary"}),
    button(copy("hold"), () => verdict(1))), verdict};
}

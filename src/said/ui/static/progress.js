import saidGermanCopy from "/i18n/de/display.json" with {type:"json"};
import {el,icon} from "./dom.js";
import {activities} from "./project-plan.js";

export function videoFilters(l){
  return {
    modes:{all:l(saidGermanCopy["progress.all"],"All"),with:l(saidGermanCopy["progress.with_dub"],"With dub"),without:l(saidGermanCopy["progress.no_dub"],"No dub"),
      short:l(saidGermanCopy["progress.check_duration"],"Check duration"),ok:l(saidGermanCopy["progress.reviewed"],"Reviewed"),pending:l(saidGermanCopy["progress.unreviewed_dubs"],"Unreviewed dubs"),
      linked:l(saidGermanCopy["progress.linked_preview"],"Linked preview"),missing:l(saidGermanCopy["progress.no_preview"],"No preview")},
    tracks:{"":l(saidGermanCopy["progress.all_tracks"],"All tracks"),sound:l(saidGermanCopy["progress.with_audio"],"With audio"),
      multi:l(saidGermanCopy["progress.multiple_tracks"],"Multiple tracks"),silent:l(saidGermanCopy["progress.silent"],"Silent")}
  };
}

export function matchesTrack(count,filter){
  return filter==="sound"?count>0:filter==="multi"?count>1:filter==="silent"?count===0:true;
}

export function matchesDub(value,mode,preview){
  if(mode==="linked") return !!preview;
  if(mode==="missing") return !preview;
  if(mode==="with") return !!value;
  if(mode==="without") return !value;
  if(mode==="short") return !!value?.mismatch;
  if(mode==="ok") return !!value?.checked;
  if(mode==="pending") return !!value && !value.checked;
  return true;
}

export function videoReadout(position,mode,tracks,l){
  if(!position?.videoRows) return l(saidGermanCopy["progress.open_the_video_list_first_to_check_its_status_"],
    "Open the video list first to check its status.");
  let total=0,matching=0,reviewed=0,attached=0;
  position.videoRows.forEach((row,index)=>{
    if(!matchesTrack(row[2],tracks)) return;
    total++;
    const stat=position.dubStats.get(index);
    if(matchesDub(stat,mode,row[3])) matching++;
    if(stat) attached++;
    if(stat?.checked) reviewed++;
  });
  const labels=videoFilters(l);
  return [labels.tracks[tracks],labels.modes[mode]+" · "+matching+"/"+total,
    l(saidGermanCopy["progress.dub_attached"],"Dub attached")+" "+attached,l(saidGermanCopy["progress.reviewed_2"],"reviewed")+" "+reviewed,
    l(saidGermanCopy["progress.tab_at_time_of_request"],"Tab at time of request")].join(" · ");
}

const simulated=new WeakMap();
const seenProgress=new WeakMap();

// Review of attached browser files is separate from project jobs and installed assets.
export function dubReview(position,l,open) {
  const stats=position?.dubStats;
  if(!stats?.size) return null;
  let reviewed=0;
  for(const entry of stats.values()) if(entry.checked) reviewed++;
  const pending=stats.size-reviewed;
  const title=l(saidGermanCopy["progress.dub_review_tab"],"Dub review · Tab");
  const count=reviewed+"/"+stats.size;
  const meter=el("progress",{max:stats.size,value:reviewed,"aria-label":title,"aria-valuetext":count});
  if(!open) return el("div",{className:"shelf-progress dub-snapshot"},
    el("small",{},title),el("strong",{},count),meter);
  return el("div",{className:"activity-meter dub-snapshot"},meter,
    el("span",{},icon("chapters"),el("strong",{},Math.floor(reviewed*100/stats.size)+" % · "+count+" "+l(saidGermanCopy["progress.assigned_dubs_reviewed"],"assigned dubs reviewed")),
      el("small",{},l(saidGermanCopy["progress.this_tab_only"],"This tab only"))),
    el("button",{type:"button",onclick:()=>open(pending?"pending":"with")},
      pending?l(saidGermanCopy["progress.resume_review"],"Resume review")+" · "+pending : l(saidGermanCopy["progress.show_dubs"],"Show dubs"),icon("arrow")));
}

// A snapshot from a visible project, never an estimate for an unopened title or series.
function projectSnapshot(ws,l) {
  const last=seenProgress.get(ws);
  if(!last || last.plan!==ws.plan) return null;
  const at=last.time.toLocaleTimeString(document.documentElement.lang,{hour:"2-digit",minute:"2-digit"});
  const title=(last.demo ? l("Demo","Demo") : l(saidGermanCopy["progress.last_measured"],"Last measured"))+" · "+at;
  const pct=(last.partial?"≥ ":"")+Math.floor(last.sum*100)+" %";
  return {title,pct,last};
}

export function projectReadout(ws,l){
  const snapshot=projectSnapshot(ws,l);
  if(!snapshot) return l(saidGermanCopy["progress.no_measured_project_progress_is_available_yet_for_th"],
    "No measured project progress is available yet for this title.");
  const {title,pct,last}=snapshot;
  return [title,pct,last.active+l(saidGermanCopy["progress._active_goals_and_tasks"]," active goals and tasks"),
    last.unknown && (last.unknown+l(saidGermanCopy["progress._unmeasured"]," unmeasured"))].filter(Boolean).join(" · ");
}

export function shelfProgress(ws,l) {
  const snapshot=projectSnapshot(ws,l);
  if(!snapshot) return null;
  const {title,pct,last}=snapshot;
  return el("div",{className:"shelf-progress"},el("small",{},title),el("strong",{},pct),
    el("progress",{max:1,value:last.sum,"aria-label":title+" · "+ws.label,"aria-valuetext":pct}));
}
function measured(row) {
  return ["running","fresh","partial","paused","blocked"].includes(row?.state)
    && Number.isSafeInteger(row.done) && Number.isSafeInteger(row.total)
    && row.total>0 && row.done>=0 && row.done<=row.total;
}

const reviews=new WeakMap();
export function sampleReviews(sandbox) {
  if(!reviews.has(sandbox)) reviews.set(sandbox,new Set());
  return reviews.get(sandbox);
}

function sampleProgress(sandbox,key) {
  const approved=sampleReviews(sandbox);
  const items=[];
  for(const [kind,samples] of Object.entries(sandbox.samples??{})) {
    if(kind==="frames" && !sandbox.studio) continue;
    const goal=sandbox.screen && kind==="text" ? "subtitles" : kind;
    samples.forEach(([, , ,scope=goal],index)=>{
      if(scope===key) items.push({path:kind+":"+index,done:approved.has(kind+index)});
    });
  }
  if(!items.length) return null;
  const done=items.filter(item=>item.done).length;
  return {value:done/items.length,count:done+"/"+items.length,path:(items.find(item=>!item.done)??items[0]).path};
}

export function projectMeter(ws,l,openSample) {
  const panel=el("details",{className:"project-meter"});
  const demo=!!ws.sandbox && !ws.sandbox.scan;
  if(demo && !simulated.has(ws)) simulated.set(ws,new Set());
  const checks=simulated.get(ws);
  let previous="",stages=[];
  function paint(next=stages) {
    stages=next;
    const items=activities(ws);
    panel.hidden=!items.length;
    const renderGoals=items.filter(x=>["dub","voice"].includes(x.key));
    const rows=items.map(({key,symbol,label})=>{
      const sample=demo && sampleProgress(ws.sandbox,key);
      if(sample) return {key,symbol,label,...sample};
      const stage=key==="text" || (key==="translate" && ws.start && !items.some(x=>x.key==="text")) ? "translation" :
        renderGoals.length===1 && renderGoals[0].key===key ? "drama3_render" : null;
      const row=stage && stages.find(r=>r.stage===stage);
      const value=demo ? Number(checks.has(key)) : measured(row) ? row.done/row.total : null;
      return {key,symbol,label,value,count:!demo && value!==null ?
        (stage==="translation" ? l(saidGermanCopy["progress.text_job"],"Text job") : "Drama 3")+" · "+row.done+"/"+row.total : ""};
    });
    const signature=JSON.stringify(rows);
    if(signature===previous) return;
    previous=signature;
    const unknown=rows.filter(r=>r.value===null).length;
    const total=rows.reduce((n,r)=>n+(r.value??0),0)/(rows.length||1);
    const pct=v=>Math.floor(v*100)+" %";
    const title=l(saidGermanCopy["progress.goal_completion"],"Goal completion");
    const result=el("strong",{role:"status"});
    const overall=el("progress",{max:1,"aria-label":title});
    function update(sum) {
      overall.value=sum;
      if(unknown===rows.length) seenProgress.delete(ws);
      else seenProgress.set(ws,{plan:ws.plan,active:rows.length,unknown,partial:unknown>0,demo,sum,time:new Date()});
      result.textContent=(unknown===rows.length ? l(saidGermanCopy["progress.pending"],"Pending") :
        (unknown ? "≥ ":"")+pct(sum))+" · "+rows.length+" "+l(saidGermanCopy["progress.active"],"active");
    }
    update(total);
    panel.replaceChildren(el("summary",{},el("span",{},title,demo?" · Demo":""),overall,result),
      el("small",{},l(saidGermanCopy["progress.each_goal_and_task_counts_equally_"],"Each goal and task counts equally."),
        demo?l(saidGermanCopy["progress._review_in_the_editor_or_tick_to_simulate_until_relo"]," Review in the editor or tick to simulate until reload."):
        l(saidGermanCopy["progress._based_on_text_and_render_counts_missing_measurement"],
          " Based on text and render counts. Missing measurements give a lower bound.")),
      ...rows.map(row=>{
        const bar=el("progress",{max:1,value:row.value??0,"aria-label":row.label});
        const number=el("small",{},row.value===null ? l(saidGermanCopy["progress.unmeasured"],"Unmeasured") : pct(row.value));
        const check=demo && !row.path && el("input",{type:"checkbox",checked:!!row.value,onchange:()=>{
          if(check.checked) checks.add(row.key); else checks.delete(row.key);
          row.value=Number(check.checked);
          bar.value=row.value;
          number.textContent=pct(row.value);
          previous=JSON.stringify(rows);
          update(rows.reduce((sum,r)=>sum+r.value,0)/rows.length);
        }});
        const action=row.path && el("button",{type:"button",onclick:()=>openSample(row.path)},
          icon(row.symbol),row.label,icon("arrow"));
        return el(check?"label":"div",{className:"activity-meter"},action || el("span",{},check,icon(row.symbol),row.label),
          bar,el("small",{},row.count && row.count+" · ",number));
      }));
  }
  panel.paint=paint;
  paint();
  return panel;
}

function stageEstimate(row, t) {
  if (!Number.isFinite(row.eta_target_at) || !Number.isFinite(row.eta_valid_until)) return null;
  const target = new Date(row.eta_target_at * 1000);
  const deadline = Math.min(row.eta_valid_until * 1000, target.getTime());
  const displayedAt = Date.now();
  if (!Number.isFinite(deadline) || deadline <= displayedAt) return null;

  const estimate = el("time", {className: "muted stage-eta", dateTime: target.toISOString()});
  const locale = document.documentElement.lang;
  const format = unit => new Intl.NumberFormat(locale, {style: "unit", unit, unitDisplay: "short"});
  const minutesFormat = format("minute");
  const secondsFormat = format("second");
  const label = t("eta") + " · ≈";
  function update(now) {
    if (now >= deadline) {
      estimate.remove();
      return;
    }
    const remaining = Math.ceil((target.getTime() - now) / 1000);
    const duration = remaining >= 60 ? minutesFormat.format(Math.ceil(remaining / 60)) :
      secondsFormat.format(remaining);
    estimate.textContent = label + duration;
    window.setTimeout(() => {
      if (estimate.isConnected) update(Date.now());
    }, Math.min(1000, deadline - now));
  }
  update(displayedAt);
  return estimate;
}

export function progressView(state, t) {
  const stageRows = state.stages.map(row => {
    const native = row.stage === "native_pack";
    const blocked = native && row.state === "blocked";
    const waiting = row.stage === "drama3_render" && row.state === "blocked" && row.phase === "waiting";
    const label = blocked ? "nativePackBlocked" : native ? (row.reasons?.[0] || row.state) :
      waiting ? "waiting" : row.state;
    const style = blocked || row.state === "stale" ? "warn" : !native && row.state === "fresh" ? "active" : "";
    const meter = measured(row);
    const percent = meter ? new Intl.NumberFormat(document.documentElement.lang, {style: "percent"}).format(
      (row.done === row.total ? 100 : Math.min(99, Math.floor(row.done / row.total * 100))) / 100) : "";
    return el("li", {className: blocked ? "warning" : ""},
      el("strong", {}, t(row.stage)),
      el("div", {className: "receipt stack"}, row.receipt && el("code", {className: "muted"}, row.receipt),
        row.done !== undefined && el("small", {}, row.total === undefined ? String(row.done) :
          row.done + " / " + row.total + (percent ? " · " + percent : "")),
        meter && el("progress", {value: row.done, max: row.total, "aria-label": t(row.stage)}),
        stageEstimate(row, t),
        row.digest && el("small", {}, row.digest.slice(0, 12)),
        row.reasons?.length && (!native || blocked) ?
          el("small", {}, native ? t(row.reasons[0]) : row.reasons.join(", ")) : null),
      el("span", {className: "pill " + style}, t(label)));
  });
  return [
    el("div", {className: "row"},
      el("span", {className: "pill"}, t("gpuLease") + " · " + t(state.gpu.state) +
        (state.gpu.owner ? " · " + state.gpu.owner : "")),
      Number.isInteger(state.gpu.queued) ? el("span", {className: "pill"}, t("queueCount") + " " + state.gpu.queued) : null,
      state.lock ? el("span", {className: "pill"}, t(state.lock.holder_alive ? "locked" : "staleLock")
        + " · " + state.lock.stage + " · PID " + state.lock.pid) : null,
      state.canary !== null ? el("span", {className: "pill"}, t("canary") + " · " + t(state.canary ? "pass" : "failed")) : null),
    el("div", {className: "split progress-layout"},
      el("section", {className: "panel stack"}, el("h2", {}, t("receipts")),
        stageRows.length ? el("ul", {className: "stages"}, stageRows) : el("p", {className: "muted"}, t("noReceipts"))),
      el("details", {className: "panel production-activity"}, el("summary", {}, t("activity")),
        state.activity.length ? state.activity.map(row => el("p", {className: "muted"},
          [row.at && new Date(row.at).toLocaleTimeString(document.documentElement.lang, {hour: "2-digit", minute: "2-digit"}),
            t(row.event), row.channel && t(row.channel)].filter(Boolean).join(" · "))) :
          el("p", {className: "muted"}, t("noActivity"))))
  ].filter(Boolean);
}

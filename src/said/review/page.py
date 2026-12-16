"""Bundled page: no CDN, build step, framework or filesystem URLs."""

PAGE = r'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SAID Listening Review</title>
<style>
:root{color-scheme:dark;font:16px/1.5 system-ui,sans-serif;background:#10151e;color:#edf0f7}
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:1000px;margin:auto;padding:28px 22px 60px}h1{font-size:26px;margin:0}header{display:flex;align-items:center;justify-content:space-between;margin-bottom:24px}
label{display:block;color:#bbc6d8;font-size:14px}select,textarea,input,button{font:inherit;color:inherit;background:#1a2332;border:1px solid #53617b;border-radius:8px;padding:9px}
select,textarea{width:100%}input[type=number]{width:100%;min-width:76px}input[type=checkbox]{width:auto}button{cursor:pointer}button:hover{background:#293b52}button:disabled{opacity:.45;cursor:default}
:focus-visible{outline:3px solid #78c9ff;outline-offset:3px}.panel{padding:20px;background:#17202e;border-radius:12px;margin:16px 0}.row{display:flex;gap:12px;flex-wrap:wrap;align-items:end}.row>label{flex:1;min-width:120px}.players{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:16px 0}.players button{padding:20px;font-size:22px}.players button[aria-pressed=true]{background:#174d6c;border-color:#7ed4ff}.hint{color:#b7c3d6;font-size:14px}.choices{display:flex;gap:10px;flex-wrap:wrap}.choices button{flex:1;min-width:130px}#message{min-height:26px;color:#8ce5b5}#warnings{color:#ffcb86;white-space:pre-wrap}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}summary{cursor:pointer}kbd{font-size:12px;border:1px solid #8797ac;border-radius:3px;padding:1px 5px}textarea{resize:vertical;min-height:75px}#gains{margin-top:12px}#title{overflow-wrap:anywhere;font-size:18px}#modeStatus{color:#ffcf80}
@media(max-width:600px){body{padding:16px 12px}.panel{padding:14px}.players{gap:7px}.players button{padding:17px 5px;font-size:18px}header{align-items:start;gap:12px}}
</style>
<header><h1>SAID Listening Review</h1><label><input id="shortcuts" type="checkbox" checked> Keyboard shortcuts</label></header>
<label for="cases">Comparison</label><select id="cases"></select>
<main><section class="panel" aria-labelledby="title"><h2 id="title"></h2><p id="question"></p><p id="blind" class="hint"></p>
<div id="warnings" role="alert"></div><div id="listening" hidden><div class="players" role="group" aria-label="Listening source">
<button id="playO" aria-pressed="false">Original <kbd>O</kbd></button><button id="playA" aria-pressed="false">A <kbd>A</kbd></button><button id="playB" aria-pressed="false">B <kbd>B</kbd></button></div>
<div class="row"><button id="stop">Stop <kbd>Space</kbd></button><button id="repeat">Repeat <kbd>R</kbd></button><label>Scope <select id="scope"><option value="window">Problem window + context</option><option value="line">Full line</option></select></label><label><input type="checkbox" id="loop"> Loop playback</label></div>
<div class="row" style="margin-top:14px"><label>Window start (s)<input type="number" id="start" min="0" step="0.01"></label><label>Window end (s)<input type="number" id="end" min="0" step="0.01"></label><label>Context before/after (s)<input type="number" id="context" min="0" max="10" step="0.05"></label></div>
<p class="hint">A/B/O restarts the selected window. Full line plays the complete take. Speed remains 1x.</p>
<label>Level mode <select id="level"><option value="native">Unchanged source level</option><option value="manual">Manual level adjustment (full take)</option></select></label>
<div id="gains" class="row" hidden><label>Original (dB)<input id="gainO" type="number" min="-30" max="0" step="0.5"></label><label>A (dB)<input id="gainA" type="number" min="-30" max="0" step="0.5"></label><label>B (dB)<input id="gainB" type="number" min="-30" max="0" step="0.5"></label></div>
<p id="modeStatus" class="hint"></p><p id="playing" aria-live="polite" class="hint">Ready.</p></div></section>
<section class="panel"><div id="observations" hidden><label for="note">Observation (optional)</label><textarea id="note" maxlength="2000" placeholder="What do you notice in this window?"></textarea>
<p class="hint">Record an observation for this pair. Existing candidates and approvals are preserved.</p><div class="choices" role="group" aria-label="Listening observation"><button data-choice="A">A is better</button><button data-choice="B">B is better</button><button data-choice="equal">Equal</button><button data-choice="neither">Neither is usable</button><button data-choice="unsure">Unsure</button></div>
</div><p id="message" role="status" aria-live="polite"></p><div class="row"><button id="save" disabled>Save progress</button><button id="reload">Reload case</button></div></section>
<details class="panel" id="resultsPanel" hidden><summary>Results and evidence</summary><div id="history"></div><div id="provenance"></div><details><summary>Technical evidence</summary><pre id="details"></pre></details></details></main>
<script>
'use strict';
const TOKEN='__TOKEN__', $=id=>document.getElementById(id);
let view = null, ctx = null, source = null, last = 'A', generation = 0, selection = 0;
let queue = Promise.resolve(), loading = false, audioFetch = null, caseFetch = null;
async function api(path,body,signal){const r=await fetch(path,{method:body?'POST':'GET',headers:body?{'Content-Type':'application/json','X-Review-Token':TOKEN}:{},body:body?JSON.stringify(body):undefined,cache:'no-store',signal});const d=await r.json();if(!r.ok)throw Error(d.error||'Request failed');return d;}
function stop(){if(source){source.onended=null;source.stop();source=null;}for(const l of ['O','A','B'])$('play'+l).setAttribute('aria-pressed','false');$('playing').textContent='Stopped.';}
function settings(){return {window:[Number($('start').value),Number($('end').value)],context_s:Number($('context').value),scope:$('scope').value,loop:$('loop').checked,level_mode:$('level').value,gains_db:Object.fromEntries(['O','A','B'].map(l=>[l,$('level').value==='native'?0:Number($('gain'+l).value)])),note:$('note').value};}
function mode(){const manual=$('level').value==='manual';$('gains').hidden=!manual;$('modeStatus').textContent=manual?'Level adjustment active: fixed attenuation per full candidate, recorded in the observation.':'Source level and timing are preserved.';}
function report(err){$('message').textContent=err.message;}
function schedule(fn, onError=report) {
  queue = queue.then(fn).catch(onError);
  return queue;
}
function capture() {
  if (!view || loading || view.blocked) return null;
  return {id: view.id, version: view.version, selection, settings: settings()};
}
function visible(intent) {
  return intent && !loading && intent.selection === selection &&
    view?.id === intent.id && view.version === intent.version;
}
function cancelPlayback() {
  generation++;
  audioFetch?.abort();
  audioFetch = null;
  stop();
}
function render(v){view=v;$('resultsPanel').hidden=false;$('title').textContent=v.title;$('question').textContent=v.question;$('blind').textContent=v.playback_only?'':v.blind?(v.decided?'Blind comparison decided. Mapping is now available.':'Blind comparison. Mapping remains hidden until a decision is stored.'):'Open comparison. Candidate names identify sources and do not imply approval.';
 for(const l of ['A','B']){$('play'+l).hidden=Boolean(v.playback_only);$('gain'+l).closest('label').hidden=Boolean(v.playback_only);}$('observations').hidden=Boolean(v.playback_only);if(v.playback_only)last='O';
 $('warnings').textContent=v.warnings.join('\n');const s=v.settings;$('start').value=s.window[0];$('end').value=s.window[1];$('context').value=s.context_s;$('scope').value=s.scope;$('loop').checked=s.loop;$('level').value=s.level_mode;$('note').value=s.note;for(const l of ['O','A','B'])$('gain'+l).value=s.gains_db[l];mode();results(v);for(const b of document.querySelectorAll('[data-choice],.players button'))b.disabled=v.blocked;
}
function results(v){const names={A:'A is better',B:'B is better',equal:'Equal',neither:'Neither is usable',unsure:'Unsure'};const text=(parent,tag,value)=>{const e=document.createElement(tag);e.textContent=value;parent.append(e);};$('history').replaceChildren();for(const h of v.history){text($('history'),'p',h.timestamp+' · '+names[h.choice]+' · '+(h.current?'current version':'historical; does not apply to this version'));if(h.settings?.note)text($('history'),'p',h.settings.note);}if(!v.history.length)$('history').textContent='No decision yet.';$('provenance').replaceChildren();
 if(v.key)text($('provenance'),'p','Mapping: '+(v.key.mapping?JSON.stringify(v.key.mapping):v.key.warning));
 if(v.evidence?.candidates)for(const [label,c] of Object.entries(v.evidence.candidates)){
  text($('provenance'),'h3',label+' / '+(v.names[label]||'Candidate'));text($('provenance'),'p',c.status);
  for(const entry of c.evidence||[]){text($('provenance'),'p',entry.binding);if(entry.observation)text($('provenance'),'p',entry.observation);}
 }
 $('details').textContent=v.audio?JSON.stringify({audio:v.audio,names:v.names,evidence:v.evidence,key:v.key,history:v.history},null,2):'Evidence and metrics remain hidden until a decision is stored.';}
async function load(id, persist=false) {
  const prior = persist ? capture() : null;
  const turn = ++selection;
  caseFetch?.abort();
  const controller = new AbortController();
  caseFetch = controller;
  loading = true;
  view = null;
  cancelPlayback();
  $('listening').hidden = $('observations').hidden = true;
  $('save').disabled = true;
  $('title').textContent = 'Loading comparison';
  $('question').textContent = '';
  $('blind').textContent = '';
  $('warnings').textContent = '';
  $('resultsPanel').hidden = true;
  $('message').textContent = '';
  for (const button of document.querySelectorAll('[data-choice],.players button')) button.disabled = true;
  if (prior) {
    schedule(() => action(prior, 'progress'),
      error => { if (turn === selection) report(error); });
  }
  try {
    // A rapid return to this case must see progress already queued for saving.
    await queue;
    if (turn !== selection) return;
    const loaded = await api('/api/case/' + id, undefined, controller.signal);
    if (turn !== selection) return;
    render(loaded);
    $('listening').hidden = false;
    $('save').disabled = loaded.blocked;
    $('cases').value = id;
    loading = false;
    const next = capture();
    if (persist && next) {
      schedule(() => action(next, 'progress'), error => { if (visible(next)) report(error); });
    }
    $('message').textContent = loaded.blocked
      ? 'Comparison blocked. Check input bindings.' : 'Ready. Progress is restored after restart.';
  } catch (error) {
    if (turn === selection) {
      $('title').textContent = 'Comparison unavailable';
      report(error);
    }
  } finally {
    if (caseFetch === controller) {
      caseFetch = null;
      loading = false;
    }
  }
}

async function action(intent, kind, extra={}) {
  const result = await api('/api/action', {
    case_id: intent.id, version: intent.version, kind, settings: intent.settings, ...extra
  });
  if (visible(intent)) {
    view = result.view;
    results(view);
  }
  return result;
}

async function play(label) {
  const intent = capture();
  if (!intent || (view.playback_only && label !== 'O')) return;
  cancelPlayback();
  const turn = generation;
  const stillPlaying = () => turn === generation && visible(intent);
  const controller = new AbortController();
  audioFetch = controller;
  last = label;
  const labelText = label === 'O' ? 'Original' : label;
  $('playing').textContent = 'Loading ' + labelText + '...';
  try {
    ctx ||= new AudioContext();
    await ctx.resume();
    if (!stillPlaying()) return;
    const url = '/audio/' + intent.id + '/' + label + '?version=' + intent.version;
    const response = await fetch(url, {cache: 'no-store', signal: controller.signal});
    if (!stillPlaying()) return;
    if (!response.ok) {
      const error = await response.json();
      throw Error(error.error || 'Audio request failed');
    }
    const bytes = await response.arrayBuffer();
    if (!stillPlaying()) return;
    const buffer = await ctx.decodeAudioData(bytes);
    if (!stillPlaying()) return;
    const result = await schedule(() => stillPlaying() ? action(intent, 'play', {label}) : undefined,
      error => {
        if (stillPlaying()) {
          stop();
          report(error);
        }
      });
    if (!result || !stillPlaying()) return;
    const p = result.playback;
    const node = ctx.createBufferSource(), gain = ctx.createGain();
    node.buffer = buffer;
    node.playbackRate.value = 1;
    gain.gain.value = 10 ** (p.gain_db / 20);
    node.connect(gain);
    gain.connect(ctx.destination);
    node.loop = p.loop;
    // The device sample rate can differ from the source grid.
    node.loopStart = p.start_s;
    node.loopEnd = p.end_s;
    node.onended = () => {
      if (source !== node) return;
      source = null;
      $('play' + label).setAttribute('aria-pressed', 'false');
      $('playing').textContent = 'Ready.';
    };
    node.start(0, p.start_s, p.loop ? undefined : p.end_s - p.start_s);
    source = node;
    $('play' + label).setAttribute('aria-pressed', 'true');
    $('playing').textContent = labelText + ' · ' + (p.scope === 'line' ? 'full line' : 'Problem window + context')
      + (p.loop ? ' / loop' : '');
  } catch (error) {
    if (stillPlaying()) {
      stop();
      report(error);
    }
  } finally {
    if (audioFetch === controller) audioFetch = null;
  }
}

function persistProgress(showMessage=false) {
  const intent = capture();
  if (!intent) return;
  schedule(async () => {
    await action(intent, 'progress');
    if (showMessage && visible(intent)) $('message').textContent = 'Progress saved.';
  }, error => { if (visible(intent)) report(error); });
}

for (const label of ['O', 'A', 'B']) $('play' + label).onclick = () => play(label);
$('stop').onclick = cancelPlayback;
$('repeat').onclick = () => play(last);
$('cases').onchange = () => load($('cases').value, true);
for (const id of ['start', 'end', 'context', 'scope', 'loop', 'level', 'gainO', 'gainA', 'gainB', 'note']) {
  $(id).onchange = () => {
    mode();
    cancelPlayback();
    persistProgress();
  };
}
$('save').onclick = () => persistProgress(true);
$('reload').onclick = () => load($('cases').value || view?.id);
for (const button of document.querySelectorAll('[data-choice]')) {
  button.onclick = () => {
    const intent = capture();
    if (!intent) return;
    const choice = button.dataset.choice;
    cancelPlayback();
    button.disabled = true;
    schedule(async () => {
      try {
        await action(intent, 'decision', {choice});
        if (!visible(intent)) return;
        // Keep edits made after this decision request while refreshing evidence.
        $('blind').textContent = view.blind ? 'Blind comparison decided. Mapping is now available.' : $('blind').textContent;
        $('resultsPanel').open = true;
        $('message').textContent = 'Decision stored. Results are available below.';
      } finally {
        if (visible(intent)) button.disabled = view.blocked;
      }
    }, error => { if (visible(intent)) report(error); });
  };
}
document.addEventListener('keydown', event => {
  if (!$('shortcuts').checked || event.altKey || event.ctrlKey || event.metaKey || event.repeat ||
      event.target.matches('input,textarea,select')) return;
  const key = event.key.toLowerCase();
  if (key === ' ' && event.target.matches('button')) return;
  if (!['o', 'a', 'b', 'r', ' '].includes(key)) return;
  event.preventDefault();
  if (key === ' ') cancelPlayback();
  else play(key === 'r' ? last : key.toUpperCase());
});
api('/api/state').then(async state=>{for(const c of state.cases){const o=document.createElement('option');o.value=c.id;o.textContent=c.title;$('cases').append(o);}await load(state.selected);}).catch(report);
</script></html>'''

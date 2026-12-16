let playbackContext;
export const activePlayers = new Set();

// When a modal takes away the transport controls, pause at the current
// position. Never restart media implicitly on dismissal.
document.addEventListener("toggle", event => {
  const panel=event.target;
  if (!(panel instanceof HTMLDialogElement) || !panel.matches(":modal")) return;
  for (const preview of [...activePlayers]) preview.suspend();
  for (const media of document.querySelectorAll("video,audio")) {
    if (!panel.contains(media) && !media.paused) media.pause();
  }
}, true);

const cacheByteLimit = 64 * 1024 * 1024;
const bufferBytes = buffer => buffer.length * buffer.numberOfChannels * Float32Array.BYTES_PER_ELEMENT;

export function player(onChange) {
  let source;
  let transport;
  let pending;
  let frame;
  let revision = 0;
  let last;
  const buffers = new Map();

  function rememberBuffer(url, buffer) {
    const size = bufferBytes(buffer);
    if (size > cacheByteLimit) return;

    // Move hits to the end and make room from the least recently played end.
    buffers.delete(url);
    let bytes = size;
    for (const cached of buffers.values()) bytes += bufferBytes(cached);
    for (const [key, cached] of buffers) {
      if (buffers.size < 6 && bytes <= cacheByteLimit) break;
      buffers.delete(key);
      bytes -= bufferBytes(cached);
    }
    buffers.set(url, buffer);
  }

  function currentPosition() {
    const {position, startedAt, start, end, loop} = transport;
    if (!source) return position;
    const elapsed = position + (playbackContext.currentTime - startedAt);
    return loop ? start + (elapsed - start) % (end - start) : Math.min(elapsed, end);
  }

  // A load, its replacement and seek operations share the same reservation.
  // Never resume the library between two nodes of a single preview.
  const preview = {suspend() {
    if (pending) stop();
    else if (source) togglePause();
  }};
  function syncPreview() {
    const active = Boolean(pending || source);
    if (active === activePlayers.has(preview)) return;
    if (active) activePlayers.add(preview);
    else activePlayers.delete(preview);
    document.dispatchEvent(new Event(active ? "said-preview" : "said-preview-end"));
  }

  function report() {
    syncPreview();
    onChange(transport ? {label: transport.label, playing: Boolean(source),
      position: currentPosition(), start: transport.start, end: transport.end, buffer: transport.buffer,
      outputRate: playbackContext.sampleRate, outputChannels: playbackContext.destination.channelCount} : null,
      Boolean(pending && !transport));
  }

  function tick() {
    report();
    if (source) frame = requestAnimationFrame(tick);
  }

  function releaseSource(stop) {
    cancelAnimationFrame(frame);
    if (!source) return;
    const {node, gain} = source;
    source = undefined;
    node.onended = null;
    if (stop) node.stop();
    node.disconnect();
    gain.disconnect();
  }

  function reset() {
    revision++;
    pending?.controller.abort();
    pending = undefined;
    releaseSource(true);
    transport = undefined;
  }

  function stop() {
    reset();
    report();
  }

  function start() {
    const {buffer, start, end, position, loop, gainDb} = transport;
    const output = transport.monitor ? transport.monitor(buffer,playbackContext) : buffer;
    const gain = playbackContext.createGain();
    gain.gain.value = Math.pow(10, gainDb / 20);
    gain.connect(playbackContext.destination);
    const node = playbackContext.createBufferSource();
    node.buffer = output;
    node.connect(gain);
    node.loop = loop;
    if (loop) {
      node.loopStart = start;
      node.loopEnd = end;
    }
    source = {node, gain};
    syncPreview();
    transport.startedAt = playbackContext.currentTime;
    node.onended = () => {
      if (source?.node !== node) return;
      releaseSource(false);
      transport.position = end;
      report();
    };
    try {
      if (loop) node.start(0, position);
      else node.start(0, position, end - position);
    } catch (error) {
      releaseSource(false);
      syncPreview();
      throw error;
    }
    tick();
  }

  function togglePause() {
    if (!transport) return;
    if (source) {
      transport.position = currentPosition();
      releaseSource(true);
      report();
    } else {
      if (transport.position >= transport.end) transport.position = transport.start;
      start();
    }
  }

  function seek(position) {
    if (!transport || !Number.isFinite(position)) return;
    const wasPlaying = Boolean(source);
    releaseSource(true);
    transport.position = Math.min(transport.end, Math.max(transport.start, position));
    if (wasPlaying && transport.loop && transport.position === transport.end) {
      transport.position = transport.start;
    }
    if (wasPlaying && transport.position < transport.end) start();
    else report();
  }

  function beginLoad(label, controller) {
    const previous = transport ?? pending?.previous;
    reset();
    pending = {controller, previous: previous?.label === label ? previous : undefined};
    report();
  }

  async function play(label, load) {
    const controller = new AbortController();
    beginLoad(label, controller);
    last = label;
    const generation = revision;
    try {
      const context = playbackContext ??= new AudioContext();
      await context.resume();
      if (generation !== revision) return;
      const {url, range, buffer: prepared, monitor} = await load(label);
      if (generation !== revision) return;
      let buffer = prepared || buffers.get(url);
      // A repeated oversized clip can reuse its active buffer without caching it.
      if (!buffer && url && pending.previous?.url === url) buffer = pending.previous.buffer;
      pending.previous = undefined;
      if (!buffer) {
        const response = await fetch(url, {signal: controller.signal});
        if (!response.ok) throw Object.assign(new Error("invalid_workspace_data"), {status: response.status});
        const bytes = await response.arrayBuffer();
        if (generation !== revision) return;
        buffer = await context.decodeAudioData(bytes);
        if (generation !== revision) return;
      }
      const end = Math.min(range.end_s, buffer.duration);
      if (!(end > range.start_s)) throw new Error("invalid_workspace_data");
      if (!prepared) rememberBuffer(url, buffer);
      const position = prepared && Number.isFinite(range.position_s) && range.position_s >= range.start_s &&
        range.position_s < end ? range.position_s : range.start_s;
      transport = {label, url, buffer, monitor, start: range.start_s, end, position,
        loop: range.loop, gainDb: range.gain_db};
      start();
    } catch (error) {
      if (generation === revision) throw error;
    } finally {
      if (pending?.controller === controller) {
        pending = undefined;
        report();
      }
    }
  }

  return {play, stop, seek, togglePause, last: () => last};
}

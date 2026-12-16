import {copyFor, el, localize} from "./dom.js";

const fftSize = 1024;
const columnsMaximum = 360;
const sampleLimit = 2 * columnsMaximum * fftSize;
let worker, running, queued;

function sampleWindows({buffer, start, end, view}) {
  const {sampleRate, length} = buffer;
  const channelData = typeof view === "number" ? [buffer.getChannelData(view)] :
    Array.from({length: buffer.numberOfChannels}, (_, channel) => buffer.getChannelData(channel));
  const channels = channelData.length;
  const first = Math.max(0, Math.min(length - 1, Math.floor(start * sampleRate)));
  const last = Math.max(first + 1, Math.min(length, Math.ceil(end * sampleRate)));
  const columns = Math.min(columnsMaximum, Math.floor(sampleLimit / (channels * fftSize)),
    Math.ceil(2 * (last - first) / fftSize));
  const windows = new Float32Array(columns * channels * fftSize);
  for (let column = 0; column < columns; column++) {
    const center = first + Math.round((last - first) * (column + .5) / columns);
    const from = Math.max(first, Math.min(last - fftSize, center - fftSize / 2));
    const until = Math.min(from + fftSize, last);
    for (let channel = 0; channel < channels; channel++) {
      windows.set(channelData[channel].subarray(from, until), (column * channels + channel) * fftSize);
    }
  }
  return {windows, sampleRate, channels, columns, fftSize, mode: view === "peak" ? "peak" : "mix"};
}

function complete(result) {
  const work = running;
  running = undefined;
  try {
    work?.receive?.(result);
  } finally {
    dispatch();
  }
}

function dispatch() {
  if (running || !queued) return;
  running = queued;
  queued = undefined;
  try {
    if (!worker) {
      worker = new Worker(new URL("./spectrogram-worker.js", import.meta.url));
      worker.onmessage = event => complete(event.data);
      worker.onerror = () => {
        worker.terminate();
        worker = undefined;
        complete(null);
      };
    }
    const input = sampleWindows(running.take);
    running.take = undefined;
    worker.postMessage(input, [input.windows.buffer]);
  } catch {
    complete(null);
  }
}

function analyze(take, receive) {
  const work = {take, receive};
  queued = work;
  dispatch();
  return () => {
    if (queued === work) queued = undefined;
    work.receive = undefined;
  };
}

export function spectrogram(t, clock) {
  const copy = copyFor(t);
  let take, cancel, sampled = false, currentPosition = 0, message = "spectrogramChooseTake";
  let selectedView = "peak";
  const canvas = el("canvas", {"aria-hidden": "true"});
  const cursor = el("span", {className: "spectrogram-cursor", "aria-hidden": "true"});
  const yLabels = el("div", {className: "spectrogram-frequencies", role: "group", "aria-label": copy("spectrogramFrequency")});
  const xLabels = el("div", {className: "spectrogram-times", role: "group", "aria-label": copy("spectrogramTime")});
  const select = el("select");
  const controls = el("label", {className: "spectrogram-channel", hidden: true},
    el("small", {className: "muted"}, copy("spectrogramChannelView")), select);

  function channelLabel(index) {
    const number = new Intl.NumberFormat(document.documentElement.lang).format(index + 1);
    return t("spectrogramChannel").replace("{number}", number);
  }

  function activeView(channels) {
    if (selectedView === "peak" || selectedView === "mix") return selectedView;
    const channel = Number(selectedView);
    return channel < channels ? channel : "peak";
  }

  function viewLabel() {
    const channels = take.buffer.numberOfChannels;
    if (channels < 2) return "";
    const view = activeView(channels);
    if (typeof view === "number") return channelLabel(view);
    return t(view === "peak" ? "spectrogramChannelPeak" : "spectrogramMono");
  }

  function updateOptions(channels) {
    controls.hidden = channels < 2;
    if (controls.hidden) return;
    if (select.options.length !== channels + 2) {
      select.replaceChildren(el("option", {value: "peak"}, copy("spectrogramChannelPeak")),
        el("option", {value: "mix"}, copy("spectrogramMono")),
        ...Array.from({length: channels}, (_, index) =>
          el("option", {value: String(index)}, () => channelLabel(index))));
    }
    select.value = String(activeView(channels));
  }

  const graph = el("figure", {className: "spectrogram-figure", hidden: true},
    el("figcaption", {className: "muted"}, () => take ? [
      t(take.label === "O" ? "playO" : take.label === "A" ? "playA" : "playB"),
      t(take.window ? "spectrogramWindow" : "spectrogramOverview"),
      take.window && sampled ? t("spectrogramSampled") : "",
      viewLabel()
    ].filter(Boolean).join(" · ") : ""),
    el("div", {className: "spectrogram-grid"}, yLabels,
      el("div", {className: "spectrogram-plot"}, canvas, cursor), xLabels));
  const details = el("details", {className: "spectrogram"}, el("summary", {}, copy("spectrogram")),
    controls, el("small", {className: "muted spectrogram-status", role: "status"}, () => message ? t(message) : ""), graph);

  function position(seconds) {
    currentPosition = seconds;
    if (!take || graph.hidden) return;
    const percent = 100 * Math.max(0, Math.min(1, (seconds - take.start) / (take.end - take.start)));
    cursor.style.left = percent + "%";
  }

  function render() {
    if (!details.open || !take || cancel || !graph.hidden) return;
    message = "spectrogramLoading";
    localize(details);
    cancel = analyze({...take, view: activeView(take.buffer.numberOfChannels)}, result => {
      cancel = undefined;
      if (!details.open) return;
      const context = result && canvas.getContext("2d");
      if (!context) {
        message = "spectrogramUnavailable";
      } else {
        const {columns, rows, maxHz, colors} = result;
        sampled = (take.end - take.start) * take.buffer.sampleRate > columns * fftSize;
        canvas.width = columns;
        canvas.height = rows;
        context.putImageData(new ImageData(colors, columns, rows), 0, 0);
        const hz = value => String(Math.round(value)) + " Hz";
        yLabels.replaceChildren(...[maxHz, maxHz / 2, 0].map(value => el("small", {}, hz(value))));
        xLabels.replaceChildren(...[take.start, (take.start + take.end) / 2, take.end]
          .map(value => el("small", {}, clock(value))));
        graph.hidden = false;
        message = "";
        position(currentPosition);
      }
      localize(details);
    });
  }

  function invalidateGraph() {
    cancel?.();
    cancel = undefined;
    graph.hidden = true;
    sampled = false;
    message = take ? "" : "spectrogramChooseTake";
    localize(details);
    render();
  }

  select.addEventListener("change", () => {
    selectedView = select.value;
    invalidateGraph();
  });

  function update(transport, preview) {
    if (take?.buffer !== transport?.buffer || take?.label !== transport?.label ||
        take?.start !== transport?.start || take?.end !== transport?.end) {
      take = transport?.buffer ? {buffer: transport.buffer, label: transport.label,
        start: transport.start, end: transport.end,
        window: transport.start > 0 || transport.end < transport.buffer.duration} : undefined;
      updateOptions(take?.buffer.numberOfChannels ?? 0);
      invalidateGraph();
    }
    if (transport) position(preview ?? transport.position);
  }

  details.addEventListener("toggle", () => {
    if (details.open) render();
    else {
      cancel?.();
      cancel = undefined;
    }
  });
  return {details, update, position};
}

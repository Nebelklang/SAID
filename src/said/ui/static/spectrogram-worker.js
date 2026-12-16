const rows = 72;
let plan;

function fftPlan(size) {
  const reversal = new Uint16Array(size);
  const hann = new Float64Array(size);
  for (let index = 0; index < size; index++) {
    reversal[index] = (reversal[index >> 1] >> 1) | ((index & 1) ? size >> 1 : 0);
    hann[index] = .5 - .5 * Math.cos(2 * Math.PI * index / (size - 1));
  }
  const cosine = new Float64Array(size / 2);
  const sine = new Float64Array(size / 2);
  for (let index = 0; index < size / 2; index++) {
    const angle = -2 * Math.PI * index / size;
    cosine[index] = Math.cos(angle);
    sine[index] = Math.sin(angle);
  }
  return {size, reversal, hann, cosine, sine, real: new Float64Array(size), imag: new Float64Array(size)};
}

function transform({size, real, imag, cosine, sine}) {
  for (let span = 2; span <= size; span *= 2) {
    const half = span / 2;
    const step = size / span;
    for (let start = 0; start < size; start += span) {
      for (let index = 0; index < half; index++) {
        const left = start + index;
        const right = left + half;
        const cos = cosine[index * step], sin = sine[index * step];
        const re = cos * real[right] - sin * imag[right];
        const im = cos * imag[right] + sin * real[right];
        real[right] = real[left] - re;
        imag[right] = imag[left] - im;
        real[left] += re;
        imag[left] += im;
      }
    }
  }
}

self.onmessage = ({data: {windows, sampleRate, channels, columns, fftSize, mode}}) => {
  if (plan?.size !== fftSize) plan = fftPlan(fftSize);
  const {real, imag, reversal, hann} = plan;
  const maxHz = Math.min(8000, sampleRate / 2);
  const colors = new Uint8ClampedArray(columns * rows * 4);
  const binsPerRow = maxHz * fftSize / (sampleRate * rows);
  const bands = Array.from({length: rows}, (_, row) => {
    const first = Math.ceil(row * binsPerRow);
    const last = Math.min(fftSize / 2, Math.max(first, Math.ceil((row + 1) * binsPerRow) - 1));
    return {first, last};
  });
  const power = new Float64Array(rows);
  const channelPeaks = mode === "peak";
  const transforms = channelPeaks ? channels : 1;
  const scale = 4 / fftSize;
  for (let column = 0; column < columns; column++) {
    const offset = column * channels * fftSize;
    power.fill(0);
    for (let index = 0; index < transforms; index++) {
      for (let sample = 0; sample < fftSize; sample++) {
        let value = windows[offset + index * fftSize + sample];
        if (!channelPeaks) {
          for (let channel = 1; channel < channels; channel++) value += windows[offset + channel * fftSize + sample];
          value /= channels;
        }
        real[reversal[sample]] = hann[sample] * value;
      }
      imag.fill(0);
      transform(plan);
      for (let row = 0; row < rows; row++) {
        const {first, last} = bands[row];
        for (let bin = first; bin <= last; bin++) {
          power[row] = Math.max(power[row], real[bin] ** 2 + imag[bin] ** 2);
        }
      }
    }
    for (let row = 0; row < rows; row++) {
      const db = 20 * Math.log10(Math.sqrt(power[row]) * scale);
      const level = Math.max(0, Math.min(1, (db + 75) / 75));
      const pixel = ((rows - row - 1) * columns + column) * 4;
      colors[pixel] = 15 + 223 * level ** 2;
      colors[pixel + 1] = 25 + 193 * level;
      colors[pixel + 2] = 41 + 139 * level;
      colors[pixel + 3] = 255;
    }
  }
  self.postMessage({columns, rows, maxHz, colors}, [colors.buffer]);
};

// The same sample numbers index the microphone, server replies and playout.
// A missed deadline simply leaves the original samples in the ring.
export const FRAME = 640, DELAY = 38 * FRAME;
const FADE = 160;

export class Timeline {
  ring = new Float32Array(4 * 16000);
  tail = new Float32Array(FADE);
  written = 0;
  cleanEnd = 0;

  process(input, output) {
    for (let i = 0; i < output.length; i++) {
      const n = this.written++;
      this.ring[n % this.ring.length] = input[i] || 0;
      const read = n - DELAY, fade = read - (this.cleanEnd - FADE);
      const value = read < 0 ? 0 : this.ring[read % this.ring.length];
      // A late next answer fades into raw audio at the same sample numbers.
      output[i] = fade >= 0 && fade < FADE ?
        value + (this.tail[fade] - value) * (fade + 1) / FADE : value;
    }
  }

  patch({ end, pcm }) {
    const start = end - pcm.length, until = end - 10 * FRAME;
    if (until <= this.cleanEnd) return;
    const first = Math.max(start, this.written - DELAY, this.cleanEnd - FADE);
    for (let n = first; n < until; n++) {
      const i = n % this.ring.length;
      if (n >= until - FADE) this.tail[n - (until - FADE)] = this.ring[i];
      const weight = Math.min(1, (n - first + 1) / FADE);
      this.ring[i] += (pcm[n - start] / 32768 - this.ring[i]) * weight;
    }
    this.cleanEnd = until;
  }
}

if (typeof registerProcessor === "function") {
  registerProcessor("mouth-audio", class extends AudioWorkletProcessor {
    timeline = new Timeline();
    chunk = new Int16Array(FRAME);
    constructor() {
      super();
      this.port.onmessage = ({ data }) => this.timeline.patch(data);
    }
    process([[input]], [[output]]) {
      if (!input) return true;
      const line = this.timeline;
      for (let i = 0; i < input.length; i++) {
        const n = line.written + i;
        this.chunk[n % FRAME] = Math.max(-32768, Math.min(32767, Math.round(input[i] * 32768)));
        if ((n + 1) % FRAME === 0) {
          this.port.postMessage({ pcm: this.chunk, end: n + 1,
            time: currentTime + (i + 1 - FRAME / 2) / sampleRate });
        }
      }
      line.process(input, output);
      return true;
    }
  });
}

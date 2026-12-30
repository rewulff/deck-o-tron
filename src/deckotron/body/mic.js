// Collects microphone samples as PCM16 in 40 ms blocks; "flush" sends the rest and confirms.
registerProcessor('mic', class extends AudioWorkletProcessor {
  constructor() {
    super();
    this.block = new Int16Array(640);
    this.used = 0;
    this.port.onmessage = () => { this.send(); this.port.postMessage('flushed'); };
  }
  send() {
    if (this.used) this.port.postMessage(this.block.slice(0, this.used));
    this.used = 0;
  }
  process([[samples]]) {
    if (samples) for (const s of samples) {
      this.block[this.used++] = Math.max(-1, Math.min(1, s)) * 32767;
      if (this.used === this.block.length) this.send();
    }
    return true;
  }
});

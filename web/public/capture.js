// Runs in the audio thread. Turns whatever the call hears into 16 kHz, 16-bit mono in pieces of 40 ms.
// It never pauses: the front desk needs the silence too, to know when somebody has finished.
const RATE = 16000;
const PIECE = 640;

class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / RATE; // input samples per output sample
    this.due = this.step;
    this.sum = 0;
    this.count = 0;
    this.piece = new Int16Array(PIECE);
    this.filled = 0;
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    for (let i = 0; i < 128; i++) {
      this.sum += input ? input[i] : 0;
      this.count += 1;
      this.due -= 1;
      if (this.due <= 0) {
        const value = Math.max(-1, Math.min(1, this.sum / this.count)); // the mean also keeps high tones out
        this.piece[this.filled++] = value * 32767;
        this.sum = 0;
        this.count = 0;
        this.due += this.step;
        if (this.filled === PIECE) {
          this.port.postMessage(this.piece.buffer, [this.piece.buffer]);
          this.piece = new Int16Array(PIECE);
          this.filled = 0;
        }
      }
    }
    return true;
  }
}

registerProcessor("capture", Capture);

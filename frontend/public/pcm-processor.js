/**
 * AudioWorkletProcessor that captures microphone Float32 audio,
 * resamples cleanly to 16,000 Hz mono Int16 LE PCM, and posts
 * ~40 ms (640-sample = 1280-byte) chunks plus RMS amplitude.
 */
class Pcm16kProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.targetRate = 16000;
    this.chunkSamples = 640; // 40 ms at 16 kHz
    this.inputBuffer = [];
    this.resampleOffset = 0;
    this.outputChunk = new Int16Array(this.chunkSamples);
    this.outputIndex = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0] || input[0].length === 0) {
      return true;
    }

    const channel = input[0];
    const ratio = sampleRate / this.targetRate;

    // Append incoming samples for smooth cross-block linear resampling.
    for (let i = 0; i < channel.length; i += 1) {
      this.inputBuffer.push(channel[i]);
    }

    let rmsSum = 0;
    let rmsCount = 0;

    while (this.resampleOffset + 1 < this.inputBuffer.length) {
      const idx = Math.floor(this.resampleOffset);
      const frac = this.resampleOffset - idx;
      const s0 = this.inputBuffer[idx];
      const s1 = this.inputBuffer[idx + 1];
      let sample = s0 + (s1 - s0) * frac;
      if (sample > 1) sample = 1;
      else if (sample < -1) sample = -1;

      rmsSum += sample * sample;
      rmsCount += 1;

      this.outputChunk[this.outputIndex] =
        sample < 0 ? Math.round(sample * 0x8000) : Math.round(sample * 0x7fff);
      this.outputIndex += 1;

      if (this.outputIndex >= this.chunkSamples) {
        const copy = new Int16Array(this.outputChunk);
        const rms = rmsCount > 0 ? Math.sqrt(rmsSum / rmsCount) : 0;
        this.port.postMessage({ pcm: copy.buffer, rms }, [copy.buffer]);
        this.outputIndex = 0;
        rmsSum = 0;
        rmsCount = 0;
      }

      this.resampleOffset += ratio;
    }

    const consumed = Math.floor(this.resampleOffset);
    if (consumed > 0) {
      this.inputBuffer.splice(0, consumed);
      this.resampleOffset -= consumed;
    }

    return true;
  }
}

registerProcessor("pcm-16k-processor", Pcm16kProcessor);

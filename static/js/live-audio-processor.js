class UkidLiveAudioInput extends AudioWorkletProcessor {
    constructor() {
        super();
        this.bufferSize = 4096;
        this.buffer = new Float32Array(this.bufferSize);
        this.offset = 0;
    }

    process(inputs, outputs) {
        for (const channel of outputs[0] || []) {
            channel.fill(0);
        }

        const input = inputs[0]?.[0];
        if (!input) return true;

        let inputOffset = 0;
        while (inputOffset < input.length) {
            const count = Math.min(
                input.length - inputOffset,
                this.buffer.length - this.offset
            );
            this.buffer.set(
                input.subarray(inputOffset, inputOffset + count),
                this.offset
            );
            inputOffset += count;
            this.offset += count;

            if (this.offset === this.buffer.length) {
                const chunk = this.buffer;
                this.buffer = new Float32Array(this.bufferSize);
                this.offset = 0;
                this.port.postMessage(chunk, [chunk.buffer]);
            }
        }
        return true;
    }
}

registerProcessor("ukid-live-audio-input", UkidLiveAudioInput);

"""Drives the submitted step graph the way a continuous-batching server would."""
import numpy as np
import onnx
import onnxruntime as ort

import reference_encoder as ref

MODEL = "/app/export/encoder_step.onnx"
PARAMS = ref.load_params("/tests/checkpoint.npz")
ROWS, FRAMES = 8, 40
IO = ["feats", "feat_len", "final"]


def make_utterance(frames, rng):
    """Log-mel-like features: per-channel offset, smooth envelope, fine noise."""
    kernel = np.exp(-np.arange(60) / 15)
    noise = rng.normal(0, 1, (frames, ref.FEAT_DIM))
    smooth = np.stack([np.convolve(c, kernel)[:frames] for c in noise.T], axis=1)
    offset = rng.normal(-7, 1.5, ref.FEAT_DIM)
    return (offset + 0.6 * smooth + rng.normal(0, 0.3, noise.shape)).astype(np.float32)


def determined(n):
    """Logit frames fixed by the first n input frames, whatever follows (stage by stage)."""
    n = n // ref.STRIDE                   # stride 3, two frames of right context
    n = max(0, n - ref.CTX_A[1])
    n = n // 2 * 2                        # a pair is mixed before either half is known
    n = max(0, n - 3)                     # depthwise conv, kernel 7
    return max(0, n - ref.CTX_B[1])


class Streamer:
    def __init__(self):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        self.sess = ort.InferenceSession(MODEL, opts, providers=["CPUExecutionProvider"])
        graph = onnx.load(MODEL, load_external_data=False).graph
        self.spec = {}
        for v in graph.input:
            if v.name not in IO:
                dtype = onnx.helper.tensor_dtype_to_np_dtype(v.type.tensor_type.elem_type)
                self.spec[v.name] = (dtype, [d.dim_value for d in v.type.tensor_type.shape.dim[1:]])
        self.outputs = ["logits", "logit_len"] + ["next_" + s for s in self.spec]

    def fresh(self):
        return {k: np.zeros([ROWS, *shape], dtype) for k, (dtype, shape) in self.spec.items()}

    def step(self, chunks, final, state, junk=0.0):
        """Run one call. chunks: one (t, FEAT_DIM) array per row, t <= FRAMES; the rest of the row is junk."""
        feats = np.full((ROWS, FRAMES, ref.FEAT_DIM), junk, np.float32)
        for row, c in zip(feats, chunks):
            row[: len(c)] = c
        feed = {"feats": feats, "feat_len": np.array([len(c) for c in chunks], np.int32),
                "final": np.array(final, bool), **state}
        logits, n, *new = self.sess.run(self.outputs, feed)
        return [l[:k] for l, k in zip(logits, n)], dict(zip(self.spec, new))

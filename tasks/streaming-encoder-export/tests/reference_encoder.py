"""Offline (whole-utterance) encoder. This is the evaluation path the checkpoint was signed off on."""
import numpy as np

FEAT_DIM = 16
DIM = 32
HEADS = 4
VOCAB = 29
STRIDE = 3
CTX_A = (16, 3)  # self-attention context (left, right) in encoder frames
CTX_B = (24, 1)
VAR_FLOOR = 1e-4


def silu(x):
    return x / (1.0 + np.exp(-x))


def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def layer_norm(x, p, name):
    mu = x.mean(-1, keepdims=True)
    var = ((x - mu) ** 2).mean(-1, keepdims=True)
    return (x - mu) / np.sqrt(var + 1e-5) * p[name + ".g"] + p[name + ".b"]


def linear(x, p, name):
    return x @ p[name + ".w"] + p[name + ".b"]


def running_norm(x):
    x = x.astype(np.float64)
    n = np.arange(1, len(x) + 1, dtype=np.float64)[:, None]
    mean = np.cumsum(x, 0) / n
    var = np.cumsum(x * x, 0) / n - mean * mean
    return ((x - mean) / np.sqrt(np.maximum(var, VAR_FLOOR))).astype(np.float32)


def windows(x, left, right, step=1):
    """(ceil(T/step), left+1+right, D) windows centred on every step-th frame, plus a validity mask."""
    centre = np.arange(0, len(x), step)[:, None]
    idx = centre + np.arange(-left, right + 1)[None]
    ok = (idx >= 0) & (idx < len(x))
    return np.where(ok[..., None], x[np.clip(idx, 0, len(x) - 1)], np.float32(0)), ok


def subsample(x, p):
    w, _ = windows(x, 2, 2, STRIDE)
    return silu(np.einsum("tkf,kfd->td", w, p["sub.w"]) + p["sub.b"])


def attention(x, p, name, ctx):
    h = layer_norm(x, p, name + ".ln")
    w, ok = windows(h, *ctx)
    split = lambda a: a.reshape(*a.shape[:-1], HEADS, DIM // HEADS)
    q = split(linear(h, p, name + ".q"))
    k = split(linear(w, p, name + ".k"))
    v = split(linear(w, p, name + ".v"))
    score = np.einsum("thd,tkhd->thk", q, k) / np.float32(np.sqrt(DIM // HEADS))
    score = score + p[name + ".rel"][None]
    score = np.where(ok[:, None, :], score, np.float32(-np.inf))
    a = np.exp(score - score.max(-1, keepdims=True))
    a = a / a.sum(-1, keepdims=True)
    out = np.einsum("thk,tkhd->thd", a, v).reshape(len(x), DIM)
    x = x + linear(out, p, name + ".o")
    return x + linear(silu(linear(layer_norm(x, p, name + ".ffln"), p, name + ".ff1")), p, name + ".ff2")


def gru(x, p, name):
    h = np.zeros(DIM, np.float32)
    out = np.empty_like(x)
    for t in range(len(x)):
        r = sigmoid(x[t] @ p[name + ".wr"] + h @ p[name + ".ur"] + p[name + ".br"])
        z = sigmoid(x[t] @ p[name + ".wz"] + h @ p[name + ".uz"] + p[name + ".bz"])
        c = np.tanh(x[t] @ p[name + ".wc"] + r * (h @ p[name + ".uc"]) + p[name + ".bc"])
        h = z * h + (1 - z) * c
        out[t] = h
    return out


def half_rate(x, p):
    pad = x if len(x) % 2 == 0 else np.concatenate([x, x[-1:]])
    a = np.exp(p["half.mix"]) / np.exp(p["half.mix"]).sum()
    low = pad[0::2] * a[0] + pad[1::2] * a[1]
    up = np.repeat(gru(low, p, "half.gru"), 2, axis=0)[: len(x)]
    return x + p["half.bypass"] * (up - x)


def conv_module(x, p):
    h = linear(layer_norm(x, p, "conv.ln"), p, "conv.p1")
    h = h[:, :DIM] * sigmoid(h[:, DIM:])
    w, _ = windows(h, 3, 3)
    h = silu(np.einsum("tkd,kd->td", w, p["conv.dw"]) + p["conv.dwb"])
    n = np.arange(1, len(h) + 1, dtype=np.float64)[:, None]
    ctx = (np.cumsum(h.astype(np.float64), 0) / n).astype(np.float32)
    h = h * sigmoid(linear(ctx, p, "conv.se"))
    return x + linear(h, p, "conv.p2")


def encode(feats, p):
    """feats: float32 (T, FEAT_DIM), T >= 1.  Returns float32 logits (ceil(T / STRIDE), VOCAB)."""
    x = subsample(running_norm(feats), p)
    x = attention(x, p, "a", CTX_A)
    x = half_rate(x, p)
    x = conv_module(x, p)
    x = attention(x, p, "b", CTX_B)
    return linear(layer_norm(x, p, "ln"), p, "head").astype(np.float32)


def load_params(path):
    with np.load(path) as z:
        return {k: z[k] for k in z.files}

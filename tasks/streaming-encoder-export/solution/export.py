"""Build the step graph for the accelerator target: static shapes, 32-bit types, no control flow.

Two ideas carry the whole export.

Stage: any layer that looks at neighbours keeps its last few items per row, right-aligned on that row's own
item counter, appends the new left-packed items and gathers windows for the centres that became computable.
Rows are never assumed to be in phase.

Double-float: the running mean and variance cancel badly, so their sums are carried as unevaluated
float32 pairs (hi, lo) using error-free transforms. That is what float64 gives the offline code.
"""
import sys

import numpy as np
import onnx
from onnx import TensorProto as TP, helper as oh, numpy_helper as nh

sys.path.insert(0, "/app")
import encoder as E

ROWS, FRAMES, D = 8, 40, E.DIM
P = E.load_params("/app/checkpoint.npz")
nodes, inits, states = [], {}, []


def const(a, dtype=None):
    a = np.asarray(a, dtype)
    key = (a.dtype.str, a.shape, a.tobytes())
    if key not in inits:
        inits[key] = nh.from_array(a, f"const_{len(inits)}")
    return inits[key].name


def f32(v): return const(v, np.float32)
def i32(v): return const(v, np.int32)
def shape(*v): return const(v, np.int64)
def param(k): return const(P[k])


def op(kind, *args, **attrs):
    out = f"{kind}_{len(nodes)}"
    nodes.append(oh.make_node(kind, list(args), [out], **attrs))
    return out


def add(a, *rest):
    for b in rest:
        a = op("Add", a, b)
    return a


def sub(a, b): return op("Sub", a, b)
def mul(a, b): return op("Mul", a, b)
def div(a, b): return op("Div", a, b)
def expand_dims(x, *axes): return op("Unsqueeze", x, shape(*axes))
def matmul(x, k): return op("MatMul", x, param(k))
def linear(x, name): return add(matmul(x, name + ".w"), param(name + ".b"))
def silu(x): return mul(x, op("Sigmoid", x))


def layer_norm(x, name):
    c = sub(x, op("ReduceMean", x, shape(-1)))
    var = op("ReduceMean", mul(c, c), shape(-1))
    return add(mul(div(c, op("Sqrt", add(var, f32(1e-5)))), param(name + ".g")), param(name + ".b"))


def carry(dims, dtype=TP.FLOAT):
    """Declare a per-row state tensor; the caller fills in its next value."""
    states.append({"name": f"state_{len(states)}", "dtype": dtype, "dims": dims})
    return states[-1]


def gather(x, idx, idx_dims, width):
    """x (B, T, width), idx (B, *idx_dims) -> (B, *idx_dims, width), out-of-range indices clamped by caller."""
    flat = int(np.prod(idx_dims))
    idx = op("Expand", op("Reshape", idx, shape(ROWS, flat, 1)), shape(ROWS, flat, width))
    return op("Reshape", op("GatherElements", x, idx, axis=1), shape(ROWS, *idx_dims, width))


def valid(count, slots):
    """(B, slots, 1) mask of the leading `count` items."""
    return expand_dims(op("Less", i32(np.arange(slots)[None]), expand_dims(count, 1)), 2)


class Stage:
    """Items arrive `slots` at a time (left-packed, `count` valid). Centres are every `step`-th item."""

    def __init__(self, x, count, slots, final, width, left, right, step=1):
        self.left, self.right, self.step, self.width, self.final = left, right, step, width, final
        keep = left + right + step - 1
        cache, seen = carry([keep, width]), carry([1], TP.INT32)
        self.before = op("Squeeze", seen["name"], shape(1))
        self.after = add(self.before, count)
        self.items, self.size = op("Concat", cache["name"], x, axis=1), keep + slots
        self.base = sub(self.before, i32(keep))  # stream index sitting in slot 0
        tail = add(expand_dims(count, 1), i32(np.arange(keep)[None]))
        cache["next"] = gather(self.items, tail, [keep], width)
        seen["next"] = expand_dims(self.after, 1)

        self.done = self.ready(self.before)
        total = op("Where", final, div(add(self.after, i32(step - 1)), i32(step)), self.ready(self.after))
        self.n_out = sub(total, self.done)
        # most centres one call can release, reached when `final` arrives with a full chunk
        self.slots = max(-(-(b + slots) // step) - max(b + step - 1 - right, 0) // step for b in range(4 * keep + 4))
        self.centre = add(expand_dims(self.done, 1), i32(np.arange(self.slots)[None]))

    def ready(self, n):
        return div(op("Max", add(n, i32(self.step - 1 - self.right)), i32(0)), i32(self.step))

    def at(self, idx, dims):
        rel = sub(idx, expand_dims(self.base, *range(1, 1 + len(dims))))
        rel = op("Min", op("Max", rel, i32(0)), i32(self.size - 1))
        return gather(self.items, rel, dims, self.width)

    def centres(self):
        return self.at(mul(self.centre, i32(self.step)), [self.slots])

    def windows(self):
        offsets = np.arange(-self.left, self.right + 1)
        idx = add(expand_dims(mul(self.centre, i32(self.step)), 2), i32(offsets))
        ok = op("And", op("GreaterOrEqual", idx, i32(0)), op("Less", idx, expand_dims(self.after, 1, 2)))
        return self.at(idx, [self.slots, len(offsets)]), ok


# --- double-float arithmetic on (hi, lo) pairs -------------------------------------------------------------

def fast_two_sum(a, b):
    s = add(a, b)
    return s, sub(b, sub(s, a))


def two_sum(a, b):
    s = add(a, b)
    v = sub(s, a)
    return s, add(sub(a, sub(s, v)), sub(b, v))


def two_prod(a, b):
    def halves(x):
        t = mul(x, f32(4097))
        hi = sub(t, sub(t, x))
        return hi, sub(x, hi)
    p = mul(a, b)
    (ah, al), (bh, bl) = halves(a), halves(b)
    err = add(sub(mul(ah, bh), p), mul(ah, bl), mul(al, bh), mul(al, bl))
    return p, err


def dd_add(x, y):
    s, e = two_sum(x[0], y[0])
    t, f = two_sum(x[1], y[1])
    s, e = fast_two_sum(s, add(e, t))
    return fast_two_sum(s, add(e, f))


def dd_square(x):
    p, e = two_prod(x[0], x[0])
    return fast_two_sum(p, add(e, mul(f32(2), mul(x[0], x[1]))))


def dd_div(x, n):
    q = div(x[0], n)
    p, e = two_prod(q, n)
    return fast_two_sum(q, div(add(sub(sub(x[0], p), e), x[1]), n))


def running_mean(pair, before, slots, width):
    """Cumulative mean of a (B, slots, width) pair whose padding is already zero."""
    hi, lo = carry([1, width]), carry([1, width])
    total, steps = (hi["name"], lo["name"]), []
    for t in range(slots):
        total = dd_add(total, tuple(op("Gather", v, shape(t), axis=1) for v in pair))
        steps.append(total)
    hi["next"], lo["next"] = total
    total = tuple(op("Concat", *part, axis=1) for part in zip(*steps))
    n = op("Cast", add(expand_dims(before, 1), i32(np.arange(1, slots + 1)[None])), to=TP.FLOAT)
    return dd_div(total, expand_dims(n, 2))


# --- layers, in the order of encoder.encode ----------------------------------------------------------------

def running_norm(x, before):
    zero = f32(np.zeros((ROWS, FRAMES, E.FEAT_DIM)))
    mean = running_mean((x, zero), before, FRAMES, E.FEAT_DIM)
    power = running_mean(two_prod(x, x), before, FRAMES, E.FEAT_DIM)
    sq = dd_square(mean)
    var = add(*dd_add(power, (op("Neg", sq[0]), op("Neg", sq[1]))))
    diff, err = two_sum(x, op("Neg", mean[0]))
    centred = add(diff, sub(err, mean[1]))
    return div(centred, op("Sqrt", op("Max", var, f32(E.VAR_FLOOR))))


def subsample(x, st):
    w, ok = st.windows()
    w = op("Where", expand_dims(ok, 3), w, f32(0))
    k = 5 * E.FEAT_DIM
    y = op("MatMul", op("Reshape", w, shape(ROWS, st.slots, k)), const(P["sub.w"].reshape(k, D)))
    return silu(add(y, param("sub.b")))


def attention(x, count, slots, final, name, ctx):
    st = Stage(x, count, slots, final, D, *ctx)
    u, span, head = st.slots, sum(ctx) + 1, D // E.HEADS
    xc = st.centres()
    w, ok = st.windows()
    w = layer_norm(w, name + ".ln")

    def heads(t, n, perm):
        return op("Transpose", op("Reshape", linear(t, n), shape(ROWS, u, -1, E.HEADS, head)), perm=perm)
    q = heads(layer_norm(xc, name + ".ln"), name + ".q", [0, 1, 3, 2, 4])
    k = heads(w, name + ".k", [0, 1, 3, 4, 2])
    v = heads(w, name + ".v", [0, 1, 3, 2, 4])
    score = add(div(op("MatMul", q, k), f32(np.sqrt(head))), const(P[name + ".rel"].reshape(E.HEADS, 1, span)))
    # Slots past n_out can have no valid key at all; a finite penalty keeps NaN out of the graph.
    score = op("Where", expand_dims(ok, 2, 3), score, f32(-1e9))
    out = op("Reshape", op("MatMul", op("Softmax", score, axis=-1), v), shape(ROWS, u, D))
    y = add(xc, linear(out, name + ".o"))
    y = add(y, linear(silu(linear(layer_norm(y, name + ".ffln"), name + ".ff1")), name + ".ff2"))
    return y, st.n_out, u


def gru(x, count, slots, g):
    h = carry([1, D])
    state, out = h["name"], []
    for t in range(slots):
        xt = op("Gather", x, shape(t), axis=1)
        r = op("Sigmoid", add(matmul(xt, g + ".wr"), matmul(state, g + ".ur"), param(g + ".br")))
        z = op("Sigmoid", add(matmul(xt, g + ".wz"), matmul(state, g + ".uz"), param(g + ".bz")))
        c = op("Tanh", add(matmul(xt, g + ".wc"), mul(r, matmul(state, g + ".uc")), param(g + ".bc")))
        new = add(mul(z, state), mul(sub(f32(1), z), c))
        state = op("Where", op("Less", i32(t), expand_dims(count, 1, 2)), new, state)
        out.append(state)
    h["next"] = state
    return op("Concat", *out, axis=1)


def half_rate(x, count, slots, final):
    st = Stage(x, count, slots, final, D, 0, 1, 2)
    first = mul(st.centre, i32(2))
    partner = op("Min", add(first, i32(1)), expand_dims(sub(st.after, i32(1)), 1))  # repeats an odd last item
    pair = [st.at(i, [st.slots]) for i in (first, partner)]
    mix = np.exp(P["half.mix"]) / np.exp(P["half.mix"]).sum()
    low = gru(add(*(mul(v, f32(m)) for v, m in zip(pair, mix))), st.n_out, st.slots, "half.gru")
    both = [expand_dims(add(v, mul(param("half.bypass"), sub(low, v))), 2) for v in pair]
    y = op("Reshape", op("Concat", *both, axis=2), shape(ROWS, 2 * st.slots, D))
    # An odd tail only appears on `final`, so everything released before this call came in whole pairs.
    n = sub(op("Min", mul(add(st.done, st.n_out), i32(2)), st.after), mul(st.done, i32(2)))
    return y, n, 2 * st.slots


def conv_module(x, count, slots, final):
    st = Stage(x, count, slots, final, D, 3, 3)
    w, ok = st.windows()
    w = linear(layer_norm(w, "conv.ln"), "conv.p1")
    a, b = (op("Slice", w, shape(i), shape(i + D), shape(3)) for i in (0, D))
    w = op("Where", expand_dims(ok, 3), mul(a, op("Sigmoid", b)), f32(0))
    h = silu(add(op("ReduceSum", mul(w, param("conv.dw")), shape(2), keepdims=0), param("conv.dwb")))
    h = op("Where", valid(st.n_out, st.slots), h, f32(0))
    ctx = running_mean((h, f32(np.zeros((ROWS, st.slots, D)))), st.done, st.slots, D)[0]
    h = mul(h, op("Sigmoid", linear(ctx, "conv.se")))
    return add(st.centres(), linear(h, "conv.p2")), st.n_out, st.slots


def build(path):
    count, final = "feat_len", "final"
    x = op("Where", valid(count, FRAMES), "feats", f32(0))
    seen = carry([1], TP.INT32)
    seen["next"] = add(seen["name"], expand_dims(count, 1))
    x = running_norm(x, op("Squeeze", seen["name"], shape(1)))
    st = Stage(x, count, FRAMES, final, E.FEAT_DIM, 2, 2, E.STRIDE)
    x, n, slots = subsample(x, st), st.n_out, st.slots
    x, n, slots = attention(x, n, slots, final, "a", E.CTX_A)
    x, n, slots = half_rate(x, n, slots, final)
    x, n, slots = conv_module(x, n, slots, final)
    x, n, slots = attention(x, n, slots, final, "b", E.CTX_B)
    logits = linear(layer_norm(x, "ln"), "head")

    vi = oh.make_tensor_value_info
    inputs = [vi("feats", TP.FLOAT, [ROWS, FRAMES, E.FEAT_DIM]), vi("feat_len", TP.INT32, [ROWS]), vi("final", TP.BOOL, [ROWS])]
    outputs = [vi("logits", TP.FLOAT, [ROWS, slots, E.VOCAB]), vi("logit_len", TP.INT32, [ROWS])]
    results = [(logits, "logits"), (n, "logit_len")]
    for s in states:
        inputs.append(vi(s["name"], s["dtype"], [ROWS, *s["dims"]]))
        outputs.append(vi("next_" + s["name"], s["dtype"], [ROWS, *s["dims"]]))
        results.append((s["next"], "next_" + s["name"]))
    nodes.extend(oh.make_node("Identity", [src], [dst]) for src, dst in results)
    graph = oh.make_graph(nodes, "encoder_step", inputs, outputs, list(inits.values()))
    model = oh.make_model(graph, opset_imports=[oh.make_opsetid("", 18)], ir_version=10)
    onnx.checker.check_model(model, full_check=True)
    onnx.save(model, path)


if __name__ == "__main__":
    build(sys.argv[1])

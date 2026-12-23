"""Build the tablet graph: NV21 planes, rotation and crop box in; resized pixels and logits out.

Pillow resizes in two passes. Each output pixel is a weighted sum with 22-bit fixed-point weights, rounded
back to uint8 between the passes. The box is only known at run time, so the weights are computed in the graph:

  * the filter argument is a ratio of small integers, which int32 holds exactly;
  * the cubic and its normalisation run in double-float (pairs of float32), enough to round to the same
    22-bit integer Pillow gets from doubles;
  * the integer sums are split into two float32 MatMuls whose partial sums stay below 2**24, so are exact.
"""
import sys

import numpy as np
import onnx
from onnx import TensorProto as TP, helper as oh, numpy_helper as nh
from PIL import Image

sys.path.insert(0, "/app")
import recognizer as R

W, H, S = R.SENSOR_W, R.SENSOR_H, R.SIZE
SIDE = max(W, H)      # the upright photo is placed top-left on a SIDE x SIDE canvas, black elsewhere
OVERHANG = 120        # a box can reach this far past the photo; Pillow reads black there
P = R.load_params("/app/checkpoint.npz")
nodes, inits = [], {}


def const(a, dtype=None):
    a = np.asarray(a, dtype)
    key = (a.dtype.str, a.shape, a.tobytes())
    if key not in inits:
        inits[key] = nh.from_array(a, f"const_{len(inits)}")
    return inits[key].name


def f32(v): return const(v, np.float32)
def i32(v): return const(v, np.int32)
def shape(*v): return const(v, np.int64)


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
def clip8(x): return op("Min", op("Max", x, i32(0)), i32(255))
def to_float(x): return op("Cast", x, to=TP.FLOAT)
def to_int(x): return op("Cast", x, to=TP.INT32)
def take(x, axis, start, stop): return op("Slice", x, shape(start), shape(stop), shape(axis))


# --- colour and orientation --------------------------------------------------------------------------------

def chroma_tables():
    """Offsets Pillow adds to Y, read off by converting every chroma pair at every luma."""
    grid = np.arange(256, dtype=np.uint8)
    cb, cr = np.meshgrid(grid, grid, indexing="ij")
    offsets = np.zeros((256, 256, 3), np.int32)
    for y in range(256):
        rgb = np.asarray(Image.fromarray(np.stack([np.full_like(cb, y), cb, cr], -1), "YCbCr").convert("RGB"))
        inside = (rgb > 0) & (rgb < 255)
        offsets = np.where(inside, rgb.astype(np.int32) - y, offsets)
    return offsets[0, :, 0], offsets[:, :, 1].reshape(-1), offsets[:, 0, 2]


def sensor_rgb():
    red, green, blue = chroma_tables()
    y = to_int(take("y", 2, 0, W))
    pairs = to_int(op("Reshape", take("vu", 2, 0, W), shape(0, H // 2, W // 2, 2)))
    cr, cb = (op("Gather", pairs, i32(i), axis=3) for i in (0, 1))
    offsets = [op("Gather", i32(red), cr), op("Gather", i32(green), add(mul(cb, i32(256)), cr)), op("Gather", i32(blue), cb)]
    planes = []
    for o in offsets:
        o = op("Expand", op("Unsqueeze", o, shape(2, 4)), shape(1, 1, 2, 1, 2))
        planes.append(op("Unsqueeze", clip8(add(y, op("Reshape", o, shape(0, H, W)))), shape(1)))
    return op("Concat", *planes, axis=1)  # (N, 3, H, W) int32


def upright(rgb):
    """(N, 3, SIDE, SIDE) canvas."""
    # flat sensor index of upright pixel (row v, column u) is du*u + dv*v + start
    maps = np.array([[1, W, 0], [-W, 1, (H - 1) * W], [-1, -W, H * W - 1], [W, -1, W - 1]], np.int32)
    m = op("Gather", i32(maps), div("rotation", i32(90)))
    du, dv, start = (op("Unsqueeze", op("Gather", m, i32(i), axis=1), shape(1, 2)) for i in range(3))
    grid = np.arange(SIDE, dtype=np.int32)
    idx = add(mul(du, i32(grid[None, None, :])), mul(dv, i32(grid[None, :, None])), start)
    idx = op("Min", op("Max", idx, i32(0)), i32(H * W - 1))
    idx = op("Expand", op("Reshape", idx, shape(0, 1, SIDE * SIDE)), shape(1, 3, 1))
    flat = op("Reshape", rgb, shape(0, 3, H * W))
    canvas = op("Reshape", op("GatherElements", flat, idx, axis=2), shape(0, 3, SIDE, SIDE))
    size = op("Gather", i32([[W, H], [H, W]]), op("Mod", div("rotation", i32(90)), i32(2)))
    for axis, dims in ((0, (1, 1, SIDE)), (1, (1, SIDE, 1))):
        limit = op("Reshape", op("Gather", size, i32(axis), axis=1), shape(0, 1, 1, 1))
        canvas = op("Where", op("Less", i32(grid.reshape(1, *dims)), limit), canvas, i32(0))
    return canvas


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
    return p, add(sub(mul(ah, bh), p), mul(ah, bl), mul(al, bh), mul(al, bl))


def dd_add(x, y):
    s, e = two_sum(x[0], y[0])
    t, f = two_sum(x[1], y[1])
    s, e = fast_two_sum(s, add(e, t))
    return fast_two_sum(s, add(e, f))


def dd_mul(x, y):
    p, e = two_prod(x[0], y[0])
    return fast_two_sum(p, add(e, mul(x[0], y[1]), mul(x[1], y[0])))


def dd_div(x, y):
    q = div(x[0], y[0])
    r = dd_add(x, tuple(op("Neg", v) for v in dd_mul(y, (q, f32(0)))))
    q2 = div(r[0], y[0])
    r = dd_add(r, tuple(op("Neg", v) for v in dd_mul(y, (q2, f32(0)))))
    q, q2 = fast_two_sum(q, q2)
    return dd_add((q, q2), (div(r[0], y[0]), f32(0)))


def dd_scalar(v): return f32(v), f32(0)


def dd_sum(x, size):
    """Pairwise sum over the last axis of a rank-3 pair; keeps that axis with length 1."""
    while size > 1:
        half = (size + 1) // 2
        if size % 2:
            x = tuple(op("Pad", v, shape(0, 0, 0, 0, 0, 1)) for v in x)
        x = dd_add(*(tuple(take(v, 2, i * half, (i + 1) * half) for v in x) for i in (0, 1)))
        size = half
    return x


# --- Pillow's bicubic resize -------------------------------------------------------------------------------

def fixed_point_weights(start, length):
    """(N, S, SIDE) int32: Pillow's weight of canvas pixel x for output pixel i, zero outside the crop.

    Overhanging pixels are black, so they drop out of the weighted sum, but they do count in the normalisation.
    """
    span = SIDE + 2 * OVERHANG
    length = op("Reshape", length, shape(0, 1, 1))
    pos = sub(i32(np.arange(span)[None, None] - OVERHANG), op("Reshape", start, shape(0, 1, 1)))
    inside = op("And", op("GreaterOrEqual", pos, i32(0)), op("Less", pos, length))
    # distance from the filter centre in units of the filter scale: num / den
    num = sub(mul(add(mul(pos, i32(2)), i32(1)), i32(S)), mul(i32(2 * np.arange(S)[None, :, None] + 1), length))
    den = mul(op("Max", length, i32(S)), i32(2))
    reach = op("Less", op("Abs", num), mul(den, i32(2)))
    use = op("And", inside, reach)
    num = op("Where", use, op("Abs", num), i32(0))

    t = dd_div((to_float(num), f32(0)), (to_float(den), f32(0)))
    near = dd_mul(dd_mul(dd_add(dd_mul(t, dd_scalar(1.5)), dd_scalar(-2.5)), t), t)
    near = dd_add(near, dd_scalar(1))
    far = dd_mul(dd_add(dd_mul(t, dd_scalar(-0.5)), dd_scalar(2.5)), t)
    far = dd_add(dd_mul(dd_add(far, dd_scalar(-4)), t), dd_scalar(2))
    is_near = op("Less", num, den)
    w = tuple(op("Where", use, op("Where", is_near, a, b), f32(0)) for a, b in zip(near, far))
    w = dd_div(w, dd_sum(w, span))

    w = tuple(take(v, 2, OVERHANG, OVERHANG + SIDE) for v in w)
    negative = op("Less", w[0], f32(0))

    # round half away from zero at 22 bits: |w| + 0.5 truncated, sign restored
    hi, lo = (mul(v, f32(2 ** 22)) for v in w)
    hi, lo = (op("Where", negative, op("Neg", v), v) for v in (hi, lo))
    whole = op("Floor", hi)
    rest = dd_add((sub(hi, whole), f32(0)), (lo, f32(0)))
    rest = dd_add(rest, dd_scalar(0.5))
    carry = op("Floor", rest[0])
    exact = op("And", op("Equal", carry, rest[0]), op("Less", rest[1], f32(0)))
    carry = sub(carry, op("Where", exact, f32(1), f32(0)))
    fixed = add(to_int(whole), to_int(carry))
    return op("Where", negative, op("Neg", fixed), fixed)


def weighted_sum(x, k, vertical):
    """clip8((sum of x * k + 2**21) >> 22) along one axis of x (N, 3, rows, cols)."""
    k = op("Unsqueeze", k, shape(1))
    top = div(k, i32(2048))
    parts = []
    for part in (top, sub(k, mul(top, i32(2048)))):
        part = to_float(part)
        y = op("MatMul", part, x) if vertical else op("MatMul", x, op("Transpose", part, perm=[0, 1, 3, 2]))
        parts.append(to_int(y))
    total = add(mul(parts[0], i32(2048)), parts[1], i32(1 << 21))
    return to_float(clip8(div(op("Max", total, i32(0)), i32(1 << 22))))


def resize(canvas):
    left, top, right, bottom = (op("Gather", "box", i32(i), axis=1) for i in range(4))
    x = weighted_sum(to_float(canvas), fixed_point_weights(left, sub(right, left)), vertical=False)
    return weighted_sum(x, fixed_point_weights(top, sub(bottom, top)), vertical=True)


# --- network -----------------------------------------------------------------------------------------------

def norm_act(x, name):
    mean, var, scale, shift = (P[f"{name}.{k}"].astype(np.float64) for k in ("mean", "var", "scale", "shift"))
    gain = scale / np.sqrt(var + R.BN_EPS)
    x = add(mul(x, f32(gain[:, None, None])), f32((shift - mean * gain)[:, None, None]))
    return op("HardSwish", x)


def network(x):
    mean, std = (v.astype(np.float64)[:, None, None] for v in (R.MEAN, R.STD))
    x = mul(sub(x, f32(255 * mean)), f32(1 / (255 * std)))
    conv = lambda x, w, **kw: op("Conv", x, const(P[w]), **kw)
    x = norm_act(conv(x, "stem.w", strides=[2, 2], pads=[1] * 4), "stem.bn")
    for i, (width, _) in enumerate(R.STAGES):
        x = norm_act(conv(x, f"s{i}.dw", strides=[2, 2], pads=[1] * 4, group=width), f"s{i}.bn1")
        x = norm_act(conv(x, f"s{i}.pw"), f"s{i}.bn2")
    x = op("ReduceMean", x, shape(2, 3), keepdims=0)
    return add(op("MatMul", x, const(P["head.w"])), const(P["head.b"]))


def build(path):
    x = resize(upright(sensor_rgb()))
    pixels = op("Cast", op("Transpose", x, perm=[0, 2, 3, 1]), to=TP.UINT8)
    for src, dst in ((pixels, "pixels"), (network(x), "logits")):
        nodes.append(oh.make_node("Identity", [src], [dst]))
    vi = oh.make_tensor_value_info
    inputs = [vi("y", TP.UINT8, ["N", H, R.ROW_STRIDE]), vi("vu", TP.UINT8, ["N", H // 2, R.ROW_STRIDE]),
              vi("rotation", TP.INT32, ["N"]), vi("box", TP.INT32, ["N", 4])]
    outputs = [vi("pixels", TP.UINT8, ["N", S, S, 3]), vi("logits", TP.FLOAT, ["N", R.CLASSES])]
    graph = oh.make_graph(nodes, "recognizer", inputs, outputs, list(inits.values()))
    model = oh.make_model(graph, opset_imports=[oh.make_opsetid("", 18)], ir_version=10)
    onnx.checker.check_model(model, full_check=True)
    onnx.save(model, path)


if __name__ == "__main__":
    build(sys.argv[1])

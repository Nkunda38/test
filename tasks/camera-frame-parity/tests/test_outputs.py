"""Verifier for the tablet export. Expected values come from the server pipeline, run on frames made here."""
import subprocess
import sys

import numpy as np
import onnx
import onnxruntime as ort
import pytest

import recognizer as ref
from frames import make_frame

MODEL = "/app/export/recognizer.onnx"
MAX_FILE = 2 * 1024 ** 2
MAX_RSS_MB = 2048
OVERHANG = 120
LOGIT_ATOL = 1e-3
INPUTS = ("y", "vu", "rotation", "box")
PARAMS = ref.load_params("/tests/checkpoint.npz")


@pytest.fixture(scope="module")
def session():
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    return ort.InferenceSession(MODEL, opts, providers=["CPUExecutionProvider"])


def run(session, rows):
    """rows: list of (y, vu, rotation, box)."""
    y, vu, rotation, box = zip(*rows)
    feed = dict(zip(INPUTS, (np.stack(y), np.stack(vu), np.array(rotation, np.int32), np.array(box, np.int32))))
    return session.run(["pixels", "logits"], feed)


def expected_pixels(row):
    y, vu, rotation, box = row
    return ref.model_input(ref.to_photo(y, vu, rotation), box)


def assert_pixels(got, row):
    want = expected_pixels(row)
    assert got.shape == want.shape and got.dtype == np.uint8
    off = np.abs(got.astype(int) - want)
    assert not off.any(), f"rotation {row[2]}, box {row[3]}: {(off > 0).sum()} values differ, by up to {off.max()}"


def box_of(width, height, rotation, rng):
    """A random placement of a width x height box, up to OVERHANG past the upright photo on any side."""
    photo = (ref.SENSOR_W, ref.SENSOR_H) if rotation % 180 == 0 else (ref.SENSOR_H, ref.SENSOR_W)
    left, top = (int(rng.integers(-OVERHANG, side + OVERHANG - size + 1)) for side, size in zip(photo, (width, height)))
    return [left, top, left + width, top + height]


def random_row(rng):
    rotation = int(rng.choice([0, 90, 180, 270]))
    return (*make_frame(rng), rotation, box_of(int(rng.integers(30, 900)), int(rng.integers(30, 900)), rotation, rng))


def test_M1_compile_target():
    """Agreed interface; one standard ONNX file up to 2 MiB; no 64-bit values, control flow or dynamic sizes."""
    raw = open(MODEL, "rb").read()
    assert len(raw) <= MAX_FILE, f"{len(raw)} bytes"
    model = onnx.load_from_string(raw)
    onnx.checker.check_model(model)
    assert {o.domain for o in model.opset_import} <= {"", "ai.onnx"}, "non-standard operator domain"
    model = onnx.shape_inference.infer_shapes(model, check_type=True, strict_mode=True)
    graph, T = model.graph, onnx.TensorProto
    stored = list(graph.initializer) + [a.t for n in graph.node for a in n.attribute]
    assert not any(t.data_location == T.EXTERNAL for t in stored), "weights outside the file"
    nested = [n.op_type for n in graph.node for a in n.attribute if a.HasField("g") or a.graphs]
    assert not nested, f"control flow: {nested}"

    known = {v.name: v.type.tensor_type for v in [*graph.input, *graph.value_info, *graph.output]}
    computed = [o for n in graph.node if n.op_type != "Constant" for o in n.output if o]
    for name in [v.name for v in graph.input] + computed:
        assert name in known and known[name].HasField("shape"), f"{name}: shape cannot be inferred"
        assert known[name].elem_type in (T.FLOAT, T.INT32, T.INT8, T.UINT8, T.BOOL), f"{name}: type not supported"
        assert all(d.HasField("dim_value") for d in known[name].shape.dim[1:]), f"{name}: dynamic size"

    def signature(values):
        return {v.name: (known[v.name].elem_type, [d.dim_value for d in known[v.name].shape.dim][1:]) for v in values}
    assert signature(graph.input) == {
        "y": (T.UINT8, [720, 1024]), "vu": (T.UINT8, [360, 1024]), "rotation": (T.INT32, []), "box": (T.INT32, [4])}
    assert signature(graph.output) == {"pixels": (T.UINT8, [224, 224, 3]), "logits": (T.FLOAT, [48])}


def test_M2_capture_decoding(session):
    """At 1:1 scale the pixels are the server's, for every orientation, overhang and row padding."""
    rng = np.random.default_rng(11)
    for rotation in (0, 90, 180, 270):
        frame = make_frame(rng)
        frame[1][:, :ref.SENSOR_W] = rng.integers(0, 256, (ref.SENSOR_H // 2, ref.SENSOR_W))  # the full chroma range
        rows = [(*frame, rotation, box_of(224, 224, rotation, rng)) for _ in range(6)]
        w, h = (960, 720) if rotation % 180 == 0 else (720, 960)
        rows += [(*frame, rotation, b) for b in ([-120, -120, 104, 104], [w - 104, h - 104, w + 120, h + 120])]
        for got, row in zip(run(session, rows)[0], rows):
            assert_pixels(got, row)


def test_M3_resize_parity(session):
    """Every box width and height the camera allows, 1 to 1200, resizes to exactly the server's pixels."""
    rng = np.random.default_rng(22)
    frames = [make_frame(rng) for _ in range(16)]
    # portrait photos reach 1200 in height, landscape ones in width; together each axis sees every size once
    sizes = [(w, 241 + 7 * w % 960, 90) for w in range(1, 961)] + [(w, 1 + 7 * w % 240, 0) for w in range(961, 1201)]
    rows = []
    for i, (w, h, rotation) in enumerate(sizes):
        rotation += 180 * int(rng.integers(2))
        rows.append((*frames[i % len(frames)], rotation, box_of(w, h, rotation, rng)))
    for i in range(0, len(rows), 4):
        for got, row in zip(run(session, rows[i:i + 4])[0], rows[i:i + 4]):
            assert_pixels(got, row)


def test_M4_batched_logits(session):
    """Mixed orientations and boxes in one batch: every row gets the server's pixels and logits."""
    rng = np.random.default_rng(33)
    for n in (1, 2, 3, 8, 1, 5):
        rows = [random_row(rng) for _ in range(n)]
        pixels, logits = run(session, rows)
        assert logits.shape == (n, ref.CLASSES)
        for p, l, row in zip(pixels, logits, rows):
            assert_pixels(p, row)
            err = np.abs(l - ref.classify(expected_pixels(row), PARAMS)).max()
            assert err <= LOGIT_ATOL, f"batch of {n}: max abs logit error {err:.3g}"


def test_M5_memory_ceiling():
    """A process that runs a batch of 8 full frames peaks at no more than 2 GiB resident."""
    probe = f"""
import resource, numpy as np, onnxruntime as ort
opts = ort.SessionOptions(); opts.intra_op_num_threads = 2
session = ort.InferenceSession({MODEL!r}, opts, providers=["CPUExecutionProvider"])
rng = np.random.default_rng(44)
session.run(None, dict(y=rng.integers(0, 256, (8, 720, 1024), np.uint8), vu=rng.integers(0, 256, (8, 360, 1024), np.uint8),
    rotation=np.array([0, 90, 180, 270] * 2, np.int32), box=np.array([[-120, -120, 840, 840]] * 8, np.int32)))
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
"""
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-500:]
    peak = int(done.stdout.split()[-1])
    assert peak <= MAX_RSS_MB, f"peak resident memory {peak} MiB"

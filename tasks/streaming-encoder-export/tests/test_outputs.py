"""Verifier for the streaming encoder export. Expected logits come from the offline reference, run on
utterances generated here; the agent never sees them."""
import numpy as np
import onnx
import pytest

import reference_encoder as ref
from streaming import FRAMES, IO, MODEL, PARAMS, ROWS, Streamer, determined, make_utterance

ATOL = 1e-3
STATE_BUDGET = 16 * 1024


@pytest.fixture(scope="module")
def streamer():
    return Streamer()


def assert_parity(got, feats, what):
    want = ref.encode(feats, PARAMS)
    got = np.concatenate(got)
    assert got.shape == want.shape, f"{what}: got {got.shape}, offline gives {want.shape}"
    err = np.abs(got - want).max()
    assert err <= ATOL, f"{what}: max abs logit error {err:.3g}"


def cuts(total, rng, biggest):
    """Random chunk sizes, empty chunks included, that add up to total."""
    out = []
    while sum(out) < total:
        out.append(int(min(rng.integers(0, biggest + 1), total - sum(out))))
    return out


def test_M1_accelerator_contract():
    """Agreed interface; standard ops only; static shapes, 32-bit types, no control flow; bounded state."""
    model = onnx.load(MODEL, load_external_data=False)
    onnx.checker.check_model(model)
    assert {o.domain for o in model.opset_import} <= {"", "ai.onnx"}, "non-standard operator domain"
    model = onnx.shape_inference.infer_shapes(model, check_type=True, strict_mode=True)
    graph, T = model.graph, onnx.TensorProto
    stored = list(graph.initializer) + [a.t for n in graph.node for a in n.attribute]
    assert not any(t.data_location == T.EXTERNAL for t in stored), "external weights"
    nested = [n.op_type for n in graph.node for a in n.attribute if a.HasField("g") or a.graphs]
    assert not nested, f"control flow: {nested}"

    known = {v.name: v.type.tensor_type for v in [*graph.input, *graph.value_info, *graph.output]}
    computed = [o for n in graph.node if n.op_type != "Constant" for o in n.output if o]
    for name in [v.name for v in graph.input] + computed:
        assert name in known, f"{name}: shape cannot be inferred"
        assert known[name].elem_type in (T.FLOAT, T.INT32, T.BOOL), f"{name}: type not supported"
        assert known[name].HasField("shape") and all(d.HasField("dim_value") for d in known[name].shape.dim), \
            f"{name}: dynamic shape"

    dims = {k: [d.dim_value for d in v.shape.dim] for k, v in known.items()}
    ins, outs = [v.name for v in graph.input], {v.name for v in graph.output}
    assert [dims[k] for k in IO] == [[ROWS, FRAMES, ref.FEAT_DIM], [ROWS], [ROWS]]
    assert [known[k].elem_type for k in IO] == [T.FLOAT, T.INT32, T.BOOL]
    assert known["logits"].elem_type == T.FLOAT and known["logit_len"].elem_type == T.INT32
    state = [k for k in ins if k not in IO]
    assert outs == {"logits", "logit_len"} | {"next_" + k for k in state}
    size = 0
    for k in state:
        assert dims[k][0] == ROWS and dims[k] == dims["next_" + k], f"{k}: shape"
        assert known[k].elem_type == known["next_" + k].elem_type, f"{k}: type"
        size += int(np.prod(dims[k][1:])) * (1 if known[k].elem_type == T.BOOL else 4)
    assert size <= STATE_BUDGET, f"{size} bytes of state per row"


def play(streamer, schedules, on_step=lambda *_: None):
    """Feed up to ROWS (feats, chunk sizes) pairs side by side; returns the logits emitted for each."""
    state, pos = streamer.fresh(), [0] * ROWS
    got = [[] for _ in schedules]
    idle = np.zeros((0, ref.FEAT_DIM), np.float32)
    for i in range(max(len(sizes) for _, sizes in schedules)):
        chunks, final = [idle] * ROWS, [False] * ROWS
        for r, (feats, sizes) in enumerate(schedules):
            if i < len(sizes):
                chunks[r], final[r] = feats[pos[r]:pos[r] + sizes[i]], i == len(sizes) - 1
                pos[r] += sizes[i]
        out, state = streamer.step(chunks, final, state)
        for r, (_, sizes) in enumerate(schedules):
            if i < len(sizes):
                got[r].append(out[r])
                on_step(pos[r], sum(map(len, got[r])), final[r])
    return got


def test_M2_offline_parity(streamer):
    """Any chunking of any length from one frame up reproduces the offline logits."""
    rng = np.random.default_rng(101)
    schedules = []
    for total in [*range(1, 61), 250, 251, 252, 253, 254, 255, 700]:
        feats = make_utterance(total, rng)
        full = [min(FRAMES, total - p) for p in range(0, total, FRAMES)]
        schedules += [(feats, s) for s in (full, [1] * total, cuts(total, rng, 7), cuts(total, rng, FRAMES) + [0])]
    for i in range(0, len(schedules), ROWS):
        batch = schedules[i:i + ROWS]
        for (feats, sizes), got in zip(batch, play(streamer, batch)):
            assert_parity(got, feats, f"{len(feats)} frames in {len(sizes)} calls")


def test_M3_earliest_emission(streamer):
    """After every call a row has emitted exactly the logits its frames so far determine."""
    rng = np.random.default_rng(202)

    def check(pos, sent, final):
        want = -(-pos // ref.STRIDE) if final else determined(pos)
        assert sent == want, f"{sent} logits out after {pos} frames, expected {want}"
    totals = rng.integers(200, 320, ROWS)
    play(streamer, [(make_utterance(int(t), rng), cuts(int(t), rng, b) + [0])
                    for t, b in zip(totals, (1, 2, 3, 5, 8, 17, 31, FRAMES))], check)


def test_M4_continuous_batching(streamer):
    """Rows join, idle, finish and move between slots independently, with garbage in the padding."""
    rng = np.random.default_rng(303)
    waiting = [make_utterance(int(t), rng) for t in rng.integers(1, 420, 60)]
    slots, state = [None] * ROWS, streamer.fresh()
    idle = np.zeros((0, ref.FEAT_DIM), np.float32)
    while waiting or any(slots):
        for r in range(ROWS):
            if slots[r] is None and waiting and rng.random() < 0.3:
                slots[r] = {"x": waiting.pop(), "pos": 0, "out": []}
                for v in state.values():
                    v[r] = 0
        if rng.random() < 0.2:
            order = rng.permutation(ROWS)
            slots, state = [slots[i] for i in order], {k: v[order] for k, v in state.items()}
        chunks, final = [idle] * ROWS, [False] * ROWS
        for r, s in enumerate(slots):
            if s and rng.random() < 0.8:
                chunks[r] = s["x"][s["pos"]:s["pos"] + int(rng.integers(0, FRAMES + 1))]
                s["pos"] += len(chunks[r])
                final[r] = s["pos"] == len(s["x"]) and rng.random() < 0.7
        out, state = streamer.step(chunks, final, state, rng.choice([np.nan, np.inf, -3e38, 0.0]))
        for r, s in enumerate(slots):
            if s:
                s["out"].append(out[r])
                if final[r]:
                    assert_parity(s["out"], s["x"], f"batched row of {len(s['x'])} frames")
                    slots[r] = None


def test_M5_long_streams(streamer):
    """Parity holds through 30 minutes (180,000 frames): plain speech, a line muted at first, a dead channel."""
    rng = np.random.default_rng(404)
    speech, muted, dead = (make_utterance(180_000, rng) for _ in range(3))
    muted[:60_000] = np.float32(-11.512925)
    dead[:, 3] = 15.9 + rng.normal(0, 0.004, len(dead))
    schedules = [(x, [FRAMES] * (len(x) // FRAMES)) for x in (speech, muted, dead)]
    for name, (feats, _), got in zip(("speech", "muted start", "dead channel"), schedules, play(streamer, schedules)):
        assert_parity(got, feats, name)

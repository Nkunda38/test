# Author notes (do not upload)

Facts for the parts of `tasks/streaming-encoder-export` that you write yourself. These are notes, not text to paste.

## instruction.md must state

The tests check all of this, so leaving any of it out makes the task unfair.

- Input: `/app/encoder.py` (offline model, the reference), `/app/checkpoint.npz`, `/app/samples.npz` (three example feature arrays).
- Output: `/app/export/encoder_step.onnx`, one self-contained file, standard ONNX operators only, runs in ONNX Runtime on CPU.
- Inputs: `feats` float32 [8, 40, 16], `feat_len` int32 [8], `final` bool [8], plus any number of state tensors.
- Outputs: `logits` float32 [8, U, 29] with U chosen by the solver, `logit_len` int32 [8], and `next_<name>` for every state input `<name>`, same type and shape.
- State tensors have the row as their first dimension and total at most 16 KiB per row.
- Compile target: every graph input and computed tensor is float32, int32 or bool with a static shape that ONNX shape inference can resolve. Constants and initializers are exempt (shapes and axes need int64). No If, Loop or Scan.
- All-zero state in a row means a new utterance. The server zeroes a row before reusing it, and may move a row's state to another row between calls.
- `feat_len[b]` is 0 to 40. Frames past it are uninitialised memory and can be NaN or Inf. `logits` past `logit_len[b]` are ignored.
- `final[b]` marks the utterance's last call, which may carry zero frames. Utterances have at least one frame.
- Concatenated logits for an utterance match `encode()` on the whole utterance: same count, max absolute error 1e-3.
- That holds for any chunking, up to 180,000 frames, for any feature values with magnitude under 20, including channels that are constant or nearly constant.
- A logit frame is emitted in the call where it becomes determined, meaning no later input or end of stream could change it.

Limit is 1,500 tokens. Do not mention caches, Welford, double-float or phase: those give the solution away.

## task_design.md facts

| Milestone | Checks | Where people go wrong |
|---|---|---|
| M1 accelerator contract | names, types, static shapes, no control flow, 16 KiB | `Shape`, `GatherND`, `Range` on int64 and `CumSum` on double all break the target |
| M2 offline parity | 67 lengths from 1 to 700 frames, four chunkings each | odd last item repeats in the half-rate pair; conv pads after the GLU; residuals need delaying |
| M3 earliest emission | exact logit count after each call, chunk caps 1 to 40 | half-rate branch holds back both halves of a pair, so output comes in twos |
| M4 continuous batching | 60 utterances over 8 slots, NaN/Inf padding, rows moved | multiplying by a mask keeps NaN; rows are at different stride and pair phases |
| M5 long streams | three 180,000-frame streams: speech, muted for the first 60,000, one near-constant channel | float32 Welford passes M1 to M4 and fails here |

Hard milestone candidates: M5 (numerics) and M4 (per-row phase).

Measured: reference worst error 2e-5 (tolerance 1e-3). M5 error for plain float32 sums 5e-3, float32 Welford 1.5e-3, compensated sums with a float32 variance 6.5e-2. Reference state is 7,704 bytes per row.

Approaches that should also pass, not tried: summing offsets from the first frame with compensation, ONNX `GRU` with int32 lengths, one frame at a time unrolled 40 times.

## workstream.json and task.toml: only you can answer

- Your role, years, type of employer, the systems you export models to.
- What triggers an export-parity job for you, how often, how long it takes, who receives it.
- Your phases, in order, and what you check before moving on.
- A parity failure you have seen: what looked right, and what gave it away.
- `relevant_experience` in task.toml (empty now). Also confirm `expert_time_estimate_hours`; 6 is a guess.
- Read the three explanations in task.toml and correct anything you would not defend in review.

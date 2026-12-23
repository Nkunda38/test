# Author notes (do not upload)

Facts for the parts of `tasks/camera-frame-parity` that you write yourself. These are notes, not text to paste.

## instruction.md must state

The tests check all of this, so leaving any of it out makes the task unfair.

- Input: `/app/recognizer.py` (the server pipeline, which is the reference), `/app/checkpoint.npz`, `/app/samples.npz` (four captured frames with rotation and box).
- Output: `/app/export/recognizer.onnx`, one self-contained file of at most 2 MiB, standard ONNX operators only, runs in ONNX Runtime on CPU.
- Inputs, for any batch size N: `y` uint8 [N, 720, 1024], `vu` uint8 [N, 360, 1024], `rotation` int32 [N], `box` int32 [N, 4]. They mean what they mean in `recognize()`.
- Outputs: `pixels` uint8 [N, 224, 224, 3], what the network sees, and `logits` float32 [N, 48].
- `pixels` equals `model_input()` exactly. `logits` are within 1e-3 of `recognize()`.
- `rotation` is 0, 90, 180 or 270 and can differ between rows, as can `box`.
- Box sides are 1 to 1200 pixels. A box can reach up to 120 pixels past any edge of the upright photo.
- Compile target: every graph input and computed tensor is float32, int32, int8, uint8 or bool. Only the first dimension may be dynamic; ONNX shape inference must resolve the rest. Constants and initializers are exempt (shapes and axes need int64). No If, Loop or Scan.
- Memory: a process that loads the graph in ONNX Runtime (2 threads) and runs N = 8 peaks at 2 GiB resident or less.

Limit is 1,500 tokens. Do not mention fixed point, rounding between passes, double-float or antialiasing: those give the solution away.

## task_design.md facts

| Milestone | Checks | Where people go wrong |
|---|---|---|
| M1 compile target | interface, types, fixed sizes, no control flow, 2 MiB | reshape that locks the batch size; `Shape` yields int64; tables for every box size are too big |
| M2 capture decoding | exact pixels at 224x224 boxes, 4 orientations, 8 boxes each | Pillow's integer chroma tables, V before U in NV21, Pillow's rotation being counter-clockwise, padding bytes at the row end |
| M3 resize parity | exact pixels, every width and height from 1 to 1200 | ONNX `Resize` with antialiasing is close, not equal; float32 weights are off in the last bits; Pillow rounds between passes |
| M4 batched logits | batches of 1, 2, 3, 5 and 8 with mixed rows | using `last/` weights instead of `ema/`; assuming one orientation per batch |
| M5 memory ceiling | peak resident memory at N = 8 | a guard more than a trap: gathering every filter tap peaks near 1.5 GiB in the horizontal pass alone, so 2 GiB leaves limited room for the rest |

Hard milestone candidate: M3.

Precision: plain float32 weights miss about 6 of 150,528 values per frame, each by one level (1 to 10 over 12 frames). M3 therefore rests on exact equality, and a reviewer may ask why that matters in practice.

Measured: reference file 0.41 MiB, peak about 1 GiB at N = 8, logit error under 1e-5. In a separate check on a netted 1440x1080 image, ONNX Runtime's antialiased cubic `Resize` differed from Pillow on 11% of values, by up to 10 levels.

## workstream.json and task.toml: only you can answer

- Write from what you remember or can look up. Leave out what you could not confirm.
- `relevant_experience` in task.toml (empty now). Also confirm `expert_time_estimate_hours`; 6 is a guess.
- Read the three explanations in task.toml and correct anything you would not defend in review.

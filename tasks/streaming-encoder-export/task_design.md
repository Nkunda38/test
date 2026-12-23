<!--
task_design.md template, version td-template-0.4

One file per task. It records your design intent for this task and connects it to the workstream in workstream.json.

- This file is critical to task acceptance. Write it yourself, in your own words.
  A design written with an LLM, built on a contrived workflow, or poorly documented is grounds for rejection.
- Commit it beside task.toml, outside environment/, so the solver never sees it.
- Write the design before you build. When the task is built, update exact expected values, file paths, and test names to match it.
- Leave out names, employer or client names, and personal data. Replace every <placeholder>.
- Phases come from workstream.json; a task never defines its own. Each task milestone names one of its phases (P1, P2, ...), and the workstream.json milestone it comes from (M1, M2, ...) or "new".
- A milestone is a result, not an activity. Use as many as the task needs and keep separately checked results apart.
- Mark one or two task milestones as a "hard milestone". Every task needs at least one. A "hard milestone" is specific to this task and has its own test.
- Name every test function in tests/ test_M<n>_<description>, exactly as in that milestone's Test row (e.g. test_M2_cdc_queue_integrity). Every task milestone names one test, and every test names one task milestone.
- Copy a milestone table to add one, give it the next number (M4, M5), and delete the tables you do not need.
- Comments like this one are hidden in the finished file. You can leave them in.
-->

# task_design.md

## Task Information

| Task ID | v2-ml-infrastructure-model-export-parity-3460bd69-0bd5c22f19d5 |
|---|---|
| Task | <Short title specific to this task> |
| Workstream | <The name field in your workstream.json> |
| Catalog persona | F2.P03 · ML Infrastructure |
| Catalog workstream | W1 · Model Export Parity |
| Secondary tags | <none, or a few short tags such as "clock-domain crossing"> |
| Situation | <Who asks for this and why, what state things are in, what they need delivered, and what the workspace contains> |
| Why it is hard | <The professional judgment the task demands, and the plausible mistakes a competent person makes> |
| Hard milestones | <One or two task milestone IDs, at least one, each with one line on why it is hard, e.g. "M2: ..."> |
| How it is solved | <The steps and decisions of the reference solution, and other valid approaches that should also pass> |
| How it is checked | <What the tests inspect, the expected values and where they come from, tolerances, the wrong outputs the tests catch, and how other valid solutions still pass> |

### Task milestones

<!-- One table per task milestone, in the order the work happens. -->

| Milestone | M1 · <result, stated as an outcome> |
|---|---|
| Phase | <A phase ID from workstream.json, e.g. P2> |
| From workstream milestone | <A milestone ID from workstream.json, e.g. M3, or new> |
| The ask | <What this task requires for this result: the files, values, and constraints, and the professional knowledge it relies on without spelling out> |
| Pass criteria | <Exact checks on the delivered files: values, tolerances, and rules, precise enough to write a test from> |
| Easily missed | <Where in this task's files the trap sits, and why the wrong result looks right> |
| Test | test_M1_accelerator_contract |

| Milestone | M2 · <result> |
|---|---|
| Phase | <...> |
| From workstream milestone | <...> |
| The ask | <...> |
| Pass criteria | <...> |
| Easily missed | <...> |
| Test | test_M2_offline_parity |

| Milestone | M3 · <result> |
|---|---|
| Phase | <...> |
| From workstream milestone | <...> |
| The ask | <...> |
| Pass criteria | <...> |
| Easily missed | <...> |
| Test | test_M3_earliest_emission |

| Milestone | M4 · <result> |
|---|---|
| Phase | <...> |
| From workstream milestone | <...> |
| The ask | <...> |
| Pass criteria | <...> |
| Easily missed | <...> |
| Test | test_M4_continuous_batching |

| Milestone | M5 · <result> |
|---|---|
| Phase | <...> |
| From workstream milestone | <...> |
| The ask | <...> |
| Pass criteria | <...> |
| Easily missed | <...> |
| Test | test_M5_long_streams |

# Design notes

The film directory is the unit of work. The skill tells Codex which decisions need judgment, and Python handles repeatable operations. A renderer can finish its assigned requests while the editor is away. Only an active review can decide what belongs in the film.

All paths below are relative to [the skill](skills/r3-film).

## One scene, three kinds of evidence

Consider the bell in the [courier example](skills/r3-film/assets/example.json). The screenplay asks the audience to notice an answer from a closed shop.

1. **Intention.** The director plans an insert after four seconds. `scripts/direct.py` and `scripts/coverage_map.py` compile the scene, assign speakers and number references. The viewer can inspect the proposal before any GPU work.
2. **Execution.** `scripts/prepare.py` binds files to slots. `scripts/worker.py` records the submitted request and a receipt. Inspect the saved request when investigating what the renderer received. A regenerated prompt from today's plan may differ.
3. **Observation.** The reviewer checks whether the bell moved, whether it rang once and whether the courier reacted after it rang. A detector can identify a time window. Only a viewing can settle what that moment means. Log consequential facts on retained footage with `observe` and `witness`.

## Handling interruptions

The [review cycle](skills/r3-film/references/cycle.md) owns the current batch. Its state, submission identity, verified media and editorial approval are separate. A disconnected client may have lost the response to a successful submission. Check the pending ticket and receipts before launching another batch. Preserve contradictory files for inspection.

The SSH client sends the project plan to a trusted destination, while the worker uses its own machine configuration. Local collection checks media and binding evidence. A changed local decision journal must stay on the directing machine. Broad synchronization and targeted batch collection have different overwrite behavior. Read [the SSH guide](skills/r3-film/references/remote.md) before synchronizing an existing film.

## What survives an edit

- **Revise** compares the actual proposed request with the previous one. A seed-only change can test variation, but supplies no evidence that a prompt edit helped.
- **Replan** tracks dependencies on the selected take and edit. If a crop hides the bell or a trim removes its ring, recheck downstream reactions before planning from that evidence.
- **Remember** retains the pair, intervention, outcome and limitations. A mixed outcome can justify combining two takes. It cannot establish a general rule by itself.

The [editing tools](skills/r3-film/references/finishing.md) use half-open intervals. At 24 fps, `[24, 48)` selects exactly 24 frames. Local omissions create new joins. An edited clip can include frames from several native takes. Keep the approved master, post plan and distribution copy separate. Trace a final frame back through the post clock and the master before deciding which shot to repair.

## Learning across films

The project journal records local observations. A private diagnostic index stores fixed categories and digests for checks on related shots. [Method review](skills/r3-film/references/evolve.md) is a separate, explicit process that tests narrowly defined changes across independent story families and preserves counterexamples. These mechanisms do not grant permission to alter the skill, spend GPU time on a trial or publish project records. Losing access to the diagnostic index must not invalidate an accepted delivery.

## Further reading

- [Math-RSI](https://github.com/lisresearchgroup/math-rsi) informed the separation of task execution from method evaluation.
- [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence) and [Nextflow caching](https://docs.seqera.io/nextflow/cache-and-resume) informed checkpoint and artifact recovery.
- [OpenTimelineIO time ranges](https://github.com/AcademySoftwareFoundation/OpenTimelineIO/blob/main/docs/tutorials/time-ranges.md) informed interval handling. [CutCraft](https://arxiv.org/abs/2609.08275) informed the distinction between intended and observed cuts.
- [Shuohao Skills](https://github.com/eternityspring/shuohao-skills) and [Drama Skills](https://github.com/zenstory-ai/drama-skills) informed the screenplay and directing guides. The [post-production guide](skills/r3-film/references/post.md) links the editing references.

These are conceptual references. The controller implements its own local workflow in Python.

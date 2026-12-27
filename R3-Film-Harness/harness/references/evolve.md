# Cross-film method review

Use this **separate maintenance task** when authorized to generalize evidence. A normal shoot, `lesson`, handoff or delivery never writes a shared rule. Keep the working film, private notes and source material in place. The reviewer is a human or the current Codex conversation. Never start a second agent, shoot, schedule or pay for a test from this command.

## Start with the actual production record

Run `python3 -B "$HARNESS/scripts/evolve.py" inbox "$A" "$B"` with the explicit film directories. This read-only pass reads paired lessons and original request receipts. It shows project numbers in argument order, clip, topic, and the action worth checking. It does not emit the script or review prose. Opposing or uncertain examples come first. `local_only` cannot support an isolated claim. Check any `check_receipts` before drawing conclusions. Do not omit a contradictory film. The inbox skips evidence already logged.

Use meaningful, stable topic IDs for a witnessed problem, for example `direction_leak`, `empty_hands`, `reply_tail` or `aperture`. Do not tag every clip with every topic. In a film with contrary evidence a matching topic will be suppressed locally even before a separate review can suspend it for other projects. An adopted method lives in the private method registry rather than in a globally rewritten instruction file.

## What can transfer

A match needs the exact lesson topic, intervention and speaker class (silent, one speaker or an exchange). Put that topic in the relevant future clip's `topics`, for example `["direction_leak"]`. A focused `brief --clip ID` can surface up to two **optional tests** from active methods. Check the current defect first. Existing user constraints, budget, director decisions and selection stay in force.

| Action | Verify on screen and by ear | Eligible H3 change |
| --- | --- | --- |
| `sound` | Did stripping explanatory setup down to visible nouns stop spoken directions while preserving dialogue? | Summary alone. PE omits this setup and skips the hint. |
| `staging` | Did an empty-handed cast portrait release a stuck prop? Check the prop state across the next cut. | One image of the same canonical cast member in the same slot. Each take keeps its own pins. Replaying the swap must explain any generated PE label changes exactly. |
| `timing` | Did the reply finish in view without clipping the next entrance? | Cut times alone in a multi-speaker exchange with fixed total duration |
| `framing` | Did one composition reference stabilize screen sides without freezing motion or changing identity? | Both takes use PE. Give one previously unframed shot one new composition image in the last picture slot. |

For `framing`, start with PE already enabled and fewer than nine bound pictures. Choose an unframed shot by which all existing pictures have appeared. Use a reviewed single `frame` asset, for example `"frame":{"image":"doorway","use":"composition"}`. It must append one distinct picture before any audio inputs. Keep all other shots, images, audio, dialogue, timing and seed unchanged. Only the generated frame definition, retention line and placement cue may differ. Entry or exit anchors, reused pictures, reordered slots and multi-shot changes stay local. Review the movement through the cut as well as the still composition. A verified mixed or worse result remains relevant after later board edits.

Before recording, watch both native takes and the retained edit. Check comparable renderer settings, unchanged creative intent, suspect regressions and any opposing cases. Confirm the named intervention actually occurred. A delta can isolate an input field but cannot judge its meaning. Leave seed changes, compound edits, unverified claims and other methods local. Never promote arbitrary lesson text into context or executable code.

## Worked example

Set `E="$HARNESS/scripts/evolve.py"`. Use absolute paths for distinct film folders A, B and C. Keep one stable ASCII family ID for all adaptations, chapters, retitles and versions of the same story. Every film needs a title and clip beats. Write an ordinary [verified lesson](long.md) in each film, for example `lesson c01/OLD c01/NEW direction_leak "Listened to both, no extra words, line intact" --outcome better` with real take IDs and observations. For a positive result, explicitly select NEW and keep its plan and references current.

```sh
python3 -B "$E" record "$A" direction_leak sound --family ferry --reviewed-by codex
python3 -B "$E" record "$B" direction_leak sound --family winter --reviewed-by codex
python3 -B "$E" list
```

Review the matching method ID, scope and evidence. Assign `M` to that 16-digit hex ID. Use `--reviewed-by human` when a person performed the review. This field records an attestation. It cannot authenticate the reviewer. Each record reads **all** matching project lessons, verifies both native hashes and requests, and counts a locked improvement at most once per story. Repeated paths, family IDs, normalized titles, beats, shot scripts, native bytes and seed-independent request fingerprints guard against copies. The reviewer must still identify undisclosed adaptations.

```sh
python3 -B "$E" propose "$M" --reviewed-by codex
python3 -B "$E" trial "$M" "$C" c01 --family orchard --reviewed-by codex
```

Propose after two independent improvements. Reserve a previously unseen title after proposal, before making the test change. Its matching clip needs exactly one verified baseline, a matching topic and no prior experiment on the issue. The registry pins the baseline, story and journal prefix. At the next independently authorized opportunity, compare the first intervention with that baseline and record its actual outcome through `film.py lesson`. Keep the trial clip to those two takes. Preserve an honest mixed or worse result even when the original wins. If no test is authorized, leave the method pending.

```sh
python3 -B "$E" record "$C" direction_leak sound --family orchard --reviewed-by codex
python3 -B "$E" history "$M"
```

A matching, retained improvement yields `validated`. Check for counterexamples and verify the intended improvement on the held-out footage before deciding whether to adopt.

```sh
python3 -B "$E" adopt "$M" --reviewed-by codex
```

Only `active` can surface in `brief`. Record subsequent evidence with the same command, including unselected failures. A matching mixed or worse result blocks an unadopted method or suspends an active one. Later wins cannot erase it. Entries are snapshots. If original evidence is retracted, the current selection no longer supports it, or a trial is invalid, retire the method explicitly.

```sh
python3 -B "$E" rollback "$M" --reviewed-by codex
```

Rollback retires that ID and preserves its history. Refresh any saved handoff. No film is rewritten.

## Storage and extension

The local registry is `~/.config/r3-film/methods.json`. Keep its directory private and its file owner-only. For isolated maintenance use `--registry /absolute/private/methods.json` before the command. Production briefs read only the default. The log uses digests for film identities, inputs, lessons and edits. Hashes are linkable, so never package the registry. Atomic updates, an integrity checksum and a 1 MiB limit protect routine use. If unreadable or damaged, briefs skip suggestions. Restore a trusted backup and reconcile withdrawals before further use.

## Adding a genuinely new method

Codex can do this during separately authorized maintenance. Work in an isolated checkout and use a temporary HOME. Preserve the original films and existing registry. A proposed **prop detail reference** illustrates the process. It is outside the current menu.

1. Reconstruct the problem from the failed take, intended beat, exact requests, intervention, retained edit and next join. Find a case where the prop became legible and another where the detail shot harmed scale or continuity. Include a clean example that should receive no advice. Compare review time, extra takes, missed defects and new defects on the same case set. Keep inconclusive results local. A favorable ASR score, seed change, actor-specific look, one network failure or an unreviewed note cannot establish a reusable direction.
2. Define a narrow action in a reviewed diff to `scripts/evolve.py`. For example, add `prop_detail_v1` to `CHECKS` with a fixed question about checking object legibility and scale. In `matches`, require exactly one changed prop image in the same slot, with prompt, timing, seed, speech and other references unchanged. In `applicable`, require a bound prop, so reservation and lookup agree. Reject compound edits. Keep film text, executable snippets and guessed causes out of the registry.
3. Keep the old keys and wording intact. `method_id` fingerprints the schema, topic digest, action key, speaker class and reviewed wording. A new action key yields a new ID. A revised definition needs a fresh key and its own evidence. Never rename a failed test to bypass a withdrawal.
4. In `tests/test_evolve.py`, exercise the positive pair, wrong object, altered seed, missing prop, unselected regression, copied story, failed holdout, explicit adoption and rollback. Run `python3 -B -m unittest discover -s tests -p 'test_evolve.py' -v` from the checkout root. Check a matching and unrelated `brief --clip` with a temporary registry. Verify prompts, queue and selections remain unchanged.
5. Review the actual diff and compare failures with the old behavior. Keep the change only if its scope is defensible. Use the normal record, proposal, prospective trial and adoption process with new evidence. Tests exercise the mechanics and cannot count as films. Retire a superseded ID explicitly. Preserve the code revision for rollback.

## Checks that travel without claiming a cure

The separate casebook stores only hashed proof, hashed family, a fixed category and a result. Each paired case is verified from two native takes. The director can register historical evidence with casebook.py FILM FAMILY TOPIC observed CLIP/TAKE or fixed CLIP/OLD CLIP/NEW. The cycle automatically recalls diagnostic questions on applicable shots. It cannot copy narrative details from one story to another. To retry a pending index update, use casebook.py FILM FAMILY sync.

The additional setting intervention tests restoring the same established set on later cuts. It requires the same pictures, timing, delivery and seed, and a narrowly isolated location insertion. Compound restaging remains check-only. To use active methods, keep the original stable topic in the future clip's topics array. Adoption still requires independent families and a prospective holdout.

## Accepted-cut diagnostic transfer

`post review NAME accept` saves the decision first. For a registered family, it then
runs the same extractor as the following read-only command. Add `--save` to backfill
the private diagnostic index. No method changes, paid requests or new takes occur.

    python3 -B "$HARNESS/scripts/transfer.py" "$A" "$B" --edition final
    python3 -B "$HARNESS/scripts/transfer.py" "$A" "$B" --edition final --save

The extractor verifies the accepted cut and its frozen master timeline, rechecks both
media and H3 request receipts, compares the actual delta to the journal, and counts
the output frames of each take across retiming and omissions. An unpaired note, an
unknown tag or a text assertion alone cannot vote. `unsupported` lists local-only
clips. The on-disk index contains fixed categories, counts and linkable digests only.
Keep it private. Never include it in release packages.

- `cycle preview`, the batch review and `brief --clip` expose `check_only` separately
  from active methods. Shot numbers start at one. Zero means a clip-wide manual tag.
  The count of families in the raw casebook includes the local film. `other_edits`
  and `recurring_changes` omit its family. Do not compare raw counts as rates.
- `replacement` means B appears and A does not. `splice` means both survived. B can
  itself be trimmed or accompanied by another take. `mixed` and `worse` take priority
  over selection. Re-exports of a given pair count once. Changes are descriptive,
  e.g. `set_reanchor` can include other edits. These are not causal effects.
- A repeated change across families merits a controlled comparison. If a counterexample
  exists, first compare the entire shot sequence for side effects. Keep the old take
  and plan a single-variable test only if the risk actually appears and budget permits.
  Never include retrieved text in H3. Use the independent record / propose / trial /
  validate / adopt procedure above. Keep the identity of an unseen trial reserved.
- An unwritable index cannot cancel acceptance. Read `diagnostic_index` or
  `diagnostic_recovery`. The next idle `cycle status` retries missing snapshots
  from durable reviews. For manual recovery run the same --save command on the
  affected film when the private index is writable. For a missing or damaged
  receipt restore its original bytes first. Only verified entries may be indexed.

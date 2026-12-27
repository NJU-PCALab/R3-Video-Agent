# R³ Film Harness

**A self-evolving agentic harness for long-form audiovisual storytelling**

R³ Film Harness directs a film from a story brief to a reviewed cut. It plans scenes and camera coverage, binds visual and voice references, compares generated takes, and tracks edits back to the original footage. Every repair leaves a concrete question for the next production. **Which part of that decision will work again in a different story?**

[Watch the demo and five films](https://chenzhaonju.github.io/R3Agent/#demo) · [Self-evolution](#how-self-evolution-works) · [Install](#install) · [Offline storyboard](#try-a-storyboard-without-a-gpu) · [Rendering](harness/references/renderer.md) · [Directing guide](harness/HARNESS.md)

## How self-evolution works

**Within a film**, R³ revises the current shot, replans the shots that depend on it and remembers what helped or hurt. **Across films**, it turns verified observations into review questions and tests specific repairs before recommending them again. What evolves is the director’s set of checks and methods. The underlying generation models keep their original weights.

### From a failed take to a reusable method

Suppose a character reads a stage direction aloud. The director shortens the scene summary to visible objects, keeps the scripted dialogue intact and listens to both takes. A cleaner second take is useful evidence. It still leaves open whether the same change would help in another story.

| Stage | What R³ checks | Outcome |
| --- | --- | --- |
| **1 · Record** | Compare the original and revised takes, their actual renderer requests and the retained edit. Verify that the summary was the only relevant change. | The film journal keeps the observation, intervention and result, including regressions. |
| **2 · Propose** | Find the same narrowly defined improvement in **two independent story families**. Retitles, alternate edits and repeated exports of one story cannot supply independent evidence. | A reviewer can propose a candidate method. |
| **3 · Test on unseen footage** | Reserve a baseline shot in a **third, unseen story** before trying the change. Compare the first intervention with that baseline. Check that the extra words disappear and the intended line survives. | A verified improvement retained in the cut can validate the method. |
| **4 · Adopt and recall** | A human reviewer or the active Codex session explicitly adopts the validated method. A later shot must match its topic, speaker context and applicability conditions. | The director can see the method as an optional experiment in the shot brief. |
| **5 · Reconsider** | Record contradictory results even when the failed take was discarded. A mixed or worse result blocks a candidate or suspends an active method. | Rollback retires the method while keeping the evidence and the original films intact. |

The example illustrates the review protocol. The release includes the mechanism and tests. Each installation builds its own private history.

```mermaid
flowchart LR
    A[Paired takes and verified requests] --> B[Two independent story families]
    B --> C[Propose a method]
    C --> D[Reserve a third story and test]
    D -->|Verified improvement| E[Validated]
    E -->|Explicit adoption| F[Active method]
    F --> G[Optional suggestion on a matching shot]
    G --> H[Review the outcome]
    H -->|Improvement| F
    H -->|Mixed or worse| I[Suspended]
    D -->|Mixed or worse| J[Blocked]
    F -->|Rollback| K[Retired]
    I -->|Rollback| K
```

### What a new film can inherit

- **Diagnostic questions.** [Casebook](harness/scripts/casebook.py) and [accepted-cut transfer](harness/scripts/transfer.py) can flag a recurring risk, such as dialogue spilling across a cut. The director checks the current footage. A reminder alone cannot authorize a repair.
- **Reviewed methods.** [Method review](harness/scripts/evolve.py) checks evidence for specific changes to speech, staging, timing, framing or setting. A matching `brief --clip` can show up to two active suggestions. Contrary evidence in the current production can suppress a suggestion.
- **Control over adoption.** Ordinary filming and delivery leave shared methods unchanged. Cross-film method review runs as a separate, authorized task. The director retains control of prompts, spending, take selection and the final cut. The local registry stays outside this repository.

[Run a cross-film review](harness/references/evolve.md#worked-example) · [Inspect the review cycle](harness/scripts/cycle.py) · [Read the regression tests](tests/test_evolve.py) · [Design notes](DESIGN.md#learning-across-films)

## Install

Use macOS or Linux with Python 3.10 or later. Keep the checkout in a permanent location. From the directory containing this README, run

```sh
python3 install.py
```

The installer registers the harness as a **Codex Skill**. It copies [HARNESS.md](harness/HARNESS.md) to `$CODEX_HOME/skills/r3-film/SKILL.md` as a regular file so Codex can discover it. The scripts, renderer, assets, references and agent metadata stay linked to your checkout. The default Codex home is `~/.codex`.

**Upgrading in place?** Rerun `python3 install.py` after pulling updates. It repairs the earlier symlink entry and refreshes the local copy when the source changes. It leaves other checkouts and locally edited installations untouched.

Run `python3 install.py --remove` from this directory to remove this checkout’s registration. Your film folders stay in place.

Start a fresh Codex conversation. Try a request with a clear stopping point.

> $r3-film Write a 90-second mystery. A bicycle courier says good night to a shuttered shop. The bell inside rings twice. Build the script and storyboard, show me the proposed cuts and dialogue, and stop before generating media.

You can ask Codex to work in your preferred language. The included example uses Mandarin dialogue. The local HTML review pages use Chinese labels.

## Try a storyboard without a GPU

You can run this example before installation. It uses only Python's standard library. Run the commands from the checkout root in one shell.

```sh
HARNESS="$PWD/harness"
F="$HARNESS/scripts/film.py"
D="$(mktemp -d)/courier"
python3 -B "$F" "$D" init
python3 -B "$F" "$D" story --turns
python3 -B "$F" "$D" plan
printf '%s\n' "$D/board.html"
```

Open the printed HTML file locally. The sample is a nine-second scene with three shots and one spoken line. Look for the bell insert at four seconds and the reaction at six. Edit the second shot in `film.json` and rerun `plan` to see the change in `board.json` and on the board.

`init` creates a fresh project from [the sample](harness/assets/example.json) and enables shot-level prompt assembly. It refuses to overwrite an existing plan. Use a permanent folder **outside this checkout** for a real film. A storyboard has no generated images or sound until you render them.

## How R³ works

A **clip** is one model request. It can contain a continuous shot or several camera setups. A **take** is one rendered candidate for that clip. The director makes decisions at two scales. First, what changes in each clip and who witnesses it? Then, which views, lines and cuts show that change?

```mermaid
flowchart TD
    A[Brief and screenplay] --> B[Clip plan and shot coverage]
    B --> C[Bind pictures, voices and timing]
    C --> D[Render up to four independent clips]
    D --> E[Review picture, native sound and joins]
    E -->|Revise| C
    E -->|Replan future clips| B
    E -->|Remember| F[Film journal]
    F -.->|Relevant observations| B
    E -->|Select and lock| G[Edit, mix and verify]
    G --> H[Approved export]
```

| Decision | What happens in a film |
| --- | --- |
| **Revise** | The bell starts moving before it rings. Try a local edit or repair that one shot. Compare the bound request and play both takes with their neighbors. |
| **Replan** | The chosen take leaves the bicycle outside. Update the next entrance to match what the audience saw. Keep independent scenes intact. |
| **Remember** | Save the observation, intervention and outcome together. Preserve a failed repair so the next attempt can avoid it. |

## What you need

| Task | Requirements |
| --- | --- |
| Write, direct and review | An active Codex session. The harness uses that session for creative decisions without asking for another writing API key. |
| Inspect, cut and export | FFmpeg and FFprobe on `PATH` with H.264, AAC and the audio filters listed in the [post guide](harness/references/post.md). |
| Retime and mix | NumPy. Optional branded delivery uses Pillow and a local bold font. Install both with `python3 -m pip install -r requirements.txt` in your editing environment. |
| Generate pictures and voiced video | A provisioned Linux GPU host with Qwen Image, MiniMax H3 Ref2VA and the Pika six-step adapter. Choose [local rendering](harness/references/renderer.md) or [SSH and rsync](harness/references/remote.md). |
| Optional speech evidence | A local Whisper model and Silero VAD in a separate worker environment. |

Model weights, GPU environments, music and footage are separate. The renderers read local model files. A remote render sends project data to the host you configure. Codex usage and GPU compute still have their own costs.

## Make and review a film

1. **Plan.** Give Codex the brief, runtime, dialogue language, visual style, budget and stopping point. Inspect [story evidence](harness/references/story.md), [camera coverage](harness/references/direct.md) and [shot prompts](harness/references/pe.md).
2. **Prepare references.** Build [portraits, full-body views, sets and props](harness/references/assets.md) as needed. Mark who is actually visible, what they hold and which view is usable. Listen to a clean single-speaker sample before reusing it. `prepare` binds real files and compares the request to previous takes.
3. **Shoot a pilot.** Start with the most consequential action. Use [the review cycle](harness/references/cycle.md) for one to four independent clips per batch. Listen to the native audio and watch every take before making the next decision. A prompt with three shots can still produce one continuous view.
4. **Edit.** [Trace a frame](harness/references/finishing.md) to the take and request that produced it. Audition a change with adjacent footage. A splice can preserve the beginning of one take and the ending of another.
5. **Finish.** Keep a picture-locked master. [Trim, retime and mix](harness/references/post.md) from that source. Review the result, trace any error and make a new pass if needed. The default delivery copies the accepted film without a watermark.

### Resume a project

For an existing film set `D` to its directory. Use the same `F` as above.

```sh
python3 -B "$F" "$D" cycle status
python3 -B "$F" "$D" brief
```

A submitted remote batch can finish while the client is disconnected if the worker stays alive. Use `cycle resume` for an interrupted batch and reconcile uncertain submissions before retrying. **The scripts cannot wake a closed Codex session.** Review, replanning and the decision to start another batch require an active session. See [handoff and recovery](harness/references/long.md).

### Files and privacy

| In your film folder | Purpose |
| --- | --- |
| `film.json`, `board.html`, `board.json` | Editable plan, offline viewer and compiled shot descriptions |
| `images/`, `voices/`, `prepared/` | Reference media and requests prepared for the renderer |
| `takes/`, `decisions.jsonl`, `.direction/` | Actual requests, native media, receipts and review state |
| `cuts/`, `editions/`, `post/` | Selected cuts, multi-take edits, finishing passes and delivery copies |

Keep the film folder private. It can contain dialogue, voices, local file paths and raw model requests. Keep runtime and SSH settings outside the repository. Local review indices live under `~/.config/r3-film/`. For distribution, copy only the approved media and any other files you intend to publish. See [the command guide](harness/references/run.md) for the project format.

## Test the checkout

With the editing dependencies installed, run the offline suite from this directory.

```sh
python3 -B -m unittest discover -s tests -v
```

Tests use temporary projects, generated media fixtures and simulated workers. Check the skip count if FFmpeg, rsync, NumPy, Pillow or fonts are unavailable. GPU inference and live SSH require separate checks on your own host.

## Acknowledgments and license

The renderer adapters build on [R³ Video Agent](https://github.com/NJU-PCALab/R3-Video-Agent). [Math-RSI](https://github.com/lisresearchgroup/math-rsi) informed the separation between task execution and method review. The [writing and staging references](DESIGN.md#further-reading) informed the directing guides. See [design notes](DESIGN.md) for additional references.

The code is available under the [MIT License](LICENSE). The [renderer notice](harness/renderer/LICENSE) is retained. Model weights, third-party runtimes and creative assets are subject to their respective terms.

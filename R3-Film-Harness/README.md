# R³ Film Harness

**Direct a narrative film in Codex, from a story brief to a reviewed cut.**

R³ Film Harness is a Codex Skill for short dramas, animation and longer stories. Codex writes the screenplay, plans camera coverage and reviews the footage. Python tools bind the references, run the renderers and keep a record of each take, decision and edit.

[Install](#install) · [Try a storyboard](#try-a-storyboard-without-a-gpu) · [Set up rendering](skills/r3-film/references/renderer.md) · [Review a batch](skills/r3-film/references/cycle.md) · [Finish a film](skills/r3-film/references/post.md)

## Install

Use macOS or Linux with Python 3.10 or later. Keep the checkout in a permanent location. From the directory containing this README, run

```sh
python3 install.py
```

The installer links [the skill](skills/r3-film/SKILL.md) into `$CODEX_HOME/skills/r3-film`, using `~/.codex` as the default Codex home. It leaves an existing installation from a different checkout untouched. Run `python3 install.py --remove` from the same directory to unlink it. Your film folders stay in place.

Start a fresh Codex conversation. Try a request with a clear stopping point.

> $r3-film Write a 90-second mystery. A bicycle courier says good night to a shuttered shop. The bell inside rings twice. Build the script and storyboard, show me the proposed cuts and dialogue, and stop before generating media.

You can ask Codex to work in your preferred language. The included example uses Mandarin dialogue. The local HTML review pages use Chinese labels.

## Try a storyboard without a GPU

This offline example works before installing the skill. It uses only Python's standard library. Run the commands from the checkout root in one shell.

```sh
SKILL="$PWD/skills/r3-film"
F="$SKILL/scripts/film.py"
D="$(mktemp -d)/courier"
python3 -B "$F" "$D" init
python3 -B "$F" "$D" story --turns
python3 -B "$F" "$D" plan
printf '%s\n' "$D/board.html"
```

Open the printed HTML file locally. The sample is a nine-second scene with three shots and one spoken line. Look for the bell insert at four seconds and the reaction at six. Edit the second shot in `film.json` and rerun `plan` to see the change in `board.json` and on the board.

`init` creates a fresh project from [the sample](skills/r3-film/assets/example.json) and enables shot-level prompt assembly. It refuses to overwrite an existing plan. Use a permanent folder **outside this checkout** for a real film. A storyboard has no generated images or sound until you render them.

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

[Cross-film learning](skills/r3-film/references/evolve.md) runs separately. Diagnostic reminders tell the director what to inspect. A reusable method needs evidence from two independent story families, a prospective test on an unseen third family and explicit adoption. A reviewer can suspend or retire it. The repository ships with no production history or learned registry.

## What you need

| Task | Requirements |
| --- | --- |
| Write, direct and review | An active Codex session. The harness uses that session for creative decisions without asking for another writing API key. |
| Inspect, cut and export | FFmpeg and FFprobe on `PATH` with H.264, AAC and the audio filters listed in the [post guide](skills/r3-film/references/post.md). |
| Retime and mix | NumPy. Optional branded delivery uses Pillow and a local bold font. Install both with `python3 -m pip install -r requirements.txt` in your editing environment. |
| Generate pictures and voiced video | A provisioned Linux GPU host with Qwen Image, MiniMax H3 Ref2VA and the Pika six-step adapter. Choose [local rendering](skills/r3-film/references/renderer.md) or [SSH and rsync](skills/r3-film/references/remote.md). |
| Optional speech evidence | A local Whisper model and Silero VAD in a separate worker environment. |

The installer creates a link only. Model weights, GPU environments, music and footage are separate. The renderers read local model files. A remote render sends project data to the host you configure. Codex usage and GPU compute still have their own costs.

## Make and review a film

1. **Plan.** Give Codex the brief, runtime, dialogue language, visual style, budget and stopping point. Inspect [story evidence](skills/r3-film/references/story.md), [camera coverage](skills/r3-film/references/direct.md) and [shot prompts](skills/r3-film/references/pe.md).
2. **Prepare references.** Build [portraits, full-body views, sets and props](skills/r3-film/references/assets.md) as needed. Mark who is actually visible, what they hold and which view is usable. Listen to a clean single-speaker sample before reusing it. `prepare` binds real files and compares the request to previous takes.
3. **Shoot a pilot.** Start with the most consequential action. Use [the review cycle](skills/r3-film/references/cycle.md) for one to four independent clips per batch. Listen to the native audio and watch every take before making the next decision. A prompt with three shots can still produce one continuous view.
4. **Edit.** [Trace a frame](skills/r3-film/references/finishing.md) to the take and request that produced it. Audition a change with adjacent footage. A splice can preserve the beginning of one take and the ending of another.
5. **Finish.** Keep a picture-locked master. [Trim, retime and mix](skills/r3-film/references/post.md) from that source. Review the result, trace any error and make a new pass if needed. The default delivery copies the accepted film without a watermark.

### Resume a project

For an existing film set `D` to its directory. Use the same `F` as above.

```sh
python3 -B "$F" "$D" cycle status
python3 -B "$F" "$D" brief
```

A submitted remote batch can finish while the client is disconnected if the worker stays alive. Use `cycle resume` for an interrupted batch and reconcile uncertain submissions before retrying. **The scripts cannot wake a closed Codex session.** Review, replanning and the decision to start another batch require an active session. See [handoff and recovery](skills/r3-film/references/long.md).

### Files and privacy

| In your film folder | Purpose |
| --- | --- |
| `film.json`, `board.html`, `board.json` | Editable plan, offline viewer and compiled shot descriptions |
| `images/`, `voices/`, `prepared/` | Reference media and requests prepared for the renderer |
| `takes/`, `decisions.jsonl`, `.direction/` | Actual requests, native media, receipts and review state |
| `cuts/`, `editions/`, `post/` | Selected cuts, multi-take edits, finishing passes and delivery copies |

Keep the film folder private. It can contain dialogue, voices, local file paths and raw model requests. Keep runtime and SSH settings outside the repository. Local review indices live under `~/.config/r3-film/`. For distribution, copy only the approved media and any other files you intend to publish. See [the command guide](skills/r3-film/references/run.md) for the project format.

## Test the checkout

With the editing dependencies installed, run the offline suite from this directory.

```sh
python3 -B -m unittest discover -s tests -v
```

Tests use temporary projects, generated media fixtures and simulated workers. Check the skip count if FFmpeg, rsync, NumPy, Pillow or fonts are unavailable. GPU inference and live SSH require separate checks on your own host.

## Acknowledgments and license

The renderer adapters build on [R³ Video Agent](https://github.com/NJU-PCALab/R3-Video-Agent). [Math-RSI](https://github.com/lisresearchgroup/math-rsi) informed the separation between task execution and method review. [Shuohao Skills](https://github.com/eternityspring/shuohao-skills) and [Drama Skills](https://github.com/zenstory-ai/drama-skills) informed the writing and staging guides. See [design notes](DESIGN.md) for additional references.

The code is available under the [MIT License](LICENSE). The [renderer notice](skills/r3-film/renderer/LICENSE) is retained. Model weights, third-party runtimes and creative assets are subject to their respective terms.

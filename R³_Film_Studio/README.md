# R³ Film Studio

Turn a story brief or a screenplay into a short film with dialogue, sound and editable cuts. R³ plans the story, prepares visual and voice references, directs each clip, and reviews what the models actually produced. Film Studio lets you follow that process or take over specific decisions.

[Open the studio](#open-the-studio) · [Configure local models](docs/runtime.md) · [How it works](#how-production-works) · [Run the checks](#run-the-checks)

![Film Studio home screen with a lighthouse story in the brief field](docs/studio.png)

> A lighthouse keeper sees two short flashes and one long flash from a boat in the storm. She knows the signal. Her father taught it to her.

The screenshots follow this fictional brief. In automatic mode, the Agent decides how to introduce the signal. In step-by-step mode, you can ask for a specific reveal, such as showing the flashes before cutting to the keeper’s reaction.

**What you need.** The browser UI runs on a local service. Preparing a draft needs no API key or GPU. Rendering needs configured local workers, an eligible NVIDIA GPU and cloud model credentials. The default GPU check waits for at least 79,000 MiB free with no other compute process. The [runtime guide](docs/runtime.md) lists the models and installation requirements.

## Choose how to make a film

| Workflow | What you control | What the Agent does |
| --- | --- | --- |
| Automatic | Give a brief, choose a duration and frame shape, and optionally select a pitch or a take. | Writes, plans, prepares assets, renders, reviews and assembles the film. |
| Automatic with full preflight | Enable the extra check before starting. | Prepares assets and voice auditions, then checks shot plans, speaker bindings and compiled requests across the film. Passing the checks starts filming automatically. |
| Step by step | Edit instructions, review the screenplay and storyboard, and approve the images before filming. | Tracks dependencies between stages and passes the approved materials to the video pipeline. |

The interface is in Chinese. Select **新建制作** to create a project. Use **自动制作** for automatic production or **分步制作** for approvals between stages. The full preflight option **全片剧本及资产预检** belongs to automatic production. It can use GPU time and paid model calls before the first film clip.

The studio accepts landscape and portrait projects with target lengths of 30–600 seconds. Actual runtime depends on the selected takes and edit points.

### Automatic production

Choose **新建制作 → 自动制作**, enter the title and brief, then pick a frame shape, target duration and providers. Save the draft with **保存草稿**. Starting production is a separate action. Keep automatic selection enabled to let R³ choose the pitch and takes. Manual selection pauses the run for your decision.

<details>
<summary>View the production form with full preflight enabled</summary>

![Automatic mode with duration, casting, provider choices and the optional full preflight](docs/automatic.png)

</details>

### Step-by-step production

Choose **分步制作**, enter a brief and select **建立分步项目**. You can replace the default instructions at each stage. For the lighthouse example, ask the screenwriter to let the sound of the storm interrupt the radio. On the storyboard, check that the viewer sees the signal before the keeper reacts.

![The four production stages with a custom screenplay instruction and original brief side by side](docs/staged.png)

Review and approve the screenplay, storyboard and reference images in order. You can regenerate an individual image. Changing an upstream decision can invalidate a downstream approval. Review the affected stages again before handing the approved material to video production.

### Review and edit

Use **制作队列** to follow production and respond to selection requests. Open a finished film in **影片库**. In **剪辑室**, create a rough cut, adjust the trim points, reorder clips and undo edits. Export a new cut to compare it with an earlier one. The original takes stay intact.

## How production works

The story director decides what the audience needs to learn in each scene and groups actions into clips. The shooting director then decides how to cover each clip. A reaction can motivate a cut, while a continuous action can stay in a single shot. The request compiler binds people, props, camera instructions, dialogue and timing to the selected references.

After each take, the Agent compares the plan with frames and sound from the generated video. It checks character continuity, visible actions, spoken words, speaker identity and audiovisual alignment. Three operations use that feedback.

| Operation | Decision |
| --- | --- |
| **Revise** | Change the current clip's instructions, references or timing and request another take when warranted. |
| **Replan** | Adjust the remaining story to account for what happened on screen. Keep the selected sequence intact. |
| **Remember** | Record the issue, intervention and observed result so later decisions in the same story can use that evidence. |

The asset registry distinguishes identity, appearance, pose, prop state and viewpoint. The Agent can reuse compatible references when an optional image misses a detail. The production workspace stores requests, receipts, decisions and checkpoints so an interrupted job can resume. An uncertain provider response may require reconciliation before another request.

**Where preflight can stop.** The compiler checks that each speaker, voice and character appearance matches the clip plan. A clip that calls for one appearance but supplies a reference for a different one can stop at this check. Inspect the scene’s visible cast, continuity references and appearance assignments together. A successful preflight checks the requests. Only the rendered take can show whether a camera cut, action or spoken line worked.

## Open the studio

Use Linux with Python 3.11 or later, FFmpeg and FFprobe. Start in the root of [R³ Video Agent](../README.md). Run all subsequent Studio commands inside `R³_Film_Studio`. The command-line harness in the parent directory has its own installation instructions.

The upstream [MiniMax H3 prompt guide](https://github.com/MiniMax-AI/MiniMax-H3/blob/199b7d0e1fd95e7b3eafa8c15eca692534142427/skills/h3-prompt-writing/references/ref-en.txt) is installed separately. Review the [MiniMax H3 terms](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) before using it. If you already have the pinned guide, copy it to `agent/resources/ref-en.txt` in place of the download. Startup verifies its SHA-256 digest.

```sh
cd "R³_Film_Studio"
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -p agent/resources
curl -fL https://raw.githubusercontent.com/MiniMax-AI/MiniMax-H3/199b7d0e1fd95e7b3eafa8c15eca692534142427/skills/h3-prompt-writing/references/ref-en.txt -o agent/resources/ref-en.txt
python -B manifest.py
export FILM_STUDIO_DATA="$HOME/.r3-film-studio"
sh start.sh
```

In a second terminal, print the private address and open it in a browser on the same host. Use the same data directory and port in both terminals if you changed them.

```sh
printf 'http://127.0.0.1:%s/%s/\n' "${FILM_STUDIO_PORT:-7860}" "$(cat "${FILM_STUDIO_DATA:-$HOME/.r3-film-studio}/access")"
```

**Before rendering**, follow the [local runtime guide](docs/runtime.md). Model weights and GPU environments are separate installations. The studio and Agent use the same private runtime configuration.

## Choose providers

![Provider selector with a Qwen model ID and an empty API key field](docs/providers.png)

Open **模型与 API Key**, select a provider, enter a model ID and your own key, and save. Set the writing and casting providers independently on the project form. Saving a key does not send a request or check your quota.

| Role | Supported choices |
| --- | --- |
| Screenwriting, storyboarding and casting | Gemini, Doubao, GLM, DeepSeek, Qwen, OpenAI |
| Visual review | Doubao or Gemini |
| Audiovisual review | Gemini |
| Image, video and voice generation | Local model workers |

Gemini is required for audiovisual review. Choosing Gemini for all cloud roles lets you use one provider account. Choose a model with suitable context length, structured outputs and media support for the role.

**Data boundaries.** This is a single-operator, loopback-only service. Anyone with the private URL and access to the service can operate the studio. Keep the address and data directory private. Keys are stored in owner-only files, unencrypted at rest. The browser can retain drafts. Cloud providers receive the text and media needed for their assigned tasks, including images, audio and video for review. Use material you are authorized to share.

## Run the checks

```sh
python -B manifest.py
python -B -m unittest discover -s tests
```

Once the guide and Python dependencies are installed, the offline suite tests routing with simulated provider responses, project isolation, launch configuration, the handoff to H3, and a real FFmpeg edit using temporary test media. It needs no provider keys or GPU. Run the model checks in the [runtime guide](docs/runtime.md) separately.

| Directory | Contents |
| --- | --- |
| [agent/lite](agent/lite) | Planning, direction, reference selection, review, recovery and assembly |
| [agent/tools](agent/tools) | Speech analysis and audio workers |
| [studio](studio) | Local service, project controls, browser interface and editor |
| [workers](workers) | Image and video inference adapters |
| [config](config) | Production policies and an example runtime configuration |
| [tests](tests) | Isolated offline checks |

## License

The project code is distributed under the [MIT License](LICENSE). External models, adapters, software and services retain their own terms.

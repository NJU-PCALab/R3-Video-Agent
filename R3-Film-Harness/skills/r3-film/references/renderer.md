# Set up a GPU renderer

Planning and editing can stay on a laptop. Run these steps on a Linux GPU host that you control. For a separate client, follow [SSH setup](remote.md) after verifying the renderer locally. The harness launches a short-lived worker for each request and does not install packages or fetch weights while it renders.

## Prepare the host

Use a CUDA-enabled PyTorch build compatible with your GPU and driver. Ensure the GPU supports the BF16 computation used by these workers. Make FFmpeg, FFprobe and `nvidia-smi` available on the controller's `PATH`. Use separate Python environments for the image and video workers. Model memory use depends on dimensions, reference count, clip length and attention backend. Measure a pilot before committing a film.

| Worker | Required model and runtime |
| --- | --- |
| Reference images and edits | [Qwen Image 2.1](https://huggingface.co/Qwen/Qwen-Image-2.1), PyTorch, a [Diffusers](https://github.com/huggingface/diffusers) build exposing `QwenImage21Pipeline`, Transformers, Accelerate, NumPy and Pillow. The optional age conditioning helper also uses OpenCV. |
| Native video and audio | [MiniMax H3](https://huggingface.co/MiniMaxAI/MiniMax-H3) Ref2VA, [Pika H3 Flex](https://huggingface.co/Pika-Labs/Pika-H3-Flex) Ref2VA adapter and a compatible [DiffSynth-Studio](https://github.com/modelscope/DiffSynth-Studio) checkout. Install the checkout's dependencies along with PyTorch, NumPy, Pillow, Safetensors, SoundFile, PyAV, ImageIO and its FFmpeg backend. |
| Optional blind speech review | Local Whisper weights, CPU PyTorch, Transformers, SoundFile and Silero VAD. The speech worker receives a 16 kHz mono audio excerpt without the screenplay. |

Download only the components you need, subject to each provider's terms. With the Hugging Face CLI installed in a download environment, an example layout is

```sh
MODELS="$HOME/r3-models"
mkdir -p "$MODELS"
hf download Qwen/Qwen-Image-2.1 --local-dir "$MODELS/Qwen-Image-2.1"
hf download MiniMaxAI/MiniMax-H3 --include 'Ref2VA/*' --local-dir "$MODELS/MiniMax-H3"
hf download Pika-Labs/Pika-H3-Flex ref2va/adapter.safetensors --local-dir "$MODELS/Pika-H3-Flex"
```

Keep the original files, including tokenizer and processor data. The Qwen model index must declare `QwenImage21Pipeline`. The video worker expects this structure, with the transformer directory resolving under `Ref2VA`.

```text
MiniMax-H3/Ref2VA/
├── transformer/model-*.safetensors
├── text_encoder/model-*.safetensors
├── video_vae/source/model.safetensors
├── audio_vae/model.safetensors
└── processor/
Pika-H3-Flex/ref2va/adapter.safetensors
```

The Pika worker checks the [expected adapter digest](../renderer/scripts/h3_pika.py) at load time. A mismatched adapter or a different H3 architecture requires a compatible model package. Keep the checksum check enabled.

## Check the worker environments

Use your image interpreter for the first command and your video interpreter for the second. Install an H3-capable DiffSynth checkout into the video environment, for example with `python -m pip install -e /path/to/DiffSynth-Studio`. The adapter calls pipeline internals, so a package name alone does not establish compatibility.

```sh
python -c 'from diffusers import QwenImage21Pipeline; import torch, accelerate, PIL'
python -c 'from diffsynth.pipelines.minimax_h3_audio_video import MiniMaxH3Pipeline, ModelConfig; from diffsynth.utils.data.audio_video import write_video_audio; from diffsynth.core.attention import attention; import torch, soundfile, safetensors'
```

## Create a private profile

From the repository root, copy the [runtime template](../assets/runtime.example.json) once. The command preserves an existing file.

```sh
SKILL="$PWD/skills/r3-film"
F="$SKILL/scripts/film.py"
mkdir -p "$HOME/.config/r3-film"
export R3_RUNTIME="$HOME/.config/r3-film/local.json"
test -e "$R3_RUNTIME" || cp "$SKILL/assets/runtime.example.json" "$R3_RUNTIME"
```

Edit that file. Use absolute paths. JSON does not expand shell variables. Set both interpreter paths, the image directory, the DiffSynth project root, the Ref2VA directory and the adapter file. Use a dedicated writable `locks` directory shared by all processes using the same GPUs. The default is a directory named `locks` beside the profile.

- Keep the example's dimensions or use multiples of 32. `ref_image_short_edge` is optional. Increasing it consumes memory.
- `video.attention_backend` accepts `auto`, `torch_sdpa`, `flash_attn` or `flash_attn_3`. Explicit FlashAttention choices require the corresponding implementation.
- Optional `speech` fields are `asr_python`, `asr_model_path` and `language` (`chinese`, `english` or `auto`). Leave this section out when speech review is unavailable.
- Configuration lookup uses `R3_RUNTIME` if set, then `~/.config/r3-film/local.json`, then `runtime.json` or `local.json` in `FILM_STUDIO_DATA` (default `~/.r3-film-studio`). Set an explicit profile to isolate the renderer from other installations. Keep credentials out of these files. Only use a profile you control.

## Verify before spending GPU time

```sh
D="$HOME/films/courier-pilot"
python3 -B "$F" "$D" doctor
```

`doctor` checks file layout, worker scripts and required tools. It does not run inference, inspect VRAM, import the worker dependencies or verify model bytes. An unavailable or malformed profile returns exit code 2. Planning works independently.

When rendering is authorized, use the [pilot sequence](run.md#bring-the-plan-to-the-model) on a freshly initialized project. Start with the actual images, bind the prompt with `prepare`, then inspect `cycle preview`. Render one short clip and verify the native picture and sound before scaling up. The harness uses Ref2VA with the six-step Pika adapter. A shot composition reference supplies visual guidance and does not guarantee an exact start or end frame.

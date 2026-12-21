# Local runtime setup

## Host

Use Linux with Python 3.11 or later, FFmpeg and FFprobe in the same directory on PATH, and a working NVIDIA driver. The editor needs FFmpeg with H.264 encoding, AAC and the standard filter set. Production uses Linux process identities, file locks, CUDA and FlashAttention 3. The current GPU admission check waits for an idle device with at least 79,000 MiB free. Choose physical GPU 0 or 1. Reserve sufficient CPU memory for model offload and disk space for candidates, references and finished media.

The Python environment in the [quick start](../README.md#open-the-studio) runs the studio. Each worker has an explicit interpreter path so its dependencies can be installed in a separate environment.

## Prepare the workers

Obtain compatible weights and worker packages from their publishers. Install CUDA-compatible PyTorch in the GPU environments and install each model's runtime dependencies there. Configure absolute paths on the machine running Film Studio. The example file contains placeholders and adapter digests. No credentials belong in this file.

| Configuration | Runtime and model layout |
| --- | --- |
| `image` | A Diffusers build exposing `QwenImage21Pipeline`, PyTorch, Pillow, NumPy, OpenCV and Accelerate. Point `model_path` at a local Qwen Image pipeline containing `model_index.json` and the model components. |
| `video` | A MiniMax H3 compatible DiffSynth Studio checkout, PyTorch, FlashAttention 3, NumPy, Pillow, safetensors, SoundFile and ImageIO with video support. Set `diffsynth_project` to the checkout or a project with the checkout under `vendor/DiffSynth-Studio`. The pipeline must expose `diffsynth.pipelines.minimax_h3_audio_video.MiniMaxH3Pipeline`. |
| `speech` | A CPU-capable PyTorch environment with Transformers, Silero VAD and SoundFile. Supply a local multilingual Whisper directory containing `model.safetensors`, configuration, tokenizer and processor files. |
| `audio` | Install Qwen TTS, SoundFile and the ACE-Step runtime. Use local VoiceDesign and Base checkpoints for `voice_design` and `voice_clone`. Set `music_source` to the ACE-Step source root and `models.music` to the checkpoint directory containing the turbo model, VAE and embedding weights. |

H3 creates portrait-conditioned voice references. The audio readiness probe separately runs voice design, cloning and instrumental synthesis. It requires all three local audio components even when the final edit uses only native audio.

Each H3 weight directory needs the following components.

```text
transformer/model-*.safetensors
text_encoder/model-*.safetensors
processor/
video_vae/source/model.safetensors
audio_vae/model.safetensors
```

Set `ref2va_weights` and `fl2va_weights` separately. Use the exact adapters named by [the Pika loader](../workers/scripts/h3_pika.py) and [the PDD loader](../workers/scripts/h3_pdd.py). The loaders provide the public repository IDs, filenames and expected SHA-256 digests. Visual references use the Pika adapter. Audio-only references use the Ref2VA PDD adapter. First-frame, endpoint and text-only generation use the FL2VA PDD adapter. The worker chooses its sampling schedule from the request.

## Configure and verify

Stop the local studio before changing its runtime. Activate the studio environment in the checkout.

```sh
umask 077
export FILM_STUDIO_DATA="$HOME/.r3-film-studio"
export FILM_STUDIO_GPU=0
mkdir -p "$FILM_STUDIO_DATA"
test -f "$FILM_STUDIO_DATA/local.json" || cp config/local.example.json "$FILM_STUDIO_DATA/local.json"
```

Edit the private copy. Replace all placeholder paths, including the separate interpreter for each worker. Preserve the expected checksums and model settings.

```sh
python -B configure.py "$FILM_STUDIO_DATA/local.json"
python -B agent/tools/probe_audio_runtime.py --config "$FILM_STUDIO_DATA/runtime.json"
sh start.sh
```

Configuration checks the local paths and adapter digests. The audio probe runs real local inference and saves its evidence in the private directory. It does not invoke a cloud provider. Probe only when the GPU is free. Keep the same GPU setting for configuration and startup. Reconfigure and run the probe if you change devices.

Open the [private address](../README.md#open-the-studio) and set up providers. A remote operator can forward the studio's loopback port through a private SSH tunnel and open the same loopback address locally. Keep the server bound to loopback.

## Operating notes

- Use a dedicated data directory outside the checkout, owned by the current account with mode `0700`. It holds credentials, project inputs, generated media, checkpoints and edit exports. Exclude it from publication and shared backups.
- A successful local probe checks the audio stack. The first production job also checks the active device, reference paths and provider configuration. Rendering uses the selected cloud services and can incur charges.
- The Agent copies its source into each new job workspace. If you intentionally modify Agent files, review the changes, run `python -B manifest.py --write` and rerun the offline tests before creating another job.
- If the studio reports that a model call has an uncertain result, inspect the provider's receipt before submitting another job. Keep the original workspace intact for recovery.

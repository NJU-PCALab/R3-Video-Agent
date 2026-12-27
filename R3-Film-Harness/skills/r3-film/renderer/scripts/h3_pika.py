"""Pika H3 Flex Ref2VA on the pinned DiffSynth H3 production pipeline.

Uses Pika's published rank-128 adapter and six-step re-noising schedule.
DiffSynth retains its own media encoders, tokenizer and fused attention.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
from types import MethodType

import torch

from h3_pdd import (
    AdditiveLoRA,
    _dataward_model_fn,
    _mixed_adaln,
    _mixed_embed,
    _read_header,
    _restore_fp32,
    validate_base_partition,
)

REPO = "Pika-Labs/Pika-H3-Flex"
FILENAME = "ref2va/adapter.safetensors"
SHA256 = "eef684ba1258f0cdbbbda6128188ad2688417f2eb17ff875375e74a32b6d61b5"
KNOTS = (1000, 750, 500, 250, 100, 40, 0)
STEPS = len(KNOTS) - 1
RANK = 128


def _video_noise(shape, device, generator):
    batch, channels, frames, height, width = shape
    value = torch.randn((batch, frames, channels, height, width),
                        device=device, dtype=torch.float32, generator=generator)
    return value.transpose(1, 2).contiguous()


def _audio_noise(shape, device, generator):
    channels, features, times = shape
    value = torch.randn((times, channels, features), device=device,
                        dtype=torch.float32, generator=generator)
    return value.permute(1, 2, 0).contiguous()


class PikaRenoiseScheduler:
    """Pika's float32 clean prediction and re-noising using DiffSynth's signed velocity."""

    def __init__(self, *, shift, draw_noise):
        if shift not in (12.0, 3.0):
            raise ValueError("Pika H3 Flex requires video shift 12 and audio shift 3")
        self.shift = shift
        self.draw_noise = draw_noise
        self.training = False
        self.set_timesteps()

    def set_timesteps(self, num_inference_steps=STEPS, denoising_strength=1.0,
                      training=False, shift=None):
        if (num_inference_steps != STEPS or denoising_strength != 1.0 or training
                or shift not in (None, self.shift)):
            raise ValueError("Pika H3 Flex requires the released full six-step schedule")
        base = torch.tensor(KNOTS, dtype=torch.float64) / 1000.0
        self.sigmas = (self.shift * base / (1.0 + (self.shift - 1.0) * base)).float()
        self.timesteps = 1.0 - self.sigmas[:-1]
        self._index = 0

    def step(self, model_output, timestep, sample):
        index = self._index
        if index >= STEPS or float(timestep) != self.timesteps[index].item():
            raise ValueError("Pika H3 Flex scheduler received an out-of-order timestep")
        sigma, next_sigma = self.sigmas[index:index + 2].to(sample.device)
        # DiffSynth's model_fn returns the negated H3 data-ward velocity.
        clean = sample.float() - sigma * model_output.float()
        if index < STEPS - 1:
            noise = self.draw_noise(sample.shape, sample.device)
            clean = (1.0 - next_sigma) * clean + next_sigma * noise
        self._index += 1
        return clean


def _maps(dit):
    """Describe mappings from Pika PEFT leaves to DiffSynth's fused linears."""
    groups = [(f"transformer_blocks.{i}", block) for i, block in enumerate(dit.blocks)]
    groups.extend((f"token_refiner.refiner_blocks.{i}", block)
                  for i, block in enumerate(dit.token_refiner.blocks))
    for prefix, block in groups:
        yield (block.attn, "qkv_proj", [f"{prefix}.attn.to_{v}" for v in "qkv"],
               block.attn.num_heads, False)
        yield block.attn, "out_proj", [f"{prefix}.attn.to_out.0"], None, False
        yield block.mlp, "fc1", [f"{prefix}.ff.net.0.proj"], None, True
        yield block.mlp, "fc2", [f"{prefix}.ff.net.2"], None, False


def _canonical_key(key):
    # The inference package exports full model parameter names. Accept the
    # standard PEFT forms that add a partition prefix / explicit adapter name.
    for prefix in ("base_model.model.", "transformer_ref.", "transformer."):
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    match = re.fullmatch(r"(.+)\.lora_([AB])(?:\.default)?\.weight", key)
    if match is None:
        raise ValueError(f"Unrecognized Pika H3 Flex adapter tensor: {key}")
    return match.groups()


def _adapter_keys(header, mappings):
    expected = {}
    for owner, attr, names, heads, _ in mappings:
        linear = getattr(owner, attr)
        output, inputs = linear.weight.shape
        if heads is not None:
            if output % (len(names) * heads):
                raise ValueError("Pika H3 Flex QKV projection must contain whole heads")
            output //= len(names)
        for name in names:
            expected[name, "A"] = (RANK, inputs)
            expected[name, "B"] = (output, RANK)
    actual = {}
    for key, row in header.items():
        if key == "__metadata__":
            continue
        canonical = _canonical_key(key)
        if (canonical in actual or canonical not in expected or row["dtype"] != "F32"
                or tuple(row["shape"]) != expected[canonical]):
            raise ValueError(f"Pika H3 Flex tensor dtype, shape, or identity mismatch: {key}")
        actual[canonical] = key
    missing = set(expected) - set(actual)
    if missing:
        raise ValueError(f"Pika H3 Flex adapter missing tensors: {sorted(missing)[:3]}")
    return actual


def _restore_output_heads(dit, base):
    """Keep the base checkpoint's video and audio velocity heads in FP32."""
    from safetensors import safe_open

    heads = ("video_out", "audio_out")
    required = {f"final_layer.{name}.{part}" for name in heads for part in ("weight", "bias")}
    found = {}
    for shard in sorted(base.glob("model-*.safetensors")):
        for source, tensor in _read_header(shard).items():
            key = source.removeprefix("model.diffusion_model.")
            if key not in required:
                continue
            if key in found or tensor["dtype"] != "F32":
                raise ValueError(f"Invalid original H3 FP32 output tensor: {key}")
            found[key] = shard, source
    if set(found) != required:
        raise ValueError(f"Missing original H3 FP32 heads: {sorted(required - set(found))}")

    for name in heads:
        module = getattr(dit.final_layer, name)
        if getattr(module, "disk_offload", False):
            raise ValueError("Pika H3 Flex requires CPU-resident base heads")
        module.to(device="cpu", dtype=torch.float32)
        for attr in ("offload_dtype", "onload_dtype", "preparing_dtype", "computation_dtype"):
            if hasattr(module, attr):
                setattr(module, attr, torch.float32)
        if hasattr(module, "state"):
            module.state = 0
        for part in ("weight", "bias"):
            shard, source = found[f"final_layer.{name}.{part}"]
            with safe_open(str(shard), framework="pt", device="cpu") as handle:
                value = handle.get_tensor(source)
                parameter = getattr(module, part)
                if value.shape != parameter.shape:
                    raise ValueError(f"Invalid original H3 output tensor shape: {source}")
                with torch.no_grad():
                    parameter.copy_(value)
        module.register_forward_pre_hook(_fp32_head_input)
    return {key: {"shard": shard.name, "source_key": source, "dtype": "float32"}
            for key, (shard, source) in found.items()}


def _fp32_head_input(module, args):
    return (args[0].float(),)


def _require_unit(pipe, name):
    units = [unit for unit in pipe.units if type(unit).__name__ == name]
    if len(units) != 1:
        raise ValueError(f"Unsupported DiffSynth H3 pipeline, expected one {name}")
    return units[0]


def _install_noise_hooks(pipe, seed, noise_unit, reference_unit, patchify_video):
    device = torch.device(pipe.device)
    rng_step = torch.Generator(device=device).manual_seed(seed + 1)
    rng_ref = torch.Generator(device=device).manual_seed(seed + 7919)

    def initialize(unit, pipe, seed, num_frames, height, width, rand_device):
        initial = torch.Generator(device=device).manual_seed(seed)
        rng_step.manual_seed(seed + 1)
        rng_ref.manual_seed(seed + 7919)
        frame_tokens = ((num_frames - 5) // 17) * 5 + 2
        video_shape = (1, 24, frame_tokens, height // 16, width // 16)
        audio_shape = (2, 32, round(num_frames / 24.0 * 40.0))
        return {"video_latents": _video_noise(video_shape, device, initial),
                "audio_latents": _audio_noise(audio_shape, device, initial)}

    def references(unit, pipe, references, seed, video_latents, num_frames,
                   ref_image_short_edge, ref_video_short_edge, ref_video_max_pixels):
        if not references or not any(row["type"] in ("image", "video", "video_audio") for row in references):
            raise ValueError("Pika H3 Flex Ref2VA requires at least one visual reference")
        pipe.load_models_to_device(unit.onload_model_names)
        blocks = [unit._build_block(pipe, ref, num_frames, ref_image_short_edge,
                                    ref_video_short_edge, ref_video_max_pixels) for ref in references]
        visual, audio = [], []
        for block in blocks:
            if "visual_clean" in block:
                clean = block.pop("visual_clean").to(device=device, dtype=torch.float32)
                shape = (1, 24, block["latent_t"], block["latent_h"], block["latent_w"])
                noise = patchify_video(_video_noise(shape, device, rng_ref))
                level = pipe.imgvid_cond_noise_aug
                visual.append(level * clean + (1 - level) * noise)
            if "audio_clean" in block:
                audio.append(block.pop("audio_clean").to(device=device, dtype=torch.float32))
        return {"ref_blocks": blocks, "ref_visual_anchor": torch.cat(visual),
                "ref_audio_anchor": torch.cat(audio) if audio else None}

    noise_unit.process = MethodType(initialize, noise_unit)
    reference_unit.process = MethodType(references, reference_unit)
    pipe.scheduler = PikaRenoiseScheduler(
        shift=12.0, draw_noise=lambda shape, device: _video_noise(shape, device, rng_step))
    pipe.scheduler_audio = PikaRenoiseScheduler(
        shift=3.0, draw_noise=lambda shape, device: _audio_noise(shape, device, rng_step))


def install_pika(pipe, path, *, base_weights, seed, expected_sha256):
    """Install the published Ref2VA adapter before exact AdaLN caching."""
    checkpoint = Path(path).expanduser().resolve(strict=True)
    if expected_sha256 != SHA256:
        raise ValueError("Expected SHA256 is not the pinned Pika H3 Flex Ref2VA release")
    hasher = hashlib.sha256()
    with checkpoint.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            hasher.update(chunk)
    digest = hasher.hexdigest()
    if digest != SHA256:
        raise ValueError("Pika H3 Flex Ref2VA adapter SHA256 mismatch")
    if any(getattr(pipe, marker, False)
           for marker in ("_h3_pika_installed", "_h3_pdd_installed", "_h3_adaln_exact_enabled")):
        raise ValueError("Pika H3 Flex requires one untouched H3 pipeline before exact caching")
    base = validate_base_partition(base_weights, "ref2va")
    dit = pipe.dit
    if dit.training or len(dit.blocks) != 50 or len(dit.token_refiner.blocks) != 2 or dit.hidden_size != 5376:
        raise ValueError("Pika H3 Flex requires the eval-mode 50-layer/2-refiner H3 architecture")
    noise_unit = _require_unit(pipe, "MiniMaxH3Unit_NoiseInitializer")
    reference_unit = _require_unit(pipe, "MiniMaxH3Unit_ReferenceEncoder")
    model_fn = _dataward_model_fn(pipe.model_fn)
    mappings = list(_maps(dit))
    for owner, attr, _, _, _ in mappings:
        linear = getattr(owner, attr)
        if (linear.weight.device.type != "cpu" or linear.weight.dtype != torch.bfloat16
                or getattr(linear, "disk_offload", False) or getattr(linear, "lora_A_weights", [])):
            raise ValueError("Pika H3 Flex requires unmodified BF16 base linears on CPU")
    keys = _adapter_keys(_read_header(checkpoint), mappings)
    restored = {**_restore_fp32(dit, base), **_restore_output_heads(dit, base)}

    from safetensors import safe_open

    with safe_open(str(checkpoint), framework="pt", device="cpu") as handle:
        for owner, attr, names, heads, swap in mappings:
            pairs = [tuple(handle.get_tensor(keys[name, suffix]).to(torch.bfloat16) for suffix in "AB")
                     for name in names]
            # AdditiveLoRA's alpha/rank multiplier is 1 for both PDD and Pika.
            setattr(owner, attr, AdditiveLoRA(getattr(owner, attr), pairs, heads=heads, swap=swap))
    dit._embed = MethodType(_mixed_embed, dit)
    for projection in [b.adaln_proj for b in dit.blocks] + [dit.final_layer.adaln_proj]:
        projection.forward = MethodType(_mixed_adaln, projection)
    _install_noise_hooks(pipe, seed, noise_unit, reference_unit, model_fn.__globals__["patchify_video"])

    def forward(**inputs):
        if (inputs.get("dit") is not dit or inputs.get("cfg_scale", 1.0) != 1.0
                or inputs.get("ref_visual_anchor") is None
                or any(inputs.get(key) is not None for key in (
                    "control_rows", "controlnet", "input_latents_video",
                    "input_latents_audio", "keyframe_cond_anchor"))):
            raise ValueError("Pika H3 Flex requires Ref2VA at CFG 1 without retake or ControlNet")
        return model_fn(**inputs)

    pipe.model_fn = forward
    pipe._h3_timestep_convention = "dataward"
    pipe._h3_time_embedding_dtype = torch.float32
    pipe._h3_pika_installed = True
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = True
    return {"profile": "pika6", "nfe": STEPS,
            "adapter_repository": REPO,
            "published_adapter_filename": FILENAME, "adapter_variant": "ref2va",
            "checkpoint": str(checkpoint), "checkpoint_sha256": digest,

            "lora_rank": RANK, "lora_alpha": RANK, "tensors": len(keys),
            "sampling": {"method": "renoise", "knots": list(KNOTS),
                         "video_shift": 12.0, "audio_shift": 3.0},
            "latent_arithmetic": "float32", "reference_augmentation": "float32",
            "encoder_backbone": "diffsynth", "fp32_restored": restored}

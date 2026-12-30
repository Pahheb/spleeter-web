# Stem Fission

This optional separator uses Meta's [official Python implementation](https://github.com/facebookresearch/stem-fission/tree/68b464ecb92f6d6b60747e52a46279b77e401db5), [released weights](https://huggingface.co/facebook/stem-fission/tree/42d524af9997186360cc6a5dcc227c6100ac178a) and PupuM2D-derived encoders. See the [MIT notices](stem-fission-LICENSE.txt) and [paper](https://arxiv.org/abs/2612.27694). The paper's results cannot establish local performance or the quality of Small.

## Choose a model

| Model | Input | Presets | Default |
| --- | --- | --- | --- |
| Small | Song | Medium, Highest | Medium |
| Large | Song | Medium, High, Highest | Highest |
| Dereverb | Isolated vocals | Medium, Highest | Highest |

Open a static or dynamic mix, choose Stem Fission and select a variant. Static mixes keep the checked parts. Dynamic mixes supply all four channels. Small estimates drums, bass, other and vocals jointly even for a single checked part. Large can skip whole networks for a static selection. Its Other channel needs all three estimates and subtracts their sum from the original stereo mixture. Cached predictions can satisfy any or all of these dependencies.

For Dereverb open **Create dynamic mix**, choose Stem Fission and select **Dereverb**. Pick a completed vocal stem from a dynamic mix or a completed static mix containing just vocals. Alternatively, upload an isolated recording as a track and explicitly select that recording in the vocal input list. Do not select a full song. The worker reads the chosen file, including any previous lossy encoding. It never rerenders the parent. Deleting the parent mix is blocked while processing is unfinished. The new result offers separate dry vocals and residual reverb, with normal mixer controls, downloads and export.

WAV uses FP32, FLAC uses 24-bit PCM, and MP3 supports 192, 256 and 320 kbps. A common gain prevents over-range PCM when encoding bounded formats. Compare raw predictions or WAV for numerical tests.

## Deploy an isolated build

Follow [self-hosting](self-hosted.md) and [ROCm setup](rocm.md) first. Use a distinct project and image tag for each trial. The local launcher includes DeFormer, whose separate [terms](deformer.md) apply. The optional overlay can also be added last to a compatible local build without DeFormer.

```bash
export SPL_PROJECT=spleeter-fission-trial LOCAL_TAG="sf-$(git rev-parse --short HEAD)"
export SPL_DATA_DIR="$HOME/.local/share/$SPL_PROJECT"
export NGINX_PORT=127.0.0.1:18582 NGINX_PORT_SSL=127.0.0.1:18583
export ROCM_RENDER_DEVICE=/dev/dri/renderD128 ROCM_ARCH=gfx1103 SEPARATION_DEVICE=rocm
export SPL_STEM_FISSION=1 SPL_PERFORMANCE=1 STEM_FISSION_PACE=1
export NATIVE_CACHE_DIR=/var/cache/separation/native NATIVE_CACHE_MIB=4096
scripts/local-compose init
scripts/local-compose rocm build api celery-slow frontend nginx
scripts/local-compose rocm up -d --no-build --pull never
```

Check the actual render node and target before using these example values. Use the same environment for subsequent commands. For CPU or NVIDIA deployments select `cpu` or `cuda` in the launcher and set the matching device. The API reads worker capabilities from the persistent queue. Check `GET /api/models/` after the slow worker has registered. If the family is missing, check both containers' enable flags and the slow worker log. The worker probe uses a short-lived interpreter. Only the inference child owns model allocations.

- ROCm uses the worker's existing AMD Torch and TorchAudio wheels. Other images install a separate Python 3.11 child environment at `/opt/fission` with Torch and TorchAudio 2.11.0 from the CPU or cu128 index. No new queue or GPU slot is added.
- The pinned distribution declares TorchCodec 1.0 or later. This integration deliberately installs without transitive dependencies and uses FFmpeg and the waveform API. General file decoding through the upstream CLI is outside this installation. A packaging check may report the omitted CLI dependency.
- Use `STEM_FISSION_DEVICE` to override the normal device policy. An explicitly requested accelerator fails visibly on an unavailable runtime. The application offers BF16 when the GPU runtime reports support, otherwise FP32. FP32 remains selectable. The deployed precision is checked on loaded model parameters. FFT, complex reconstruction and overlap accumulation retain upstream precision. FP16 is a benchmark option only.
- On ROCm the adapter splits independent layer batches and spectral frames while retaining every key, every attention mask, and the complete sequence. Spatial convolutions retain one input frame on either side of each tile. PyTorch selects native SDPA kernels. This path does not install custom CUDA kernels.
- `STEM_FISSION_PACE=1` synchronizes and spaces GPU operations on ROCm. It slows execution and does not monitor temperatures or guarantee thermal safety. The developer preview uses it. Monitor the machine independently and begin with a short clip.

### Files and offline use

The slow worker provisions verified files in its private `fission-weights` volume, under `/var/lib/spleeter/stem-fission/<revision>`. The upstream loader uses `weights_only=True`. Each file is locked, downloaded to a private partial, checked against the exact size and SHA-256, synced and renamed. Interrupted transfers can resume when the server honors ranges. Move a damaged file aside before retrying. Set `STEM_FISSION_OFFLINE=1` and recreate the worker after provisioning the selections needed offline.

| Variant | Encoder GB | Other files GB | Total GB | Upstream BF16 GPU estimate |
| --- | ---: | ---: | ---: | ---: |
| Small | 1.613 | 0.162 | 1.774 | 4 GB |
| Large, one instrument | 3.359 | 0.259 | 3.618 | 7 GB for full model |
| Large, all instruments | 3.359 | 0.778 | 4.137 | 7 GB |
| Dereverb | 3.359 | 0.276 | 3.635 | 7 GB |

Reserve 9.546 decimal GB for all eight files, plus images, checkpoints, cache, source and export space. Large shares its encoder across instrument networks. Dereverb has a different encoder checksum and selects the louder input channel for conditioning.

## Persistence and compatibility

Use the [render queue controls](render-queue.md) for all application jobs. A restart with unfinished work always requires **Resume Queue**. Individual manual pauses persist. Active inference can stop at window boundaries. Large also saves completed networks inside multi-network windows. Version 2 requests also save intermediate Large refinement passes. Older requests finish the current instrument before a cooperative stop. During a hard stop, at most one unfinished window needs repeating with intact storage. Large can reuse complete network estimates and repeat its encoder. Preprocessing, resampling, verification and encoding may repeat. Window progress advances only on a durable overlap commit. Large Highest can take longer than the worker shutdown grace period.

A window is 352,800 stereo samples at 44.1 kHz. Medium and High use stride 176,400. Highest uses 88,200. The fade is 35,280 samples. Only Large refines estimates, with one pass at Medium and three at High or Highest. Small and Large follow the original conditional edge reflection. Dereverb anchors the last window to the end of the recording. Residuals are computed after exact length and rate restoration.

The mix endpoints accept `stem_fission_small`, `stem_fission_large`, or dynamic-only `stem_fission_dereverb`. Supply `quality` in `separator_args` and `inference_precision` at the top level. Dereverb requires `input` in its arguments, using `isolated`, `dynamic/<mix UUID>` or `static/<mix UUID>` for the same track. Alternatively supply [validated numeric settings](inference-quality.md). Custom stride and unofficial combinations are rejected.

The saved request records the effective numeric schedule, model release, weight identities and dependencies. The execution plan binds ordered starts to decoded samples, worker environment and model code. Incompatible state requires explicit restart. Numeric requests preserve the original schedule for each preset. Keep current defaults and the semantics of existing queued jobs.

The optional native cache stores completed, original-rate FP32 estimates keyed by source bytes, decoded PCM, model, component hashes, runtime, precision and geometry. Small is one group. Large stores instrument groups independently. Dereverb stores dry vocals. Residuals are reconstructed on demand. A partially cached render snapshots the reused estimates under its private checkpoint directory until cleanup, costing eight bytes per stereo frame per reused instrument. These files survive cache eviction. Allow up to two extra full-window stereo FP32 files for Large. The [checkpoint sizing formula](render-queue.md) applies to newly computed stems.

## Rollback

Before upgrading an existing preview, drain or pause work, save the previous image tags and back up the offline SQLite database, media and checkpoint volume together. Migration 0017 updates Django choices only. Run the new API and worker together. Never run two workers against the same library. Reverting to pre-feature images requires the matching backup if feature jobs or mixes exist. Keep the newer data intact for later recovery. For a separate trial, stop that project and restart the previous checkout with its original project, data, environment and tags. Preserve named volumes and original media.

See [validation results and limitations](performance-results.md#stem-fission-on-radeon-780m) and the [milestone log](../STEM_FISSION_PROGRESS.md).

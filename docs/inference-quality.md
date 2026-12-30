# Inference quality

Create a static or dynamic mix. Use **Reset inference settings** to restore the current model's default precision and quality. This leaves the output format, selected parts and vocal input intact. The server advertises only validated choices. An overlap slider appears when there is more than one choice. The arrow keys move one supported position.

| Model | Public overlap | Other controls | Default on validated gfx1103 |
|---|---|---|---|
| DeFormer S, M, Paper, Paper Adv | 50% | FP16 or FP32, optional LowMem | 50%, FP16. LowMem uses FP32 |
| BS-RoFormer 4, both 5-stem modes, 6 | 50% | FP16 or FP32 | 50%, FP16 |
| Demucs v4 and Fine-tuned | 25% | 0, 1, 2, 4 shifts | 25%, zero shifts, FP32 |
| Stem Fission Small | 50%, 75% | BF16 or FP32 | 50%, BF16 |
| Stem Fission Large | 50%, 75% | One or three passes at 50%, three at 75% | 75%, three passes, BF16 |
| Stem Fission Dereverb | 50%, 75% | Isolated vocal input, BF16 or FP32 | 75%, BF16 |

Existing deployment overrides still apply. The worker probes precision in an isolated process at startup. Unsupported accelerated defaults fall back to FP32 during capability selection. A saved precision that becomes unavailable on another worker stops the render with a compatibility error. Earlier jobs keep their original resolution policy. Older Demucs variants retain the existing shift input. Spleeter and legacy models have no new controls.

For long recordings the approximate number of windows relative to the default is (1 − default overlap) / (1 − selected overlap). For a 50% baseline, 25% needs about 0.67× as many windows, 37.5% needs 0.80× and 75% needs 2×. Padding and final windows can change those ratios significantly on short tracks. Encoder cost, refinement, shifts, memory pressure and cooling all affect elapsed time. More overlap may improve consistency. See the [measurements and limitations](inference-quality-results.md).

## API and compatibility

GET /api/models/ includes a quality map keyed by separator. DeFormer is additionally keyed by checkpoint. Each entry contains overlaps as fractions and default_overlap. Demucs v4 adds shifts and default_shifts. The Fission presets map gives the permitted overlap and refinement_passes pairs. The precision and stem_fission fields remain available to existing clients.

Example options for a static Large render, alongside the usual source_track and bitrate fields

```json
{
  "separator": "stem_fission_large",
  "separator_args": { "overlap": 0.5, "refinement_passes": 3 },
  "inference_precision": "bf16",
  "parts": ["bass"]
}
```

The equivalent quality value is high. Use either the preset or the numeric fields. Small and Dereverb accept overlap alone. Dereverb also requires the existing input reference. Large Other requires all three native instruments. Demucs uses random_shifts. DeFormer keeps its checkpoint, mode and optional lowmem. Explicit unsupported settings in separator_args return HTTP 400. Numeric requests are canonicalized to preserve existing mix uniqueness and filename recovery.

## Durability

The version 2 request records numeric quality and the worker profile at submission. The execution plan binds decoded audio to exact ordered windows, weights, model files, runtime and precision. No schema migration is required. Existing version 1 jobs and completed mixes retain their historical interpretation. Output changes require a fresh submission. Use Restart only to discard the current attempt and start again.

* DeFormer uses the upstream end-aligned four-second Hann schedule. BS uses a 563200-sample chunk and a 56320-sample linear fade at the current default. Old BS jobs continue to use YAML division.
* Demucs v4 stores the seed, actual offsets, transformer position draws, segment starts and ends per ensemble member and shift. Separate streams share a single ordered checkpoint index. During restore, one stream's FP32 regions are loaded at a time. Budget approximately 36 bytes per stereo frame per member per effective shift for four stems, plus shift padding, overlap tails and staging. Fine-tuned with four shifts can use 16 streams. Zero uses one unshifted stream.
* Large retains checksummed, private target and complement estimates between passes. Resuming can repeat encoding and the last unfinished pass. The displayed count advances only when the full window is durable.
* Native caching remains optional. DeFormer and BS cache FP32 predictions only. Demucs keys include weights and shift realization, so new randomly shifted jobs normally miss. Fission keeps its per-instrument groups and snapshots partial hits. Only explicitly verified default adapter revisions reuse historical keys.

After a restart the [render queue](render-queue.md) always waits for **Resume Queue** when unfinished work exists. Individual pauses survive global activation.

## Upgrade and rollback

Use the [isolated deployment guide](stem-fission.md) with a new image tag. Verify the project name and mounted volumes before stopping anything. Drain or pause preview work and back up the offline SQLite, checkpoint and media volumes as a set. Keep the prior image tags. Upgrade API, worker and frontend together. Verify the model capability response, queue activation gate and a disposable render before using the installation.

For the local trial, run from the feature checkout using the private launchers below. These launchers are outside Git.

```bash
bash ../perfdata/quality/preview ps
bash ../perfdata/quality/preview up
```

To roll back, first preserve the newer data offline. Stop the quality preview. Restore the matching offline backup into the isolated volumes if any version 2 jobs or mixes have been submitted, then start the prior build with `bash ../perfdata/fission/preview up`. Never run the two workers concurrently or point the launchers at production. The old worker cannot process version 2 jobs.

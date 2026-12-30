# Inference quality and performance report

The first campaign retains every established default. The [control guide](inference-quality.md) lists the available combinations and recovery behavior. No authorized, aligned music multitracks were identified. This run measures computation, output changes on synthetic signals and reproducibility. It cannot establish musical separation quality, perceptual equivalence or a musical Pareto frontier.

## Decisions by checkpoint

| Checkpoint | Decision and evidence |
|---|---|
| DeFormer S | Retain 50%. The guarded four-second, single-window FP16 probe reached 90°C GPU edge and was stopped. No timing from that attempt is usable. |
| DeFormer M | Retain 50%. The previous release had a thermal stop on M. No heavier run followed the new S stop. |
| DeFormer Paper and Paper Adv | Retain 50% for each. The same schedule passed structural tests. No real reduced-overlap measurements on either checkpoint. |
| BS six-stem fixed | Retain 50% across 4, both 5 and 6 outputs. Lower overlap saved time on the synthetic six-stem test but materially changed a quiet estimate near the end. |
| Demucs v4 and Fine-tuned | Retain 25% with zero shifts. Real CPU continuation matched official inference on both. Additional shifts still require separate predictions. |
| Stem Fission Small | Retain official Medium, 50%. Highest, 75%, remains available. The [previous BF16 measurement](performance-results.md#stem-fission-on-radeon-780m) supports the existing precision default. |
| Stem Fission Large | Retain official Highest, 75% and three passes. Medium at 50% and one pass is the lighter supported choice. High gives 50% and three passes. |
| Stem Fission Dereverb | Retain Highest, 75%, with 50% available. Uses a different encoder, a final end-aligned window and no refinement. |

DeFormer at 25% and 37.5% remains the first musical comparison to run on a thermally suitable system. The estimated window savings are 33.3% and 20%. Neither estimate measures render speed. All eight eighth-window fractions from 0% through 87.5% passed synthetic schedule tests. The endpoints stay experimental. The fixed BS checkpoint provides no validated alternative context or augmentation preset. The private BS augmentation trial triples the calls using channel reversal and polarity inversion.

## BS-RoFormer on Radeon 780M

An eight-second synthetic noise and sweep fixture was repeated once to make a 16-second stereo PCM16 input at 44.1 kHz. Its SHA-256 is `d6cb98c94ee36254490d43963d1cc87f2c070efcb23112d1d4ca8ffbda07e79f`. All six estimates had 705600 stereo frames and finite values. One fresh offline worker per condition, FP16, complex rotary, automatic attention, batch one, two CPU threads, paced GPU operations, no native cache or queue overhead. The order was 50%, 25%, 37.5%. There was one first call and one warm call per condition. Elapsed times include pacing. Kernel caches could already be warm.

| Overlap | Stride | Windows | First inference | Warm | Warm RTF | Load through WAV | Warm time saved |
|---|---:|---:|---:|---:|---:|---:|---:|
| 50% | 281600 | 5 | 52.31 s | 50.97 s | 3.186 | 54.53 s | — |
| 37.5% | 352000 | 4 | 42.03 s | 40.66 s | 2.541 | 44.22 s | 20.2% |
| 25% | 422400 | 3 | 32.70 s | 30.62 s | 1.913 | 34.77 s | 39.9% |

RTF is inference seconds per second of audio. The first end-to-end measurement includes model construction, decode, inference, checks and float WAV encoding. The 16-second excerpt magnifies the effects of edge padding and whole-window rounding. No full-song inference estimate follows from these numbers.

| Overlap | Peak allocated MiB | Reserved MiB | Peak host RSS MiB | Peak device-wide GTT MiB | Minimum free host MiB | Peak edge |
|---|---:|---:|---:|---:|---:|---:|
| 50% | 1405.89 | 1916 | 3555 | 2729 | 19176 | 55°C |
| 37.5% | 1405.33 | 1916 | 3409 | 2741 | 18832 | 62°C |
| 25% | 1405.33 | 1916 | 3407 | 2730 | 18922 | 62°C |

The iGPU shares physical memory with the host. Allocator, GTT and RSS measurements overlap and must never be added together. The largest observed Tctl was 72.875°C during these comparisons.

### Changes relative to the 50% predictions

RMS values are linear full-scale amplitudes. Spectral change is the relative L2 distance of 2048-frame Hann-windowed FFT magnitudes. The last columns measure the maximum adjacent-sample change in the difference signal within 10 ms of an interior candidate window start. All comparisons use raw predictions before encoding.

| Stem | Baseline RMS | Difference RMS 37.5% | Difference RMS 25% | Spectral 37.5% | Spectral 25% | Boundary 37.5% | Boundary 25% |
|---|---:|---:|---:|---:|---:|---:|---:|
| Bass | 1.79e-6 | 3.40e-7 | 4.11e-7 | .186 | .219 | 1.13e-6 | 2.19e-6 |
| Drums | 1.77e-6 | 3.68e-7 | 4.67e-7 | .162 | .206 | 2.47e-6 | 9.13e-6 |
| Other | .0653 | 5.89e-5 | 8.78e-5 | .000872 | .00145 | .000308 | .00108 |
| Vocals | 4.62e-7 | 1.15e-7 | 1.49e-7 | .226 | .314 | 1.34e-6 | 2.78e-6 |
| Guitar | 9.68e-7 | 1.61e-7 | 4.96e-5 | .125 | 61.47 | 1.16e-6 | .00103 |
| Piano | 1.25e-6 | 2.37e-7 | 2.82e-7 | .173 | .209 | 9.91e-7 | 2.36e-6 |

The 25% guitar difference peaked in adjacent-sample change at frame 705590 in one channel, only ten frames from the end. Relative spectral error is particularly sensitive to the very small baseline. The result warrants testing real guitar and absent-guitar material.

Mixture residual RMS actually decreased from .0001250 at 50% to .0001188 at 37.5% and .0001031 at 25%. That would obscure the guitar change if used as the sole metric. There was no listening panel. No SDR, SI-SDR, interference or artifact scores can be attributed to real instruments from this fixture.

## Recovery evidence

* The complete isolated worker suite passed 99 tests including HIP, audio, LowMem and official Fission block tests. Django reported no issues or migration drift. Six process-exit injection points recovered the expected committed window. Concurrent claims, controls and cleanup passed.
* Mocked DeFormer output matched the installed upstream schedule at every candidate. BS identity and repeated pause tests exercised zero, short, partial, end-aligned, multi-window and unequal-stride boundaries. Large stopped after the first or second refinement pass and reproduced the official iterative result. An incompatible saved estimate was rejected.
* Real four-second CPU v4 with two shifts and Fine-tuned with one shift per member each produced four 176400-frame stereo outputs. A first comparison exposed a 0.007167 peak error from an unaccounted transformer random draw. After correcting that draw, interruption, worker recovery and manual resume matched the seeded upstream outputs exactly on both models. Subsequent cached calls with loaded models took 0.165 and 0.410 seconds respectively. The corresponding upstream inference calls took 5.466 and 10.916 seconds. These are separate diagnostics, not GPU speed ratios.
* Production Webpack, React tests, changed-file ESLint and TypeScript with the existing relaxed catch flag passed. Chromium verified both modal variants including slider keyboard control, dependent passes, model switching, precision independence and reset. The isolated preview restarted its worker with three unfinished synthetic jobs, preserved order and the manual pause, and dispatched nothing before activation. Synthetic jobs were cancelled and removed. All 13 original preview files retained matching hashes.
* Physical reboot, real multi-pass failure injection, sustained full-song operation and NVIDIA hardware were not tested. See [earlier isolated recovery measurements](render-queue.md) for historical checkpoint overhead. This campaign does not establish a new full-song overhead figure.

## Large refinement probe on Radeon 780M

One BF16 bass request per setting, 50% overlap, first four seconds of the same synthetic source, one window, bounded attention, 8192 rows and cooling enabled. The one- and three-pass runs are historical controls from the Stem Fission campaign. Two passes was a new offline-only experiment using Medium with the pass count overridden. These separate runs are indicative timings only.

| Passes | Inference | GPU allocated MiB | Host RSS MiB | Bass RMS | Bass difference RMS vs three |
|---|---:|---:|---:|---:|---:|
| 1 | 123.09 s | 2763 | 4695 | 7.14e-6 | 6.69e-5 |
| 2 | 245.04 s | 2766 | 4668 | 6.93e-5 | 3.92e-6 |
| 3 | 355.81 s | 2766 | 4678 | 6.85e-5 | — |

The two-pass run peaked at 74°C edge and 67.625°C Tctl. It took about 31% less time than the historical three-pass run. There is no evidence here about sustained musical bass. Keep the official presets. Choosing Other requires bass, drums and vocals, so these timings cannot be applied to an Other request.

## Running matched comparisons

Use only authorized local multitracks. Keep inputs, outputs, identities, listening files and manifests outside Git. Work in a disposable offline worker from the repository root with installed models and no production volumes. Use aligned stereo 44100 Hz WAVs with matched gains, no independent normalization, and the same channel order. Verify that the truth sum corresponds to the mix before relying on reconstruction metrics. Provide the actual weight and configuration paths visible to the worker and identify its immutable image, device and environment. These paths fingerprint the installed files and do not redirect model loading.

Example private manifest for a 60-second excerpt, scoring the central 30 seconds

```json
{
  "common": {
    "model": "bs_roformer_6s",
    "runtime": "replace-with-worker-image-digest-and-environment",
    "weights": ["pretrained_models/bs_roformer/BS-Rofo-SW-Fixed.ckpt",
                "pretrained_models/bs_roformer/BS-Rofo-SW-Fixed.yaml"],
    "flags": ["--device", "rocm", "--precision", "fp16", "--attention", "auto",
              "--rotary", "complex", "--batch-size", "1", "--threads", "2", "--runs", "2", "--cool"],
    "groups": {"bass": ["bass"], "drums": ["drums"], "vocals": ["vocals"],
               "other": ["other", "piano", "guitar"]}
  },
  "clips": [{
    "track": "screen-01", "split": "screen", "mix": "01/mixture.wav",
    "truth": {"bass": "01/bass.wav", "drums": "01/drums.wav",
              "vocals": "01/vocals.wav", "other": "01/other.wav"},
    "score_frames": [661500, 1984500]
  }],
  "baseline": "50",
  "settings": [
    {"name": "50", "flags": ["--overlap", "0.5"]},
    {"name": "25", "flags": ["--overlap", "0.25"]},
    {"name": "37.5", "flags": ["--overlap", "0.375"]}
  ]
}
```

```bash
python3.11 -m unittest scripts.test_quality_campaign
python3.11 -m scripts.quality_campaign /private/bs.json /private/trials --guard-780m
```

Use one process at a time with the same private output directory. The optional guard requires visible Linux amdgpu edge, k10temp Tctl and memory sensors. It checks idle conditions before each child, samples about every 50 ms and stops the group at 78°C GPU, 90°C CPU, below 4 GiB available RAM or the estimated 12-hour cumulative active limit in that directory. Include outside trials in the time budget separately. The reported experiments used a host-side guard for disposable containers. Sampling cannot prevent rapid thermal spikes. Do not retry the DeFormer probes on this laptop under the observed conditions.

The runner fingerprints each input, runtime declaration, code, flags and weight set. It saves inference logs, prediction checksums, scores and incremental summary.json. Reuse an unchanged manifest to resume. Archive the summary when switching manifests. Review the worker log for actual device, precision and geometry. Use independent manifests per checkpoint and precision.

* Screen the four deformer_ suffixes s, m, paper and paper_adv on suitable hardware. Start with 50%, 25% and 37.5%. Vary only overlap. Keep LowMem separate. For BS, group native outputs to match each target layout and test --tta separately. Use --overlap in fractional eighths. Do not change context.
* For htdemucs and htdemucs_ft use --seed 0, --shifts 0, 1, 2 or 4 and compare at 25% first. Omit precision and rotary flags. For v1-Large use --precision bf16 --bounded --rows 8192 --cool --runs 2 and vary --quality medium, high or highest. Only the private two-pass trial adds --passes 2 to medium. Fission counts the first call in --runs. The other driver counts additional warm calls.
* Balance distorted and acoustic guitars, sustained bass, drum attacks, cymbals, vocals, dense and sparse passages and absent instruments. Preserve at least one full context on each side for excerpt scoring. Include actual starts and ends in separate whole-track tests. Alternate condition order across tracks. Eliminate dominated or impractical settings before longer excerpts and full tracks. Reserve independent songs for a separate validation split.
* Inspect waveform SDR and mean-centered SI-SDR per active stem, spectral distance, peak error steps, RMS within 10 ms of internal window starts and quiet-target leakage. References below 1e-4 RMS are inactive. Undefined ratios are null. Interference and artifact estimates use unfiltered least-squares projections. Reconstruction metrics require a complete, non-overlapping set of outputs.
* Review paired medians, worst cases, bootstrap intervals and non-dominated settings by split. Compare warm measurements separately from first-call and actual queue render times. For finalists repeat with checkpoints on and off, measure disk growth and recovery time and conduct level-matched blind listening around transients, boundaries and quiet passages. No automatic promotion. Require at least 20% shorter renders, at most 0.2 dB median loss in **each** of SDR and SI-SDR per active stem, independent material, listening review and no material regression for each checkpoint.

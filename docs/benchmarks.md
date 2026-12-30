# Validation and timings

The tables below describe the integration baseline. See the [performance branch results](performance-results.md) for matched optimization trials and the [benchmark guide](performance.md) for reproduction.

## Workload

A Linux x86-64 laptop with a Ryzen 7 7840HS, Radeon 780M (native gfx1103) and 32 GB of shared system RAM ran the official checkpoints locally. The CPU image used Python 3.11 and torch/torchaudio 2.9.1+cpu. The separate AMD worker used torch 2.15.0+rocm10.2.0 and torchaudio 2.11.1+rocm10.2.0. HIP reported 7.17.26434. No architecture override, privileged container, custom kernel driver or lower-precision mode was used. This is evidence for one system. Check other hosts separately.

The comparison uses one private recording, 44.1 kHz stereo FP32. Files, names, samples, arrays, account details and model weights are excluded from this report. Each pair uses the same audio, checkpoint, sample count, model configuration and seeds. The operator probe passed matrix multiplication, 1D and 2D convolution, FFT, STFT, inverse STFT and mathematical SDPA. Each GPU timing synchronizes before reading the clock. AMD emitted missing optional CK grouped convolution and MIOpen tuning data warnings. All reported pairs completed with finite outputs.

## Full recording

Demucs v4 (`htdemucs`) processed 192.087 seconds with the model's default segment length, overlap 0.25 and one seeded shift. CPU and ROCm ran sequentially. The warm run was **1.49× faster on ROCm**. The first run from model load through encoding was 1.43× faster. Each measurement used one pass of the entire recording.

| Metric | CPU | ROCm |
| --- | ---: | ---: |
| Model load with cached weights | 0.22 s | 0.37 s |
| Warm inference | 37.55 s | 25.24 s |
| End-to-end | 38.84 s | 27.07 s |
| Warm real-time factor | 0.1955 | 0.1314 |
| Peak process RSS | 2,366 MiB | 2,900 MiB |
| Peak GPU allocation / reservation | — | 592 / 928 MiB |

All four stems on both paths contained 8,471,041 stereo frames each. There were no NaN or infinite values. Maximum absolute FP32 sample difference was 2.98e-6. This is the only full-recording comparison.

## Four-second excerpt

The input has 176,400 stereo frames. DeFormer uses the official 176,400-sample window, batch 1, overlap 0.5 and 4,194,304 elements per activation slice. BS-RoFormer uses its released six-stem config, 1,101 time frames, a 512-sample hop and overlap factor 2. Demucs uses the default model segments, overlap 0.25 and zero shifts for this excerpt. All stereo output lengths were checked before encoding.

Times are seconds. Pairs are CPU / ROCm. Load is cold model construction with cached weights. End-to-end covers that load, FFmpeg decode, the first inference, output validation and float WAV encoding. It excludes process startup, the operator probe, network downloads, web and queue overhead. Warm is a single subsequent pass per DeFormer model and the median of two for the others. RTF is warm time divided by input duration. Speedup is CPU warm time divided by ROCm warm time.

| Model | Load | Warm | End-to-end | RTF | Warm ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| DeFormer-S | 0.50 / 1.27 | 263.90 / 140.29 | 277.54 / 232.12 | 65.97 / 35.07 | 1.88× |
| DeFormer-M | 1.87 / 1.19 | 645.04 / 393.64 | 711.68 / 468.17 | 161.26 / 98.41 | 1.64× |
| BS-RoFormer 6 | 1.81 / 1.69 | 18.74 / 13.95 | 20.74 / 16.00 | 4.69 / 3.49 | 1.34× |
| htdemucs | 0.21 / 0.36 | 1.09 / 0.82 | 2.02 / 1.82 | 0.27 / 0.21 | 1.32× |
| htdemucs_ft | 1.10 / 0.94 | 4.49 / 3.24 | 6.24 / 4.87 | 1.12 / 0.81 | 1.39× |
| hdemucs_mmi | 0.42 / 0.33 | 0.29 / 0.39 | 1.79 / 1.76 | 0.07 / 0.10 | 0.74× |
| mdx_extra | 1.55 / 1.43 | 1.23 / 1.59 | 3.83 / 4.05 | 0.31 / 0.40 | 0.77× |

Peak memory in MiB uses process RSS high water for host memory and PyTorch's allocated / reserved high water for the GPU. Shared memory can appear in both. The last column is the largest absolute single-sample error across all stems, comparing the raw warm FP32 arrays with the CPU reference.

| Model | Host RSS CPU / ROCm | GPU allocated / reserved | Max absolute error |
| --- | ---: | ---: | ---: |
| DeFormer-S | 6715 / 1864 | 6200 / 8536 | 1.55e-6 |
| DeFormer-M | 7303 / 2257 | 7048 / 11152 | 1.01e-6 |
| BS-RoFormer 6 | 2832 / 2920 | 6801 / 7170 | 1.51e-4 |
| htdemucs | 1574 / 1842 | 581 / 864 | 3.84e-6 |
| htdemucs_ft | 2064 / 2530 | 581 / 864 | 5.02e-6 |
| hdemucs_mmi | 1416 / 2082 | 513 / 652 | 5.39e-6 |
| mdx_extra | 2376 / 3345 | 513 / 682 | 9.82e-5 |

These short samples are diagnostic. Both runtimes were allotted eight CPU threads. Demucs and BS-RoFormer were timed sequentially. Other CPU activity overlapped some of the DeFormer measurements, so those ratios are approximate. CPU and AMD used different builds of PyTorch. Shared power, memory pressure and kernel caches affect the ratios. Avoid extrapolating them to a long recording. The worker starts a fresh process for each job, so warm times can substantially understate real latency. The two v3 cases favored CPU on this excerpt. Four seconds of DeFormer-M still required several minutes on the 780M.

## ZFTurbo comparison

A separate matched test compared the [optional ZFTurbo adapter](deformer.md#optional-zfturbo-low-memory) against Meta's sliced default on the same Radeon 780M. It used the real DeFormer-S checkpoint, a four-second stereo noise signal (PyTorch CPU generator seed 7, standard deviation 0.07), all twelve outputs, FP32, batch 1, overlap 0.5 and mathematical attention. Each path ran once, Meta first, in one worker process with synchronization and allocator peak resets between runs.

| Path | Model load | Inference | GPU allocated / reserved |
| --- | ---: | ---: | ---: |
| Meta, 4,194,304 elements | 0.35 s | 111.90 s | 6200 / 7200 MiB |
| ZFTurbo, one slot and four rows | 0.54 s | 111.52 s | 5685 / 6976 MiB |

Peak allocation dropped 515 MiB (8.3%). There is no clear speed improvement. Both paths produced finite stereo samples with zero maximum absolute difference in this test. Using the web UI on a one-second mono 48 kHz fixture also produced identical six-stem WAV samples. These results cover S on this host. They do not establish equivalence for all inputs, checkpoints or devices.

For a new paired measurement in a worker built with `DEFORMER_ZFTURBO=1`, run `python3.11 -m api.benchmark deformer_s /bench/input.wav --device rocm --save-output /bench/meta.npy` followed by `python3.11 -m api.benchmark deformer_s /bench/input.wav --device rocm --lowmem --reference /bench/meta.npy`. The CLI uses separate processes and multiple warm passes by default. Keep the two input paths, settings and weights identical.

## Additional checks

* Real CPU passes on S, M, Paper and Paper Adversarial produced all twelve finite, aligned outputs. The paper variants took approximately 200 and 243 seconds for one four-second CPU pass. No GPU numbers are reported for those variants.
* The isolated browser exercise used synthetic audio. It covered a 48 kHz mono upload, model and mode choices, dynamic DeFormer-S with twelve stems, selective loading, playback, volume, mute, solo, local server WAV rendering, ZIP and legacy browser export. The API also completed Spleeter CPU and ROCm Demucs jobs and an AMD DeFormer-S static six-stem selection. A mono recording passed the six-stem BS-RoFormer web flow, playback, export and ZIP on the AMD stack. Cancellation was repeated after fixing the revoke ID and process cleanup.
* Django checks and migration consistency passed. The combined suite passed 27 tests in each worker image with the optional synthetic audio tests enabled. These ran with networking and accelerators disabled, separately from hardware tests. The suite checks canonical requests, migration of populated 0013 data, local and in-memory storage, recovery, offline integrity, MP3/FLAC/WAV, above-full-scale stereo WAV mixdown for four and six outputs, process errors, missing GPUs and numerical checks on a small synthetic DeFormer. Run `DEFORMER_ZFTURBO=1 DEFORMER_AUDIO_TESTS=1 SEPARATION_AUDIO_TESTS=1 python3.11 manage.py test api` inside an enabled worker image with a temporary database and media root.
* The library rehearsal migrated a temporary database, verified an existing six-stem mix in Chromium, exported a WAV and ZIP, and created a new Demucs FLAC in the same synthetic media folder. Rolling the test project back restored the prior listing and retained the new file. A separate read-only check combined two existing indexes in temporary storage and verified their referenced paths and track listing. No live cutover was performed.
* CUDA hardware, real cloud credentials, full-length DeFormer and browser memory limits on low-memory devices were not tested. The frontend build succeeds. Standalone TypeScript checking reproduces TS18046 in the installed upstream uploader package.

See the [benchmark commands](rocm.md#reproducible-benchmarks). When using the integration worker, add `deformer_s` and `deformer_m` and set `DEFORMER_SLICE_ELEMENTS=4194304` for a matched slice setting. Keep reference files outside Git. To repeat a comparison, use new output names.

# Measured inference performance

These runs compare the performance branch against the FP32 implementation at `5ec94e6`. See [reproduction and worker controls](performance.md). No change to weights, model context, sample rate or overlap was made. These are measurements on one laptop. Use FP32 as the reference for quality-sensitive work.

## Practical results

| Run | FP32 s | FP16 tiled + complex s | Ratio | Peak device MiB | Peak host RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| BS six stems, warm 4 s | 13.637 | 2.369 | 5.76× | 6801 → 1405 | 3447 → 3445 |
| BS six stems, first 16 s | 67.626 | 12.515 | 5.40× | 6801 → 1405 | 3296 → 3339 |
| DeFormer-S, warm 4 s | 113.461 | 20.775 | 5.46× | 6200 → 4100 | 2098 → 2005 |
| DeFormer-S, first 6 s † | 277.730 | 74.287 | 3.74× | 6200 → 4100 | 1904 → 2114 |
| DeFormer-M, first 4 s † | 394.328 | 99.071 | 3.98× | 7048 → 6443 | 2633 → 2660 |

The combined settings are **experimental**. The four-second warm real-time factors were 3.41 → 0.59 for BS and 28.37 → 5.19 for S. The M candidate took 51.719 s warm (RTF 12.93). M lacks a matched warm reference in this series. The 16 s BS case averaged 13.53 → 2.50 s per segment on the first pass. Do not extrapolate four-second timings directly to whole songs with overlapping windows.

* **BS** warm ratios against 13.637 s were 1.14× using complex rotation alone, 1.34× with either mixed precision using math, 3.14× with BF16 tiled and 3.18× with FP16 tiled. Rotation on top of FP16 tiling gave a further 1.81×. Auto FP16 plus complex used 24 tiled calls and no native fallback per pass (2.393 s median of two). The 16 s case gained almost nothing from batch two (21.66 → 21.60 s) and allocated 928 MiB more.
* **DeFormer-S** FP16 tiling alone took 27.465 s warm (4.13×). Rotation gave another 1.32×. Raising the activation cap from 4 to 8 Mi elements took 26.425 s with tiled FP16 (1.04×), too little evidence for a new cap. FP32 rotation alone was inconclusive (114.405 s warm with cooling vs 113.461 s reference). The auto mixed pass took 20.788 s warm. Batch two on six seconds cost 8,057 vs 4,106 MiB and was slower. No adaptive batch growth. Allocation statistics and host memory are shared on this APU.
* **BS compilation in FP32** delivered 1.48× warm speedup with four compiled transformer graphs across 24 layers. Backend compilation took 38.366 s. Including first-use overhead, the measured 63.172 s cold call and 9.211 s warm call imply about 13 windows to beat a 13.637 s eager pass. A second worker reused the files, taking 1.032 s of backend time, 12.509 s first inference and 10.996 s warm (two passes, with cooling). No new graphs appeared during warm passes. Worst sample difference was 9.54e-7. Compiling just the feed-forward layers was marginal at 13.398 s warm, about 1.02×. The 15.947 s first inference implies roughly 11 windows to break even.
* **LowMem on S** used tiled FP16. First passes with the default 1 slot / 4 rows, 6 rows, 2 slots, 8,192 MLP tokens and 2 slots + 8,192 tokens took 42.11, 44.35, 48.10, 42.14 and 43.92 s respectively. Cooling and first-use overhead limit those comparisons. Raising the slot count increased device allocation from 4,106 to 5,064 MiB without a clear speed benefit. Keep the existing LowMem settings. The row-only setting also changes ZFTurbo's derived MLP chunk until explicitly overridden.
* **Static vocals** were bit-identical to full decoding on both reference runs. BS went from 13.637 to 13.093 s warm (1.04×). S device allocation dropped by 1,643 MiB. Its selective first run took 112.193 s with thermal pauses. Only independent output work can be skipped. All slots still interact.
* **Lossless cache** with the final PCM and dependency identity, the real four-second BS six-stem WAV export took 16.226 s to write and 0.981 s to repeat (16.54×). The cache entry occupied 8,467,200 bytes. The repeat ran with model construction forbidden and all six decoded files matched sample for sample. The compiled worker also passed (15.965 vs 1.224 s). On a cache miss the worker computes every output even for a static selection. Long material costs more disk I/O.
* **Other checkpoints** Paper and Paper Adv had elapsed first-pass ratios of 1.97× and 2.11× respectively with thermal pauses. Both dropped from 5,982 to 3,515 MiB device allocation. M tiled FP16 without complex rotation took 111.918 s first (3.52× elapsed ratio) vs 99.071 s combined. The models differ in size and layout. Avoid transferring ratios between them.
* **CPU** eight physical cores delivered the fastest measured BS reference (16.464 s). Four, six, twelve and sixteen threads took 26.093, 18.676, 17.940 and 18.469 s respectively. The 12/16 cases include SMT siblings. BF16 reached 13.706 s (1.20×), BF16 plus complex rotation 9.294 s (1.77×). The CPU FP32 rotation pass included thermal pauses. On DeFormer-S the first profiled passes were 166.848 s FP32 and 108.762 s BF16 (1.53× elapsed ratio). The CPU guard paused them 24 and 6 times respectively, so this is not a controlled throughput speedup. Host RSS dropped from 7,632 to 5,692 MiB, but worst per-stem relative L2 increased to 0.567 versus GPU FP32. CPU feed-forward compilation required a separate disposable C++ build toolchain and regressed to 16.795 s after 10.22 s of backend compilation.
* **Audio** checks covered exact stereo shape, frame count, finite values, sample error, relative RMS/L2, spectral magnitude error and SER. The four-second S main drums, bass, vocals and electric guitar measured 61–66 dB SER. Low-level parts such as pitched percussion showed much larger relative differences (22.9 dB SER). The official BF16 body was further from FP32 on this recording. No isolated ground truth was available for SI-SDR. No listening panel or perceptual equivalence claim. Keep the FP32 option when auditioning quiet stems.

### Reference and temperature checks

For S with FP16 auto and complex rotation, the twelve stereo stems together had a relative L2 of 0.000816 against FP32. Residual RMS was 0.0000693, maximum adjacent-sample change in that residual 0.000449 and worst absolute channel DC difference 0.00000145. The FP32 pitched percussion stem was about −63.5 dBFS RMS. The joint relative error can hide instrument-level changes, so inspect the per-stem table as well. Relative L2 against the official BF16 body was 0.00649 for FP16 auto and 0.00672 for BF16 tiled. The BF16 body itself differed from FP32 by 0.00646. Raw float peaks can exceed unity. These checks used unclamped predictions before export.

Two-second whole-system samples on the 16 s BS pair showed average GPU activity 90% → 59%, CPU activity 8% → 15% and GPU sensor peaks 93°C → 81°C. Both reached 2,700 MHz. Peak system GTT was 7,847 → 2,930 MiB and reserved VRAM in use 329 → 397 MiB. On M, peak GTT was 10,350 → 7,964 MiB with at least 11,148 → 14,645 MiB of system memory available. These include the desktop and process startup. APU host, device and GTT statistics overlap. Do not sum them.

## Workload and interpretation

* Ryzen 7 7840HS, integrated Radeon 780M, native gfx1103, 32 GB shared RAM. Linux, disposable offline workers, Python 3.11. The ROCm worker reported PyTorch 2.15.0+rocm10.2.0, HIP 7.17.26434 and Triton 3.9.0. CPU used PyTorch 2.9.1+cpu. The worker host memory limit was 18 GiB. One separation at a time.
* One private stereo recording at 44.1 kHz from the same offset. Four seconds correspond to 176,400 frames per channel. DeFormer uses the full four-second context, 50% overlap and 12 outputs. Six seconds exercise two overlapping windows. BS uses 1,101 STFT frames per segment and overlap factor two. Its 16-second case exercises five segments. All use batch one unless specified. Timings are local, with cached weights, synchronized GPU execution and no network.
* Load measures model construction. First includes any lazy compilation and profiling. End-to-end includes model load, setup, FFmpeg stereo decode, first inference, validation and float WAV export. Process startup, device probe and job queueing are excluded. Warm excludes file handling and uses one further pass unless specified. The frozen API grouped decode with first inference (13.961 s for BS and 145.131 s for S), so their first-only fields are blank.
* Temperatures and clock changes matter. The test guard paused only disposable benchmark containers when hot. Its GPU threshold was initially 98°C, then 94°C after a brief 105°C sensor peak. Queued kernels can continue after a host pause. Reported elapsed times include those delays without subtraction. Use first-only comparisons as indicative. In the BS, S and M headline warm runs the last recorded resume preceded the estimated timed interval. The first S reference predates the guard. No thermal or power settings on the host changed.
* The early development runs exercised compiled and uncompiled paths separately. Results with small differences in time are inconclusive. Keep private recordings, output arrays, weights, profiler traces and hardware-specific tuning files outside the repository.

## Where the time went

Exclusive percentages of a traced FP32 pass follow. Nested module timings are subtracted. Stream events include stalls and instrumentation. The remainder includes tensor layout, launch gaps, residual operations, device transfers and accumulation. Rows are rounded.

| Model | SDPA | Linear | Conv | Transposed conv | Rotation | Norms | GELU | STFT / iSTFT |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BS 6 ROCm | 38.58 | 38.77 | – | – | 15.35 | 2.56 | 1.33 | 0.030 / 0.151 |
| S ROCm | 37.52 | 27.30 | 10.41 | 13.50 | 4.88 | 3.08 | 0.67 | 0.004 / 0.009 |
| M ROCm | 39.80 | 36.24 | 5.86 | 8.03 | 4.88 | 2.76 | 0.53 | 0.001 / 0.003 |
| BS 6 CPU | 18.80 | 39.94 | – | – | 27.12 | 3.73 | 3.16 | 0.012 / 0.184 |

Feed-forward layers **including** their children accounted for 19.9% of BS, 15.1% of S and 19.2% of M. BS mask estimators took 4.22%. The S / M bottleneck took 60.2% / 77.4% and decoder 29.1% / 16.6%. Overlap-add and non-module work together fall within the outside intervals of 1.46% BS, 0.04% S and 0.006% M on these single windows. A window is already shared between forward and inverse BS transforms. Caching additional Hann windows was low priority.

PyTorch Profiler showed 3,272 calls to hipLaunchKernel (111 ms host), 974 extended launches (9 ms) and 27 hipMalloc calls (189 ms) on BS FP32. Tiled FP16 with complex rotation took 4,876 launches (106 ms), 926 extended launches (5 ms) and 40 allocations (48 ms). Tensor copy and cast time rose from 275 to 489 ms on device. Synchronous host copy calls include waiting on outstanding work. In a separate tiled FP16 rocprofv3 trace, 1,021 copy events took 39.6 ms, 24 dense attention kernels 328 ms and 945 Cijk kernels 708 ms out of 7,714 dispatches. FFmpeg decode took 39–40 ms and validation plus six WAV writes 208–213 ms on the two operator profiles. Profiler runs are separate from throughput comparisons.

## Kernel choices

* Replayed actual Q/K/V shapes, strides, dtypes, 64-wide heads and sequence lengths 62, 348, 1,101, 2,088 and 2,232. Native ROCm auto selected mathematical SDPA for FP32, FP16 and BF16. Forced AOTriton flash and memory-efficient SDPA did not run these layouts. CK SDPA was unavailable in the build. CPU selected PyTorch flash attention for CPU. For explicit mixed ROCm jobs, auto checks native fused availability and then uses tiled attention on eligible shapes. Profiled real DeFormer-M SDPA boundaries consumed FP32 Q and returned FP16 for all 2,484 calls. All 39 transposed convolutions returned FP16. BS used FP16 at all 24 SDPA boundaries. The transforms stayed FP32 / complex64.
* The tiled kernel computes a dense softmax over all keys. It has no masks, dropout or custom scaling fast path. FP32 tiling lost to math on both models. A replay of the S 2,088-token group measured 64.93 ms math vs 153.62 ms tiled (64 × 32). The BS 1,101-token group took 390.8 vs 915.6 ms. With FP16 on the same layouts those pairs became 74.08 vs 5.51 and 507.2 vs 22.92 ms. The 64 × 32 tile with four warps won both FP16 trials against 32 × 32, 64 × 64 and 128 × 32. The profiler confirmed the dense kernel symbol. Keep native FP32. BF16 is available for comparison with the upstream DeFormer body. An early BS BF16 experiment rounded rotary positions, causing up to 0.451 absolute error. Those results are excluded. Positions now use FP32.
* The installed build warned about the missing gfx1103 CK grouped-convolution library and system MIOpen tuning database. Native kernels worked. Normal find mode took 86.47 vs 88.53 ms on the sampled transpose and 23.17 vs 23.66 ms on a merge. Channels-last transpose took about 740 ms. Forced hipBLASLt took 76.89 / 40.74 / 54.86 ms on BS feed-forward, S QKV and S projection probes versus 46.28 / 12.70 / 16.94 ms with the default. Neither change justifies a new default.
* Bounded TunableOp search on three FP32 projections selected rocBLAS algorithms. Measured speedups were 2.66× / 2.79× / 2.80× against their in-process defaults. Worst absolute operator error was 7.63e-6. Tuning took roughly 91–99 repetitions to break even. These are microbenchmarks. Replaying only those three shapes was inconclusive on full BS (13.030 s first and 15.004 s warm with cooling). The expanded 11-shape table reduced full BS FP32 to 10.835 s warm (1.26×, no cooling pause). Combined with complex rotation it measured 9.406 s first and 10.773 s warm including a pause. With cached transformer compilation it took 10.310 s first and 8.081 s warm (1.69× elapsed ratio, with cooling). In a separate two-process worker check, compilation and tuned FP32 replay gave identical WAV files on the repeat cache hit and maximum native sample difference 1.11e-6 from BS FP32. The S projection trial finished in 153.965 s with 18 pauses and a concurrent preview build during startup. It passed numerical checks (maximum 6.47e-7), but did not demonstrate a speedup.
* Meta's compile helper targets the full joint bottleneck and all fusions and raises global graph limits. Slicing produces many repeated shapes. Compiling one joint attention group reduced 93.7 to 62.1 ms with 5.73 s first-call latency (about 180 calls to recover). One fusion dropped from 837 to 694 ms with 17.72 s startup (about 120 calls). The isolated MLP regressed from 36.78 to 37.41 ms. Whole sliced bottleneck compilation would unroll hundreds of attention calls and is unsuitable for this shared memory budget. The component CLI leaves global graph limits unchanged.

## Detailed runs

Times are seconds. GPU is peak PyTorch allocation and RSS is process high-water memory. Errors are the worst stem for each statistic. Blank measurements (–) were unavailable, inapplicable or reference runs. † indicates one or more cooling pauses in the process. See the discussion above for warm timing. All LowMem rows use tiled FP16, 4 attention rows and 1 slot unless marked otherwise. CPU rows use 8 threads unless specified.

### BS-RoFormer, six outputs on ROCm

| Run | Audio s | Load s | First s | Warm s | End-to-end s | GPU MiB | RSS MiB | Max abs | Max rel L2 | Max spectral L2 | Min SER dB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| FP32 base | 4.000 | 1.872 | – | 13.637 | 16.042 | 6801 | 3447 | – | – | – | – |
| FP32 vocals only | 4.000 | 1.667 | 13.193 | 13.093 | 14.933 | 6801 | 3297 | 0 | 0 | 0 | – |
| FP32 complex | 4.000 | 1.615 | 12.000 | 11.940 | 13.861 | 6801 | 3290 | 1.162e-06 | 7.206e-06 | 2.738e-06 | 102.8 |
| FP32 compiled FF | 4.000 | 1.636 | 15.947 | 13.398 | 18.868 | 6801 | 3534 | 1.177e-06 | 4.801e-06 | 3.241e-06 | 106.4 |
| FP32 compiled transformer † | 4.000 | 1.611 | 63.172 | 9.211 | 66.090 | 5807 | 3556 | 9.537e-07 | 3.647e-06 | 2.728e-06 | 108.8 |
| FP32 restarted transformer † | 4.000 | 1.577 | 12.509 | 10.996 | 15.212 | 5534 | 3427 | 9.537e-07 | 3.647e-06 | 2.728e-06 | 108.8 |
| FP32 small tuning table † | 4.000 | 1.584 | 13.030 | 15.004 | 14.860 | 6801 | 3304 | 1.252e-06 | 5.505e-06 | 4.712e-06 | 105.2 |
| FP32 projection tuning | 4.000 | 1.604 | 11.036 | 10.835 | 12.894 | 6801 | 3302 | 1.252e-06 | 6.165e-06 | 2.794e-06 | 104.2 |
| FP32 tuned complex † | 4.000 | 1.661 | 9.406 | 10.773 | 11.318 | 6801 | 3300 | 1.371e-06 | 7.23e-06 | 4.059e-06 | 102.8 |
| FP32 tuned transformer † | 4.000 | 1.646 | 10.310 | 8.081 | 13.134 | 5534 | 3441 | 1.11e-06 | 7.194e-06 | 4.004e-06 | 102.9 |
| FP16 math | 4.000 | 1.626 | 10.327 | 10.196 | 12.205 | 6835 | 3302 | 0.00115 | 0.007959 | 0.007373 | 41.98 |
| BF16 math | 4.000 | 1.659 | 10.289 | 10.198 | 12.200 | 6835 | 3300 | 0.008088 | 0.07538 | 0.07839 | 22.45 |
| BF16 tiled | 4.000 | 1.628 | 5.270 | 4.341 | 7.151 | 1606 | 3449 | 0.008266 | 0.04328 | 0.03695 | 27.27 |
| FP16 tiled | 4.000 | 1.638 | 5.251 | 4.291 | 7.136 | 1606 | 3451 | 0.001018 | 0.007497 | 0.006526 | 42.5 |
| FP16 tiled complex | 4.000 | 1.579 | 3.362 | 2.369 | 5.181 | 1405 | 3445 | 0.00142 | 0.006396 | 0.005173 | 43.88 |
| FP16 auto complex | 4.000 | 1.656 | 3.447 | 2.393 | 5.356 | 1405 | 3439 | 0.00142 | 0.006396 | 0.005173 | 43.88 |
| FP32 | 16.000 | 1.584 | 67.626 | – | 69.519 | 6801 | 3296 | – | – | – | – |
| FP16 tiled | 16.000 | 1.560 | 21.661 | – | 23.516 | 1606 | 3351 | 0.001067 | 0.003879 | 0.001962 | 48.23 |
| FP16 tiled batch 2 | 16.000 | 1.575 | 21.602 | – | 23.480 | 2534 | 3350 | 0.001067 | 0.003879 | 0.001962 | 48.23 |
| FP16 tiled complex | 16.000 | 1.620 | 12.515 | – | 14.452 | 1405 | 3339 | 0.004412 | 0.005807 | 0.004864 | 44.72 |

### DeFormer-S on ROCm

| Run | Audio s | Load s | First s | Warm s | End-to-end s | GPU MiB | RSS MiB | Max abs | Max rel L2 | Max spectral L2 | Min SER dB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| FP32 base | 4.000 | 0.431 | – | 113.461 | 145.977 | 6200 | 2098 | – | – | – | – |
| FP32 vocals only † | 4.000 | 0.351 | 112.193 | – | 112.619 | 4557 | 1925 | 0 | 0 | 0 | – |
| FP32 complex † | 4.000 | 0.381 | 167.660 | 114.405 | 168.513 | 6206 | 1918 | 6.771e-07 | 8.396e-05 | 5.309e-05 | 81.52 |
| FP32 projection tuning † | 4.000 | 0.357 | 153.965 | – | 154.799 | 6200 | 1901 | 6.473e-07 | 8.3e-05 | 5.257e-05 | 81.62 |
| FP16 math † | 4.000 | 0.345 | 118.627 | – | 119.417 | 4473 | 1923 | 0.000768 | 0.0753 | 0.04496 | 22.46 |
| BF16 upstream math † | 4.000 | 0.347 | 114.861 | – | 115.658 | 4473 | 1954 | 0.005986 | 0.5825 | 0.3484 | 4.695 |
| BF16 tiled † | 4.000 | 0.352 | 55.221 | – | 56.031 | 4093 | 2064 | 0.005375 | 0.5786 | 0.3457 | 4.752 |
| FP16 tiled † | 4.000 | 0.359 | 58.897 | 27.465 | 59.731 | 4105 | 2167 | 0.0007025 | 0.07134 | 0.0421 | 22.93 |
| FP16 tiled complex † | 4.000 | 0.368 | 55.342 | 20.775 | 56.151 | 4100 | 2005 | 0.0006699 | 0.07144 | 0.04206 | 22.92 |
| FP16 auto complex † | 4.000 | 0.354 | 57.077 | 20.788 | 57.893 | 4100 | 1998 | 0.0006699 | 0.07144 | 0.04206 | 22.92 |
| FP16 tiled 8 Mi elements † | 4.000 | 0.358 | 60.249 | 26.425 | 61.052 | 4093 | 2009 | 0.0007441 | 0.0751 | 0.04489 | 22.49 |
| LowMem FP16 tiled † | 4.000 | 0.467 | 42.113 | – | 43.029 | 4106 | 1963 | 0.0007328 | 0.07483 | 0.04504 | 22.52 |
| LowMem 6 rows † | 4.000 | 0.474 | 44.352 | – | 45.284 | 4093 | 1959 | 0.0007328 | 0.07483 | 0.04504 | 22.52 |
| LowMem 2 slots † | 4.000 | 0.496 | 48.104 | – | 49.296 | 5064 | 1984 | 0.000752 | 0.07112 | 0.04191 | 22.96 |
| LowMem MLP 8192 † | 4.000 | 0.508 | 42.141 | – | 43.125 | 4106 | 1988 | 0.0007056 | 0.0712 | 0.04252 | 22.95 |
| LowMem 2 slots + MLP 8192 † | 4.000 | 0.464 | 43.921 | 27.891 | 44.829 | 5064 | 2008 | 0.0007068 | 0.07113 | 0.04225 | 22.96 |
| FP32 † | 6.000 | 0.350 | 277.730 | – | 278.553 | 6200 | 1904 | – | – | – | – |
| FP16 tiled † | 6.000 | 0.337 | 86.041 | – | 86.852 | 4106 | 2009 | 0.0007266 | 0.07683 | 0.04645 | 22.29 |
| FP16 tiled batch 2 † | 6.000 | 0.345 | 113.889 | – | 114.702 | 8057 | 2010 | 0.0007679 | 0.07452 | 0.04548 | 22.55 |
| FP16 tiled complex † | 6.000 | 0.365 | 74.287 | – | 75.173 | 4100 | 2114 | 0.0008037 | 0.07241 | 0.0436 | 22.8 |

### Other DeFormer checkpoints on ROCm

| Run | Audio s | Load s | First s | Warm s | End-to-end s | GPU MiB | RSS MiB | Max abs | Max rel L2 | Max spectral L2 | Min SER dB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| M FP32 † | 4.000 | 1.087 | 394.328 | – | 395.889 | 7048 | 2633 | – | – | – | – |
| M FP16 tiled † | 4.000 | 0.979 | 111.918 | – | 113.344 | 6430 | 2779 | 0.0006652 | 0.05756 | 0.03471 | 24.8 |
| M FP16 tiled complex † | 4.000 | 0.959 | 99.071 | 51.719 | 100.499 | 6443 | 2660 | 0.0006031 | 0.05723 | 0.03491 | 24.85 |
| Paper FP32 † | 4.000 | 1.146 | 152.212 | – | 153.819 | 5982 | 2652 | – | – | – | – |
| Paper FP16 tiled complex † | 4.000 | 1.014 | 77.172 | – | 78.681 | 3515 | 2650 | 0.00101 | 0.1326 | 0.09155 | 17.55 |
| Paper Adv FP32 † | 4.000 | 1.049 | 173.797 | – | 175.309 | 5982 | 2649 | – | – | – | – |
| Paper Adv FP16 tiled complex † | 4.000 | 0.957 | 82.479 | – | 83.914 | 3515 | 2651 | 0.0006813 | 0.129 | 0.08863 | 17.79 |

### CPU worker

| Run | Audio s | Load s | First s | Warm s | End-to-end s | GPU MiB | RSS MiB | Max abs | Max rel L2 | Max spectral L2 | Min SER dB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| BS FP32 4 threads | 4.000 | 1.414 | 26.259 | 26.093 | 27.966 | – | 2823 | 6.855e-07 | 4.414e-06 | 2.352e-06 | 107.1 |
| BS FP32 6 threads | 4.000 | 1.474 | 18.967 | 18.676 | 20.755 | – | 2824 | 8.345e-07 | 4.297e-06 | 3.807e-06 | 107.3 |
| BS FP32 8 threads | 4.000 | 1.480 | 16.997 | 16.464 | 18.952 | – | 2820 | – | – | – | – |
| BS FP32 12 threads | 4.000 | 1.515 | 18.464 | 17.940 | 20.298 | – | 2828 | 8.047e-07 | 2.368e-06 | 1.759e-06 | 112.5 |
| BS FP32 16 threads | 4.000 | 1.453 | 18.350 | 18.469 | 20.213 | – | 2834 | 1.431e-06 | 3.163e-06 | 1.086e-06 | 110 |
| BS FP32 complex † | 4.000 | 1.430 | 16.881 | 16.871 | 18.604 | – | 2830 | 0 | 0 | 0 | – |
| BS FP32 compiled FF | 4.000 | 1.528 | 27.382 | 16.795 | 29.898 | – | 3028 | 1.46e-06 | 6.291e-06 | 6.313e-06 | 104 |
| BS BF16 | 4.000 | 1.480 | 13.335 | 13.706 | 15.125 | – | 2828 | 0.009938 | 0.04254 | 0.01797 | 27.42 |
| BS BF16 complex | 4.000 | 1.416 | 8.920 | 9.294 | 10.633 | – | 2629 | 0.009938 | 0.04254 | 0.01797 | 27.42 |
| S FP32 † | 4.000 | 0.319 | 166.848 | – | 167.726 | – | 7632 | 1.729e-06 | 0.0002684 | 0.0001713 | 71.42 |
| S BF16 † | 4.000 | 0.357 | 108.762 | – | 109.713 | – | 5692 | 0.005939 | 0.5673 | 0.3405 | 4.924 |

### Per-stem numerical checks

Each entry gives relative L2 / spectral L2 / SER in dB against the FP32 output for the same instrument. All use FP16 tiled attention with complex rotation, four seconds, all outputs. A dash indicates a different stem set.

| Output | BS 6 | S | M | Paper | Paper Adv |
| --- | --- | --- | --- | --- | --- |
| bass | 0.000832 / 0.000583 / 61.6 | 0.000612 / 0.000426 / 64.3 | 0.000565 / 0.000396 / 65.0 | 0.000688 / 0.000429 / 63.2 | 0.000574 / 0.000394 / 64.8 |
| drums | 0.000847 / 0.000583 / 61.4 | 0.000803 / 0.000552 / 61.9 | 0.00074 / 0.000505 / 62.6 | 0.000693 / 0.000528 / 63.2 | 0.000683 / 0.000475 / 63.3 |
| other | 0.0064 / 0.00517 / 43.9 | – | – | – | – |
| vocals | 0.000549 / 0.000435 / 65.2 | 0.000491 / 0.000368 / 66.2 | 0.000486 / 0.000365 / 66.3 | 0.000707 / 0.00054 / 63.0 | 0.000659 / 0.000531 / 63.6 |
| guitar | 0.000883 / 0.000657 / 61.1 | – | – | – | – |
| piano | 0.00508 / 0.00317 / 45.9 | 0.068 / 0.0418 / 23.3 | 0.0519 / 0.0321 / 25.7 | 0.0964 / 0.0646 / 20.3 | 0.102 / 0.0694 / 19.9 |
| ac_guitar | – | 0.0389 / 0.0256 / 28.2 | 0.0414 / 0.0268 / 27.7 | 0.0912 / 0.0629 / 20.8 | 0.0975 / 0.0651 / 20.2 |
| e_guitar | – | 0.000862 / 0.000622 / 61.3 | 0.000766 / 0.000553 / 62.3 | 0.000708 / 0.000531 / 63.0 | 0.000703 / 0.000531 / 63.1 |
| wind | – | 0.0588 / 0.0372 / 24.6 | 0.0406 / 0.0264 / 27.8 | 0.0835 / 0.0562 / 21.6 | 0.082 / 0.0542 / 21.7 |
| pitched_perc | – | 0.0714 / 0.0395 / 22.9 | 0.0544 / 0.0325 / 25.3 | 0.116 / 0.0807 / 18.7 | 0.12 / 0.0829 / 18.4 |
| keys | – | 0.0141 / 0.00864 / 37.0 | 0.0241 / 0.0159 / 32.4 | 0.0159 / 0.0106 / 36.0 | 0.0172 / 0.0123 / 35.3 |
| sitar | – | 0.0604 / 0.0314 / 24.4 | 0.0449 / 0.0264 / 27.0 | 0.065 / 0.0439 / 23.7 | 0.0679 / 0.0463 / 23.4 |
| sfx | – | 0.054 / 0.0338 / 25.4 | 0.0572 / 0.0349 / 24.8 | 0.133 / 0.0915 / 17.6 | 0.129 / 0.0886 / 17.8 |
| strings | – | 0.0635 / 0.0421 / 23.9 | 0.0496 / 0.0326 / 26.1 | 0.0832 / 0.055 / 21.6 | 0.053 / 0.0342 / 25.5 |

## Release review on an eight-second excerpt

The release review used one private 44.1 kHz stereo snippet, unchanged for the main comparisons. The original FP32 inference code was from `5ec94e6`, and the optimized implementation was from `8af1ba1`. Both ran in the same native gfx1103 ROCm worker, with batch one and the checkpoint's usual overlap. The optimized FP32 path used complex rotary embeddings without compilation or projection tuning. FP16 used complex rotation and automatic attention. The measurement covered synchronized inference through reconstruction and six-stem grouping. It excluded checkpoint construction, file I/O and queue time. All completed main runs produced six finite stereo stems and 352,800 samples per channel.

| BS-RoFormer mode | Model load (s) | Inference (s) | Peak device allocation (MiB) | Peak process RSS (MiB) | Peak GPU edge / CPU Tctl (°C) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original FP32 | 4.53 | 27.26 | 6801 | 3287 | 79 / 75.1 |
| Optimized FP32 | 3.24 | 23.97 | 6801 | 3288 | 84 / 81.5 |
| Optimized FP16 | 3.27 | 5.73 | 1405 | 3344 | 83 / 76.5 |

The elapsed inference ratios were 1.14× and 4.76× against original FP32. Relative to optimized FP32, FP16 was 4.19×. These are first-pass results from an eight-second excerpt with two BS-RoFormer segments. The separate cache experiment measured a cold six-WAV export at 26.22 s and byte-equivalent decoded WAV samples in a second export at 0.93 s, with model loading disabled on the cache hit. The latter is cache lookup and export time.

| Stem | FP32 → FP32 peak error | FP32 → FP32 rel. L2 | FP32 → FP16 peak error | FP32 → FP16 rel. L2 | FP32 → FP16 spectral L2 | FP32 → FP16 SER (dB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Bass | 7.75e-7 | 5.87e-7 | 6.75e-4 | 6.32e-4 | 4.79e-4 | 64.0 |
| Drums | 1.13e-6 | 8.10e-7 | 1.10e-3 | 8.43e-4 | 7.16e-4 | 61.5 |
| Other | 7.50e-10 | 5.64e-6 | 7.87e-7 | 6.93e-3 | 6.03e-3 | 43.2 |
| Vocals | 1.64e-6 | 7.53e-7 | 2.80e-3 | 1.52e-3 | 1.05e-3 | 56.4 |
| Guitar | 1.58e-6 | 8.77e-7 | 2.92e-3 | 1.54e-3 | 1.05e-3 | 56.3 |
| Piano | 2.84e-10 | 6.39e-6 | 5.89e-7 | 7.06e-3 | 5.51e-3 | 43.0 |

Cross-correlation over ±32 samples found zero lag in both channels for every stem and both comparisons. At the second segment start (frame 281,600), the largest adjacent-sample change in the FP16 error within ±10 ms was 0.000137 (drums). For FP32 it was 1.94e-7. The quietest 10 ms piano and Other blocks were about 2.06e-6 and 3.11e-6 RMS. The FP16 peak errors in those blocks were 3.14e-8 and 6.74e-8.

### Thermal limit and exclusions

The previous 105°C value came from the AMDGPU **edge** reading at `card1/device/hwmon/hwmon4/temp1_input` on this host. The CPU reading was the separate `k10temp` **Tctl** sensor. [AMD lists a 100°C Tjmax for the 7840HS](https://www.amd.com/en/support/downloads/drivers.html/processors/ryzen/ryzen-7000-series/amd-ryzen-7-7840hs.html). The release review used conservative local abort thresholds of 88°C GPU edge, 92°C CPU Tctl or less than 4 GiB available host RAM, sampled every 200 ms. Readings can jump between samples. These cutoffs are benchmark decisions, with no change to firmware or power settings.

The GPU reached 2,700 MHz in all completed runs. Most high-utilization samples reported that state. Brief lower clock states also occurred. The clock samples could not isolate thermal throttling from idling or normal power management. Peak system GTT was 7,582 / 7,847 / 2,328 MiB and VRAM use about 399 MiB for original FP32, optimized FP32 and FP16. GTT, process RSS and allocator figures overlap on this iGPU.

DeFormer-S ROCm original FP32, optimized FP32 and optimized FP16 were aborted at observed GPU edge readings of 89°C, 88°C and 95°C respectively. The DeFormer-M FP16 trial was aborted at 95°C. The four-core CPU DeFormer-S original FP32 trial reached 92.25°C Tctl and was aborted. No completed timings or quality comparisons for this excerpt were obtained for DeFormer. The earlier smaller-input results remain separate evidence. Full-song sustained speed and perceptual equivalence were outside the evidence from this review.

The original clip contained no exactly silent stereo frames. A separate copy muted the last second. Both the original FP32 BS-RoFormer path and the optimized FP16 path returned exact zero across all six stems for the last half-second, away from the mute transition. The optimized FP32 attempt on that variant reached the thermal cutoff. The synthetic DeFormer silence test passed in the worker suite.

## Stem Fission on Radeon 780M

Tested on the Ryzen 7 7840HS with integrated gfx1103 graphics, 32 GB shared RAM, AMD Torch 2.15.0 and TorchAudio 2.11.1 on ROCm 10.2.0. See the [installation and model guide](stem-fission.md). The input was an eight-second synthetic stereo sweep and noise fixture at 44.1 kHz. Large used its first four seconds. Dereverb used the eight-second vocal output of Small. One disposable process ran at a time, with two host threads. An external monitor stopped trials at 88°C GPU edge, 92°C CPU Tctl or under 4 GiB available memory. Unpaced Small and Demucs and early Large trials reached the GPU limit. A two-thread CPU reference reached the CPU limit. No results below include aborted runs.

| Model and mode | Load s | First s | Warm s | RTF | Peak device MiB | Max RSS MiB | GPU °C |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Small Medium BF16 | 0.43 | 58.46 | 49.51 | 6.19 | 1530 | 3006 | 68 |
| Large Medium BF16, bass only, 4 s | 0.77 | 123.09 | — | 30.77 first | 2763 | 4695 | 66 |
| Large High BF16, bass only, 4 s | 0.90 | 355.81 | — | 88.95 first | 2766 | 4678 | 69 |
| Dereverb Highest BF16 | 1.82 | 132.36 | — | 16.54 first | 2765 | 4682 | 68 |
| BS-RoFormer 4 FP16 | 1.68 | 6.35 | 4.76 | 0.60 | 1405 | 3411 | 79 |
| BS-RoFormer 6 FP16 | 1.94 | 6.86 | 5.02 | 0.63 | 1405 | 3413 | 86 |
| Demucs v4 FP32 | 0.24 | 35.15 | 9.72 | 1.22 | 841 | 2279 | 75 |
| Demucs v4 Fine-tuned FP32 | 1.10 | 61.11 | 38.84 | 4.86 | 841 | 2941 | 76 |

Load measures model setup with local weights. First and warm measure separate waveform calls in one process. RTF is elapsed seconds divided by source seconds, using warm where available. Each entry is one observation. Device memory is peak allocated Torch memory, RSS is process high water. They can overlap on this APU. The worker starts a fresh child per job. Cold startup, downloads, file hashing, queue, checkpoint and export costs are separate. The two Small windows averaged 24.75 s warm. BS 4 and 6 averaged 2.38 and 2.51 s per window. Large and Dereverb each processed one window. Short clips still incur padding and fixed work.

Stem Fission used bounded attention, 8192-row budgeting, convolution tiling, operation spacing and extra benchmark layer delays. Demucs used operation spacing and zero random shifts. BS used its existing FP16 auto attention, complex rotary path and batch size one without spacing. These timings describe the tested settings. Differences in pacing preclude equal-condition speed ratios. Historical DeFormer S and M measurements above used other conditions. Further runs were avoided given previous thermal stops. Large High ran three passes and took 2.89 times as long as Medium. On the near-silent synthetic bass estimate, their RMS difference was 0.00006685 against a Medium RMS of 0.00000714. This does not establish a quality benefit. Large full-song, multi-instrument and Highest timings remain unmeasured.

### Small precision comparison

The same four-second excerpt, Medium settings, bounded layers and benchmark pacing gave these first-call results. All outputs were finite. Relative L2 and spectral magnitude errors use the FP32 estimate as reference.

| Dtype | Seconds | Device MiB | Other relative L2 | Other spectral error | Largest RMS error across vocals, drums and bass |
| --- | ---: | ---: | ---: | ---: | ---: |
| BF16 | 32.23 | 1510 | 0.001011 | 0.000972 | 0.00001333 |
| FP16 | 37.87 | 1510 | 0.000191 | 0.000172 | 0.00000327 |
| FP32 | 85.74 | 2971 | — | — | — |

The three quiet stems have tiny denominators. BF16 relative L2 ranged from 0.64 to 2.61 on those estimates. FP16 was numerically closer to FP32 on this fixture, took longer than BF16 and saved no peak device allocation. Keep BF16 as the supported accelerated default. No general FP16 stability or music fidelity conclusion follows from this one test.

### Accuracy and recovery

- Two uninterrupted Small calls through the official pipeline with the same ROCm layer limits exactly matched all four preview WAV stems after killing the worker at 1/2 committed windows and explicitly resuming. Each stem had 352800 stereo frames. RMS error, maximum error step, spectral difference and relative L2 were zero. Before activation the interrupted job retained 50%, the waiting job retained its place and the individual pause survived. Resume through publication took 32.8 s. The following cached bass export took 3.44 s with about 34 MB peak device allocation. Static and mixer bass exports matched. This measures a whole resume and cache hit. Worst-case real pause latency depends on the active network and remaining passes.
- In a separate single-core CPU Django test with mocked Large forwards, a pinned bass estimate and 370000 input frames, the five window commits took 3.19–11.45 ms (median 6.55 ms). Requesting pause immediately before the first commit through finishing the attempt took 14.89 ms. Restoring that window took 5.99 ms. These measurements include local checkpoint file I/O under the test transaction. They exclude remaining GPU work, Celery, child startup, source validation and model loading.
- On four seconds, an earlier bounded BF16 GPU pass before convolution tiling ran in 28.11 s (3310 MiB allocated). An unmodified BF16 CPU reference in the AMD image under one-core quota and cooling took 126.34 s. Relative L2 for Other was 0.000671. The three near-silent estimates had relative errors of 0.40–0.52 and RMS errors below 0.000009. Treat these as cross-backend numerical differences.
- The two Dereverb outputs were finite and sample-aligned. The reverb estimate equaled input minus dry vocals exactly. Mocked network tests exercise all released schedules, rate restoration, residual dependency order and three-pass interruption. No physical reboot or real three-pass interruption was tested.
- No matched music multitracks were available for this protocol. The signal has no known vocal, bass or drum target. These checks cannot establish SDR, instrument leakage, listening quality or superiority on rock and metal. Prefer BS-RoFormer 4 for speed on this setup. Keep Large optional. For future aligned comparisons retain native vocals, drums and bass. Group BS six-stem Other with guitar and piano. Group DeFormer piano, ac_guitar, e_guitar, wind, pitched_perc, keys, sitar, sfx and strings as Other. Score corresponding targets individually.

Run `python -m scripts.benchmark_fission v1-Small input.wav output.npz --cool --bounded --rows 8192 --runs 2` inside an isolated, externally monitored worker with the weights volume. Use unique output paths. Supply `--reference` and optionally `--truth` with aligned, source-rate FP32 stereo NPZ arrays keyed by stem for per-source error and SI-SDR. Use `--stems bass --quality medium` for selective Large. The offline harness has no application queue access. Reserve the device and keep every other project idle before running.

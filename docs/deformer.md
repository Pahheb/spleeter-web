# Meta DeFormer

Choose **DeFormer-M** for quality and **DeFormer-S** to reduce compute and memory. Try a short excerpt first. Even four seconds of music can take minutes on a laptop. The paper and paper adversarial checkpoints are separate choices for reproducing the research configurations.

## Terms and attribution

[DeFormer](https://github.com/facebookresearch/DeFormer/tree/23e0b72043e043aa1e42f971c7fc40c1489ec874) © Meta Platforms, Inc. and affiliates. The [inference code](https://github.com/facebookresearch/DeFormer/blob/23e0b72043e043aa1e42f971c7fc40c1489ec874/LICENSE) and [official weights](https://huggingface.co/facebook/DeFormer/tree/5e8783ca563f997dc697bc10c0241a1e42d63ee7) are subject to [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/). Use only for noncommercial purposes under those terms. Obtain separate permission for commercial use. Retain the attribution, license link, notices and indication of changes when sharing. Check your rights to the input audio separately.

The MIT license for Spleeter Web remains unchanged. This adapter installs the external package only on request, overrides automatic BF16 on the model instance, uses upstream layer slicing and groups outputs. No Meta code or weights are vendored. An enabled worker image contains the external package and should stay private. Review the license before distributing images, offering a hosted service or combining this feature with other licensed software. The compatibility of any particular distribution needs its own review.

## Build from this checkout

For a fresh CPU installation, use a separate checkout with an empty media directory. Use a unique project name and ports. The stock Nginx entrypoint may rename the SSL template in the bind mount. Keep personal configuration and data out of Git.

```bash
export LOCAL_TAG=deformer-cpu ENABLE_CROSS_ORIGIN_HEADERS=1
export NGINX_PORT=127.0.0.1:18500 NGINX_PORT_SSL=127.0.0.1:18501
dc=(docker compose -p deformer-preview -f docker-compose.yml -f docker-compose.build.yml
    -f docker-compose.build.local.yml -f docker-compose.build.cpu.yml
    -f docker-compose.deformer.yml -f docker-compose.prod.yml -f docker-compose.prod.selfhost.yml)
"${dc[@]}" pull redis
"${dc[@]}" build api celery-slow frontend nginx
"${dc[@]}" up -d --no-build --pull never
```

Open http://127.0.0.1:18500. For NVIDIA, replace the first two files with `docker-compose.gpu.yml` and `docker-compose.build.gpu.yml`, drop `docker-compose.build.cpu.yml` and set `LOCAL_TAG=deformer-cuda` before building. The existing NVIDIA container runtime is required. The API advertises DeFormer at `GET /api/models/` only when enabled. The flag records configuration, so verify the worker can load the package too. Plain upstream images lack these changes.

For a non-Docker setup, install `requirements-deformer.txt` in the existing worker virtual environment after the regular pinned requirements. Set `DEFORMER_ENABLED=1` on the API and slow worker, apply migrations, rebuild the frontend and restart both services. The standalone feature uses `CPU_SEPARATION` to select CPU or NVIDIA. The combined version also supports per-model settings.

## Optional ZFTurbo low memory

The standard path already uses Meta's layer slicing. To add a switch to both creation forms, export `DEFORMER_ZFTURBO=1` before building and starting the stack. Rebuild the slow worker and recreate both the API and the worker. The switch is off on new jobs. Choose **Low memory (ZFTurbo)** to decode one instrument at a time with four attention rows per chunk. In this mode the worker uses batch 1, replacing Meta's activation slicing. The checkpoint, FP32 policy, full four-second context, resampling and Meta overlap-add are unchanged. Lower peak allocation may help a tight memory budget. Speed and output differences depend on the device. Try S and a short excerpt first.

The opt-in build fetches only [ZFTurbo's DeFormerLowMem adapter](https://github.com/ZFTurbo/Music-Source-Separation-Training/blob/83d87ed6b557a8779f784fad1f7ed99dcf04db4f/models/deformer/lowmem.py), its [notice](https://github.com/ZFTurbo/Music-Source-Separation-Training/blob/83d87ed6b557a8779f784fad1f7ed99dcf04db4f/models/deformer/NOTICE.md) and its [CC BY-NC 4.0 license](https://github.com/ZFTurbo/Music-Source-Separation-Training/blob/83d87ed6b557a8779f784fad1f7ed99dcf04db4f/models/deformer/LICENSE). Copyright © Meta Platforms, Inc. and affiliates. ZFTurbo adapted the forward pass. The installer verifies SHA-256 and redirects two imports to the pinned Meta model modules, which have identical source blobs to ZFTurbo's copies. It installs no training environment, extra weights or alternate stitching code. For a virtual environment use `python3.11 scripts/install_deformer_lowmem.py` after installing Meta's dependency, then enable the same flag in both services. Keep enabled images private.

Add `"lowmem": true` to `separator_args` only if `/api/models/` advertises `zfturbo`. The selection appears in the mix details and filename and survives recovery. Omitting it or explicitly sending false preserves the original job identity. A disabled installation can still play saved mixes.

## Cache and settings

On first use the slow worker downloads the selected file from the pinned Facebook repository into `pretrained_models/deformer/<revision>/`. Allow about 2.1 GB for all four files. The worker takes a per-file lock, verifies length and SHA-256, then atomically renames a temporary file. Cache hits are rechecked. If verification fails, move only the reported corrupt file aside and retry online. Restrict write access to the cache. Nothing needs to upload the source recording.

| Key | Checkpoint | Intended use |
| --- | --- | --- |
| `m` | `deformer_m.pt` | Recommended quality |
| `s` | `deformer_s.pt` | Lightweight |
| `paper` | `deformer_paper.pt` | Paper model |
| `paper_adv` | `deformer_paper_adv.pt` | Adversarial training variant |

To prefetch all four, after building, run the following from the shell containing the Compose array.

```bash
"${dc[@]}" run --rm --no-deps --entrypoint python3.11 celery-slow -c 'import django; django.setup(); from api.separators.deformer_separator import FILES, checkpoint; [print(checkpoint(k)) for k in FILES]'
```

Set environment values before recreating the worker. Use `DEFORMER_OFFLINE=1` to prohibit checkpoint downloads. `DEFORMER_BATCH_SIZE` defaults to 1. `DEFORMER_OVERLAP` defaults to 0.5 and accepts values from 0 to 0.95. A large overlap substantially increases work. Set the same default on the API and worker. Overlap is stored on the job. `DEFORMER_LOW_MEMORY=auto` and `1` use Meta's sliced operations, `0` uses the unsliced path and may exhaust memory. `DEFORMER_SLICE_ELEMENTS` limits activation slices. HIP defaults to 4194304, other runtimes use Meta's default. Reduce this if memory is short. The four-second window and FP32 precision remain fixed. A small synthetic model verifies sliced versus unsliced inference within numerical tolerance. Bitwise equality on every device is unverified.

## Mix and download

Choose a static or dynamic mix, then DeFormer, checkpoint, output mode and format. The mode buttons are labeled **4-stem**, **6-stem (guitar + piano)** and **12-stem (all)**. In a static mix, use the checkboxes to select which instruments to keep. Saved mixes display the checkpoint and mode, with a LowMem suffix when enabled. Hover over the model in an expanded song row to see the file format. The original slot order is drums, bass, vocals, piano, acoustic guitar, electric guitar, wind, pitched percussion, keys, sitar, sound effects and strings.

* Four outputs keep vocals, drums and bass, with every other slot summed into Other.
* Six outputs additionally keep piano and sum both guitars into Guitar. Other contains wind through strings.
* Twelve outputs keep the original slots. Select Load beside a track to decode it or Unload to release it. Five minutes of playback of twelve stereo stems at 44.1 kHz needs about 1.18 GiB of decoded buffers alone. Load all only with sufficient free memory.

Source audio is resampled to stereo 44.1 kHz for inference. Mono is duplicated. The official separator accumulates overlapping windows on CPU and trims to the input length at the source rate. Sums happen before encoding. Float WAV preserves peaks above full scale. FLAC uses 24-bit PCM. Bounded formats share one attenuation factor when necessary. Use WAV for archival or numeric comparisons. MP3 encoder delay, resampling to a supported rate and lossy reconstruction can affect playback.

Use the displayed row-order keys for mute and solo. Hold Shift, Ctrl or Cmd for multiple solos. Space toggles playback outside form controls. A custom export in any DeFormer mode includes every unmuted, solo-eligible track, even unloaded ones. The API stages temporary files and runs FFmpeg locally. Allow enough disk space for the stems and float mix. Other models use browser FFmpeg and require a secure context or localhost with cross-origin isolation. ZIP streams the original saved stems independent of the current mix settings.

## API and database

POST to `/api/mix/dynamic/` with an existing source track ID. Static jobs use `/api/mix/static/` and additionally include `"parts": ["vocals", "ac_guitar"]` for example. Select at least one but fewer than all displayed parts, matching existing static mix validation.

```json
{"source_track":"<uuid>","separator":"deformer","separator_args":{"checkpoint":"m","mode":12,"overlap":0.5},"bitrate":0}
```

`bitrate` accepts 0 for WAV, 1 for FLAC and 192, 256 or 320 for MP3. The canonical slot keys are in [api/stems.py](../api/stems.py). Dynamic responses include `parts` and `stem_urls` alongside legacy URL fields. GET `/api/mix/dynamic/<uuid>/stems.zip` for an archive. POST `{"gains":{...}}` to `/api/mix/dynamic/<uuid>/export/` with exactly one linear gain from 0 to 1 per native key.

Migration 0014 adds a nullable selection and child file records, replacing static uniqueness with separate indexes for legacy and canonical selections. Existing columns, records and media paths remain. Back up the database before upgrading. Keep the old database for rollback, since an older application cannot represent native mixes. Filename suffixes include the checkpoint, mode and overlap for local media recovery. Recovery ignores incomplete multi-file DeFormer sets. Test restoration on a copy.

## Tests

```bash
python3.11 manage.py check
python3.11 manage.py makemigrations --check --dry-run
python3.11 manage.py test api
DEFORMER_AUDIO_TESTS=1 python3.11 manage.py test api.test_deformer_audio
```

The last command needs the optional package and FFmpeg. It uses a small random network and synthetic audio. To smoke-test the weights, prefetch as above, disable downloads, run a short local WAV and inspect `celery-slow` logs, all stem lengths, selective playback and ZIP contents.

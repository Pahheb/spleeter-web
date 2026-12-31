# Persistent render queue

## Using the queue

Open **Render queue** on Home. Expand **Queue and recent renders** to see unfinished jobs in their queue order and the latest 30 terminal jobs. Waiting and paused rows can be reordered with the drag handle or the labelled **Move up** and **Move down** buttons. Running and Pausing rows stay outside the reorder controls. The mix table and the Mixer for unfinished dynamic mixes also expose controls. Closing a tab, refreshing the page or restarting just the web server leaves an active worker alone.

Queue order is stored in a durable rank on each job. Reordering only changes that rank: each job keeps its public submission number (`sequence`), pause reason and pause state, and newly submitted jobs append at the end. Moving a manually paused job above a queued job gives it priority once it is individually resumed; the worker skips it until then. After recovery with unfinished work, **Resume Queue** is still required. A stale reorder request receives a conflict with a fresh queue snapshot so a delayed drag cannot undo another change. Reordering also invalidates pending dispatch tokens for affected queued jobs, and claims recheck the eligible head under the same SQLite write lock.

**After recovery, choose Resume Queue to activate the queue.** Opening the site never schedules a render. If the worker is still checking files, wait for the worker indicator to clear. A newly submitted job waits behind a paused queue too.

| Action | Result |
| --- | --- |
| Pause Queue | Blocks new claims, invalidates pending dispatches and requests a safe stop for active renders. Queued jobs keep their positions. |
| Resume Queue | Runs eligible jobs in order, including resumable jobs suspended with the queue or interrupted by worker loss. Individual pauses, damaged checkpoints and jobs requiring Restart stay on hold. |
| Pause | Skips a waiting job. An active checkpointable job enters Pausing, finishes its current batch and commits before its inference process exits. Paused releases its slot for the next eligible job. |
| Resume | Makes a paused render eligible in its original position. A paused queue still requires Resume Queue. A currently running render keeps its turn. |
| Cancel | Stops work, removes the unfinished mix and discards its checkpoints. A Cancelled history row remains and the same mix can be submitted again. Deleting the source removes its history. |
| Restart from beginning | Explicitly discards saved progress after confirmation, checks the current input and takes the current worker profile. The job keeps its identity, position and requested mix options. It follows the global pause. |

Progress counts committed windows. The display reserves 100% for successful output publication, so fully committed inference can show 99% during finalization. A pause during preprocessing, resampling, encoding or cache work may wait for that operation. Resume may repeat input preparation, model loading, final normalization, resampling and encoding. No inference windows need repeating after the last batch commits. A valid full-stem cache hit can skip inference altogether.

| Separator | Active pause and interruption |
| --- | --- |
| DeFormer S, M, Paper, Paper Adv | Continue at the next batch for 4, 6 and 12 outputs, including selective static and dynamic mixes and the optional LowMem path. |
| BS-RoFormer | Continue at the next batch for 4, 5 with guitar, 5 with piano and 6 outputs, including selective static and dynamic mixes. |
| [Stem Fission](stem-fission.md) | Small and Dereverb resume at the next window. Large also saves completed instruments inside a window. New Large jobs also save completed refinement passes. Progress advances once the window commits. |
| Demucs v4 and Fine-tuned, request version 2 | Continue at the next segment with the recorded shift and member schedule. See [storage sizing](inference-quality.md#durability). |
| Older Demucs requests and Spleeter | Library calls own the whole render. Pausing an active job stops its process. **Restarts from beginning** requires a per-job Restart. Waiting jobs can be paused and resumed normally. |
| Pre-0016 In Progress | Paused as a legacy interruption with no invented progress. Requires Restart even for a checkpointable model. |

## Startup and scheduling

The SQLite database owns the queue. Redis carries delivery attempts. The slow Celery worker acquires an exclusive coordinator lock and runs recovery before starting consumption. Startup covers graceful stops, container replacement, crashes and reboots. The worker checks its checkpoint volume before advertising readiness.

- If any unfinished job exists, recovery closes the queue. Previously running jobs become interrupted pauses. A pending manual or global pause keeps its reason. Queued jobs remain Queued. Completed, Cancelled and Failed stay terminal. A manually paused job stays paused even if it is the only one.
- An explicit global pause survives an empty restart. A previously enabled empty queue can accept **new** work immediately. The first worker startup registers the worker's configuration before new submissions are accepted.
- The queue uses a monotonically increasing sequence and a public UUID per job. SQLite write transactions serialize submissions and controls. A claim requires the current worker session, queue generation, eligible queue head, matching dispatch token and free capacity. Pausing or recovering invalidates outstanding messages. Delayed, repeated or obsolete task names cannot authorize work. The coordinator retries lost dispatches.
- A per-attempt filesystem lock detects unexpected pool process loss. An abandoned active attempt suspends the queue. On Linux an inference child requests a parent-death signal. Normal shutdown requests a cooperative stop, with a three-minute Compose grace period. A hard stop falls back to the last commit.
- Run one slow worker per library with the standard Linux prefork pool. GPU and auto-device configurations have one active render slot. CPU-only deployments retain their configured parallelism. The device lock belongs to this project. Separate projects and external benchmark processes must be kept off the same accelerator during inference.

The web API reads `GET /api/render-queue/`. Send a JSON object to `POST /api/render-queue/pause/` or `POST /api/render-queue/resume/` with the current `generation` from GET. A stale activation is rejected. Reorder with `POST /api/render-queue/reorder/` and JSON `{"revision": <snapshot revision>, "jobs": [<ordered queued/paused job UUIDs>]}`. The list must contain every currently reorderable job exactly once; stale revisions, missing jobs, running/pausing jobs and duplicates return HTTP 409 with a fresh snapshot in the response body. Individual actions use `POST /api/render-jobs/<uuid>/<action>/` with `pause`, `resume`, `cancel` or `restart`. Each job lists its available actions. Refresh on a conflict. Existing mix responses retain their legacy status strings and include the detailed `render` object when managed by the queue.

## Checkpoints, storage and recovery

Compose mounts the private **render-checkpoints** volume at `/var/lib/spleeter/render-checkpoints` in the API and slow worker. Outside Docker set the same absolute `RENDER_CHECKPOINT_DIR` on both, or use the default directory beside the SQLite database. Keep it private and separate from served media, model downloads and the [optional native cache](performance.md#lossless-cache). It contains unencoded audio. Use a local filesystem with reliable exclusive locks, atomic rename, fsync and durable SQLite commits.

Version 1 uses the job's storage UUID as its directory. The job holds a frozen request and an execution plan. The request includes source digest, separator and arguments, selection, bitrate, requested precision and an allowlist of worker controls. At first inference the adapter records actual input and decoded sample identities, model and code digests, runtime and execution policy, exact ordered starts, native and decoded stem order, sample rates, lengths, channels, batch size, overlap, window length, blend and padding information. The execution plan is compared again on resume. These evaluation loops have no stochastic shifts or recurrent hidden state between batches. Input preparation is repeated and verified.

Every completed inference batch commits independently.

1. For the region from the first start in this batch up to the next unprocessed start, future windows can no longer change the samples. Save that prefix once. Separately save the unnormalized overlapping tail up to the end of the last processed window. The final batch seals through the end of the padded signal.
2. Write planar little-endian FP32 stem/channel data and one FP32 normalization plane to unique temporary files. Validate finite values, compute SHA-256, sync each file, rename to a unique checksummed name and sync the directory.
3. In a single SQLite transaction check the live attempt and previous count, insert the manifest row and advance committed progress. Recovery reads the immutable prefixes and the latest tail straight into the original accumulators. It never replays their weighted additions.
4. Keep one previous tail for recovery. Startup checks sizes, hashes, row order and boundaries, and removes unreferenced staging files. If only the newest batch is damaged and the preceding complete generation verifies, recovery rolls back to that generation and reports it. Missing earlier data, incompatible formats or changed source, weights or settings block continuation. Inspect the error before explicitly restarting. A disk-space pause can be resumed after freeing space.

**Maximum recomputation with intact durable storage is one uncommitted inference batch**, plus any incomplete finalization. Physical storage loss, undetected write-cache failures or damage to multiple files can require a backup or Restart. A job that never committed a batch starts at its first window.

For `S` decoded stems and `C` channels, each frame uses `4 × (S × C + 1)` bytes. Budget for padded frames, two overlap tails and space for an in-flight batch, plus source, encoded outputs, temporary working files and any cache. Five minutes at 44.1 kHz stereo uses about 656 MiB for six stems or 1.23 GiB for twelve, before padding and tails. The worker checks available space at initialization and each commit with a 16 MiB reserve. Other writers can still fill the disk. If SQLite itself runs out of space, free space and restart the worker to recover.

Completion, cancellation, explicit restart or deletion removes the old checkpoint files. Failed jobs retain data until restart or deletion. A completed native cache entry can outlive a render and is subject to its own eviction policy. Only complete validated native FP32 arrays enter that cache. Local encoded outputs are verified for an audio stream and staged as a complete directory. A guarded rename and database update publish them. After a crash between rename and commit the worker accepts identical files and refuses to overwrite different ones. Inspect the mix directory if that check fails. Remote object stores lack local atomic directory rename. Failed uploads receive best-effort cleanup and a hard stop can leave unreferenced objects.

### Extending inference settings

Keep newly introduced output-affecting parameters in the frozen request, resolved plan and native-cache identity. Include explicit defaults, pass schedule, augmentation and blending parameters rather than a mutable preset name. The current DeFormer overlap comes from the saved model arguments. The BS window and overlap come from the pinned configuration, whose hash is checked. Cache compatibility with pre-queue entries is restricted to their original geometry. A batch manifest has a JSON `state` field for model-specific continuation data, such as a refinement index or random state. Version incompatible layouts and validate the state before restoring. See the [current quality controls and request versions](inference-quality.md).

## Deployment and rollback

Use the [self-hosted guide](self-hosted.md) for prerequisites. Build this checkout with distinct image tags and a new Compose project, isolated media and fresh volumes. The example uses an unused loopback port and CPU. For ROCm use the matching device, groups and architecture from the [ROCm guide](rocm.md), and substitute `rocm` in the commands.

```bash
export SPL_PROJECT=spleeter-queue-trial LOCAL_TAG="queue-$(git rev-parse --short HEAD)"
export SPL_DATA_DIR="$HOME/.local/share/$SPL_PROJECT"
export SPL_MEDIA_DIR="$SPL_DATA_DIR/media" SPL_PERFORMANCE=1
export NGINX_PORT=127.0.0.1:18582 NGINX_PORT_SSL=127.0.0.1:18583
export SEPARATION_DEVICE=cpu
scripts/local-compose init
scripts/local-compose cpu build api celery-slow frontend nginx
scripts/local-compose cpu up -d --no-build --pull never
scripts/local-compose cpu exec -T api python3.11 manage.py showmigrations api
curl -fsS http://127.0.0.1:18582/api/render-queue/
```

For an existing library, stop writers and retain a consistent backup of SQLite, media, model files, configuration and any checkpoint volume together. Rehearse on an isolated copy. Never attach the same writable data to two versions. Keep the same Compose project name and volumes for restart or recreation. Avoid `down -v` and volume pruning. The library copy tool requires drained queues and cannot transfer an active render by copying media alone.

The web startup migration applies **0016_render_queue** after **0015_mix_inference_precision**. It adds queue, job and manifest tables, imports pending mixes by creation time and UUID, and projects old running mixes as waiting for explicit restart. Historical finished and failed mixes remain visible through their original mix rows. **0018_queue_reorder** adds the durable job rank, backfills it from the existing submission `sequence`, and adds the queue snapshot revision. Use the same code revision for the API, frontend and workers. Allow the worker to finish validation. Check the recovery banner before activating any work. The legacy `recover_interrupted_mixes` command skips managed jobs.

For rollback, pause the queue, wait for Pausing to finish, stop the new project and retain its data. Start the previous code only against its original pre-upgrade data or a verified matching backup on separate volumes. Do not feed the upgraded database or pending broker messages to the old worker. Reversing the schema discards render history and cannot reconstruct old in-flight tasks. Work created after the snapshot remains in the new project.

## Validation and measurements

The Radeon 780M trial used synthetic stereo noise and sweeps, 352,800 frames at 44.1 kHz, BS-RoFormer six-stem FP16, automatic attention, complex rotary, batch one and two inference windows. Each phase ran in a fresh process. Times exclude process startup, decoding, model load and encoding unless stated.

| Measurement | Observed |
| --- | --- |
| Optimized loop without checkpoints | 6.357 s |
| Uninterrupted loop with checkpoints | 6.067 s |
| Direct time in both checkpoint commits | 38.36 + 16.38 ms, about 0.90% of the checkpointed interval |
| Stored FP32 bytes at first pause / after final batch | 18,345,600 / 22,048,000 |
| Resume model load / restore and remaining inference | 1.686 s / 3.795 s |
| Forced worker loss at 50%, explicit activation to completed dynamic mix | 12.44 s end to end |
| Individual pause / global pause in separate preview runs | 3.47 s / 3.27 s |
| Device-wide GTT before / after individual pause | 2,574 / 305 MiB, includes other processes |

Single timings cannot resolve total overhead or a speedup. Identity hashing and startup validation are additional costs. Both checkpointed outputs matched the uncheckpointed reference sample for sample in all six stereo stems. Order and lengths matched. Best lag, maximum absolute error, relative L2, RMS error, spectral magnitude L2 and residual step within 10 ms of the resume boundary were zero. Full-weight DeFormer-S trials were stopped twice at 89°C GPU edge under the external 88°C cutoff. There is no full-weight DeFormer continuation result on this hardware. A small real CPU DeFormer network matched exactly across two interruptions with 48 kHz mono input, 0.3 overlap and selective decoding. See [thermal limitations](performance-results.md#thermal-limit-and-exclusions). The service has no automatic temperature guard.

Use a disposable test database and media root in the worker image. Run `python3.11 manage.py check`, `python3.11 manage.py makemigrations --check --dry-run` and `python3.11 manage.py test api`. Enable `SEPARATION_AUDIO_TESTS=1` and `DEFORMER_AUDIO_TESTS=1` with the optional dependencies. Enable `TILED_HIP_TESTS=1` only with a supported HIP device. Run `python3.11 -m scripts.test_render_recovery` for concurrent actions and six forced process exits around durable publication. In the frontend build image run `node test-render-queue.js` and `npm run build`.

For a short offline comparison on suitable hardware, use the [private benchmark setup](performance.md) and monitor temperatures independently. Use a fresh output directory and identical device, batch and precision settings for all phases. Run the following separately for each phase in order, allowing the system to cool between runs.

```bash
phase=reference  # then continuous, pause, resume
scripts/performance-bench rocm SEPARATION_DEVICE=rocm BS_ROFORMER_PRECISION=fp16 \
  BS_ROFORMER_ATTENTION=auto BS_ROFORMER_ROTARY=complex BS_ROFORMER_BATCH_SIZE=1 \
  python3.11 -m scripts.benchmark_resume bs_roformer_6s "$phase" /bench/signal.wav /bench/trial-1
```

Use a 44.1 kHz stereo input long enough for at least two windows. An optional `repeat` phase measures baseline variation. The harness stores raw outputs privately and prints alignment and error metrics. See the [milestone log](../RENDER_QUEUE_PROGRESS.md) for the isolated migration, browser, hard-stop and restart exercises.

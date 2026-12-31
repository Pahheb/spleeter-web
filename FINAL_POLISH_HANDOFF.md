# Final polish handoff

Branch `feature/final-polish-rebuild` lives at `/home/kostya/Documents/Tools/spleeter-web/.worktrees/final-polish-rebuild`. The authoritative baseline is `eda59ae629efd64fe41bffc8ac665cf91a3a331d`.

Delivery ref is `origin/feature/final-polish-rebuild`. The branch includes these independently validated milestones.

| Milestone | Commit |
| --- | --- |
| Queue reordering | `af5c69f` |
| Elapsed time and ETA | `d59d1d3` |
| Batch upload | `9a41d2c` |
| Automatic stem loading | `1ecd10f` |
| Local folder helper | `924e854` |

The tip records this handoff and stores checkpoint progress and elapsed time in the same row update. Keep database and application versions together during an upgrade. Migrations 0018–0020 add queue ranks, timing, and batch receipts. The baseline queue, checkpoint, and cache formats remain compatible.

## Validation and limits

The final backend pass ran 112 tests with three optional skips. Django checks, migration consistency, crash and queue-race checks, baseline-generated artifact upgrade, quality-campaign tests, frontend regressions, TypeScript, and the production build passed. Chromium verified partial batch submission, queue ordering, 12-stem playback and seeking, and the paired folder action in Dolphin. The isolated preview and bridge were stopped after testing.

ETA can be unavailable until comparable finalization data and sufficient committed progress exist. Sudden worker loss retains the last persisted active sample. The existing Tone.js mixer still holds decoded stems while they are loaded. Optional GPU validation was omitted.

## Local folder action on Arch Linux

Run the optional helper from a desktop terminal. Set the origin to the actual loopback web port and the root to the host media bind source's `separate` directory.

```bash
python3 scripts/open_result_folder.py \
  --app-origin http://127.0.0.1:18492 \
  --separation-root /home/kostya/Documents/Tools/spleeter-web/media/separate/
```

The helper opens a paired browser tab. Keep the helper running while using **Open in File Explorer** or **Copy Folder Path**. If the helper restarts, use the new paired tab. The app supplies relative published-file metadata. The helper supplies the host path only to its authorized local tab. The host directory and the Docker media bind must refer to the same files.

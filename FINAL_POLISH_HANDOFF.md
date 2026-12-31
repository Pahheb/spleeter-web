# Final polish handoff

Branch `feature/final-polish-rebuild` lives at `/home/kostya/Documents/Tools/spleeter-web/.worktrees/final-polish-rebuild`. The authoritative baseline is `eda59ae629efd64fe41bffc8ac665cf91a3a331d`.

See the progress file for verified milestones. The rebuild branch is unpublished while validation is in progress.

## Local folder action on Arch Linux

Run the optional helper from a desktop terminal. Set the origin to the actual loopback web port and the root to the host media bind source's `separate` directory.

```bash
python3 scripts/open_result_folder.py \
  --app-origin http://127.0.0.1:18492 \
  --separation-root /home/kostya/Documents/Tools/spleeter-web/media/separate/
```

The helper opens a paired browser tab. Keep the helper running while using **Open in File Explorer** or **Copy Folder Path**. If the helper restarts, use the new paired tab. The app supplies relative published-file metadata. The helper supplies the host path only to its authorized local tab. The host directory and the Docker media bind must refer to the same files.

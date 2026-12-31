# Automatic synchronized stem playback

Opening a completed dynamic mix now creates one playback session for all of its
stems automatically. The manual **Load all stems**, **Load** and **Unload**
controls are gone.

## Session design

- `frontend/src/components/Mixer/playback.ts` creates one `<audio>` element
  per stem. Each element uses `preload="auto"` and streams the stem URL, so the
  browser performs range requests against `/media/` (Nginx serves static media
  with byte ranges) and keeps decoder/buffer memory bounded instead of decoding
  every stem into a full Web Audio buffer.
- Metadata is collected from every stem. Play is enabled when all stems have
  reported metadata/duration, and duration is the largest stem duration.
- Media elements set `crossOrigin="anonymous"` before assigning their source so
  CORS-enabled cloud media remains loadable on pages using COEP isolation.
- Play, pause and seek are group operations. Playback starts every ready stem
  muted from the same session position, waits until every `play()` promise has
  settled, aligns the clocks, then unmutes the group. This prevents a ready stem
  from becoming audible while another is still starting. The session monitors
  the shared clock every 50 ms.
- Alignment compares each stem's `currentTime` with the first stem. Drift up to
  5 ms is ignored; larger drift is corrected with a small temporary playback-rate
  nudge (bounded to ±2%) so small drift is inaudible; drift over 50 ms is hard
  resynced. Group start/seek/resume always force-aligns to the target position.
- A `waiting` event on any stem pauses the group, remembers the session
  position, and shows a buffering notice. Once every stem can play again, the
  group seeks back to that remembered position and resumes together.
- Mute, solo and volume changes are applied to the HTML media element volumes
  through the existing row/shortcut UI. Export and individual stem downloads
  are unchanged.
- The session is keyed by mix ID plus ordered stem URLs. Changing the mix
  disposes the old sessions (removes all listeners, pauses, clears `src`, calls
  `load()`), resets channel state and creates a fresh session; unmount does the
  same cleanup.

## Validation

`frontend/test-playback.js` runs deterministic synthetic media fixtures with
per-stem clock drift and aligned impulse crossings:

- a 300-second 12-stem fixture tracks impulse crossings at 60 seconds and keeps
  position/impulse spread under 12 ms, compared with the much larger drift of
  the old independent/Tone.js-style baseline;
- delayed `play()` completion keeps the group muted until alignment, CORS mode
  is set before loading, and seeking exactly to the end stops instead of
  restarting playback;
- seek while playing with a stalled stem, and a mid-playback `waiting`
  interruption, freeze the group, resume from the saved position and remain
  aligned across a later impulse;
- overlapping seek/start operations use a generation fence: a stale play
  promise cannot unmute the group or start the monitor after a replacement
  seek or resume operation has taken over;
- paused seeks, natural end/reset, slow-stem priming, error handling, listener
  and source disposal, mix-change cleanup and removal of the manual load UI.

Run it with the frontend image:

```sh
docker run --rm --entrypoint sh \
  -v "$PWD/frontend/src:/webapp/frontend/src" \
  -v "$PWD/frontend/test-playback.js:/webapp/frontend/test-playback.js" \
  -w /webapp/frontend spleeter-local/frontend:quality-v2 \
  -c 'node test-playback.js'
```

The test uses deterministic media doubles; it does not capture real browser
audio or exercise a cross-origin COEP deployment. Validate those deployment
conditions separately when configuring a cloud media origin.

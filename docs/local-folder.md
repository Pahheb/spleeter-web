# Local result folder action

Completed results expose a compact folder action that asks an opt-in helper on the
desktop to open the published result directory in the file manager.

## Eligibility and local mapping

`api/local_folder.py` resolves the common parent directly from stored outputs:

- `StaticMix.file` for static results.
- Every `DynamicMix.stem_files()` entry, including `DynamicMixStem` additional
  stems, for dynamic results.

The endpoint `GET /api/local-folder/<kind>/<uuid>/` returns `200` with the host
folder path only when all of these hold:

- The file storage is the local filesystem (`storage_is_local()`); cloud storage
  is ineligible.
- The mix status is `Done` (published).
- At least one output file is stored.
- Every output field name is a safe relative path whose parent is exactly
  `<SEPARATE_DIR>/<mix.id>`. Legacy results stored directly in the separate root,
  missing outputs, and outputs in disagreeing folders are ineligible (`409`).
- Every output exists as a regular file and no path component is a symlink under
  the media root.

Eligibility is computed from existing fields, so no database migration is needed.
`GET /api/local-folder/` reports whether the feature is configured for this
deployment. The feature is opt-in through environment variables read by
`api/local_folder.py` (no settings or Compose files are changed):

- `LOCAL_FOLDER_HOST_ROOT`: absolute host path corresponding to the configured
  separate directory. For the local installation this is
  `/home/kostya/Documents/Tools/spleeter-web/media/separate/`; the isolated
  preview uses its own temporary root.
- `LOCAL_FOLDER_HELPER_URL`: loopback HTTP URL of the helper, for example
  `http://127.0.0.1:18765`.
- `LOCAL_FOLDER_TOKEN`: per-session token of at least 16 non-whitespace
  characters shared with the helper.

If any value is absent or invalid, storage is remote, or the mapping is not
available, the config and eligibility responses are unavailable and the frontend
hides the action. Remote deployments therefore never show it.

## Loopback helper

`scripts/folder_helper.py` is a standard-library-only process that runs as the
desktop user on the host, not in a container, and needs no Docker socket, host
filesystem mount or session bus access. Start it with a fresh per-session token:

```bash
python3 scripts/folder_helper.py \
  --root /home/kostya/Documents/Tools/spleeter-web/media/separate/ \
  --app http://127.0.0.1:18492 \
  --token "$LOCAL_FOLDER_TOKEN"
```

It listens on `127.0.0.1:18765` by default. `--opener` defaults to `xdg-open` and
can be replaced with a stub executable for tests. For the isolated preview use
the same command with the preview's loopback origin and temporary host root.

The helper validates:

- The browser `Origin` exactly matches the configured loopback app origin for
  CORS preflight and `POST /open`; missing or other origins are rejected.
- `Authorization: Bearer <token>` matches the session token using a constant-time
  comparison.
- The JSON body has exactly `kind` (`static` or `dynamic`) and a canonical
  lowercase UUID `id`, with bounded size and `application/json`.
- It asks the configured app at `/api/local-folder/<kind>/<id>/` for the
  published folder ID, rather than trusting a browser-supplied path.
- The resolved folder is a real directory named by that UUID directly under the
  trusted host root. Traversal, wrong IDs, symlinks, missing folders and
  unpublished results are rejected before launching.
- `xdg-open` is invoked with a single validated absolute directory argument and
  no shell. A non-zero exit is reported as a launch failure; an opener that stays
  in the foreground after opening a desktop window (observed with Dolphin under
  a non-KDE desktop) is treated as launched once it has stayed running for the
  short probe interval.

## Frontend action and fallback

`frontend/src/components/FolderAction.tsx` first checks the config and mix
eligibility. It remains hidden unless both are available and eligible. Clicking
the folder button posts `{kind, id}` to the helper with the session token. If the
helper is unreachable, rejects the request, or launching fails, the component
offers **Copy Folder Path** using the already validated local path (clipboard
API with a textarea fallback). This is wired into completed static/dynamic rows
in `MixTable` and the completed dynamic mixer header.

## Validation

- `api/test_local_folder.py`: eligibility, additional stems, legacy/missing/
  disagreeing outputs, unpublished statuses, cloud storage, symlinks, config.
- `scripts/test_folder_helper.py`: exact stub-opener argument capture, origin/
  preflight/token rejection, malformed identifiers/JSON, traversal, symlink,
  unpublished/error responses, opener failure, foreground desktop opener,
  config validation.
- `frontend/test-folder-action.js`: config/eligibility hiding, helper request
  shape, error handling, copy fallback and action markup.

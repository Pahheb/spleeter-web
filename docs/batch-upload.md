# Batch upload and folder submission

The upload dialog keeps the single-file and YouTube flow and adds a **Batch files or folder** mode.

- Multi-file selection, drag-and-drop and `<input webkitdirectory>` folder selection collect local files.
- Relative paths are used for display and deterministic ordering only: path, file name, size, modified time and original selection order form a stable tie-breaker. Unsupported extensions are summarized by type before submission; the server still validates every file's size, MIME type, content and extension.
- One shared model, inference configuration, output format and (for static mixes) selected-parts set applies to the batch. Static batches require at least one selected part and leave one unchecked. Dynamic batch dereverb accepts an explicit `isolated` vocal input for uploaded vocal-only files; existing-mix references remain track-specific in the ordinary modal.
- Files are submitted sequentially in selection order to `POST /api/batch/items/` as multipart form data containing the file, `idempotency_key`, `kind` (`static` or `dynamic`) and JSON `config`.
- Each request runs inside the existing queue write lock and reuses `SourceFileSerializer`, `FullSourceTrackSerializer`, `FullStaticMixSerializer`/`FullDynamicMixSerializer`, source fingerprinting and `render_queue.enqueue()`. The source file, source track, mix and render job commit atomically. On a validation or write failure the transaction rolls back and the uploaded file is deleted. Processing continues to the next item.
- `BatchSubmission` (migration `0020_batch_submission`) stores the durable per-item idempotency key and original JSON result. Repeating a completed key returns the same source, mix and render identifiers with `replayed: true` and creates no duplicate rows or files. Failed writes never leave a key, so retrying a failed item is allowed.
- The batch summary lists each item's status and error, reports succeeded/failed counts and lets the user retry only failed/pending items with their original keys. Home data refreshes when the batch run completes. The existing queue stays in charge of global pause, ordering and capacity.

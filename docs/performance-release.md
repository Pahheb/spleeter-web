# Deploying the performance release locally

This procedure replaces the active site at port 80 with a separate Compose project. It copies your current `spleeter-library` SQLite database, media and model cache. The existing project stays available for rollback with its own data. Run from Bash with Docker running and set `PERFORMANCE_CHECKOUT` to the absolute path of the performance checkout. Use the existing performance checkout and a fresh destination project.

## Build before taking the site offline

```bash
cd "$PERFORMANCE_CHECKOUT"
export SPL_PROJECT=spleeter-optimized
export SPL_DATA_DIR="$HOME/.local/share/$SPL_PROJECT"
export SPL_MEDIA_DIR="$SPL_DATA_DIR/media"
export LOCAL_TAG="optimized-$(git rev-parse --short HEAD)"
export ROCM_ARCH=gfx1103 ROCM_RENDER_DEVICE=/dev/dri/renderD128
export SEPARATION_DEVICE=rocm DEFORMER_ZFTURBO=1 SPL_PERFORMANCE=1
export NGINX_PORT=127.0.0.1:80 NGINX_PORT_SSL=127.0.0.1:443
export DEFORMER_PRECISION=auto BS_ROFORMER_PRECISION=auto
unset DEFORMER_ATTENTION BS_ROFORMER_ATTENTION DEFORMER_ROTARY BS_ROFORMER_ROTARY
unset ROCM_TUNING_FILE BS_ROFORMER_COMPILE NATIVE_CACHE_DIR
(
set -euo pipefail
test -z "$(docker ps -aq --filter "label=com.docker.compose.project=$SPL_PROJECT")"
if docker volume inspect "${SPL_PROJECT}_sqlite-data" >/dev/null 2>&1; then
    echo 'Destination database already exists' >&2
    exit 1
fi
scripts/local-compose init
scripts/local-compose rocm build api celery-slow frontend nginx
)
```

Keep these exports for all later commands. Supported DeFormer and BS-RoFormer jobs default to FP16 on this Radeon worker. The same procedure works in a different checkout by setting its path and a unique project, port and image tag.

## Copy the library and switch

Run this section only at cutover. Drain pending uploads and separations and close the original site in your browser. The SQLite copy rejects queued or in-progress records and verifies all referenced media. Keep the port closed to clients until verification completes. The copy assumes Btrfs reflink support in your home filesystem. Keep an independent backup as usual. If the media copy fails, use the rollback commands, then choose a fresh destination project for another attempt.

Save and run this block in the same shell so it stops on any failed command.

```bash
(
set -euo pipefail
old_project=spleeter-library
old_api=$(docker ps -q --filter "label=com.docker.compose.project=$old_project" \
    --filter label=com.docker.compose.service=api)
test -n "$old_api"
old_media=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/webapp/media"}}{{.Source}}{{end}}{{end}}' "$old_api")
old_db=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/webapp/sqlite"}}{{.Name}}{{end}}{{end}}' "$old_api")
test -d "$old_media"
test -n "$old_db"
test "$old_media" != "$SPL_MEDIA_DIR"
test -z "$(find "$SPL_MEDIA_DIR" -mindepth 1 -print -quit)"
test -z "$(docker ps -aq --filter "label=com.docker.compose.project=$SPL_PROJECT")"
if docker volume inspect "${SPL_PROJECT}_sqlite-data" >/dev/null 2>&1; then
    echo 'Destination database already exists' >&2
    exit 1
fi
mapfile -t old_ids < <(docker ps -q --filter "label=com.docker.compose.project=$old_project")
test "${#old_ids[@]}" -eq 5
docker update --restart=no "${old_ids[@]}"
docker stop --timeout 60 "${old_ids[@]}"
cp -a --no-preserve=ownership --reflink=always "$old_media/." "$SPL_MEDIA_DIR/"
scripts/local-compose rocm create --no-build --pull never
docker run --rm --network none \
    --mount "type=volume,source=$old_db,target=/library/sqlite,readonly" \
    --mount "type=bind,source=$SPL_MEDIA_DIR,target=/library/media" \
    --mount "type=volume,source=${SPL_PROJECT}_sqlite-data,target=/destination" \
    -e DJANGO_SETTINGS_MODULE=django_react.settings_docker \
    --entrypoint python3.11 "spleeter-local/backend:$LOCAL_TAG" -m scripts.prepare_library prepare
docker run --rm --network none \
    --mount type=volume,source=spleeter-library_pretrained-models,target=/source,readonly \
    --mount "type=volume,source=${SPL_PROJECT}_pretrained-models,target=/target" \
    --entrypoint sh "spleeter-local/backend:$LOCAL_TAG" -ec 'cp -a /source/. /target/'
scripts/local-compose rocm up -d --no-build --pull never
curl -fsS --retry 30 --retry-all-errors --retry-delay 2 http://127.0.0.1/api/models/
scripts/local-compose rocm ps
)
```

Play a saved result and then create a short six-stem separation. Select Reference (FP32) in either mix form when you want FP32 for that job. See [the performance guide](performance.md) for deployment-wide overrides. The new project owns a frozen copy of the old library plus any new work created after cutover.

## Interrupted jobs and rollback

The `integration-before-performance` tag identifies the source baseline. Use the retained original project for operational rollback. It has its own database at the old schema version.

After an abrupt shutdown, interrupted separations can remain marked In Progress. Drain and stop **all** separation workers connected to this database before updating their status. Run with only the command name first to see the count. The update preserves files, source tracks, completed mixes and queued jobs. Delete only the failed separation record in the UI when you are ready to submit it again.

```bash
scripts/local-compose rocm stop --timeout 60 celery-slow
scripts/local-compose rocm run --rm --no-deps --entrypoint python3.11 api manage.py recover_interrupted_mixes
scripts/local-compose rocm run --rm --no-deps --entrypoint python3.11 api manage.py recover_interrupted_mixes --workers-stopped
scripts/local-compose rocm up -d --no-build --pull never celery-slow
```

Separation restarts from the beginning on resubmission. A cached native result can be reused when eligible. A crash partway through publication may leave files that you can inspect through media recovery.

To return to the original project, retain the optimized project and its data for later use. Run with the same exports.

```bash
(
set -euo pipefail
mapfile -t new_ids < <(docker ps -q --filter "label=com.docker.compose.project=$SPL_PROJECT")
if (( ${#new_ids[@]} )); then
    docker update --restart=no "${new_ids[@]}"
    docker stop --timeout 60 "${new_ids[@]}"
fi
for service in redis api celery-fast celery-slow nginx; do
    id=$(docker ps -aq --filter label=com.docker.compose.project=spleeter-library \
        --filter "label=com.docker.compose.service=$service")
    test -n "$id"
    docker update --restart=always "$id"
    docker start "$id"
done
curl -fsS --retry 30 --retry-all-errors --retry-delay 2 http://127.0.0.1/api/models/
)
```

If you later switch back to the prepared optimized project, drain and stop the original project first, run the optimized startup command from the cutover section, then restore its restart policy as needed. Mixes created after the library copy remain in the project where they were created.

# Running the combined version

Read [DeFormer's noncommercial terms](deformer.md) before installing its worker. See [AMD setup](rocm.md) for driver and operator checks. This is a self-hosted application. Keep it on a trusted network. The preview below binds only loopback.

## Separate preview

Run these commands from the integration checkout. The script has no host driver installer. Its `init` command creates a new media directory and a private copy of the Nginx templates outside the checkout. The separate project owns its own SQLite, Redis, worker state, model cache and assets. Choose a new project if the default is already in use.

```bash
export SPL_PROJECT=spleeter-preview
export SPL_DATA_DIR="$HOME/.local/share/$SPL_PROJECT"
export ROCM_RENDER_DEVICE=/dev/dri/renderD128 ROCM_ARCH=gfx1103
export SEPARATION_DEVICE=rocm
scripts/local-compose init
scripts/local-compose rocm config --images
scripts/local-compose rocm pull redis
scripts/local-compose rocm build api celery-slow frontend nginx
```

Save other work before the first GPU operation. Verify the target and render node on your own machine. Then run the probe and start the services.

```bash
scripts/local-compose rocm run --rm --no-deps --entrypoint python3.11 celery-slow -m api.devices --device rocm
scripts/local-compose rocm up -d --no-build --pull never
scripts/local-compose rocm ps
curl -fsS --retry 30 --retry-connrefused --retry-delay 2 http://127.0.0.1:18492/api/models/
scripts/local-compose rocm logs --tail=50 celery-slow
```

Open http://127.0.0.1:18492 after the frontend build, static collection and migrations complete. A successful frontend container exits with status zero. Upload a short track and start a dynamic mix. Verify the worker log shows the requested backend. DeFormer downloads a checkpoint on first use. Check [timings](benchmarks.md) before submitting long recordings. To stop the preview use `scripts/local-compose rocm stop`. Keep the same exported settings for future operations.

For CPU use the following in a fresh shell with the same project and data settings. This uses a separate worker build without mapping devices. For NVIDIA substitute `cuda` for `cpu` and check the NVIDIA container runtime first.

```bash
export SPL_PROJECT=spleeter-preview SPL_DATA_DIR="$HOME/.local/share/spleeter-preview"
export SEPARATION_DEVICE=cpu
scripts/local-compose init
scripts/local-compose cpu pull redis
scripts/local-compose cpu build api celery-slow frontend nginx
scripts/local-compose cpu up -d --no-build --pull never
```

### Explicit Compose equivalent for AMD

The script sets project-specific image tags and uses only the local Dockerfiles for application services. Redis is the only service pulled. The fast worker shares the API image. The CPU wheel argument applies to the ordinary backend. The ROCm Dockerfile installs its own pinned torch packages. With the directory initialized above, the equivalent Bash commands are

```bash
export ROCM_ARCH=gfx1103 ROCM_RENDER_DEVICE=/dev/dri/renderD128 SEPARATION_DEVICE=rocm
export RENDER_GID=$(stat -c %g "$ROCM_RENDER_DEVICE")
export VIDEO_GID=$(getent group video | cut -d: -f3)
export SPL_PROJECT=spleeter-preview SPL_DATA_DIR="$HOME/.local/share/spleeter-preview"
export LOCAL_TAG="$SPL_PROJECT-rocm" ENABLE_CROSS_ORIGIN_HEADERS=1
export NGINX_PORT=127.0.0.1:18492 NGINX_PORT_SSL=127.0.0.1:18493
dc=(docker compose -p "$SPL_PROJECT"
    -f docker-compose.yml -f docker-compose.build.yml
    -f docker-compose.build.local.yml -f docker-compose.build.cpu.yml
    -f docker-compose.deformer.yml -f docker-compose.rocm.yml -f docker-compose.build.rocm.yml
    -f docker-compose.prod.yml -f docker-compose.prod.selfhost.yml -f docker-compose.local-data.yml)
"${dc[@]}" pull redis
"${dc[@]}" build api celery-slow frontend nginx
"${dc[@]}" up -d --no-build --pull never
```

## Updating an existing combined deployment

Identify the correct Compose project, bind mounts and container image tags first. Keep a backup of the SQLite volume and media. Drain jobs before replacing workers. A running container retains its previous code until recreated. For a combined deployment named `integration` that already uses this checkout's own `media` and `nginx/templates` directories and listens on 80 and 443, use the following in a fresh shell. These settings publish to all host interfaces, just as in the original production overlay. Keep your existing bind addresses if different.

```bash
export SPL_PROJECT=integration SPL_DATA_DIR="$PWD"
export NGINX_PORT=80 NGINX_PORT_SSL=443
export ROCM_RENDER_DEVICE=/dev/dri/renderD128 ROCM_ARCH=gfx1103
export SEPARATION_DEVICE=auto
export LOCAL_TAG="local-$(git rev-parse --short HEAD)"
scripts/local-compose rocm config --images
scripts/local-compose rocm build api celery-slow frontend nginx
scripts/local-compose rocm up -d --no-build --pull never
```

To return to the previous combined build, set `LOCAL_TAG` back to its retained value and run the same `up` command. For example, if the old tags were `spleeter-local/backend:combined` and `spleeter-local/rocm:combined`, keep the other exports above and run

```bash
export LOCAL_TAG=combined
scripts/local-compose rocm config --images
scripts/local-compose rocm up -d --no-build --pull never
```
Use this only across compatible schemas. For an older upstream deployment use the independent data procedure below.

## Optional cutover from an upstream library

Use this procedure only when deliberately switching services. It preserves the upstream project and creates a separate copy for migration. It assumes local filesystem storage, a stopped or drainable upstream Compose project named `spleeter-web`, its original checkout two levels above this linked worktree, and Btrfs on the media filesystem. For other directory layouts set `oldroot` accordingly. **Do not start a second application against the same SQLite database.** Secure separate backups first. Copies on one filesystem are not protection against disk failure.

In Bash, start from the integration worktree with a new project name. Restore any custom configuration through your usual private environment. Confirm available disk space for the model cache and growing media. Build before downtime.

```bash
set -euo pipefail
oldroot=$(cd ../.. && pwd)
old=(docker compose --project-directory "$oldroot" -p spleeter-web
     -f "$oldroot/docker-compose.yml" -f "$oldroot/docker-compose.prod.yml"
     -f "$oldroot/docker-compose.prod.selfhost.yml")
export SPL_PROJECT=spleeter-upgrade SPL_DATA_DIR="$HOME/.local/share/spleeter-upgrade"
export LOCAL_TAG="upgrade-$(git rev-parse --short HEAD)"
export ROCM_RENDER_DEVICE=/dev/dri/renderD128 ROCM_ARCH=gfx1103 SEPARATION_DEVICE=auto
export NGINX_PORT=127.0.0.1:18510 NGINX_PORT_SSL=127.0.0.1:18511
test ! -e "$SPL_DATA_DIR"
test -d "$oldroot/media"
docker volume inspect spleeter-web_sqlite-data spleeter-web_pretrained-models >/dev/null
test -z "$(docker volume ls -q --filter name=^spleeter-upgrade_)"
scripts/local-compose init
scripts/local-compose rocm pull redis
scripts/local-compose rocm build api celery-slow frontend nginx
scripts/local-compose rocm create --no-build --pull never
"${old[@]}" ps -a
```

Once the old queues are empty, freeze writes and copy data. The command fails if the destination volumes are populated. If reflinks are unavailable, leave the original in place and use a fully provisioned independent copy instead. The temporary container has read-only source mounts and no network. Do not copy Redis queues or Celery task state.

```bash
"${old[@]}" stop
cp -a --reflink=always "$oldroot/media/." "$SPL_DATA_DIR/media/"
for suffix in sqlite-data pretrained-models; do
    docker run --rm --network none --entrypoint sh \
      -v "spleeter-web_$suffix:/source:ro" -v "${SPL_PROJECT}_$suffix:/target" \
      "spleeter-local/backend:$LOCAL_TAG" -ec 'test -z "$(ls -A /target)" && cp -a /source/. /target/'
done
scripts/local-compose rocm up -d --no-build --pull never
scripts/local-compose rocm logs --tail=60 api
```

Verify the copied tracks, old mixes, recovery and a new separation at http://127.0.0.1:18510. To switch HTTP ports, drain and stop any other project occupying them first. If a separate project named `integration` currently occupies 80 and 443, the following block stops only that project before changing ports. Skip the first two commands if it is absent. Replace the bind addresses with the prior values for LAN use.

```bash
running=$(docker ps -q --filter label=com.docker.compose.project=integration)
if [[ -n "$running" ]]; then docker stop $running; fi
export NGINX_PORT=127.0.0.1:80 NGINX_PORT_SSL=127.0.0.1:443
scripts/local-compose rocm up -d --no-build --pull never
```

The HTTP configuration does not provision HTTPS. Carry over custom certificates and proxy settings separately when applicable.

## Rollback

In the same Bash session, stop the upgraded stack, then start the desired parked project. To return to unmodified upstream with the pre-cutover data and retained images, use

```bash
scripts/local-compose rocm stop
"${old[@]}" start redis api celery-fast celery-slow nginx
"${old[@]}" ps
```

To return to the previously active combined project instead, use `docker start $running` in Bash after stopping the upgrade and confirming the captured list. Do not start both on the same ports. Post-cutover changes remain in the upgraded project and need deliberate reconciliation. Keep both data copies. Avoid `down -v`, database downgrades and automatic pruning.

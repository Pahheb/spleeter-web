#!/bin/bash

CELERY_SLOW_QUEUE_CONCURRENCY="${CELERY_SLOW_QUEUE_CONCURRENCY:-1}"

echo "Starting Celery (slow)"

mkdir -p celery

exec celery -A api worker --prefetch-multiplier=1 -l INFO -Q slow_queue \
    --concurrency $CELERY_SLOW_QUEUE_CONCURRENCY \
    --statedb=./celery/celery-slow.state

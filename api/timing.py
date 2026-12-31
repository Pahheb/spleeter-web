"""Attempt-scoped runtime timing and conservative remaining-time estimates.

Timing writes are advisory: an inference must never fail because an update could
not be recorded. Every write is guarded by the attempt token and active status,
so delayed messages, pause/restart and shutdown recovery cannot double count.
"""
import logging
import time

from django.db import transaction

from .models import RenderJob as Job

LOG = logging.getLogger(__name__)
STAGES = ('preparing', 'loading', 'inferring', 'encoding', 'publishing')
MAX_SAMPLES = 16
TOUCH_INTERVAL = 2.0
_last_touch = {}


def now():
    """Monotonic clock, injectable in tests. Linux shares CLOCK_MONOTONIC across processes."""
    return time.monotonic()


def attempt_of(owner):
    return getattr(owner, '_attempt', None) or getattr(
        getattr(owner, 'session', None), 'attempt', None)


def _elapsed(job, state):
    base = int(state.get('base_ms', job.elapsed_ms or 0))
    stored = int(job.elapsed_ms or 0)
    if (state.get('attempt') == str(job.attempt) and job.attempt is not None
            and job.status in Job.ACTIVE and state.get('anchor') is not None):
        delta = max(0.0, now() - float(state['anchor'])) * 1000.0
        return max(stored, base + int(delta))
    return max(stored, base)


def _append_sample(state, elapsed, fraction, stage):
    samples = list(state.get('samples') or [])
    fraction = max(0.0, min(1.0, float(fraction)))
    item = {'ms': int(elapsed), 'p': round(fraction, 6), 'stage': stage}
    if samples and samples[-1].get('stage') == stage and samples[-1].get('ms') == item['ms']:
        samples[-1] = item
    else:
        samples.append(item)
    state['samples'] = samples[-MAX_SAMPLES:]


def _fraction(job, state):
    partial = float((state.get('partial') or {}).get('fraction') or 0.0)
    if job.total:
        done = job.committed + max(0.0, min(1.0, partial))
        return max(0.0, min(1.0, done / job.total))
    if state.get('inference_done'):
        return 1.0
    return None


def _mutate(attempt, fn, statuses=Job.ACTIVE):
    if not attempt:
        return None
    result = None
    try:
        from . import render_queue as rq
        with rq.locked():
            job = Job.objects.filter(attempt=attempt).first()
            if not job or job.status not in statuses:
                return None
            state = dict(job.timing or {})
            if state.get('attempt') != str(attempt):
                return None
            elapsed = _elapsed(job, state)
            result = fn(job, state, elapsed)
            if result is None:
                return None
            new_elapsed = max(int(job.elapsed_ms or 0), int(elapsed),
                              int(result.get('elapsed_ms', elapsed)))
            state['elapsed_ms'] = new_elapsed
            job.elapsed_ms = new_elapsed
            job.timing = state
            job.save(update_fields=['elapsed_ms', 'timing'])
    except Exception:
        LOG.warning('Unable to persist timing milestone for attempt %s', attempt, exc_info=True)
        return None
    return result


def begin(job, attempt):
    """Initialize timing for a new attempt, preserving elapsed work across a resume."""
    existing = dict(job.timing or {})
    base = int(job.elapsed_ms or 0)
    state = dict(existing)
    state.update(attempt=str(attempt), anchor=now(), base_ms=base,
                 stage='preparing', stage_entered_ms=base, finalized=False)
    state.setdefault('samples', [])
    state.setdefault('stage_ms', {})
    state.setdefault('stage_count', {})
    state.pop('partial', None)
    state.pop('stage_progress', None)
    job.elapsed_ms = base
    job.timing = state
    return state


def start(attempt):
    """Record anchor for a claimed job. Called under the queue write lock."""
    job = Job.objects.filter(attempt=attempt).first()
    if not job or job.status not in Job.ACTIVE:
        return
    job.timing = begin(job, attempt)


def _set_stage(job, state, elapsed, stage):
    previous = state.get('stage')
    if previous == stage:
        return False
    entered = int(state.get('stage_entered_ms') or 0)
    duration = max(0, int(elapsed) - entered)
    if previous in STAGES:
        durations = dict(state.get('stage_ms') or {})
        counts = dict(state.get('stage_count') or {})
        durations[previous] = int(durations.get(previous, 0)) + duration
        counts[previous] = int(counts.get(previous, 0)) + 1
        state['stage_ms'] = durations
        state['stage_count'] = counts
    state['stage'] = stage
    state['stage_entered_ms'] = int(elapsed)
    state.pop('stage_progress', None)
    fraction = _fraction(job, state)
    if stage == 'inferring':
        _append_sample(state, elapsed, 0.0 if fraction is None else fraction, stage)
    elif stage == 'encoding':
        _append_sample(state, elapsed, 0.0, stage)
    return True


def stage(attempt, name):
    if not attempt or name not in STAGES or name == 'preparing' and attempt is None:
        return None
    if not attempt:
        return None

    def apply(job, state, elapsed):
        if state.get('finalized'):
            return None
        if _set_stage(job, state, elapsed, name):
            state['elapsed_ms'] = elapsed
            return state
        return None

    return _mutate(attempt, apply)


def touch(attempt):
    """Throttled elapsed-only sample during long child operations."""
    if not attempt:
        return None
    key = str(attempt)
    current = now()
    previous = _last_touch.get(key)
    if previous is not None and current - previous < TOUCH_INTERVAL:
        return None

    def apply(job, state, elapsed):
        state['elapsed_ms'] = elapsed
        return state

    result = _mutate(attempt, apply)
    if result is not None:
        _last_touch[key] = current
    return result


def progress(attempt, committed, total, partial=0.0, *, clear_partial=True):
    """Persist a durable milestone or intra-window refinement step."""
    if not attempt:
        return None

    def apply(job, state, elapsed):
        if state.get('stage') != 'inferring':
            _set_stage(job, state, elapsed, 'inferring')
        if clear_partial:
            state.pop('partial', None)
        elif total:
            state['partial'] = {'window': int(committed), 'fraction': max(0.0, min(1.0, partial))}
        fraction = _fraction(job, state)
        if fraction is not None and clear_partial:
            _append_sample(state, elapsed, fraction, 'inferring')
        state['elapsed_ms'] = elapsed
        return state

    return _mutate(attempt, apply)


def partial(attempt, window, fraction):
    """Record progress inside the current uncommitted window."""
    if not attempt:
        return None

    def apply(job, state, elapsed):
        state['partial'] = {'window': int(window),
                            'fraction': max(0.0, min(1.0, float(fraction)))}
        state['elapsed_ms'] = elapsed
        return state

    return _mutate(attempt, apply)


def cache(attempt, required, missing):
    """Record how many inference networks remain after verified cache hits."""
    if not attempt:
        return None

    def apply(job, state, elapsed):
        state['cache'] = {'required': int(required), 'missing': int(missing)}
        if missing == 0:
            state['inference_done'] = True
            _set_stage(job, state, elapsed, 'encoding')
        return state

    return _mutate(attempt, apply)


def inference_done(attempt):
    if not attempt:
        return None

    def apply(job, state, elapsed):
        state['inference_done'] = True
        _set_stage(job, state, elapsed, 'encoding')
        return state

    return _mutate(attempt, apply)


def stage_progress(attempt, done, total):
    """Progress within a non-inference stage (for example stem encoding)."""
    if not attempt or not total:
        return None

    def apply(job, state, elapsed):
        fraction = max(0.0, min(1.0, float(done) / float(total)))
        state['stage_progress'] = {'done': float(done), 'total': float(total)}
        _append_sample(state, elapsed, fraction, state.get('stage') or 'preparing')
        state['elapsed_ms'] = elapsed
        return state

    return _mutate(attempt, apply)


def freeze(job, stage_name):
    """Finalize timing on an already locked job object (publication path)."""
    attempt = job.attempt
    if not attempt:
        return
    state = dict(job.timing or {})
    if state.get('attempt') != str(attempt) or state.get('finalized'):
        return
    elapsed = _elapsed(job, state)
    previous = state.get('stage')
    if previous in STAGES:
        durations = dict(state.get('stage_ms') or {})
        counts = dict(state.get('stage_count') or {})
        durations[previous] = int(durations.get(previous, 0)) + max(
            0, int(elapsed) - int(state.get('stage_entered_ms') or 0))
        counts[previous] = int(counts.get(previous, 0)) + 1
        state['stage_ms'] = durations
        state['stage_count'] = counts
    state.update(stage=stage_name, finalized=True, anchor=None,
                 base_ms=int(elapsed), elapsed_ms=int(elapsed))
    job.elapsed_ms = max(int(job.elapsed_ms or 0), int(elapsed))
    job.timing = state


def finish_locked(job, *, stage_name='paused', persisted_only=False):
    """Finalize an attempt while its caller holds the render-queue lock."""
    attempt = job.attempt
    state = dict(job.timing or {})
    if not attempt or state.get('attempt') != str(attempt) or state.get('finalized'):
        return
    if persisted_only:
        elapsed = max(int(job.elapsed_ms or 0), int(state.get('elapsed_ms') or 0))
    else:
        elapsed = _elapsed(job, state)
    previous = state.get('stage')
    if previous in STAGES and not (previous == 'publishing' and stage_name != 'completed'):
        durations = dict(state.get('stage_ms') or {})
        counts = dict(state.get('stage_count') or {})
        durations[previous] = int(durations.get(previous, 0)) + max(
            0, int(elapsed) - int(state.get('stage_entered_ms') or 0))
        counts[previous] = int(counts.get(previous, 0)) + 1
        state['stage_ms'] = durations
        state['stage_count'] = counts
    state.update(stage=stage_name, finalized=True, anchor=None,
                 base_ms=int(elapsed), elapsed_ms=int(elapsed))
    job.elapsed_ms = max(int(job.elapsed_ms or 0), int(elapsed))
    job.timing = state


def finish(attempt, *, stage_name='completed', final_status=None):
    """Freeze elapsed time, including a cooperative pause's final interval."""
    if not attempt:
        return None

    def apply(job, state, elapsed):
        if not state.get('finalized'):
            previous = state.get('stage')
            if previous in STAGES and not (previous == 'publishing' and stage_name != 'completed'):
                durations = dict(state.get('stage_ms') or {})
                counts = dict(state.get('stage_count') or {})
                durations[previous] = int(durations.get(previous, 0)) + max(
                    0, int(elapsed) - int(state.get('stage_entered_ms') or 0))
                counts[previous] = int(counts.get(previous, 0)) + 1
                state['stage_ms'] = durations
                state['stage_count'] = counts
            state['stage'] = stage_name
            state['finalized'] = True
            state['anchor'] = None
            state['base_ms'] = int(elapsed)
            state['elapsed_ms'] = int(elapsed)
        return state

    statuses = (Job.RUNNING, Job.PAUSING)
    if final_status:
        statuses = statuses + (final_status,)
    result = _mutate(attempt, apply, statuses=statuses)
    _last_touch.pop(str(attempt), None)
    return result


def _stage_rate(samples, stage_name):
    points = [item for item in samples if item.get('stage') == stage_name]
    if len(points) < 2:
        return None
    points = points[-6:]
    first, last = points[0], points[-1]
    dt = (float(last['ms']) - float(first['ms'])) / 1000.0
    dp = float(last['p']) - float(first['p'])
    if dt <= 0 or dp <= 0:
        return None
    return dp / dt


def _observed_stage(state, name):
    count = int((state.get('stage_count') or {}).get(name) or 0)
    if not count:
        return None
    total = float((state.get('stage_ms') or {}).get(name) or 0)
    if total <= 0:
        return None
    return total / count / 1000.0


def _committed_fraction(job):
    if not job.total:
        return None
    return max(0.0, min(1.0, float(job.committed) / float(job.total)))


def estimate(job, state=None, elapsed_ms=None):
    """Return elapsed, stage and a conservative ETA from persisted evidence."""
    state = state if state is not None else dict(job.timing or {})
    if elapsed_ms is None:
        elapsed_ms = int(job.elapsed_ms or 0)
    elapsed_ms = int(elapsed_ms or 0)
    active_attempt = bool(state.get('attempt') == str(job.attempt) and job.attempt is not None)
    active = active_attempt and job.status in Job.ACTIVE
    stage_name = state.get('stage') or ('completed' if job.status == Job.DONE else '')
    result = dict(elapsed_ms=elapsed_ms, stage=stage_name, eta_seconds=None,
                  eta_state='unavailable', progress_fraction=_fraction(job, state))
    if job.status == Job.DONE:
        result['eta_state'] = 'complete'
        result['eta_seconds'] = 0.0
        return result
    if job.status in (Job.FAILED, Job.CANCELLED):
        return result
    if not active or not state:
        return result
    if elapsed_ms <= 0:
        result['eta_state'] = 'calculating'
        return result

    order = ('preparing', 'loading', 'inferring', 'encoding', 'publishing')
    current_index = order.index(stage_name) if stage_name in order else len(order)
    current_remaining = None
    if stage_name == 'inferring':
        fraction = _committed_fraction(job)
        rate = _stage_rate(state.get('samples') or [], 'inferring')
        if fraction is not None and rate is not None and rate > 0:
            current_remaining = max(0.0, 1.0 - fraction) / rate
    elif stage_name in ('encoding', 'publishing'):
        stage_rate = _stage_rate(state.get('samples') or [], stage_name)
        progress_known = bool(state.get('stage_progress'))
        if progress_known and stage_rate is not None and stage_rate > 0:
            fraction_done = float(state['stage_progress']['done']) / float(state['stage_progress']['total'])
            current_remaining = max(0.0, 1.0 - fraction_done) / stage_rate
        else:
            observed = _observed_stage(state, stage_name)
            if observed is not None:
                elapsed_stage = max(0, elapsed_ms - int(state.get('stage_entered_ms') or 0)) / 1000.0
                current_remaining = max(0.0, observed - elapsed_stage)
    else:
        observed = _observed_stage(state, stage_name)
        if observed is not None:
            elapsed_stage = max(0, elapsed_ms - int(state.get('stage_entered_ms') or 0)) / 1000.0
            current_remaining = max(0.0, observed - elapsed_stage)

    if current_remaining is None:
        result['eta_state'] = 'calculating'
        return result

    future = 0.0
    future_known = True
    for name in order[current_index + 1:]:
        if name == 'inferring':
            if state.get('inference_done'):
                continue
            fraction = _committed_fraction(job)
            rate = _stage_rate(state.get('samples') or [], 'inferring')
            if fraction is None or rate is None or rate <= 0:
                future_known = False
                break
            future += max(0.0, 1.0 - fraction) / rate
        else:
            observed = _observed_stage(state, name)
            if observed is None:
                future_known = False
                break
            future += observed
    if future_known:
        result.update(eta_seconds=current_remaining + future, eta_state='estimated')
    else:
        result.update(eta_seconds=current_remaining, eta_state='stage_estimated',
                      eta_scope='stage')
    return result

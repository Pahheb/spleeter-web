"""Numerical checks on unencoded, sample-aligned stereo arrays."""
import math

import numpy as np


def compare(actual, reference, truth=None):
    if actual.shape != reference.shape or actual.ndim != 2 or not actual.size:
        raise ValueError('Reference shape mismatch')
    if not np.isfinite(actual).all() or not np.isfinite(reference).all():
        raise ValueError('Non-finite samples')
    # Bound temporary spectral arrays even for a long recording.
    signal = error = spectral = spectral_error = absolute = peak = step = 0.
    previous = None
    dc = np.zeros(actual.shape[0], dtype='float64')
    window = np.hanning(2048)
    for start in range(0, actual.shape[-1], 2048 * 64):
        block = slice(start, start + 2048 * 64)
        ref = reference[:, block].astype('float64')
        test = actual[:, block].astype('float64')
        diff = test - ref
        peak = max(peak, abs(diff).max())
        # Check for discontinuities in the residual, including block boundaries.
        if previous is not None:
            step = max(step, abs(diff[:, 0] - previous).max())
        step = max(step, abs(np.diff(diff, axis=-1)).max(initial=0.))
        previous = diff[:, -1].copy()
        dc += diff.sum(axis=-1)
        signal += np.sum(ref ** 2)
        error += np.sum(diff ** 2)
        absolute += np.sum(abs(diff))

        def spectrum(x):
            padded = np.pad(x, ((0, 0), (0, -x.shape[-1] % 2048)))
            return abs(np.fft.rfft(padded.reshape(-1, 2048) * window))

        mag = spectrum(ref)
        spectral += np.sum(mag ** 2)
        spectral_error += np.sum((spectrum(test) - mag) ** 2)
    result = dict(max_abs=float(peak), mae=absolute / actual.size,
                  max_error_step=float(step), max_dc_error=float(abs(dc).max() / actual.shape[1]),
                  reference_rms=math.sqrt(signal / actual.size),
                  rms=math.sqrt(error / actual.size),
                  relative_l2=math.sqrt(error / max(signal, 1e-24)),
                  spectral_l2=math.sqrt(spectral_error / max(spectral, 1e-24)),
                  ser_db=10 * math.log10(signal / error) if error and signal else None)
    if truth is not None:
        if truth.shape != actual.shape or not np.isfinite(truth).all():
            raise ValueError('Invalid ground truth')
        target = truth.astype('float64')
        estimate = actual.astype('float64')
        target -= target.mean(axis=-1, keepdims=True)
        estimate -= estimate.mean(axis=-1, keepdims=True)
        projection = target * (np.sum(target * estimate) / max(np.sum(target ** 2), 1e-24))
        energy = np.sum(projection ** 2)
        noise = np.sum((estimate - projection) ** 2)
        result['si_sdr_db'] = 10 * math.log10(energy / noise) if energy and noise else None
    return result

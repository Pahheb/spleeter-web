"""Device policy and diagnostics. Only import torch inside an inference child."""
import logging
import os

LOG = logging.getLogger(__name__)
DEVICES = ('auto', 'cpu', 'cuda', 'rocm')


def requested(model, legacy_cpu):
    if model.startswith('spleeter'):
        family = 'SPLEETER'
    elif model.startswith('bs_roformer'):
        family = 'BS_ROFORMER'
    elif model.startswith('stem_fission_'):
        family = 'STEM_FISSION'
    elif model == 'deformer':
        family = 'DEFORMER'
    else:
        family = 'DEMUCS'
    choice = os.getenv(family + '_DEVICE') or (
        'cpu' if family == 'SPLEETER' else os.getenv('SEPARATION_DEVICE'))
    choice = choice or ('cpu' if legacy_cpu else 'cuda')
    if choice not in DEVICES:
        raise ValueError(f'Invalid {family} device {choice!r}. Expected {", ".join(DEVICES)}.')
    if family == 'SPLEETER':
        if choice not in ('auto', 'cpu'):
            raise ValueError('Spleeter uses the CPU TensorFlow Estimator runtime. Set SPLEETER_DEVICE=cpu.')
        return 'cpu'
    return choice


def backend(torch):
    if torch.version.hip:
        return 'rocm'
    if torch.version.cuda:
        return 'cuda'
    return 'cpu'


def probe(torch):
    """Check model operator families with deterministic inputs and CPU references."""
    from torch.nn import functional as F
    from torch.nn.attention import SDPBackend, sdpa_kernel
    from contextlib import nullcontext

    def operations(device):
        x = torch.linspace(-1, 1, 8192, dtype=torch.float32).to(device)
        m = x[:4096].view(64, 64)
        yield 'matmul', m @ m
        yield 'conv1d', F.conv1d(x.view(1, 4, -1), torch.ones(8, 4, 3, device=device))
        yield 'conv2d', F.conv2d(m.view(1, 1, 64, 64), torch.ones(4, 1, 3, 3, device=device))
        yield 'FFT', torch.fft.irfft(torch.fft.rfft(x))
        for size in (2048, 4096):
            window = torch.hann_window(size, device=device)
            z = torch.stft(x, size, size // 4, window=window, return_complex=True)
            yield f'STFT-{size}', z.abs()
            yield f'iSTFT-{size}', torch.istft(z, size, size // 4, window=window, length=x.numel())
        q = x.view(1, 2, 64, 64)
        with sdpa_kernel(SDPBackend.MATH) if torch.version.hip else nullcontext():
            yield 'attention', F.scaled_dot_product_attention(q, q, q)

    with torch.inference_mode():
        for (name, ref), (_, actual) in zip(operations('cpu'), operations('cuda')):
            torch.cuda.synchronize()
            if not torch.allclose(actual.cpu(), ref, atol=5e-4, rtol=1e-4):
                raise RuntimeError(f'{name} failed numerical comparison with CPU')
            LOG.info('%s passed', name)


def resolve(choice):
    if choice == 'cpu':
        return 'cpu'
    import torch
    runtime = backend(torch)
    try:
        if runtime == 'cpu' or choice not in ('auto', runtime) or not torch.cuda.is_available():
            raise RuntimeError(f'PyTorch runtime={runtime}, HIP={torch.version.hip}, CUDA={torch.version.cuda}. '
                               'Check worker image, host driver and GPU device permissions.')
        props = torch.cuda.get_device_properties(0)
        arch = getattr(props, 'gcnArchName', None) or torch.cuda.get_device_capability()
        LOG.warning('Probing %s %s arch=%s FP32 free/total bytes=%s', runtime, props.name, arch,
                    torch.cuda.mem_get_info())
        torch.set_float32_matmul_precision('highest')
        torch.backends.cudnn.allow_tf32 = False
        probe(torch)
        return runtime
    except (RuntimeError, AssertionError, OSError) as exc:
        if choice != 'auto':
            raise RuntimeError(f'Requested {choice} failed validation: {exc}') from exc
        LOG.warning('Accelerator check failed, using CPU: %s', exc)
        return 'cpu'


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--device', choices=DEVICES, default='rocm')
    logging.basicConfig(level=logging.INFO)
    print('Validated backend:', resolve(parser.parse_args().device))

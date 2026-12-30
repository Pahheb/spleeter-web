"""Optional inference-only rotation for full-head, interleaved rotary pairs."""
import torch


def rotate(x, phases):
    # Multiplication by cos(theta) + i sin(theta) is the same 2-D rotation.
    # Keep both the positions and the computation in FP32.
    pairs = torch.view_as_complex(x.float().unflatten(-1, (-1, 2)))
    return torch.view_as_real(pairs * phases).flatten(-2).to(x.dtype)


def rotate_bs(embedding, q, k):
    length = q.size(-2)
    cached = getattr(embedding, '_inference_phases', None)
    if cached is None or cached.shape != (length, q.size(-1) // 2) or cached.device != q.device:
        positions = embedding.get_seq_pos(length, device=q.device, dtype=torch.float32)
        frequencies = embedding(positions, seq_len=length)
        if frequencies.size(-1) != q.size(-1) or embedding.use_xpos:
            raise ValueError('Expected full, unscaled rotary heads')
        angles = frequencies[:, ::2]
        cached = torch.complex(angles.cos(), angles.sin())
        embedding._inference_phases = cached
    return rotate(q, cached), rotate(k, cached)


def configure_deformer(net):
    # Each JointAttention owns a fixed ID grid. Cache only the small phase
    # table for that layer, never a full activation or the caller's input.
    from deformer.model.layers import JointAttention

    def fixed_rotation():
        phases = None

        def apply(x, cos, sin):
            nonlocal phases
            if phases is None:
                phases = torch.complex(cos[:, ::2], sin[:, ::2])
            return rotate(x, phases)
        return apply

    for layer in net.modules():
        if isinstance(layer, JointAttention):
            layer.rope.rotate = fixed_rotation()

import torch
from torch import nn, einsum
import torch.nn.functional as F

from torch.nn.attention import SDPBackend, sdpa_kernel

"""
Code adapted from https://github.com/Anjok07/ultimatevocalremovergui/blob/v5.6.0_roformer_add%2Bdirectml/lib_v5/bs_roformer.py and https://github.com/lucidrains/BS-RoFormer which are copyrighted under the terms of the MIT license.
"""

class Attend(nn.Module):
    def __init__(
        self,
        dropout = 0.,
        flash = False,
        scale = None
    ):
        super().__init__()
        self.dropout = dropout
        self.attn_dropout = nn.Dropout(dropout)
        self.scale = scale

        self.flash = flash

    def flash_attn(self, q, k, v):
        dropout = self.dropout if self.training else 0.
        if q.is_cuda and torch.version.hip:
            # HIP tensors report is_cuda too. Do not select NVIDIA-specific kernels.
            with sdpa_kernel(SDPBackend.MATH):
                return F.scaled_dot_product_attention(q, k, v, dropout_p=dropout)
        return F.scaled_dot_product_attention(q, k, v, dropout_p=dropout)

    def forward(self, q, k, v):
        """
        einstein notation
        b - batch
        h - heads
        n, i, j - sequence length (base sequence length, source, target)
        d - feature dimension
        """

        q_len, k_len, device = q.shape[-2], k.shape[-2], q.device

        scale = self.scale if self.scale is not None else q.shape[-1] ** -0.5

        if self.flash:
            return self.flash_attn(q, k, v)

        # similarity

        sim = einsum(f"b h i d, b h j d -> b h i j", q, k) * scale

        # attention

        attn = sim.softmax(dim=-1)
        attn = self.attn_dropout(attn)

        # aggregate values

        out = einsum(f"b h i j, b h j d -> b h i d", attn, v)

        return out

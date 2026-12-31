from pathlib import Path

import torch

from demucs.pretrained import get_model, ModelLoadingError
from demucs.apply import apply_model, BagOfModels
from demucs.htdemucs import HTDemucs
from demucs.separate import load_track
from django.conf import settings
from spleeter.audio.adapter import AudioAdapter
from api.models import OutputFormat

from api import timing
from api.util import output_format_to_ext, is_output_format_lossy

"""
This module defines a wrapper interface over the Demucs API.
Code adapted from https://github.com/facebookresearch/demucs/blob/main/demucs/separate.py which is copyrighted by Facebook, Inc. and its affiliates. under the terms of the MIT license.
"""

class DemucsSeparator:
    """Performs source separation using Demucs API."""
    session = None
    quality = None

    def __init__(self,
                 model_name='mdx_extra_q',
                 cpu_separation=True,
                 output_format=OutputFormat.MP3_256.value,
                 shifts=5):
        self.device = 'cpu' if cpu_separation else 'cuda'
        self.sample_rate = 44100
        self.model_name = model_name
        self.repo = None
        self.model_dir = Path('pretrained_models')
        self.shifts = shifts
        self.split = True
        self.overlap = 0.25
        self.workers = 0
        self.verbose = True
        self.audio_bitrate = f'{output_format}k' if is_output_format_lossy(output_format) else None
        self.audio_format = output_format_to_ext(output_format)
        self.audio_adapter = AudioAdapter.default()
        self.segment = int(settings.DEMUCS_SEGMENT_SIZE) if settings.DEMUCS_SEGMENT_SIZE else None

    def get_model(self):
        timing.stage(timing.attempt_of(self), 'loading')
        torch.hub.set_dir(str(self.model_dir))
        try:
            model = get_model(self.model_name, self.repo)
        except ModelLoadingError as error:
            raise RuntimeError(str(error)) from error

        limit = (model.max_allowed_segment if isinstance(model, BagOfModels)
                 else model.segment if isinstance(model, HTDemucs) else float('inf'))
        if self.segment is not None and not 0 < self.segment <= limit:
            raise ValueError(f'Invalid DEMUCS_SEGMENT_SIZE for {self.model_name} (maximum {limit}s)')
        self.sample_rate = model.samplerate
        model.cpu()
        model.eval()
        return model

    @torch.inference_mode()
    def apply_model(self, model, input_path: Path):
        """Applies model to waveform file"""
        print(f"Separating track {input_path}")
        timing.stage(timing.attempt_of(self), 'preparing')
        wav = load_track(input_path, model.audio_channels, model.samplerate)

        if self.quality:
            from .demucs_schedule import separate
            return separate(self, model, input_path, wav)
        return self.infer(model, wav)

    @torch.inference_mode()
    def infer(self, model, wav):
        ref = wav.mean(0)
        std = ref.std(unbiased=ref.numel() > 1)
        if std.item() == 0:
            std = torch.ones_like(std)
        # Demucs accumulates on mix.device and transfers only split segments.
        raw_sources = apply_model(model, ((wav - ref.mean()) / std)[None],
                                  device=self.device, shifts=self.shifts, split=self.split,
                                  overlap=self.overlap, progress=True, segment=self.segment,
                                  num_workers=self.workers)[0]
        raw_sources *= std
        raw_sources += ref.mean()
        if not torch.isfinite(raw_sources).all():
            raise RuntimeError('Demucs returned non-finite samples')
        return raw_sources

    def create_static_mix(self, parts, input_path: str, output_path: Path):
        """Creates a static mix by performing source separation and adding the
           parts to be kept into a single track.

        :param parts: List of parts to keep ('vocals', 'drums', 'bass', 'other')
        :param input_path: Path to source file
        :param output_path: Path to output file
        """
        input_path = Path(input_path)
        model = self.get_model()

        raw_sources = self.apply_model(model, input_path)
        timing.stage(timing.attempt_of(self), 'encoding')

        final_source = None

        for source, name in zip(raw_sources, model.sources):
            if not parts[name]:
                continue

            final_source = source if final_source is None else final_source + source

        final_source = final_source.cpu().transpose(0, 1).numpy()

        print(f'Exporting to {output_path}...')
        self.audio_adapter.save(output_path, final_source, self.sample_rate,
                                self.audio_format, self.audio_bitrate)


    def separate_into_parts(self, input_path: str, output_path: str):
        """Creates a dynamic mix

        :param input_path: Input path
        :param output_path: Output path
        """
        input_path = Path(input_path)
        output_path = Path(output_path)

        model = self.get_model()
        raw_sources = self.apply_model(model, input_path)
        timing.stage(timing.attempt_of(self), 'encoding')

        # Do not fork another pool after initializing an accelerator.
        sources = list(zip(raw_sources, model.sources))
        for position, (source, name) in enumerate(sources):
            timing.stage_progress(timing.attempt_of(self), position, len(sources))
            filename = output_path / f'{name}.{self.audio_format}'
            self.audio_adapter.save(str(filename), source.cpu().T.numpy(), self.sample_rate,
                                    self.audio_format, self.audio_bitrate)
            timing.stage_progress(timing.attempt_of(self), position + 1, len(sources))

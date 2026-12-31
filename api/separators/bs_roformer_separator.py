import os
import hashlib
import subprocess
from pathlib import Path
from typing import Dict

import numpy as np
import torch
import torch.nn as nn
import yaml
from omegaconf import OmegaConf
from spleeter.audio.adapter import AudioAdapter
from tqdm import tqdm

from api import native_cache, timing
from api.models import OutputFormat
from api.performance import Inference, positive
from api.util import output_format_to_ext, is_output_format_lossy
from .bs_roformer import BSRoformer

"""
This module defines a wrapper interface over the BS-RoFormer model for music source separation.

Code adapted from https://github.com/Anjok07/ultimatevocalremovergui/blob/v5.6.0_roformer_add%2Bdirectml/separate.py which is copyrighted under the terms of the MIT license.
"""

# Hugging Face repository and files
HF_REPO_ID = 'noblebarkrr/mvsepless_resources'
HF_REVISION = '370198fbb6997e3f5774778254698794e7b1267d'
HF_MODEL_FILENAME = 'bs_roformer/bs_6stem_fixed.ckpt'
HF_CONFIG_FILENAME = 'bs_roformer/bs_6stem_fixed_config.yaml'

# Default paths for model files
DEFAULT_MODEL_DIR = Path('pretrained_models/bs_roformer')
DEFAULT_MODEL_PATH = DEFAULT_MODEL_DIR / 'bs_6stem_fixed.ckpt'
DEFAULT_CONFIG_PATH = DEFAULT_MODEL_DIR / 'bs_6stem_fixed_config.yaml'


def try_download_model(model_dir: Path = DEFAULT_MODEL_DIR,
                       model_path: Path = DEFAULT_MODEL_PATH,
                       config_path: Path = DEFAULT_CONFIG_PATH):
    """
    Download BS-RoFormer model from Hugging Face if not already present.
    Uses huggingface cli to fetch only the required files.
    """

    if model_path.is_file() and config_path.is_file():
        return

    print(f'Downloading BS-RoFormer model from {HF_REPO_ID} if needed...')
    
    # Create parent directory if needed
    model_dir.mkdir(parents=True, exist_ok=True)
    
    # Download using huggingface cli - no-ops if already present
    try:
        subprocess.run(
            [
                'hf', 'download', HF_REPO_ID,
                HF_MODEL_FILENAME, HF_CONFIG_FILENAME,
                '--revision', HF_REVISION,
                '--local-dir', str(model_dir.parent),
            ],
            check=True
        )
    except (OSError, subprocess.CalledProcessError) as e:
        raise RuntimeError('Failed to download BS-RoFormer model') from e

    missing_paths = [path for path in (model_path, config_path) if not path.is_file()]
    if missing_paths:
        raise RuntimeError(
            f'BS-RoFormer download completed but files are missing: {missing_paths}'
        )


def load_config(config_path):
    """Load YAML config with support for !!python/tuple tags."""
    class ConfigLoader(yaml.SafeLoader):
        pass
    ConfigLoader.add_constructor('tag:yaml.org,2002:python/tuple',
                                 lambda loader, node: tuple(loader.construct_sequence(node)))
    with open(config_path, 'r') as f:
        config = yaml.load(f, Loader=ConfigLoader)
    # Convert to OmegaConf for convenient attribute access
    return OmegaConf.create(config)


class BSRoformerSeparator:
    """Performs source separation using BS-RoFormer model."""
    
    session = None

    # Stem order from the model config (training.instruments)
    # The model outputs 6 stems: bass, drums, other, vocals, guitar, piano
    # We can output 4, 5, or 6 stems depending on stem_mode
    STEM_NAMES = ['bass', 'drums', 'other', 'vocals', 'guitar', 'piano']
    
    # Stem modes
    STEM_MODE_4 = '4stem'           # bass, drums, other (incl guitar+piano), vocals
    STEM_MODE_5_GUITAR = '5stem_guitar'  # bass, drums, other (incl piano), vocals, guitar
    STEM_MODE_5_PIANO = '5stem_piano'    # bass, drums, other (incl guitar), vocals, piano
    STEM_MODE_6 = '6stem'           # bass, drums, other, vocals, guitar, piano
    
    def __init__(self,
                 model_path=None,
                 config_path=None,
                 cpu_separation=False,  # Default to GPU as per user request
                 output_format=OutputFormat.MP3_256.value,
                 batch_size=1,
                 overlap=2,
                 stem_mode='4stem',
                 performance=None):
        """
        Initialize BS-RoFormer separator.
        
        :param model_path: Path to .ckpt checkpoint file
        :param config_path: Path to .yaml config file
        :param cpu_separation: Use CPU for inference (default: False for GPU)
        :param output_format: Output audio format
        :param batch_size: Batch size for inference
        :param overlap: Number of overlapping segments
        :param stem_mode: Output stem configuration ('4stem', '5stem_guitar', '5stem_piano', '6stem')
        """
        self.model_path = Path(model_path) if model_path else DEFAULT_MODEL_PATH
        self.config_path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
        
        self.device = 'cpu' if cpu_separation else 'cuda'
        self.performance = performance or Inference.read('BS_ROFORMER')
        self.compile = os.getenv('BS_ROFORMER_COMPILE') or 'off'
        if self.compile not in ('off', 'transformer'):
            raise ValueError('BS_ROFORMER_COMPILE must be off or transformer')
        if self.compile != 'off' and not (self.device == 'cuda' and torch.version.hip
                                           and self.performance == Inference()):
            if performance is None:
                raise ValueError('Worker transformer compilation requires the reference FP32 ROCm policy')
            # Only the reference graph was validated for persisted compilation.
            self.compile = 'off'
        self.sample_rate = 44100
        self.batch_size = batch_size
        self.overlap = overlap
        self.stem_mode = stem_mode
        
        # Output format settings
        self.audio_bitrate = f'{output_format}k' if is_output_format_lossy(output_format) else None
        self.audio_format = output_format_to_ext(output_format)
        self.audio_adapter = AudioAdapter.default()
        
        # Config will be loaded lazily in get_model after download
        self.config = None
        
    def _prepare(self):
        """Resolve checkpoint paths and config without constructing the network."""
        # Download model if not present
        if self.model_path == DEFAULT_MODEL_PATH and not self.model_path.exists():
            old = DEFAULT_MODEL_DIR / 'BS-Rofo-SW-Fixed.ckpt'
            if old.is_file() and old.with_suffix('.yaml').is_file():
                with old.open('rb') as f:
                    if hashlib.file_digest(f, 'sha256').hexdigest() == '24e7d35ee9c64415673d3fd33e06a67cac2c103c5df6267ba1576459c775916e':
                        self.model_path, self.config_path = old, old.with_suffix('.yaml')
        try_download_model(DEFAULT_MODEL_DIR, self.model_path, self.config_path)
        
        # Load config if not already loaded
        if self.config is None:
            self.config = load_config(self.config_path)
            if os.getenv('BS_ROFORMER_BATCH_SIZE'):
                self.config.inference.batch_size = positive('BS_ROFORMER_BATCH_SIZE', 1)
        
    def get_model(self):
        """Load BS-RoFormer model from checkpoint."""
        timing.stage(timing.attempt_of(self), 'loading')
        self._prepare()
        # Convert config to dict and handle tuple conversion
        model_config = OmegaConf.to_container(self.config.model, resolve=True)
        
        # Ensure freqs_per_bands is a tuple (OmegaConf may load as list)
        if 'freqs_per_bands' in model_config and isinstance(model_config['freqs_per_bands'], list):
            model_config['freqs_per_bands'] = tuple(model_config['freqs_per_bands'])
        
        # Ensure multi_stft_resolutions_window_sizes is a tuple
        if 'multi_stft_resolutions_window_sizes' in model_config and isinstance(model_config['multi_stft_resolutions_window_sizes'], list):
            model_config['multi_stft_resolutions_window_sizes'] = tuple(model_config['multi_stft_resolutions_window_sizes'])
        
        # Instantiate model from config
        model = BSRoformer(**model_config)
        
        # Load checkpoint
        checkpoint = torch.load(self.model_path, map_location='cpu', weights_only=True)
        model.load_state_dict(checkpoint)
        model.to(self.device).eval()
        if self.performance.rotary == 'complex':
            from .bs_roformer.bs_roformer import Attention
            for module in model.modules():
                if isinstance(module, Attention):
                    module.complex_rotary = True
        if self.compile != 'off':
            from api.compilation import prepare
            model.compile_report = prepare(model, self.compile)
        
        return model
    
    # None preserves historical YAML divisor semantics, including nonstandard configs.
    overlap_fraction = None

    def geometry(self):
        length = self.config.model.stft_hop_length * (self.config.inference.dim_t - 1)
        divisor = self.config.inference.num_overlap
        fraction = self.overlap_fraction
        stride = length // divisor if fraction is None else round(length * (1 - fraction))
        if not 0 < stride <= length:
            raise ValueError('Invalid BS-RoFormer stride')
        fade = 0 if stride == length else min(length // 10, length - stride)
        return length, stride, fade

    def demix(self, mix: np.ndarray, model, names=None) -> Dict[str, np.ndarray]:
        """
        Separate audio mixture into stems using BS-RoFormer.
        
        :param mix: Input audio as numpy array (channels, samples)
        :param model: Loaded BS-RoFormer model
        :return: Dictionary mapping stem names to separated audio arrays
        """
        device = self.device
        timing.stage(timing.attempt_of(self), 'inferring')
        
        # Get inference parameters from config
        C, step, fade_size = self.geometry()
        N = self.config.inference.num_overlap
        batch_size = self.config.inference.batch_size
        
        # FFmpeg preserves mono on file input. The released checkpoint expects
        # stereo even for a single-channel source. Keep stereo samples unchanged.
        mix_tensor = torch.tensor(mix, dtype=torch.float32)
        if mix_tensor.ndim == 1:
            mix_tensor = mix_tensor.unsqueeze(0)
        if mix_tensor.ndim != 2 or mix_tensor.shape[0] not in (1, 2) or not mix_tensor.shape[1]:
            raise ValueError('BS-RoFormer requires non-empty mono or stereo audio')
        if self.config.model.stereo and mix_tensor.shape[0] == 1:
            mix_tensor = mix_tensor.expand(2, -1)
        elif not self.config.model.stereo and mix_tensor.shape[0] == 2:
            mix_tensor = mix_tensor.mean(dim=0, keepdim=True)
        length_init = mix_tensor.shape[-1]
        
        # Padding for border effects
        if length_init > 2 * (C - step) and (C - step > 0):
            mix_tensor = nn.functional.pad(mix_tensor, (C - step, C - step), mode='reflect')
        
        policy = os.getenv('BS_ROFORMER_ACCUMULATION_DEVICE') or 'auto'
        if policy not in ('auto', 'cpu', 'device'):
            raise ValueError('BS_ROFORMER_ACCUMULATION_DEVICE must be auto, cpu or device')
        accumulator = 'cpu' if policy == 'cpu' or (policy == 'auto' and torch.version.hip) else device

        # Set up windows for fade-in/out
        fadein = torch.linspace(0, 1, fade_size).to(accumulator)
        fadeout = torch.linspace(1, 0, fade_size).to(accumulator)
        window_start = torch.ones(C).to(accumulator)
        window_middle = torch.ones(C).to(accumulator)
        window_finish = torch.ones(C).to(accumulator)
        if fade_size:
            window_start[-fade_size:] *= fadeout
            window_finish[:fade_size] *= fadein
            window_middle[:fade_size] *= fadein
            window_middle[-fade_size:] *= fadeout

        # Number of stems
        native = list(self.config.training.instruments)
        instruments = native if names is None else list(names)
        S = len(instruments)
        if S == 0 or len(set(instruments)) != S:
            raise ValueError('Expected distinct BS-RoFormer sources')
        indices = [native.index(name) for name in instruments] if instruments != native else None
        
        starts = list(range(0, mix_tensor.shape[1], step))
        total_segments = len(starts)

        with torch.inference_mode(), self.performance.kernels(device):
            req_shape = (S,) + tuple(mix_tensor.shape)
            result = torch.zeros(req_shape, dtype=torch.float32, device=accumulator)
            counter = torch.zeros(mix_tensor.shape[1], dtype=torch.float32, device=accumulator)
            batch_data = []
            batch_locations = []
            
            done = 0
            if self.session:
                schedule = {} if self.overlap_fraction is None else dict(
                    stride=step, padding=(mix_tensor.shape[1] - length_init) // 2, algorithm=2)
                done = self.session.begin(result, counter, names=instruments, starts=starts,
                                          batch=batch_size, length=C, input_frames=length_init,
                                          rate=self.sample_rate, overlap=N if not schedule else self.overlap_fraction, fade=fade_size,
                                          blend='linear', accumulator=accumulator, **schedule)
            i = starts[done] if done < total_segments else mix_tensor.shape[1]
            with tqdm(total=total_segments, initial=done, desc='Separating', unit='segment', ncols=120) as pbar:
                while i < mix_tensor.shape[1]:
                    part = mix_tensor[:, i:i + C].to(device)
                    length = part.shape[-1]
                    if length < C:
                        if length > C // 2 + 1:
                            part = nn.functional.pad(part, (0, C - length), mode='reflect')
                        else:
                            part = nn.functional.pad(part, (0, C - length, 0, 0), mode='constant', value=0)
                    
                    batch_data.append(part)
                    batch_locations.append((i, length))
                    i += step
                    
                    # Process in batches
                    if len(batch_data) >= batch_size or (i >= mix_tensor.shape[1]):
                        if self.session:
                            self.session.boundary()
                        arr = torch.stack(batch_data, dim=0)
                        with self.performance.autocast(device):
                            prediction = model(arr) if indices is None else model(arr, stem_indices=indices)
                        x = prediction.float().to(accumulator)
                        del prediction
                        
                        for j in range(len(batch_locations)):
                            start, l = batch_locations[j]
                            window = window_middle
                            if start == 0:
                                window = window_start
                            elif start + step >= mix_tensor.shape[1]:
                                window = window_finish
                            
                            result[..., start:start + l] += x[j][..., :l] * window[..., :l]
                            counter[..., start:start + l] += window[..., :l]
                        
                        done += len(batch_data)
                        if self.session:
                            self.session.commit(result, counter, done)
                        # Update progress bar
                        pbar.update(len(batch_data))
                        batch_data = []
                        batch_locations = []
            
            # Normalize by overlap counter
            if not (counter > 0).all():
                raise RuntimeError('Uncovered BS-RoFormer samples')
            estimated_sources = result.div_(counter.clamp_min_(1e-10))
            
            if not torch.isfinite(estimated_sources).all():
                raise RuntimeError('BS-RoFormer returned non-finite samples')

            # Remove padding
            if length_init > 2 * (C - step) and (C - step > 0):
                estimated_sources = estimated_sources[..., (C - step):-(C - step)]
        
        if self.compile != 'off':
            from api.compilation import summarize
            summarize(model.compile_report)
            print('Compiled BS-RoFormer', model.compile_report)

        # Convert to dict mapping stem names to numpy arrays
        sources = {}
        for idx, name in enumerate(instruments):
            sources[name] = estimated_sources[idx].cpu().numpy()
        
        return sources
    
    def _groups(self):
        """Use the same native grouping for mask selection and final summation."""
        if self.stem_mode == self.STEM_MODE_6:
            return {key: (key,) for key in self.STEM_NAMES}
        keys = ['vocals', 'drums', 'bass']
        if self.stem_mode == self.STEM_MODE_5_GUITAR:
            keys.append('guitar')
        if self.stem_mode == self.STEM_MODE_5_PIANO:
            keys.append('piano')
        groups = {name: (name,) for name in keys}
        groups['other'] = tuple(name for name in self.STEM_NAMES if name not in groups)
        return groups

    def _get_output_stems(self, sources, parts=None):
        output = {}
        for key, group in self._groups().items():
            if parts is None or parts.get(key):
                result = sources[group[0]]
                for name in group[1:]:
                    result = result + sources[name]
                output[key] = result
        return output

    def _sources(self, input_path, names=None):
        timing.stage(timing.attempt_of(self), 'preparing')
        waveform, _ = self.audio_adapter.load(str(input_path), sample_rate=self.sample_rate)
        mix = waveform.T
        cache = native_cache.enabled(self.performance)
        if not cache and not self.session:
            return self.demix(mix, self.get_model(), names)
        self._prepare()
        folder = Path(__file__).parent / 'bs_roformer'
        files = [__file__, folder / 'attend.py', folder / 'bs_roformer.py', self.model_path, self.config_path]
        if self.compile != 'off':
            files.append(Path(__file__).parent.parent / 'compilation.py')
        config = dict(rate=self.sample_rate, policy=vars(self.performance), compilation=self.compile,
                      batch=self.config.inference.batch_size,
                      accumulation=os.getenv('BS_ROFORMER_ACCUMULATION_DEVICE'))
        length = self.config.model.stft_hop_length * (self.config.inference.dim_t - 1)
        geometry = dict(algorithm=1, length=length, overlap=self.config.inference.num_overlap,
                        fade=length // 10, blend='linear', native=list(self.config.training.instruments))
        if self.overlap_fraction is not None:
            length, stride, fade = self.geometry()
            if self.session:
                from api.render_queue import Incompatible
                saved = self.session.job.specification['quality']
                if (length, stride, fade) != (saved['length'], saved['stride'], saved['fade']):
                    raise Incompatible('BS-RoFormer checkpoint geometry changed.')
            if stride != length // self.config.inference.num_overlap:
                geometry.update(algorithm=2, overlap=self.overlap_fraction, stride=stride, fade=fade)
        key = native_cache.identity(input_path, mix, self.device, 'bs_roformer', config, files,
                                    geometry=geometry, evidence=self.session.identity if self.session else None)
        if self.session:
            self.session.verify()
        if not cache:
            return self.demix(mix, self.get_model(), names)
        computed = False

        def compute():
            nonlocal computed
            computed = True
            return self.demix(mix, self.get_model())

        values = native_cache.cached(key, self.STEM_NAMES, mix.shape[-1], compute)
        if not computed:
            timing.cache(timing.attempt_of(self), 1, 0)
        return values

    def create_static_mix(self, parts: Dict[str, bool], input_path: str, output_path: Path):
        """
        Create a static mix by performing source separation and combining selected stems.
        
        :param parts: Dict mapping stem names to booleans indicating if they should be included
        :param input_path: Path to source file
        :param output_path: Path to output file
        """
        input_path = Path(input_path)
        groups = self._groups()
        selected = [name for key in parts if parts[key] and key in groups for name in groups[key]]
        names = selected if os.getenv('SELECTIVE_DECODING', '1') == '1' else None
        sources = self._sources(input_path, names)
        timing.stage(timing.attempt_of(self), 'encoding')
        output_sources = self._get_output_stems(sources, parts)

        if self.device == 'cuda':
            torch.cuda.empty_cache()

        # Combine selected parts
        if self.session:
            self.session.boundary()
        final_source = None
        for stem_name, include in parts.items():
            if not include:
                continue
            if stem_name in output_sources:
                source = output_sources[stem_name]
                final_source = source if final_source is None else final_source + source
        
        # Convert back to (samples, channels) for saving
        final_source = final_source.T
        
        print(f'Exporting to {output_path}...')
        self.audio_adapter.save(str(output_path), final_source, self.sample_rate,
                                self.audio_format, self.audio_bitrate)
    
    def separate_into_parts(self, input_path: str, output_path: str):
        """
        Separate audio into individual stem files.
        
        :param input_path: Input audio file path
        :param output_path: Output directory path
        """
        input_path = Path(input_path)
        output_path = Path(output_path)
        
        sources_6 = self._sources(input_path)
        timing.stage(timing.attempt_of(self), 'encoding')
        
        # Get output stems based on stem_mode
        output_sources = self._get_output_stems(sources_6)
        
        # Free GPU memory
        if self.device == 'cuda':
            torch.cuda.empty_cache()
        
        # Export all stems
        stems_list = list(output_sources.items())
        for position, (stem_name, source) in enumerate(stems_list):
            if self.session:
                self.session.boundary()
            timing.stage_progress(timing.attempt_of(self), position, len(stems_list))
            # Convert to (samples, channels) for saving
            source_transposed = source.T
            filename = f'{stem_name}.{self.audio_format}'
            stem_path = output_path / filename
            
            print(f'Exporting {filename}...')
            self.audio_adapter.save(str(stem_path), source_transposed, self.sample_rate,
                                    self.audio_format, self.audio_bitrate)
            timing.stage_progress(timing.attempt_of(self), position + 1, len(stems_list))

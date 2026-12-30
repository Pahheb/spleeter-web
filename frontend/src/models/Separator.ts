import { DeformerOptions } from './MusicParts';

export type InferencePrecision = 'fp16' | 'fp32' | 'bf16';

export interface FissionOptions {
  quality: 'medium' | 'high' | 'highest';
  input?: string;
}

export interface FissionCapability {
  default: InferencePrecision;
  precisions: InferencePrecision[];
  default_quality: FissionOptions['quality'];
  quality: FissionOptions['quality'][];
}

export type SeparatorFamily = 'stem_fission' | 'deformer' | 'spleeter' | 'd3net' | 'xumx' | 'demucs' | 'bs_roformer';

export type Separator =
  | 'stem_fission_small'
  | 'stem_fission_large'
  | 'stem_fission_dereverb'
  | 'deformer'
  | 'spleeter'
  | 'spleeter_5stems'
  | 'd3net'
  | 'xumx'
  | 'bs_roformer'
  | 'bs_roformer_5s_guitar'
  | 'bs_roformer_5s_piano'
  | 'bs_roformer_6s'
  // Demucs v4
  | 'htdemucs'
  | 'htdemucs_ft'
  // Demucs v3
  | 'hdemucs_mmi'
  | 'mdx'
  | 'mdx_extra'
  | 'mdx_q'
  | 'mdx_extra_q'
  // Deprecated
  | 'demucs'
  | 'demucs48_hq'
  | 'demucs_extra'
  | 'demucs_quantized'
  | 'tasnet'
  | 'tasnet_extra'
  | 'light'
  | 'light_extra';

// Map of separator IDs to labels
export const separatorLabelMap = {
  stem_fission_small: 'Stem Fission Small 4-stem',
  stem_fission_large: 'Stem Fission Large 4-stem',
  stem_fission_dereverb: 'Stem Fission Dereverb',
  deformer: 'DeFormer',
  spleeter: 'Spleeter',
  spleeter_5stems: 'Spleeter 5-stem',
  bs_roformer: 'BS-RoFormer 4-stem',
  bs_roformer_5s_guitar: 'BS-RoFormer 5-stem (guitar)',
  bs_roformer_5s_piano: 'BS-RoFormer 5-stem (piano)',
  bs_roformer_6s: 'BS-RoFormer 6-stem',
  d3net: 'D3Net (legacy)',
  xumx: 'X-UMX (legacy)',
  // Demucs v4
  htdemucs: 'Demucs v4',
  htdemucs_ft: 'Demucs v4 Fine-tuned',
  // Demucs v3
  hdemucs_mmi: 'Demucs v3 MMI',
  mdx: 'Demucs v3',
  mdx_extra: 'Demucs v3 Extra',
  mdx_q: 'Demucs v3 Q',
  mdx_extra_q: 'Demucs v3 Extra Q',
  // Demucs v2
  demucs: 'Demucs v2',
  demucs48_hq: 'Demucs v2 HQ',
  demucs_extra: 'Demucs v2 Extra',
  demucs_quantized: 'Demucs v2 Q',
  tasnet: 'Tasnet v2',
  tasnet_extra: 'Tasnet v2 Extra',
  light: 'Demucs v1 Light',
  light_extra: 'Demucs v1 Light (extra)',
};

export const isBsRoformer = (separator: Separator): boolean => {
  return (
    separator === 'bs_roformer' ||
    separator === 'bs_roformer_5s_guitar' ||
    separator === 'bs_roformer_5s_piano' ||
    separator === 'bs_roformer_6s'
  );
};

export const isDemucsOrTasnet = (separator: Separator): boolean => {
  return (
    // Demucs v4
    separator === 'htdemucs' ||
    separator === 'htdemucs_ft' ||
    // Demucs v3
    separator === 'hdemucs_mmi' ||
    separator === 'mdx' ||
    separator === 'mdx_extra' ||
    separator === 'mdx_q' ||
    separator === 'mdx_extra_q' ||
    // Deprecated
    separator === 'demucs' ||
    separator === 'demucs48_hq' ||
    separator === 'demucs_extra' ||
    separator === 'demucs_quantized' ||
    separator === 'tasnet' ||
    separator === 'tasnet_extra' ||
    separator === 'light' ||
    separator === 'light_extra'
  );
};

const deformerCheckpointLabels: Record<DeformerOptions['checkpoint'], string> = {
  s: 'S',
  m: 'M',
  paper: 'Paper',
  paper_adv: 'Paper Adv',
};

export function getMixModelPresentation(mix: {
  separator: Separator;
  separator_args?: Partial<DeformerOptions>;
  extra_info: string[];
}): { label: string; details: string[] } {
  const { separator, separator_args: options, extra_info: info } = mix;
  const label = separatorLabelMap[separator];
  if (separator.startsWith('stem_fission_')) {
    return { label, details: info.length ? [info[0].endsWith(' kbps') ? 'MP3' : info[0]] : [] };
  }
  if (separator !== 'deformer') {
    return { label, details: info };
  }

  const checkpoint = options?.checkpoint && deformerCheckpointLabels[options.checkpoint];
  const variant = checkpoint && options?.mode ? `${label} ${checkpoint} ${options.mode}-stem` : label;
  const format = info[0];
  return {
    label: options?.lowmem ? `${variant} · LowMem` : variant,
    details: format ? [format.endsWith(' kbps') ? 'MP3' : format] : [],
  };
}

export interface QualityCapability {
  overlaps: number[];
  default_overlap: number;
  shifts?: number[];
  default_shifts?: number;
  presets?: Partial<Record<FissionOptions['quality'], { overlap: number; refinement_passes: number | null }>>;
}

export type QualityCapabilities = Partial<Record<Exclude<Separator, 'deformer'>, QualityCapability>> & {
  deformer?: Record<string, QualityCapability>;
};

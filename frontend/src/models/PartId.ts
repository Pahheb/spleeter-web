export const labels = {
  dry_vocals: 'Dry vocals',
  reverb: 'Reverb',
  vocals: 'Vocals',
  other: 'Other',
  drums: 'Drums',
  bass: 'Bass',
  guitar: 'Guitar',
  piano: 'Piano',
  ac_guitar: 'Acoustic Guitar',
  e_guitar: 'Electric Guitar',
  wind: 'Wind',
  pitched_perc: 'Pitched Percussion',
  keys: 'Keys',
  sitar: 'Sitar',
  sfx: 'Sound Effects',
  strings: 'Strings',
};
export type PartId = keyof typeof labels;

export const nativeParts: PartId[] = [
  'drums',
  'bass',
  'vocals',
  'piano',
  'ac_guitar',
  'e_guitar',
  'wind',
  'pitched_perc',
  'keys',
  'sitar',
  'sfx',
  'strings',
];

export function partsFor(model: string, mode = 4): PartId[] {
  if (model === 'stem_fission_dereverb') {
    return ['dry_vocals', 'reverb'];
  }
  const parts: PartId[] = ['vocals', 'other', 'bass', 'drums'];
  if (model === 'deformer' && mode === 12) {
    return nativeParts;
  }
  if (model === 'bs_roformer_6s' || (model === 'deformer' && mode === 6)) {
    return [...parts, 'guitar', 'piano'];
  }
  if (model === 'bs_roformer_5s_guitar') {
    return [...parts, 'guitar'];
  }
  if (model === 'bs_roformer_5s_piano' || model === 'spleeter_5stems') {
    return [...parts, 'piano'];
  }
  return parts;
}

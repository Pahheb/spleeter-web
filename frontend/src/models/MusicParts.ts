export interface DeformerOptions {
  checkpoint: 'm' | 's' | 'paper' | 'paper_adv';
  mode: 4 | 6 | 12;
  overlap?: number;
  lowmem?: boolean;
}
export const defaultDeformer: DeformerOptions = { checkpoint: 'm', mode: 12 };

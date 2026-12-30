import { RenderJob } from './Render';
import { DeformerOptions } from './MusicParts';
import { PartId } from './PartId';
import { Separator } from './Separator';
import { TaskStatus } from './TaskStatus';

/**
 * Dynamic mix model from backend.
 */
export interface DynamicMix {
  id: string;
  render?: RenderJob;
  parts: PartId[];
  stem_urls: Partial<Record<PartId, string>>;
  source_track: string;
  separator: Separator;
  effective_precision?: string;
  separator_args?: Partial<DeformerOptions>;
  bitrate: number;
  random_shifts?: number;
  extra_info: string[];
  artist: string;
  title: string;
  status: TaskStatus;
  error: string;
  date_created: string;
  date_finished?: string;
  vocals_url: string | null;
  other_url: string | null;
  piano_url: string | null;
  bass_url: string | null;
  drums_url: string | null;
  guitar_url: string | null;
}

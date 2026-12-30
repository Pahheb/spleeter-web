import { RenderJob } from './Render';
import { DeformerOptions } from './MusicParts';
import { PartId } from './PartId';
import { Separator } from './Separator';
import { TaskStatus } from './TaskStatus';

/**
 * Static mix model from backend.
 */
export interface StaticMix {
  id: string;
  render?: RenderJob;
  parts: PartId[];
  source_track: string;
  separator: Separator;
  effective_precision?: string;
  separator_args?: Partial<DeformerOptions>;
  random_shifts?: number;
  extra_info: string[];
  artist: string;
  title: string;
  url: string;
  status: TaskStatus;
  error: string;
  date_created: string;
  date_finished?: string;
  vocals: boolean;
  other: boolean;
  piano: boolean;
  guitar: boolean;
  bass: boolean;
  drums: boolean;
}

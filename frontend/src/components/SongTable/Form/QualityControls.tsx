import * as React from 'react';
import { Form } from 'react-bootstrap';
import { QualityCapability, FissionOptions } from '../../../models/Separator';

interface Props {
  capability: QualityCapability;
  overlap?: number;
  preset?: FissionOptions['quality'];
  change: (overlap: number, preset?: FissionOptions['quality']) => void;
}

export function validOverlap(cap: QualityCapability, value?: number): number {
  return value !== undefined && cap.overlaps.includes(value) ? value : cap.default_overlap;
}

export default class QualityControls extends React.Component<Props> {
  render(): JSX.Element | null {
    const { capability, preset, change } = this.props;
    const { overlaps, presets, default_overlap: baseline } = capability;
    const current = preset && presets?.[preset];
    const overlap = validOverlap(capability, current?.overlap ?? this.props.overlap);
    const passes = current?.refinement_passes;
    const keys = Object.keys(presets || {}) as FissionOptions['quality'][];
    const available = (o: number) => keys.filter(key => presets?.[key]?.overlap === o);
    const select = (o: number, count = passes) => {
      const choices = available(o);
      const key = choices.find(k => presets?.[k]?.refinement_passes === count) || choices[0];
      if (!presets || key) {
        change(o, key);
      }
    };
    if (overlaps.length < 2 && !passes) {
      return null;
    }
    return (
      <div className="mt-2">
        {overlaps.length > 1 && (
          <>
            <Form.Label htmlFor="quality-overlap" className="d-flex justify-content-between mb-0">
              Overlap <strong>{overlap * 100}%</strong>
            </Form.Label>
            <input
              type="range"
              className="custom-range"
              id="quality-overlap"
              min={0}
              max={overlaps.length - 1}
              step={1}
              value={overlaps.indexOf(overlap)}
              aria-valuetext={overlap * 100 + '%'}
              aria-describedby="overlap-explanation"
              onChange={event => select(overlaps[Number(event.target.value)])}
            />
            <small id="overlap-explanation" className="form-text text-muted mt-0">
              Lower is usually faster. Higher may improve consistency. Estimated window count at this overlap is{' '}
              {((1 - baseline) / (1 - overlap)).toFixed(2)}× the default for long tracks.
            </small>
          </>
        )}
        {passes && (
          <>
            <Form.Label className="mt-2" htmlFor="quality-passes">
              Refinement passes
            </Form.Label>
            <Form.Control
              as="select"
              size="sm"
              id="quality-passes"
              value={passes}
              onChange={(e: React.ChangeEvent<HTMLSelectElement>) => select(overlap, Number(e.target.value))}>
              {[1, 3].map(n => (
                <option
                  key={n}
                  value={n}
                  disabled={!available(overlap).some(k => presets?.[k]?.refinement_passes === n)}>
                  {n}
                </option>
              ))}
            </Form.Control>
            <small className="form-text text-muted">75% overlap requires three passes.</small>
          </>
        )}
      </div>
    );
  }
}

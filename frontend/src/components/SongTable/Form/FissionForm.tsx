import * as React from 'react';
import { Col, Form } from 'react-bootstrap';
import { SongData } from '../../../models/SongData';
import {
  FissionOptions,
  FissionCapability,
  separatorLabelMap,
  InferencePrecision,
  Separator,
} from '../../../models/Separator';

interface Props {
  model: Separator;
  selection: FissionOptions;
  capability?: FissionCapability;
  numeric?: boolean;
  track?: SongData;
  batch?: boolean;
  precision?: InferencePrecision;
  change: (model: Separator, options?: FissionOptions) => void;
  changePrecision: (precision: InferencePrecision) => void;
}

export default class FissionForm extends React.Component<Props> {
  render(): JSX.Element | null {
    const { model, capability, selection, track, batch, change, precision, changePrecision } = this.props;
    if (!capability) {
      return null;
    }
    const inputs = [
      ...(track?.dynamic || [])
        .filter(m => m.status === 'Done' && m.stem_urls.vocals)
        .map(m => ({
          id: 'dynamic/' + m.id,
          label: separatorLabelMap[m.separator] + ' · ' + m.extra_info.join(' · '),
        })),
      ...(track?.static || [])
        .filter(m => m.status === 'Done' && m.parts.length === 1 && m.parts[0] === 'vocals')
        .map(m => ({
          id: 'static/' + m.id,
          label: separatorLabelMap[m.separator] + ' · Static · ' + m.extra_info.join(' · '),
        })),
    ];
    const canDereverb = batch || Boolean(track && (!track.is_youtube || inputs.length > 0));
    return (
      <div className="mt-2">
        <Form.Label htmlFor="fission-model">Variant</Form.Label>
        <Form.Control
          as="select"
          size="sm"
          id="fission-model"
          value={model}
          onChange={(e: React.ChangeEvent<HTMLSelectElement>) => change(e.target.value as Separator)}>
          <option value="stem_fission_small">Small 4-stem</option>
          <option value="stem_fission_large">Large 4-stem</option>
          {canDereverb && <option value="stem_fission_dereverb">Dereverb · isolated vocals</option>}
        </Form.Control>
        {model === 'stem_fission_dereverb' && (track || batch) && (
          <>
            <Form.Label className="mt-2" htmlFor="vocal-input">
              Isolated vocal input
            </Form.Label>
            <Form.Control
              as="select"
              size="sm"
              id="vocal-input"
              value={selection.input || ''}
              onChange={(e: React.ChangeEvent<HTMLSelectElement>) =>
                change(model, { ...selection, input: e.target.value })
              }>
              <option value="" disabled>
                Choose isolated vocals
              </option>
              {batch ? (
                <option value="isolated">Uploaded files contain only isolated vocals</option>
              ) : (
                <>
                  {track && !track.is_youtube && (
                    <option value="isolated">Uploaded recording contains only vocals</option>
                  )}
                  {inputs.map((input, i) => (
                    <option key={input.id} value={input.id}>
                      {i + 1}. {input.label}
                    </option>
                  ))}
                </>
              )}
            </Form.Control>
          </>
        )}
        <Form.Row className="mt-2">
          {!this.props.numeric && (
            <Col>
              <Form.Label htmlFor="fission-quality">Quality</Form.Label>
              <Form.Control
                as="select"
                id="fission-quality"
                size="sm"
                value={selection.quality}
                onChange={(e: React.ChangeEvent<HTMLSelectElement>) =>
                  change(model, { ...selection, quality: e.target.value as FissionOptions['quality'] })
                }>
                {capability.quality.map(q => (
                  <option key={q} value={q}>
                    {q[0].toUpperCase() + q.slice(1)}
                  </option>
                ))}
              </Form.Control>
            </Col>
          )}
          <Col>
            <Form.Label htmlFor="fission-precision">Inference precision</Form.Label>
            <Form.Control
              as="select"
              id="fission-precision"
              size="sm"
              value={precision || capability.default}
              onChange={(e: React.ChangeEvent<HTMLSelectElement>) =>
                changePrecision(e.target.value as InferencePrecision)
              }>
              {capability.precisions.map(p => (
                <option key={p} value={p}>
                  {p.toUpperCase()}
                </option>
              ))}
            </Form.Control>
          </Col>
        </Form.Row>
      </div>
    );
  }
}

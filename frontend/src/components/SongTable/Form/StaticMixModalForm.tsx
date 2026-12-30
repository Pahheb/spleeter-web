import { DeformerOptions } from '../../../models/MusicParts';
import * as React from 'react';
import { InferencePrecision, FissionOptions } from '../../../models/Separator';
import { Form } from 'react-bootstrap';
import { partsFor, labels } from '../../../models/PartId';
import { SongData } from '../../../models/SongData';
import SeparatorFormGroup from './SeparatorFormGroup';
import SongInfoFormGroup from './SongInfoFormGroup';
import './MixModalForm.css';

interface Props {
  song: SongData;
  precision?: InferencePrecision;
  handlePrecisionChange: (precision?: InferencePrecision) => void;
  model: string;
  mode: number;
  selected: string[];
  handleCheckboxChange: (event: React.ChangeEvent<HTMLInputElement>) => void;
  handleModelChange: (newModel: string, options?: DeformerOptions, fission?: FissionOptions, overlap?: number) => void;
  handleRandomShiftsChange: (newRandomShifts: number) => void;
  handleOutputFormatChange: (newOutputFormat: number) => void;
}

class StaticMixModalForm extends React.Component<Props> {
  render(): JSX.Element {
    const { song, handleCheckboxChange, handleRandomShiftsChange, handleOutputFormatChange } = this.props;

    // Map part names to checkboxes
    const checkboxes = partsFor(this.props.model, this.props.mode).map((key): JSX.Element => {
      return (
        <Form.Group key={key} controlId={`${key}-checkbox`} className="mb-0">
          <Form.Check
            type="checkbox"
            name={key}
            checked={this.props.selected.includes(key)}
            label={
              key === 'other' && this.props.model !== 'deformer' && !this.props.model.startsWith('stem_fission_')
                ? 'Accompaniment'
                : labels[key]
            }
            onChange={handleCheckboxChange}
            className="capitalize"
          />
        </Form.Group>
      );
    });

    return (
      <Form>
        <SongInfoFormGroup song={song} />
        <SeparatorFormGroup
          className="mt-3 mb-0"
          handleModelChange={this.props.handleModelChange}
          handleRandomShiftsChange={handleRandomShiftsChange}
          handleOutputFormatChange={handleOutputFormatChange}
          precision={this.props.precision}
          handlePrecisionChange={this.props.handlePrecisionChange}
        />
        <Form.Group className="mt-3">
          <Form.Label>Parts to keep:</Form.Label>
          <div className="ml-3">{checkboxes}</div>
        </Form.Group>
      </Form>
    );
  }
}

export default StaticMixModalForm;

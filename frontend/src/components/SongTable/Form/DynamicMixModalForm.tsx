import { DeformerOptions } from '../../../models/MusicParts';
import * as React from 'react';
import { InferencePrecision, FissionOptions } from '../../../models/Separator';
import { Form } from 'react-bootstrap';
import { SongData } from '../../../models/SongData';
import SeparatorFormGroup from './SeparatorFormGroup';
import SongInfoFormGroup from './SongInfoFormGroup';
import './MixModalForm.css';

interface Props {
  song: SongData;
  precision?: InferencePrecision;
  handlePrecisionChange: (precision?: InferencePrecision) => void;
  handleModelChange: (newModel: string, options?: DeformerOptions, fission?: FissionOptions, overlap?: number) => void;
  handleRandomShiftsChange: (newRandomShifts: number) => void;
  handleOutputFormatChange: (newOutputFormatChange: number) => void;
}

/**
 * Source separation form portion of the modal.
 */
class DynamicMixModalForm extends React.Component<Props> {
  render(): JSX.Element {
    const { song, handleModelChange, handleRandomShiftsChange, handleOutputFormatChange } = this.props;

    return (
      <Form>
        <SongInfoFormGroup song={song} />
        <SeparatorFormGroup
          vocalTrack={song}
          className="mt-3"
          handleModelChange={handleModelChange}
          handleRandomShiftsChange={handleRandomShiftsChange}
          handleOutputFormatChange={handleOutputFormatChange}
          precision={this.props.precision}
          handlePrecisionChange={this.props.handlePrecisionChange}
        />
      </Form>
    );
  }
}

export default DynamicMixModalForm;

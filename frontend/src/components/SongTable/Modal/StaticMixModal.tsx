import { partsFor } from '../../../models/PartId';
import { DeformerOptions, defaultDeformer } from '../../../models/MusicParts';
import axios from 'axios';
import { InferencePrecision, FissionOptions } from '../../../models/Separator';
import * as React from 'react';
import { Alert, Button, Modal } from 'react-bootstrap';
import { DEFAULT_MODEL, DEFAULT_OUTPUT_FORMAT } from '../../../Constants';
import { SongData } from '../../../models/SongData';
import { StaticMix } from '../../../models/StaticMix';
import StaticMixModalForm from '../Form/StaticMixModalForm';

interface Props {
  song?: SongData;
  show: boolean;
  hide: () => void;
  exit: () => void;
  refresh: () => void;
  submit: (srcId: string, id: string, status: string) => void;
}

interface State {
  /**
   * Separator model.
   */
  model: string;
  options: DeformerOptions;
  fission?: FissionOptions;
  precision: InferencePrecision | undefined;
  /**
   * Random shifts parameter (Demucs).
   */
  overlap?: number;
  randomShifts: number;
  /**
   * Output format/bitrate.
   */
  outputFormat: number;
  selected: string[];
  /**
   * Whether currently in process of creating mix.
   */
  isCreating: boolean;
  /**
   * Errors.
   */
  errors: string[];
}

/**
 * Component for the source separation modal.
 */
class StaticMixModal extends React.Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = {
      model: DEFAULT_MODEL,
      options: defaultDeformer,
      fission: undefined,
      precision: undefined,
      overlap: undefined,
      randomShifts: 0,
      outputFormat: DEFAULT_OUTPUT_FORMAT,
      selected: [],
      isCreating: false,
      errors: [],
    };
  }

  /**
   * Reset all non-error state fields
   */
  resetState = (): void => {
    this.setState({
      model: DEFAULT_MODEL,
      options: defaultDeformer,
      fission: undefined,
      precision: undefined,
      overlap: undefined,
      randomShifts: 0,
      outputFormat: DEFAULT_OUTPUT_FORMAT,
      selected: [],
      isCreating: false,
      errors: [],
    });
  };

  /**
   * Called when modal hidden without finishing
   */
  onHide = (): void => {
    this.props.hide();
  };

  /**
   * Called when modal finishes exit animation
   */
  onExited = (): void => {
    // Reset here so modal contents do not flicker during animation
    this.resetState();
    this.props.exit();
  };

  /**
   * Called when primary modal button is clicked
   */
  onSubmit = (): void => {
    if (!this.props.song) {
      return;
    }

    const data = {
      source_track: this.props.song.id,
      inference_precision: this.state.precision,
      separator: this.state.model,
      separator_args:
        this.state.fission ||
        (this.state.model === 'deformer'
          ? this.state.options
          : {
              overlap: this.state.overlap,
              random_shifts: this.state.model.startsWith('bs_roformer') ? undefined : this.state.randomShifts,
            }),
      bitrate: this.state.outputFormat,
      parts: this.state.selected,
    };

    this.setState({
      isCreating: true,
    });

    // Make request to add Song
    axios
      .post<StaticMix>('/api/mix/static/', data)
      .then(({ data }) => {
        this.props.hide();
        this.props.submit(data.source_track, data.id, data.status);
        this.setState({
          isCreating: false,
        });
      })
      .catch(({ response }) => {
        const { data } = response;
        this.setState({
          isCreating: false,
          errors: data.errors,
        });
      });
  };

  handleCheckboxChange = (event: React.ChangeEvent<HTMLInputElement>): void => {
    const { name, checked } = event.target;
    this.setState(({ selected }) => ({
      selected: checked ? [...selected, name] : selected.filter(p => p !== name),
      errors: [],
    }));
  };

  handleModelChange = (
    newModel: string,
    options = defaultDeformer,
    fission?: FissionOptions,
    overlap?: number
  ): void => {
    const reset = newModel !== this.state.model || options.mode !== this.state.options.mode;
    const precision = newModel === this.state.model && !options.lowmem ? this.state.precision : undefined;
    this.setState({
      model: newModel,
      options,
      fission,
      overlap,
      precision,
      selected: reset ? [] : this.state.selected,
    });
    console.log('Model change:', newModel);
  };

  handleRandomShiftsChange = (newRandomShifts: number): void => {
    this.setState({ randomShifts: newRandomShifts });
    console.log('Rand shift change:', newRandomShifts);
  };

  handleOutputFormatChange = (newOutputFormat: number): void => {
    this.setState({ outputFormat: newOutputFormat });
    console.log('Output format change:', newOutputFormat);
  };

  render(): JSX.Element | null {
    const { model, selected, options, errors, isCreating } = this.state;
    const { show, song } = this.props;
    if (!song) {
      return null;
    }

    // Display error if all or no parts are checked
    const allChecked = selected.length === partsFor(model, options.mode).length;
    const noneChecked = selected.length === 0;
    const slowCpuModel = model === 'deformer' || model.startsWith('bs_roformer') || model.startsWith('stem_fission_');

    return (
      <Modal size="lg" show={show} onHide={!isCreating ? this.onHide : undefined} onExited={this.onExited}>
        <Modal.Header closeButton>
          <Modal.Title>Create static mix</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <StaticMixModalForm
            selected={selected}
            model={model}
            mode={options.mode}
            song={song}
            handleCheckboxChange={this.handleCheckboxChange}
            handleModelChange={this.handleModelChange}
            handleRandomShiftsChange={this.handleRandomShiftsChange}
            handleOutputFormatChange={this.handleOutputFormatChange}
            precision={this.state.precision}
            handlePrecisionChange={precision => this.setState({ precision })}
          />
          {allChecked && <Alert variant="warning">You must leave at least one part unchecked.</Alert>}
          {noneChecked && <Alert variant="warning">You must check at least one part.</Alert>}
          {slowCpuModel && <Alert variant="warning">This model has very long CPU separation times.</Alert>}
          {errors.length > 0 && (
            <Alert variant="danger">
              {errors.map((val, idx) => (
                <div key={idx}>{val}</div>
              ))}
            </Alert>
          )}
        </Modal.Body>
        <Modal.Footer>
          <Button variant="outline-danger" disabled={isCreating} onClick={this.onHide}>
            Cancel
          </Button>
          <Button variant="primary" disabled={allChecked || noneChecked || isCreating} onClick={this.onSubmit}>
            Create Mix
          </Button>
        </Modal.Footer>
      </Modal>
    );
  }
}

export default StaticMixModal;

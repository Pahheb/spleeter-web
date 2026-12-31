import { DeformerOptions, defaultDeformer } from '../../../models/MusicParts';
import * as React from 'react';
import { Col, Form, OverlayTrigger, ToggleButton, ToggleButtonGroup, Tooltip } from 'react-bootstrap';
import { QuestionCircle } from 'react-bootstrap-icons';
import { OverlayInjectedProps } from 'react-bootstrap/esm/Overlay';
import {
  DEFAULT_BS_ROFORMER_MODEL,
  DEFAULT_DEMUCS_MODEL,
  DEFAULT_MODEL,
  DEFAULT_MODEL_FAMILY,
  DEFAULT_OUTPUT_FORMAT,
  DEFAULT_SPLEETER_MODEL,
  LOSSLESS_OUTPUT_FORMATS,
  LOSSY_OUTPUT_FORMATS,
  MAX_RANDOM_SHIFT,
} from '../../../Constants';
import { SongData } from '../../../models/SongData';
import QualityControls, { validOverlap } from './QualityControls';
import FissionForm from './FissionForm';
import {
  FissionOptions,
  QualityCapabilities,
  FissionCapability,
  InferencePrecision,
  Separator,
  SeparatorFamily,
} from '../../../models/Separator';

interface Props {
  vocalTrack?: SongData;
  batch?: boolean;
  className: string;
  precision?: InferencePrecision;
  handlePrecisionChange: (precision?: InferencePrecision) => void;
  handleModelChange: (newModel: string, options?: DeformerOptions, fission?: FissionOptions, overlap?: number) => void;
  handleRandomShiftsChange: (newRandomShifts: number) => void;
  handleOutputFormatChange: (newOutputFormat: number) => void;
}

interface State {
  quality: QualityCapabilities;
  overlap?: number;
  fission: Partial<Record<Separator, FissionCapability>>;
  selection?: FissionOptions;
  enabled: boolean;
  zfturbo: boolean;
  precision: Partial<Record<SeparatorFamily, { fp16: boolean; default: InferencePrecision }>>;
  options: DeformerOptions;
  /**
   * Selected separation model.
   */
  selectedModel: Separator;
  /**
   * Selected separation model family.
   */
  selectedModelFamily: SeparatorFamily;
  /**
   * Random shifts.
   */
  randomShifts: number;
  /**
   * Output format/bitrate.
   */
  output_format: number;
}

/**
 * Source separation form portion of the modal.
 */
class SeparatorFormGroup extends React.Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = {
      quality: {},
      fission: {},
      enabled: false,
      zfturbo: false,
      precision: {},
      options: defaultDeformer,
      selectedModel: DEFAULT_MODEL,
      selectedModelFamily: DEFAULT_MODEL_FAMILY,
      randomShifts: 0,
      output_format: DEFAULT_OUTPUT_FORMAT,
    };
  }

  renderPrecision(family: SeparatorFamily): JSX.Element {
    const capability = this.state.precision[family];
    if (!capability || !capability.fp16 || (family === 'deformer' && this.state.options.lowmem)) {
      return <small className="form-text text-muted">Inference precision: FP32 on this configuration.</small>;
    }
    const explanation = (
      <Tooltip id="precision-tooltip">
        FP16 is faster and uses less GPU memory. FP32 preserves more numerical precision and takes more time and memory.
        The worker uses FP32 if FP16 is unavailable.
      </Tooltip>
    );
    return (
      <Form.Group className="mt-2 mb-0" controlId="inference-precision">
        <Form.Label>
          Inference precision{' '}
          <OverlayTrigger placement="top" overlay={explanation}>
            <span tabIndex={0} aria-label="About inference precision">
              <QuestionCircle />
            </span>
          </OverlayTrigger>
        </Form.Label>
        <Form.Control
          as="select"
          size="sm"
          value={this.props.precision || capability.default}
          onChange={(event: React.ChangeEvent<HTMLInputElement>) =>
            this.props.handlePrecisionChange(event.target.value as InferencePrecision)
          }>
          <option value="fp16">Optimized (FP16){capability.default === 'fp16' ? ' — default' : ''}</option>
          <option value="fp32">Reference (FP32){capability.default === 'fp32' ? ' — default' : ''}</option>
        </Form.Control>
      </Form.Group>
    );
  }

  controller = new AbortController();

  componentDidMount(): void {
    fetch('/api/models/', { signal: this.controller.signal })
      .then(r => r.json())
      .then(data => {
        if (!this.controller.signal.aborted) {
          this.setState({
            quality: data.quality || {},
            fission: data.stem_fission || {},
            enabled: Boolean(data.deformer),
            zfturbo: Boolean(data.zfturbo),
            precision: data.precision || {},
          });
        }
      })
      .catch(() => undefined);
  }

  componentWillUnmount(): void {
    this.controller.abort();
  }

  changeOptions = (options: DeformerOptions): void => {
    const cap = this.state.quality.deformer?.[options.checkpoint];
    if (cap) {
      options = { ...options, overlap: validOverlap(cap, options.overlap) };
    }
    this.setState({ options });
    this.props.handleModelChange('deformer', options);
  };

  onModelFamilyChange = (modelFamily: SeparatorFamily): void => {
    this.setState({
      selectedModelFamily: modelFamily,
    });
    if (modelFamily === 'stem_fission') {
      this.selectFission('stem_fission_small');
    } else if (modelFamily === 'deformer') {
      this.setState({ selectedModel: 'deformer' });
      this.changeOptions(this.state.options);
    } else if (modelFamily === 'spleeter') {
      this.onModelSelectChange(DEFAULT_SPLEETER_MODEL);
    } else if (modelFamily === 'demucs') {
      this.onModelSelectChange(DEFAULT_DEMUCS_MODEL);
    } else if (modelFamily === 'bs_roformer') {
      this.onModelSelectChange(DEFAULT_BS_ROFORMER_MODEL);
    }
  };

  selectFission = (model: Separator, options?: FissionOptions): void => {
    const capability = this.state.fission[model];
    if (!capability) {
      return;
    }
    const selection = options || { quality: capability.default_quality };
    this.setState({ selectedModel: model, selection });
    this.props.handleModelChange(model, undefined, selection);
  };

  onModelSelectChange = (model: Separator): void => {
    const cap = model !== 'deformer' ? this.state.quality[model] : undefined;
    const randomShifts = cap?.default_shifts ?? 0;
    this.setState({ selectedModel: model, randomShifts, overlap: cap?.default_overlap });
    this.props.handleModelChange(model, undefined, undefined, cap?.default_overlap);
    this.props.handleRandomShiftsChange(randomShifts);
  };

  resetInference = (): void => {
    const { selectedModel: model, options, selection, fission } = this.state;
    const sf = fission[model];
    if (model === 'deformer') {
      this.changeOptions({ ...options, lowmem: false, overlap: undefined });
    } else if (sf) {
      this.selectFission(model, { quality: sf.default_quality, input: selection?.input });
    } else {
      this.onModelSelectChange(model);
    }
    this.props.handlePrecisionChange(undefined);
  };

  onRandomShiftFocusOut = (event: React.FocusEvent<HTMLInputElement>): void => {
    // If field is empty or outside of allowable range on focus out, fall back to defaults
    if (!event.target.value || parseInt(event.target.value) > MAX_RANDOM_SHIFT || parseInt(event.target.value) < 0) {
      event.target.value = '0';
      this.setState({
        randomShifts: 0,
      });
      this.props.handleRandomShiftsChange(0);
    }
  };

  onRandomShiftsChange = (event: React.ChangeEvent<HTMLSelectElement>): void => {
    const parsedVal = parseInt(event.target.value);
    this.setState({
      randomShifts: parsedVal,
    });
    this.props.handleRandomShiftsChange(parsedVal);
  };

  onBitrateChange = (event: React.ChangeEvent<HTMLSelectElement>): void => {
    const parsedVal = parseInt(event.target.value);
    this.setState({
      output_format: parsedVal,
    });
    this.props.handleOutputFormatChange(parsedVal);
  };

  render(): JSX.Element {
    const { selectedModel, selectedModelFamily, randomShifts, output_format: bitrate } = this.state;
    const { className } = this.props;
    const cap =
      selectedModel === 'deformer'
        ? this.state.quality.deformer?.[this.state.options.checkpoint]
        : this.state.quality[selectedModel];

    const randomShiftLabel = 'Random shifts';
    const randomShiftRenderTooltip = (props: OverlayInjectedProps) => {
      const text =
        'Number of random shifts for equivariant stabilization. Zero disables shifts. One uses a random time offset. More shifts may improve consistency but take longer.';
      return (
        <Tooltip id="status-tooltip" {...props}>
          {text}
        </Tooltip>
      );
    };
    const randomShiftOverlay = (
      <OverlayTrigger placement="right" delay={{ show: 50, hide: 50 }} overlay={randomShiftRenderTooltip}>
        <QuestionCircle className="ml-1" id="random-shifts-question" size={14} />
      </OverlayTrigger>
    );
    const randomShiftOnChange = this.onRandomShiftsChange;
    const randomShiftId = 'random-shifts';

    const spleeterVariantPicker = (
      <Form.Group className="mt-2 mb-1">
        <Form.Label>Variant:</Form.Label>
        <Form.Row>
          <Col>
            <ToggleButtonGroup type="radio" name="options" value={selectedModel} onChange={this.onModelSelectChange}>
              <ToggleButton id="variant-spleeter" variant="outline-secondary" value="spleeter">
                4-stem
              </ToggleButton>
              <ToggleButton id="variant-spleeterpiano" variant="outline-secondary" value="spleeter_5stems">
                5-stem (piano)
              </ToggleButton>
            </ToggleButtonGroup>
          </Col>
        </Form.Row>
      </Form.Group>
    );

    const demucsVariantPicker = (
      <Form.Group className="mt-2 mb-1">
        <Form.Label>Variant:</Form.Label>
        <Form.Row>
          <Col>
            <ToggleButtonGroup type="radio" name="options" value={selectedModel} onChange={this.onModelSelectChange}>
              <ToggleButton id="tbg-radio-1" variant="outline-secondary" value="htdemucs">
                v4
              </ToggleButton>
              <ToggleButton id="tbg-radio-2" variant="outline-secondary" value="htdemucs_ft">
                v4 Fine-tuned
              </ToggleButton>
              <ToggleButton id="tbg-radio-3" variant="outline-secondary" value="hdemucs_mmi">
                v3 MMI
              </ToggleButton>
              <ToggleButton id="tbg-radio-4" variant="outline-secondary" value="mdx">
                v3
              </ToggleButton>
              <ToggleButton id="tbg-radio-5" variant="outline-secondary" value="mdx_extra">
                v3 Extra
              </ToggleButton>
              <ToggleButton id="tbg-radio-6" variant="outline-secondary" value="mdx_q">
                v3 Quantized
              </ToggleButton>
              <ToggleButton id="tbg-radio-7" variant="outline-secondary" value="mdx_extra_q">
                v3 Extra Quantized
              </ToggleButton>
            </ToggleButtonGroup>
          </Col>
        </Form.Row>
      </Form.Group>
    );

    const bsRoformerVariantPicker = (
      <Form.Group className="mt-2 mb-1">
        <Form.Label>Variant:</Form.Label>
        <Form.Row>
          <Col>
            <ToggleButtonGroup type="radio" name="options" value={selectedModel} onChange={this.onModelSelectChange}>
              <ToggleButton id="variant-bsroformer-4stem" variant="outline-secondary" value="bs_roformer">
                4-stem
              </ToggleButton>
              <ToggleButton
                id="variant-bsroformer-5stem-guitar"
                variant="outline-secondary"
                value="bs_roformer_5s_guitar">
                5-stem (guitar)
              </ToggleButton>
              <ToggleButton
                id="variant-bsroformer-5stem-piano"
                variant="outline-secondary"
                value="bs_roformer_5s_piano">
                5-stem (piano)
              </ToggleButton>
              <ToggleButton id="variant-bsroformer-6stem" variant="outline-secondary" value="bs_roformer_6s">
                6-stem (guitar + piano)
              </ToggleButton>
            </ToggleButtonGroup>
          </Col>
        </Form.Row>
      </Form.Group>
    );

    return (
      <Form.Group className={className} controlId="separator">
        <Form.Group className="mb-1">
          <Form.Label>Model:</Form.Label>
          <Form.Row>
            <Col>
              <ToggleButtonGroup
                type="radio"
                className="flex-wrap"
                name="family"
                value={selectedModelFamily}
                onChange={this.onModelFamilyChange}>
                {this.state.fission.stem_fission_small && (
                  <ToggleButton id="family-fission" variant="outline-secondary" value="stem_fission">
                    Stem Fission
                  </ToggleButton>
                )}
                {this.state.enabled && (
                  <ToggleButton id="family-deformer" variant="outline-secondary" value="deformer">
                    DeFormer
                  </ToggleButton>
                )}
                <ToggleButton id="family-bsroformer" variant="outline-secondary" value="bs_roformer">
                  BS-RoFormer
                </ToggleButton>
                <ToggleButton id="family-spleeter" variant="outline-secondary" value="spleeter">
                  Spleeter
                </ToggleButton>
                <ToggleButton id="family-demucs" variant="outline-secondary" value="demucs">
                  Demucs
                </ToggleButton>
              </ToggleButtonGroup>
            </Col>
          </Form.Row>
        </Form.Group>
        {selectedModelFamily === 'stem_fission' && this.state.selection && (
          <FissionForm
            model={selectedModel}
            selection={this.state.selection}
            numeric={Boolean(cap?.presets)}
            capability={this.state.fission[selectedModel]}
            change={this.selectFission}
            track={this.props.vocalTrack}
            batch={this.props.batch}
            precision={this.props.precision}
            changePrecision={this.props.handlePrecisionChange}
          />
        )}
        {selectedModelFamily === 'deformer' && (
          <div className="mt-3">
            <Form.Label htmlFor="checkpoint">Checkpoint</Form.Label>
            <Form.Control
              as="select"
              id="checkpoint"
              value={this.state.options.checkpoint}
              onChange={(e: React.ChangeEvent<HTMLSelectElement>) =>
                this.changeOptions({
                  ...this.state.options,
                  checkpoint: e.target.value as DeformerOptions['checkpoint'],
                })
              }>
              <option value="m">DeFormer-M · Recommended quality</option>
              <option value="s">DeFormer-S · Lightweight</option>
              <option value="paper">Paper</option>
              <option value="paper_adv">Paper · Adversarial</option>
            </Form.Control>
            <ToggleButtonGroup
              className="mt-2"
              type="radio"
              name="stem-mode"
              value={this.state.options.mode}
              onChange={(mode: DeformerOptions['mode']) => this.changeOptions({ ...this.state.options, mode })}>
              <ToggleButton id="mode-4" variant="outline-secondary" value={4}>
                4-stem
              </ToggleButton>
              <ToggleButton id="mode-6" variant="outline-secondary" value={6}>
                6-stem (guitar + piano)
              </ToggleButton>
              <ToggleButton id="mode-12" variant="outline-secondary" value={12}>
                12-stem (all)
              </ToggleButton>
            </ToggleButtonGroup>
            {this.state.zfturbo && (
              <div className="mt-2">
                <Form.Check
                  id="deformer-lowmem"
                  type="switch"
                  label="Low memory (ZFTurbo)"
                  checked={Boolean(this.state.options.lowmem)}
                  onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                    this.changeOptions({ ...this.state.options, lowmem: e.target.checked })
                  }
                />
                <small className="form-text text-muted">
                  Uses FP32 and decodes one stem at a time by default. May be slower.
                </small>
              </div>
            )}
            <small className="form-text text-muted">
              Meta DeFormer ·{' '}
              <a href="https://creativecommons.org/licenses/by-nc/4.0/" target="_blank" rel="noopener noreferrer">
                CC BY-NC 4.0
              </a>{' '}
              · Noncommercial use only
            </small>
          </div>
        )}
        {selectedModelFamily === 'spleeter' && spleeterVariantPicker}
        {selectedModelFamily === 'demucs' && demucsVariantPicker}
        {selectedModelFamily === 'bs_roformer' && bsRoformerVariantPicker}
        {(selectedModelFamily === 'deformer' || selectedModelFamily === 'bs_roformer') &&
          this.renderPrecision(selectedModelFamily)}
        {cap && (
          <QualityControls
            capability={cap}
            preset={cap.presets ? this.state.selection?.quality : undefined}
            overlap={selectedModel === 'deformer' ? this.state.options.overlap : this.state.overlap}
            change={(overlap, quality) => {
              if (selectedModel === 'deformer') {
                this.changeOptions({ ...this.state.options, overlap });
              } else if (quality) {
                this.selectFission(selectedModel, { ...this.state.selection, quality });
              } else {
                this.setState({ overlap });
                this.props.handleModelChange(selectedModel, undefined, undefined, overlap);
              }
            }}
          />
        )}
        {selectedModelFamily === 'demucs' && (
          <Form.Group className="mb-0 mt-2">
            <Form.Label id={randomShiftId}>
              {randomShiftLabel}: {randomShiftOverlay}
            </Form.Label>
            <Form.Row>
              <Col xs={6}>
                {cap?.shifts ? (
                  <Form.Control
                    as="select"
                    size="sm"
                    aria-label="Random shifts"
                    value={randomShifts}
                    onChange={randomShiftOnChange}>
                    {cap.shifts.map(n => (
                      <option key={n} value={n}>
                        {n}
                      </option>
                    ))}
                  </Form.Control>
                ) : (
                  <Form.Control
                    type="number"
                    min={0}
                    max={MAX_RANDOM_SHIFT}
                    step={1}
                    defaultValue={randomShifts}
                    placeholder="1"
                    onChange={randomShiftOnChange}
                    onBlur={(e: React.FocusEvent<HTMLInputElement, Element>) => this.onRandomShiftFocusOut(e)}
                  />
                )}
              </Col>
            </Form.Row>
          </Form.Group>
        )}
        {cap && (
          <button type="button" className="btn btn-link btn-sm p-0 mt-2" onClick={this.resetInference}>
            Reset inference settings
          </button>
        )}
        <Form.Row className="mt-2">
          <Col xs={6}>
            <Form.Group className="mb-0" controlId="bitrate-group">
              <Form.Label id="bitrate">Format:</Form.Label>
              <Form.Row>
                <Col>
                  <Form.Control as="select" defaultValue={bitrate} onChange={this.onBitrateChange}>
                    <optgroup label="Lossy">
                      {LOSSY_OUTPUT_FORMATS.map(val => (
                        <option key={val[1]} value={val[0]}>
                          MP3 {val[1]}
                        </option>
                      ))}
                    </optgroup>
                    <optgroup label="Lossless">
                      {LOSSLESS_OUTPUT_FORMATS.map(val => (
                        <option key={val[1]} value={val[0]}>
                          {val[1]}
                        </option>
                      ))}
                    </optgroup>
                  </Form.Control>
                </Col>
              </Form.Row>
            </Form.Group>
          </Col>
        </Form.Row>
      </Form.Group>
    );
  }
}

export default SeparatorFormGroup;

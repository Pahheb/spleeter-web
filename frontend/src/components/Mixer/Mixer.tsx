import axios from 'axios';
import * as React from 'react';
import { Alert, Badge, Container, Row, Spinner } from 'react-bootstrap';
import { RouteComponentProps } from 'react-router';
import { DynamicMix } from '../../models/DynamicMix';
import { getMixModelPresentation } from '../../models/Separator';
import RenderQueue, { RenderControls } from '../RenderQueue';
import ResultFolderButton from '../ResultFolderButton';
import PlainNavBar from '../Nav/PlainNavBar';
import CancelButton from './CancelButton';
import CancelTaskModal from './CancelTaskModal';
import DeleteButton from './DeleteButton';
import DeleteTaskModal from './DeleteTaskModal';
import MixerPlayer from './MixerPlayer';

interface MatchParams {
  mixId: string;
}

interface State {
  data?: DynamicMix;
  isAborted: boolean;
  isDeleting: boolean;
  isDeleted: boolean;
  isLoaded: boolean;
  showCancelTaskModal: boolean;
  showDeleteTaskModal: boolean;
  errors: string[];
}

/**
 * Component for playing dynamic mixes.
 */
class Mixer extends React.Component<RouteComponentProps<MatchParams>, State> {
  timeout?: number;
  requestId = 0;

  constructor(props: RouteComponentProps<MatchParams>) {
    super(props);
    this.state = {
      data: undefined,
      isAborted: false,
      isDeleting: false,
      isDeleted: false,
      isLoaded: false,
      showCancelTaskModal: false,
      showDeleteTaskModal: false,
      errors: [],
    };
  }

  getMixId = (): string => {
    const {
      match: { params },
    } = this.props;
    const mixId = params.mixId;
    return mixId;
  };

  loadData = (): void => {
    clearTimeout(this.timeout);
    const id = ++this.requestId;
    const mixId = this.getMixId();
    axios
      .get<DynamicMix>(`/api/mix/dynamic/${mixId}/`)
      .then(({ data }) => {
        if (id !== this.requestId) {
          return;
        }
        if (data) {
          this.setState({ isLoaded: true, data: data, errors: [] });
          document.title = `${data.title} - ${data.artist} · Spleeter Web`;
        }
        if (data.error) {
          this.setState({
            errors: [data.error],
          });
        }
        if (data.status === 'Queued' || data.status === 'In Progress') {
          this.timeout = setTimeout(() => this.loadData(), 5000);
        } else if (data.status === 'Done') {
          this.setState({ showCancelTaskModal: false });
        }
      })
      .catch(() => {
        if (id !== this.requestId) {
          return;
        }
        this.setState({
          isLoaded: true,
          data: undefined,
          errors: [`Dynamic mix ${mixId} does not exist.`],
        });
      });
  };

  cancelTask = (): Promise<void> => {
    const mixId = this.getMixId();
    this.setState({
      isDeleting: true,
    });
    // Cancel dynamic mix task
    return axios
      .delete(`/api/mix/dynamic/${mixId}/`)
      .then(() => {
        this.setState({
          isDeleting: false,
          isAborted: true,
        });
        clearTimeout(this.timeout);
      })
      .catch(({ response }) => {
        const { data } = response;
        this.setState({
          isDeleting: false,
          errors: [data.error],
        });
      });
  };

  deleteTask = (): Promise<void> => {
    const mixId = this.getMixId();
    this.setState({
      isDeleting: true,
    });
    // Delete dynamic mix task
    return axios
      .delete(`/api/mix/dynamic/${mixId}/`)
      .then(() => {
        this.setState({
          isDeleting: false,
          isDeleted: true,
        });
        clearTimeout(this.timeout);
      })
      .catch(({ response }) => {
        const { data } = response;
        this.setState({
          isDeleting: false,
          errors: [data.error],
        });
      });
  };

  componentDidMount(): void {
    this.loadData();
  }

  componentWillUnmount(): void {
    this.requestId++;
    clearInterval(this.timeout);
  }

  onCancelTaskClick = (): void => {
    this.setState({ showCancelTaskModal: true });
  };

  handleCancelTaskModalHide = (): void => {
    this.setState({ showCancelTaskModal: false });
  };

  onDeleteTaskClick = (): void => {
    this.setState({ showDeleteTaskModal: true });
  };

  handleDeleteTaskModalHide = (): void => {
    this.setState({ showDeleteTaskModal: false });
  };

  render(): JSX.Element | null {
    const { data, errors, isAborted, isDeleting, isDeleted, isLoaded, showCancelTaskModal, showDeleteTaskModal } =
      this.state;
    let alert = null;

    if (!isLoaded) {
      return null;
    }

    const isQueued = data && data.status === 'Queued';
    const isProcessing = data && data.status === 'In Progress';
    const isDone = data && data.status === 'Done';
    const isError = data && data.status === 'Error';

    if (isAborted) {
      // Dynamic mix task was aborted
      alert = <Alert variant="danger">Aborted.</Alert>;
    } else if (isDeleted) {
      // Dynamic mix task was aborted
      alert = <Alert variant="danger">Deleted.</Alert>;
    } else if (errors.length > 0) {
      // Some other error has occurred
      alert = (
        <Alert variant="danger">
          {errors.map((val, idx) => (
            <div key={idx}>{val}</div>
          ))}
        </Alert>
      );
    } else if (isQueued && !data?.render) {
      // Task is queued
      alert = (
        <Alert className="mt-3" variant="secondary">
          <Row className="align-items-center pl-2">
            <span>In queue </span>
            <Spinner className="ml-2" animation="border" size="sm" />
          </Row>
        </Alert>
      );
    } else if (isProcessing && !data?.render) {
      // Task is in progress
      alert = (
        <Alert className="mt-3" variant="warning">
          <Row className="align-items-center pl-2">
            <span>Processing mix...</span>
            <Spinner className="ml-2" animation="border" size="sm" />
          </Row>
        </Alert>
      );
    }

    const model = data && getMixModelPresentation(data);
    const extraBadges = model?.details.map((extra, idx) => (
      <Badge variant="light" key={idx}>
        {extra}
      </Badge>
    ));

    return (
      <div>
        <PlainNavBar />
        <Container>
          <h2 className="mt-3">Mixer</h2>
          {data && model ? (
            <div>
              <h4 className="mt-3">
                {data.title} - {data.artist}
              </h4>
              <h5 className="mt-1">
                <Badge variant="dark">{model.label}</Badge>
                {extraBadges}
              </h5>
            </div>
          ) : null}
          {alert}
          {data?.render && !isDone && !isAborted && !isDeleted && (
            <>
              <RenderQueue refresh={this.loadData} />
              <RenderControls job={data.render} onCancel={this.onCancelTaskClick} />
            </>
          )}
          {!data?.render && (isQueued || isProcessing) && !(isAborted || isDeleted) && (
            <CancelButton disabled={isDeleting} onClick={this.onCancelTaskClick} />
          )}
          {isDone && !isDeleted && <MixerPlayer key={data?.id} data={data} />}
          {isDone && !isDeleted && data && <ResultFolderButton key={data.id} kind="dynamic" id={data.id} />}
          {(isDone || isError) && !(isAborted || isDeleted) && (
            <DeleteButton className="mt-4" disabled={isDeleting} onClick={this.onDeleteTaskClick} />
          )}
        </Container>
        <CancelTaskModal
          show={showCancelTaskModal}
          hide={this.handleCancelTaskModalHide}
          isCancelling={isDeleting}
          submit={this.cancelTask}
        />
        <DeleteTaskModal
          show={showDeleteTaskModal}
          hide={this.handleDeleteTaskModalHide}
          isDeleting={isDeleting}
          submit={this.deleteTask}
        />
      </div>
    );
  }
}

export default Mixer;

"""Opt-in, component-scoped Inductor compilation."""


def prepare(model, component):
    """Compile the selected repeated layers in place, keeping weights and state dicts."""
    targets = {'ff': 'FeedForward', 'transformer': 'Transformer',
               'fusion': 'JointFusionLayer', 'bottleneck': 'DeMixBottleneck'}
    layers = [module for module in model.modules() if type(module).__name__ == targets[component]]
    if not layers:
        raise ValueError(f'Component {component} does not exist on this model')
    # Compilation remains lazy. Measure backend invocations separately from
    # execution (this excludes Dynamo graph capture and initial kernel launches).
    import time
    from torch._dynamo.backends.registry import lookup_backend
    inductor = lookup_backend('inductor')
    report = dict(component=component, layers=len(layers), backend_s=[])

    def timed(gm, inputs):
        start = time.perf_counter()
        result = inductor(gm, inputs)
        report['backend_s'].append(time.perf_counter() - start)
        return result

    for layer in layers:
        layer.compile(backend=timed, fullgraph=True, dynamic=False)
    return report


def summarize(report):
    if not report:
        return
    if not report['backend_s']:
        raise RuntimeError('No graphs reached Inductor, do not report an eager run as compiled')
    report['total_backend_s'] = sum(report['backend_s'])
    report['graphs'] = len(report['backend_s'])

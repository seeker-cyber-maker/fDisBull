"""Independent application checks built only from minimal authored trace dictionaries."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from fdisbull.behavior_diff import compare_trace_topology
from fdisbull.rust_dos_experiments import RustDOSExperimentsMixin
from fdisbull.rust_dos_layer_trace import SEMANTICS


def _layer(run='case', address='0x10000', verified=True):
    meta=dict(backend='rust-dos',source_sha256='a'*64,version_sha256='b'*64)
    session=SimpleNamespace(run_id=run, version={'id':1,'sha256':'b'*64},
                            metadata=deepcopy(meta),project=SimpleNamespace(meta=deepcopy(meta)))
    event=dict(project_address=address,static_bytes_verified=verified,
               address={'offset':'0x10','segment':'0x1000'}, index=0)
    trace=dict(format='fdisbull-rust-dos-layer-trace-1',trace_semantics=SEMANTICS,backend='rust-dos',
               version=1,run=run,mapping=meta,events=[event])
    return session,trace


def _converted(pair):
    session,trace=pair
    before=deepcopy(trace)
    try:
        events, semantics=RustDOSExperimentsMixin._experiment_trace(
                session,{'kind':'layer-trace'},trace,'rust-dos-native-pre-execution-fetch')
    finally:
        assert trace==before
    assert events[0] is not trace['events'][0]
    return dict(events=events,semantics=semantics)


@pytest.mark.parametrize('key,value', [
    ('backend','dosbox'),('run','elsewhere'),('version',2),('version',True),
    ('trace_semantics','other'),('format','other'),('mapping',None),
    ('mapping.backend','dosbox'),('mapping.source_sha256','f'*64),
    ('mapping.version_sha256','c'*64),('mapping.source_sha256',None),
    ('mapping.version_sha256',None),
    ('identity', {'source_version': 2, 'project_address':'0x10000'}),
    ('identity', {'source_version': 1, 'project_address':'0x10001'}),
])
def test_mismatched_layer_refused(key,value):
    session,trace=_layer()
    if key=='identity':
        trace['events'][0][key]=value
    elif '.' in key:
        trace['mapping'][key.split('.')[1]]=value
    else:
        trace[key]=value
    with pytest.raises(ValueError):
        _converted((session,trace))


def test_each_run_must_match_its_own_trace():
    left=_layer('first')
    right=_layer('second')
    comparison=compare_trace_topology(_converted(left), _converted(right), same_source=True)
    assert comparison['coverage']['aligned_pairs']==1
    with pytest.raises(ValueError):
        _converted((left[0],right[1]))


@pytest.mark.parametrize('address,verified', [('0x10000',False),(None,True),('0x10001',True)])
def test_runtime_equality_cannot_establish_a_shared_site(address,verified):
    a=_converted(_layer())
    b=_converted(_layer(address=address,verified=verified))
    report=compare_trace_topology(a,b,same_source=True)
    assert report['coverage']['aligned_pairs']==0
    assert not report['coverage']['all_events_paired']


def test_two_individually_valid_versions_cannot_be_mistaken_for_one():
    left=_converted(_layer())
    right, trace=_layer('second')
    trace['mapping']['source_sha256']=right.metadata['source_sha256']=right.project.meta['source_sha256']='c'*64
    with pytest.raises(ValueError,match='one matching source version'):
        compare_trace_topology(left,_converted((right,trace)),same_source=True)


@pytest.mark.parametrize('site',['0x', '0x100000000', 'runtime', True])
def test_malformed_project_address_is_not_a_site(site):
    with pytest.raises(ValueError):
        _converted(_layer(address=site))

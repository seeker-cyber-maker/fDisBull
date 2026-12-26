"""Disposable installer wiring and rejection tests; no native qualification."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import zipfile

import pytest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('install_system_test',ROOT/'scripts/install_system.py')
installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)


def ref(path):
    return {'path':str(path),'size':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def put(path,data):
    path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);return ref(path)


def doc(path,value):return put(path,(json.dumps(value)+'\n').encode())


def fixture(tmp_path):
    source='a'*40;version='0.35.0';inp=tmp_path/'input';inp.mkdir()
    shared_version='0.1.0.dev7'
    artifacts={}
    for role,name,distribution,dist_version,requires in [('core','fdisbull-0.35.0-py3-none-any.whl','fdisbull',version,'Requires-Dist: fdisbull-core=='+shared_version+'\n'),('shared','fdisbull_core-0.1.0.dev7-py3-none-any.whl','fdisbull-core',shared_version,''),('player','fdisbull_player-0.35.0-py3-none-any.whl','fdisbull-player',version,'')]:
        path=inp/name
        with zipfile.ZipFile(path,'w') as z:z.writestr(distribution.replace('-','_')+'-'+dist_version+'.dist-info/METADATA',f'Name: {distribution}\nVersion: {dist_version}\n{requires}')
        artifacts[role]=ref(path)
    path=inp/'fdisbull-0.35.0.tar.gz'
    with tarfile.open(path,'w:gz') as t:
        data=b'Name: fdisbull\nVersion: 0.35.0\n';info=tarfile.TarInfo('fdisbull-0.35.0/PKG-INFO');info.size=len(data);t.addfile(info,io.BytesIO(data))
    artifacts['sdist']=ref(path);path=inp/'fdisbull-0.35.0-tool.zip'
    with zipfile.ZipFile(path,'w') as z:
        for name in ('verify_system_install.py','check_local_install.py'):
            z.write(ROOT/'scripts'/name,'fdisbull-0.35.0/scripts/'+name)
        z.writestr('fdisbull-0.35.0/.github/workflows/example.yml','name: test')
        z.writestr('fdisbull-0.35.0/docs/guide.md','docs')
    artifacts['tool']=ref(path)
    dependency=inp/'dep-1.0-py3-none-any.whl'
    with zipfile.ZipFile(dependency,'w') as z:
        z.writestr('dep-1.0.dist-info/METADATA','Name: dep\nVersion: 1.0\n')
    wheel=ref(dependency)
    pypi=doc(inp/'pypi.json',{'schema':'fdisbull-retained-third-party-wheel-pypi-identity-v1','files':[{'filename':Path(wheel['path']).name,'metadata_match':True,'yanked':False,'packagetype':'bdist_wheel','pypi_file_url':'https://files.pythonhosted.org/example','pypi_release_api':'https://pypi.org/pypi/dep/1/json','pypi_sha256':wheel['sha256'],'pypi_size':wheel['size']}]})
    backend=put(inp/'backend',b'synthetic backend');resource=put(inp/'kernel',b'synthetic kernel')
    log_root=inp/'logs';out=put(log_root/'share/native-logs/stdout',b'one native case');err=put(log_root/'share/native-logs/stderr',b'')
    for row in (out,err):row['path']=str(Path(row['path']).relative_to(log_root))
    delivery={'schema':'fdisbull-cdn-delivery-1','status':'passed','source_sha':source,'size':30,'sha256':'b'*64,'full_sha256':'b'*64,'resume_sha256':'b'*64,'resume_offset':10,'url':'https://release.brewsterjennings.ca/ci-0.35.0/transfer-'+'1'*32+'-fdisbull-0.35.0-'+source+'-chat-offline.zip'}
    delivery_ref=doc(inp/'delivery.json',delivery)
    result={'schema':'fdisbull-production-release-result-1','status':'complete','source_sha':source,'tag':'v'+version,'release_url':'https://github.com/seeker-cyber-maker/fDisBull/releases/tag/v'+version,'download_url':delivery['url'],'delivery_receipt':{'path':'/var/lib/fdisbull-ci/results/delivery.json','sha256':delivery_ref['sha256']}}
    release_ref=doc(inp/'release.json',result)
    inventory={'schema':'fdisbull-package-payloads-2','source_commit':source,'tracked_worktree_dirty':False,'version':version,'shared_version':shared_version,'artifacts':{k:{'name':Path(v['path']).name,'size_bytes':v['size'],'sha256':v['sha256']} for k,v in artifacts.items()},'inventory_counts':{'core':1,'player':1,'shared':1,'source_total':3}}
    inv=doc(inp/'package.json',inventory);inv['path']='package.json'
    ci_ref=doc(inp/'ci.json',{'schema':'fdisbull-ci-qualification-1','status':'qualified','source_commit':source,'package_inventory':inv})
    native={'schema':'fdisbull-macos-native-qualification-1','status':'passed','source_commit':source,'version':version,'platform':'darwin','architecture':'arm64','backends':{'qemu':backend['sha256']},'resources':{'resources/kernel':resource['sha256']},'commands':[{'argv':['qemu-native-test'],'returncode':0,'native_cases':6,'profiles':sorted(installer.PROFILES),'stdout':out,'stderr':err}],'build_receipts':{'qemu':{'artifact_sha256':backend['sha256'],'upstream_sha256':'c'*64,'patch_sha256':None,'commands':[{'argv':['ninja','qemu-system-x86_64'],'returncode':0}]}}}
    native_ref=doc(inp/'native.json',native)
    data={'schema':'fdisbull-system-install-input-1','source_commit':source,'version':version,'artifacts':artifacts,'dependencies':[{'wheel':wheel,'pypi_identity':pypi}],'backends':{'qemu':backend},'resources':[{'destination':'resources/kernel','input':resource}],'proofs':{'ci':ci_ref,'release':release_ref,'delivery':delivery_ref,'native':native_ref},'native_log_root':str(log_root)}
    manifest=inp/'input.json';doc(manifest,data)
    return manifest,data,native


def rewrite_wheel_metadata(tmp_path,role,distribution,version,requires=''):
    manifest,data,_=fixture(tmp_path)
    inp=manifest.parent
    wheelpath=Path(data['artifacts'][role]['path'])
    with zipfile.ZipFile(wheelpath,'w') as z:
        z.writestr(distribution.replace('-','_')+'-'+version+'.dist-info/METADATA',
                    f'Name: {distribution}\nVersion: {version}\n{requires}')
    data['artifacts'][role]=ref(wheelpath)
    inventory=json.loads((inp/'package.json').read_text())
    inventory['artifacts'][role]={'name':wheelpath.name,'size_bytes':data['artifacts'][role]['size'],'sha256':data['artifacts'][role]['sha256']}
    inv=doc(inp/'package.json',inventory);inv['path']='package.json'
    ci=json.loads((inp/'ci.json').read_text());ci['package_inventory']=inv
    data['proofs']['ci']=doc(inp/'ci.json',ci)
    doc(manifest,data)
    return manifest


def rewrite_dependency(tmp_path,filename,distribution):
    manifest,data,_=fixture(tmp_path)
    inp=manifest.parent
    wheelpath=inp/filename
    with zipfile.ZipFile(wheelpath,'w') as z:
        z.writestr('dep-1.0.dist-info/METADATA',f'Name: {distribution}\nVersion: 1.0\n')
    wheel=ref(wheelpath)
    pypi=json.loads((inp/'pypi.json').read_text())
    pypi['files'][0].update(filename=filename,pypi_sha256=wheel['sha256'],pypi_size=wheel['size'])
    data['dependencies']=[{'wheel':wheel,'pypi_identity':doc(inp/'pypi.json',pypi)}]
    doc(manifest,data)
    return manifest


@pytest.mark.parametrize('requires',[
    '',
    'Requires-Dist: fdisbull-core==0.1.0.dev7; python_version < "3.0"\n',
    'Requires-Dist: fdisbull-core==0.1.0.dev7\nRequires-Dist: fdisbull-core==0.1.0.dev7\n',
    'Requires-Dist: fdisbull-core==0.1.0.dev6\n',
])
def test_application_requires_one_unconditional_shared_pin(tmp_path,requires):
    path=rewrite_wheel_metadata(tmp_path,'core','fdisbull','0.35.0',requires)
    with pytest.raises(ValueError,match='application must require one exact shared core pin'):
        installer.validate_input(path)


def test_shared_wheel_refuses_runtime_dependencies(tmp_path):
    path=rewrite_wheel_metadata(tmp_path,'shared','fdisbull-core','0.1.0.dev7','Requires-Dist: dep>=1\n')
    with pytest.raises(ValueError,match='shared wheel has runtime dependencies'):
        installer.validate_input(path)


@pytest.mark.parametrize('filename,distribution',[
    ('dep-1.0-py3-none-any.whl','fdisbull_player'),
    ('fdisbull-extra-1.0-py3-none-any.whl','dep'),
])
def test_dependency_refuses_first_party_metadata_or_filename(tmp_path,filename,distribution):
    path=rewrite_dependency(tmp_path,filename,distribution)
    with pytest.raises(ValueError,match='first-party wheel not allowed as dependency'):
        installer.validate_input(path)


@pytest.mark.parametrize('roles',[
    ('core','player','sdist','tool'),
    ('core','shared','player','sdist','tool'),
])
def test_v1_historical_inventory_is_rejected(tmp_path,roles):
    manifest,data,_=fixture(tmp_path)
    inp=manifest.parent
    inventory=json.loads((inp/'package.json').read_text())
    inventory['schema']='fdisbull-package-payloads-1'
    inventory['artifacts']={role:inventory['artifacts'][role] for role in roles}
    inv=doc(inp/'package.json',inventory);inv['path']='package.json'
    ci=json.loads((inp/'ci.json').read_text());ci['package_inventory']=inv
    data['proofs']['ci']=doc(inp/'ci.json',ci)
    doc(manifest,data)
    with pytest.raises(ValueError,match='package inventory schema mismatch'):
        installer.validate_input(manifest)


def test_duplicate_dependency_filename_is_refused(tmp_path):
    manifest, data, _ = fixture(tmp_path)
    other = manifest.parent / 'another'
    other.mkdir()
    source = Path(data['dependencies'][0]['wheel']['path'])
    wheel = put(other / source.name.upper().replace('.WHL', '.whl'), source.read_bytes())
    proof = json.loads((manifest.parent / 'pypi.json').read_text())
    proof['files'][0]['filename'] = Path(wheel['path']).name
    data['dependencies'].append({'wheel': wheel, 'pypi_identity': doc(other / 'pypi.json', proof)})
    doc(manifest, data)
    with pytest.raises(ValueError, match='dependency wheel names collide'):
        installer.validate_input(manifest)


def source_build_fixture(tmp_path):
    path,data,_=fixture(tmp_path);inp=path.parent
    wheelpath=inp/'iced_x86-1.21.0-cp313-cp313-macosx_11_0_arm64.whl'
    with zipfile.ZipFile(wheelpath,'w') as z:
        z.writestr('iced_x86-1.21.0.dist-info/METADATA','Name: iced-x86\nVersion: 1.21.0\n')
        z.writestr('iced_x86-1.21.0.dist-info/WHEEL','Wheel-Version: 1.0\nTag: cp313-cp313-macosx_11_0_arm64\n')
    wheel=ref(wheelpath);sdist=put(inp/'iced-x86-1.21.0.tar.gz',b'simulated sdist')
    identity=doc(inp/'sdist-pypi.json',{'schema':'fdisbull-source-sdist-pypi-identity-1','name':'iced-x86','version':'1.21.0','files':[{'filename':Path(sdist['path']).name,'metadata_match':True,'yanked':False,'packagetype':'sdist','pypi_file_url':'https://files.pythonhosted.org/example','pypi_release_api':'https://pypi.org/pypi/iced-x86/1.21.0/json','pypi_sha256':sdist['sha256'],'pypi_size':sdist['size']}]})
    stdout=put(inp/'build-stdout',b'build output');stderr=put(inp/'build-stderr',b'')
    command={'argv':['python','build.py'],'returncode':0,'stdout':stdout,'stderr':stderr}
    proof={'schema':'fdisbull-source-built-wheel-1','name':'iced-x86','version':'1.21.0','platform':'darwin','architecture':'arm64','wheel':{'name':wheelpath.name,'size':wheel['size'],'sha256':wheel['sha256']},'sdist':sdist,'pypi_identity':identity,'build_commands':[command.copy()],'validation_commands':[command.copy()],'toolchain':{'compiler':put(inp/'compiler-identity',b'compiler identity')}}
    proofpath=inp/'source-build.json';data['dependencies']=[{'wheel':wheel,'source_build':doc(proofpath,proof)}];doc(path,data)
    return path,data,proof,proofpath


def test_source_built_wheel_accepts_bound_evidence(tmp_path):
    path,data,_,_=source_build_fixture(tmp_path)
    assert installer.validate_input(path)['dependencies']==data['dependencies']


@pytest.mark.parametrize('mutation,match',[
    (lambda p:p['wheel'].update(sha256='0'*64),'wheel identity'),
    (lambda p:p.update(architecture='x86_64'),'wheel identity'),
    (lambda p:p['build_commands'][0].update(returncode=1),'command invalid'),
    (lambda p:p['validation_commands'][0]['stdout'].update(path='/missing/log'),'regular non-state'),
    (lambda p:p['pypi_identity'].update(path='/missing/identity'),'regular non-state'),
])
def test_source_built_wheel_rejects_unbound_or_failed_evidence(tmp_path,mutation,match):
    path,data,proof,proofpath=source_build_fixture(tmp_path);mutation(proof)
    data['dependencies'][0]['source_build']=doc(proofpath,proof);doc(path,data)
    with pytest.raises(ValueError,match=match):installer.validate_input(path)


def test_source_built_wheel_requires_arm64_tag(tmp_path):
    path,data,proof,proofpath=source_build_fixture(tmp_path)
    wheel=Path(data['dependencies'][0]['wheel']['path']);renamed=wheel.with_name(wheel.name.replace('arm64','x86_64'));wheel.rename(renamed)
    data['dependencies'][0]['wheel']=ref(renamed);proof['wheel']['name']=renamed.name
    data['dependencies'][0]['source_build']=doc(proofpath,proof);doc(path,data)
    with pytest.raises(ValueError,match='platform invalid'):installer.validate_input(path)


def test_source_build_refuses_wrong_official_sdist_hash(tmp_path):
    path,data,proof,proofpath=source_build_fixture(tmp_path)
    identitypath=Path(proof['pypi_identity']['path']);identity=json.loads(identitypath.read_text())
    identity['files'][0]['pypi_sha256']='0'*64
    proof['pypi_identity']=doc(identitypath,identity)
    data['dependencies'][0]['source_build']=doc(proofpath,proof);doc(path,data)
    with pytest.raises(ValueError,match='official source identity'):installer.validate_input(path)


def test_source_build_evidence_staged_with_payload(tmp_path,monkeypatch):
    path,_,_,_=source_build_fixture(tmp_path)
    def fake_run(argv,*args,**kwargs):
        if 'venv' in argv:
            target=Path(argv[-1]);(target/'bin').mkdir(parents=True);(target/'bin/python').write_bytes(b'simulated python')
    monkeypatch.setattr(installer,'_run',fake_run)
    monkeypatch.setattr(installer,'_verify',lambda *a,**kw:{'status':'simulated'})
    prefix=Path(installer.stage(path,tmp_path/'base')['prefix'])
    evidence=prefix/'share/dependency-proofs/000-source-build'
    assert (evidence/'sdist').read_bytes()==b'simulated sdist'
    assert (evidence/'build_commands/000-stdout').read_bytes()==b'build output'
    payload=json.loads((prefix/'PAYLOAD.json').read_text())['files']
    for name in ('source-build.json','sdist','pypi-identity.json','toolchain/compiler','build_commands/000-stdout','validation_commands/000-stderr','retained-evidence.json'):
        assert 'share/dependency-proofs/000-source-build/'+name in payload


def test_input_accepts_only_bound_complete_evidence(tmp_path):
    path,data,native=fixture(tmp_path)
    assert installer.validate_input(path)['source_commit']==data['source_commit']
    native['commands'][0]['native_cases']=0
    data['proofs']['native']=doc(Path(data['proofs']['native']['path']),native);doc(path,data)
    with pytest.raises(ValueError,match='native command evidence'):installer.validate_input(path)


def test_missing_build_chain_or_modified_native_backend_refuses_before_stage(tmp_path):
    path,data,native=fixture(tmp_path)
    native['build_receipts']={};data['proofs']['native']=doc(Path(data['proofs']['native']['path']),native);doc(path,data)
    with pytest.raises(ValueError,match='build receipts'):installer.validate_input(path)
    native['build_receipts']={'qemu':{'artifact_sha256':data['backends']['qemu']['sha256'],'upstream_sha256':'c'*64,'patch_sha256':None,'commands':[{'argv':['ninja'],'returncode':0}]}}
    data['proofs']['native']=doc(Path(data['proofs']['native']['path']),native);doc(path,data)
    Path(data['backends']['qemu']['path']).write_bytes(b'changed')
    with pytest.raises(ValueError,match='input identity mismatch'):installer.validate_input(path)


def test_stage_refuses_invalid_input_before_creating_base(tmp_path):
    path,data,native=fixture(tmp_path);native['commands'][0]['returncode']=1
    data['proofs']['native']=doc(Path(data['proofs']['native']['path']),native);doc(path,data)
    base=tmp_path/'not-created'
    with pytest.raises(ValueError,match='native command evidence'):installer.stage(path,base)
    assert not base.exists()


def test_stage_wiring_uses_only_declared_inputs_with_simulated_verification(tmp_path,monkeypatch):
    path,data,native=fixture(tmp_path);base=tmp_path/'base'
    def fake_run(argv,*args,**kwargs):
        if 'venv' in argv:
            assert '--copies' in argv
            target=Path(argv[-1]);(target/'bin').mkdir(parents=True)
            (target/'bin/python').write_bytes(b'simulated python')
        return None
    monkeypatch.setattr(installer,'_run',fake_run)
    monkeypatch.setattr(installer,'_verify',lambda *args,**kwargs:{'status':'simulated'})
    result=installer.stage(path,base);prefix=Path(result['prefix'])
    manifest=json.loads((prefix/'share/install-manifest.json').read_text())
    assert result['status']=='staged_verified' and manifest['source_commit']==data['source_commit']
    assert manifest['backends']['qemu']['sha256']==data['backends']['qemu']['sha256']
    assert (prefix/'resources/kernel').read_bytes()==b'synthetic kernel'
    assert (prefix/'share/native-logs/stdout').read_bytes()==b'one native case'
    assert '.github/workflows/example.yml' in '\n'.join(manifest['files'])
    assert not (base/'current').exists()


def test_activation_route_failure_rolls_back_exact_selector(tmp_path,monkeypatch):
    base=tmp_path/'base';releases=base/'releases';old=releases/'old';prefix=releases/'candidate'
    old.mkdir(parents=True);(prefix/'share').mkdir(parents=True)
    (base/'current').symlink_to('releases/old')
    installer._write(prefix/'INSTALLATION.json',{'status':'staged_verified','source_commit':'a'*40,'version':'0.35.0'})
    installer._write(prefix/'share/install-manifest.json',{'schema':'fdisbull-system-install-manifest-1','source_commit':'a'*40,'version':'0.35.0','base':str(base)})
    monkeypatch.setattr(installer,'_verify',lambda *a,**kw:{'status':'simulated'})
    def fail(*args):raise ValueError('caller PATH does not resolve to verified wrapper')
    monkeypatch.setattr(installer,'_verify_resolution',fail)
    with pytest.raises(ValueError,match='caller PATH'):installer.activate(prefix,base)
    assert (base/'current').is_symlink() and (base/'current').readlink()==Path('releases/old')
    assert installer.read_json(prefix/'INSTALLATION.json')['status']=='staged_verified'
    assert old.is_dir()


@pytest.mark.parametrize('mutation,match',[
    (lambda n:n['resources'].update({'resources/kernel':'d'*64}),'qualification identity'),
    (lambda n:n['commands'][0]['profiles'].remove('win16'),'profile coverage'),
    (lambda n:n['commands'][0]['profiles'].append('win16'),'profile evidence'),
    (lambda n:n['commands'][0].update(native_cases=1),'profile evidence'),
])
def test_native_resources_and_six_profiles_fail_closed(tmp_path,mutation,match):
    path,data,native=fixture(tmp_path);mutation(native)
    data['proofs']['native']=doc(Path(data['proofs']['native']['path']),native);doc(path,data)
    with pytest.raises(ValueError,match=match):installer.validate_input(path)


def test_dosbox_build_requires_a_patched_source_receipt(tmp_path):
    path,data,native=fixture(tmp_path)
    data['backends']={'dosbox-stable':data['backends']['qemu']}
    native['backends']={'dosbox-stable':data['backends']['dosbox-stable']['sha256']}
    native['build_receipts']={'dosbox-stable':native['build_receipts']['qemu']}
    data['proofs']['native']=doc(Path(data['proofs']['native']['path']),native);doc(path,data)
    with pytest.raises(ValueError,match='build chain'):installer.validate_input(path)


def test_simulated_activate_and_rollback_restore_previous_selector(tmp_path,monkeypatch):
    base=tmp_path/'base';releases=base/'releases';old=releases/'old';prefix=releases/'candidate'
    old.mkdir(parents=True);(prefix/'share').mkdir(parents=True);(base/'current').symlink_to('releases/old')
    installer._write(prefix/'INSTALLATION.json',{'status':'staged_verified','source_commit':'a'*40,'version':'0.35.0'})
    installer._write(prefix/'share/install-manifest.json',{'schema':'fdisbull-system-install-manifest-1','source_commit':'a'*40,'version':'0.35.0','base':str(base)})
    monkeypatch.setattr(installer,'_verify',lambda *a,**kw:{'status':'simulated'})
    monkeypatch.setattr(installer,'_verify_resolution',lambda *a:{'status':'simulated'})
    monkeypatch.setattr(installer,'_run',lambda argv,*a,**kw:{'status':'prechecked' if '--activation-precheck' in argv else 'passed',
        'selected_default':True,'active_default':False if '--activation-precheck' in argv else True,
        'version':'0.35.0','source_commit':'a'*40})
    result=installer.activate(prefix,base)
    assert result['status']=='active_verified' and (base/'current').readlink()==Path('releases/candidate')
    assert installer.rollback(prefix,base)['restored_selector']=='releases/old'
    assert (base/'current').readlink()==Path('releases/old') and old.is_dir()


def test_bounded_runner_captures_real_command_and_rejects_failure(tmp_path):
    import sys
    work=tmp_path/'work';work.mkdir()
    assert installer._run([sys.executable,'-c','import json; print(json.dumps({"ok": True}))'],work,json_output=True)=={'ok':True}
    with pytest.raises(ValueError,match='command failed'):
        installer._run([sys.executable,'-c','raise SystemExit(1)'],work)


def test_existing_native_routes_require_all_selected_backend_targets(tmp_path):
    prefix=tmp_path/'candidate';native=prefix/'backend/native-macos-arm64';native.mkdir(parents=True)
    refs={}
    for name in ('dosbox-x','dosbox-layers','qemu-system-x86_64'):
        path=native/name;path.write_bytes(('authored route fixture '+name).encode())
        refs[name]={'path':str(path.relative_to(prefix)),'sha256':installer.digest(path)}
    link=tmp_path/'dosbox';link.symlink_to(native/'dosbox-x')
    wrapper=tmp_path/'qemu';wrapper.write_text('#!/bin/sh\nset -eu\nROOT=$(CDPATH= cd /Users/Shared/fDisBull/current && pwd -P)\nexec "$ROOT/backend/native-macos-arm64/qemu-system-x86_64" "$@"\n')
    assert installer._verify_backend_resolution(prefix,{'backends':refs},dosbox_route=link,qemu_route=wrapper)['targets']==sorted(refs)
    with pytest.raises(ValueError,match='backends missing'):
        installer._verify_backend_resolution(prefix,{'backends':{'qemu':refs['qemu-system-x86_64']}},dosbox_route=link,qemu_route=wrapper)
    (native/'dosbox-x').write_bytes(b'changed')
    with pytest.raises(ValueError,match='target mismatch'):
        installer._verify_backend_resolution(prefix,{'backends':refs},dosbox_route=link,qemu_route=wrapper)


def activation_case(tmp_path,monkeypatch):
    base=tmp_path/'base';old=base/'releases/old';prefix=base/'releases/candidate'
    old.mkdir(parents=True);(prefix/'share').mkdir(parents=True)
    (base/'current').symlink_to('releases/old')
    receipt={'status':'staged_verified','source_commit':'a'*40,'version':'0.35.0'}
    installer._write(prefix/'INSTALLATION.json',receipt)
    installer._write(prefix/'share/install-manifest.json',{'schema':'fdisbull-system-install-manifest-1',
        'source_commit':'a'*40,'version':'0.35.0','base':str(base)})
    monkeypatch.setattr(installer,'_verify',lambda *a,**kw:{'status':'simulated'})
    monkeypatch.setattr(installer,'_verify_resolution',lambda *a:{'prefix':str(prefix),'version':'0.35.0',
        'caller_path':'/authored/fdisbull','wrapper':'/authored/fdisbull','wrapper_sha256':'b'*64,
        'native_commands':{'dosbox':'/authored/dosbox','qemu':'/authored/qemu',
                           'targets':['dosbox-x','dosbox-layers','qemu-system-x86_64']}})
    def run(argv,*a,**kw):
        pre='--activation-precheck' in argv
        return {'status':'prechecked' if pre else 'passed','version':'0.35.0','source_commit':'a'*40,
                'selected_default':True,'active_default':not pre}
    monkeypatch.setattr(installer,'_run',run)
    return base,prefix,receipt


def test_retry_after_postcheck_failure_and_explicit_rollback_retains_attempt_history(tmp_path,monkeypatch):
    base,prefix,receipt=activation_case(tmp_path,monkeypatch)
    run=installer._run
    def fail(*args,**kw):raise ValueError('authored postcheck failure')
    monkeypatch.setattr(installer,'_run',fail)
    with pytest.raises(ValueError,match='authored postcheck'):installer.activate(prefix,base)
    first=list((prefix/'share/activations').iterdir())
    assert len(first)==1 and (first[0]/'rollback-complete.json').is_file()
    assert installer.read_json(prefix/'INSTALLATION.json')==receipt
    assert (base/'current').readlink()==Path('releases/old')
    monkeypatch.setattr(installer,'_run',run)
    active=installer.activate(prefix,base)
    assert active['attempt']!=first[0].name
    assert installer.activate(prefix,base)['already_active'] is True
    installer.rollback(prefix,base)
    assert installer.rollback(prefix,base)['already_inactive'] is True
    active_again=installer.activate(prefix,base)
    assert active_again['attempt']!=active['attempt'] and len(list((prefix/'share/activations').iterdir()))==3
    assert (first[0]/'rollback-complete.json').is_file()


def test_legacy_fixed_intent_is_preserved_without_retry_collision(tmp_path,monkeypatch):
    base,prefix,_=activation_case(tmp_path,monkeypatch)
    old={'schema':'fdisbull-install-activation-1','source_commit':'a'*40,'version':'0.35.0',
         'previous_selector':'releases/old','new_selector':'releases/candidate'}
    installer._write(prefix/'share/activation-intent.json',old)
    before=(prefix/'share/activation-intent.json').read_bytes()
    result=installer.activate(prefix,base)
    assert (prefix/'share/activation-intent.json').read_bytes()==before
    intent=installer.read_json(prefix/'share/activations'/result['attempt']/'intent.json')
    assert intent['legacy_intent_sha256']==hashlib.sha256(before).hexdigest()


def _activation_state_module():
    spec=importlib.util.spec_from_file_location('installer_fault_verifier',ROOT/'scripts/verify_system_install.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('boundary,expected',[
    ('intent','staged_verified'),('activating','activating'),('selector','activating'),
    ('complete','activating'),('final-marker','active_verified'),
])
def test_process_death_at_activation_boundaries_fails_closed_and_reconciles(tmp_path,monkeypatch,boundary,expected):
    import multiprocessing
    import os
    base,prefix,_=activation_case(tmp_path,monkeypatch)
    write=installer._write;switch=installer._switch
    def crash_write(path,value,**kw):
        write(path,value,**kw)
        if ((boundary=='intent' and path.name=='intent.json')
                or boundary=='activating' and path.name=='INSTALLATION.json' and value.get('status')=='activating'
                or boundary=='complete' and path.name=='complete.json'
                or boundary=='final-marker' and path.name=='INSTALLATION.json' and value.get('status')=='active_verified'):
            os._exit(91)
    def crash_switch(base_,target):
        switch(base_,target)
        if boundary=='selector' and target=='releases/candidate':os._exit(91)
    # Real child termination bypasses Python compensation, like process loss.
    with monkeypatch.context() as child_patches:
        child_patches.setattr(installer,'_write',crash_write)
        child_patches.setattr(installer,'_switch',crash_switch)
        process=multiprocessing.get_context('fork').Process(target=installer.activate,args=(prefix,base))
        process.start();process.join(10)
        if process.is_alive():process.kill();process.join();pytest.fail('authored crash child did not stop')
    assert process.exitcode==91
    receipt=installer.read_json(prefix/'INSTALLATION.json')
    assert receipt['status']==expected
    verifier=_activation_state_module()
    if expected=='activating':
        with pytest.raises(ValueError):verifier.activation_state(prefix,base,receipt,'0.35.0','a'*40)
        with pytest.raises(ValueError,match='reconcile'):installer.activate(prefix,base)
        result=installer.reconcile(prefix,base)
        assert result['status']=='rolled_back' and (base/'current').readlink()==Path('releases/old')
        assert installer.reconcile(prefix,base)['reconciliation_performed'] is False
    elif expected=='active_verified':
        assert verifier.activation_state(prefix,base,receipt,'0.35.0','a'*40)['active_default'] is True
        assert installer.reconcile(prefix,base)['already_active'] is True
        installer.rollback(prefix,base)
    else:
        assert (base/'current').readlink()==Path('releases/old')
    # A new explicitly requested attempt can use the preserved staged prefix.
    assert installer.activate(prefix,base)['status']=='active_verified'


def test_reconcile_does_not_overwrite_an_unrelated_selector(tmp_path,monkeypatch):
    base,prefix,_=activation_case(tmp_path,monkeypatch)
    write=installer._write
    def interrupt(path,value,**kw):
        write(path,value,**kw)
        if path.name=='INSTALLATION.json' and value.get('status')=='activating':
            raise RuntimeError('authored external selector change')
    # Preserve an unresolved activation using an authored unavailable rollback.
    restore=installer._restore_attempt
    with monkeypatch.context() as changes:
        changes.setattr(installer,'_write',interrupt)
        changes.setattr(installer,'_restore_attempt',lambda *a,**kw:(_ for _ in ()).throw(RuntimeError('held')))
        with pytest.raises(RuntimeError):installer.activate(prefix,base)
    other=base/'releases/other';other.mkdir();installer._switch(base,'releases/other')
    before=(prefix/'INSTALLATION.json').read_bytes()
    with pytest.raises(RuntimeError,match='outside activation'):installer.reconcile(prefix,base)
    assert (base/'current').readlink()==Path('releases/other')
    assert (prefix/'INSTALLATION.json').read_bytes()==before


def test_dead_leader_live_child_is_killed_on_owned_group_timeout(tmp_path,monkeypatch):
    import os
    import signal
    import subprocess
    import sys
    import time
    work=tmp_path/'work';work.mkdir();pidfile=work/'child.pid';leaders=[]
    popen=subprocess.Popen
    def capture(*args,**kw):
        process=popen(*args,**kw);leaders.append(process.pid)
        # Establish the exact dead-leader/live-child condition before starting
        # the runner's timeout; slow CI startup must not change the test case.
        ready=time.monotonic()+10
        while process.poll() is None or not pidfile.is_file() or not pidfile.read_text().strip().isdecimal():
            if time.monotonic()>=ready:pytest.fail('authored child did not report readiness')
            time.sleep(.01)
        return process
    code=('import subprocess,sys; from pathlib import Path; '
          'p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"]); '
          'Path(sys.argv[1]).write_text(str(p.pid))')
    try:
        with monkeypatch.context() as changes:
            changes.setattr(installer.subprocess,'Popen',capture)
            with pytest.raises(TimeoutError):installer._run([sys.executable,'-c',code,str(pidfile)],work,timeout=.6)
        assert pidfile.is_file();child=int(pidfile.read_text())
        def live():
            if sys.platform.startswith('linux'):
                # Ordinary CI uses slim images; procps is not a prerequisite.
                try:status=Path('/proc')/str(child)/'stat';raw=status.read_text()
                except FileNotFoundError:return False
                return raw.rsplit(')',1)[1].split()[0] not in ('Z','X')
            result=subprocess.run(['/bin/ps','-p',str(child),'-o','state='],capture_output=True,text=True,timeout=5)
            return bool(result.stdout.strip()) and not result.stdout.strip().startswith('Z')
        end=time.monotonic()+3
        while live() and time.monotonic()<end:time.sleep(.05)
        assert not live()
    finally:
        for group in leaders:
            try:os.killpg(group,signal.SIGKILL)
            except ProcessLookupError:pass


def test_process_death_after_rollback_switch_reconciles_without_repeating_switch(tmp_path,monkeypatch):
    import multiprocessing
    import os
    base,prefix,staged=activation_case(tmp_path,monkeypatch)
    installer.activate(prefix,base)
    switch=installer._switch
    def crash_after_restore(base_,target):
        switch(base_,target)
        if target=='releases/old':os._exit(92)
    with monkeypatch.context() as child_patches:
        child_patches.setattr(installer,'_switch',crash_after_restore)
        process=multiprocessing.get_context('fork').Process(target=installer.rollback,args=(prefix,base))
        process.start();process.join(10)
        if process.is_alive():process.kill();process.join();pytest.fail('authored rollback child did not stop')
    assert process.exitcode==92 and (base/'current').readlink()==Path('releases/old')
    receipt=installer.read_json(prefix/'INSTALLATION.json');assert receipt['status']=='rolling_back'
    with pytest.raises(ValueError):_activation_state_module().activation_state(prefix,base,receipt,'0.35.0','a'*40)
    monkeypatch.setattr(installer,'_switch',lambda *a:pytest.fail('restore already happened; must not replay it'))
    assert installer.reconcile(prefix,base)['status']=='rolled_back'
    assert installer.read_json(prefix/'INSTALLATION.json')==staged


def test_selector_change_applied_before_error_is_observed_and_compensated(tmp_path,monkeypatch):
    base,prefix,staged=activation_case(tmp_path,monkeypatch)
    switch=installer._switch
    def lost_ack(base_,target):
        switch(base_,target)
        if target=='releases/candidate':raise OSError('authored lost switch acknowledgement')
    monkeypatch.setattr(installer,'_switch',lost_ack)
    with pytest.raises(OSError,match='lost switch'):installer.activate(prefix,base)
    assert (base/'current').readlink()==Path('releases/old')
    assert installer.read_json(prefix/'INSTALLATION.json')==staged


def test_runner_setup_error_also_reaps_the_owned_process(tmp_path,monkeypatch):
    import subprocess
    import sys
    work=tmp_path/'work';work.mkdir();children=[];closed=[];popen=subprocess.Popen
    def capture(*args,**kw):
        process=popen(*args,**kw);children.append(process);return process
    class BrokenSelector:
        def register(self,*args):raise OSError('authored selector setup failure')
        def close(self):closed.append(True)
    monkeypatch.setattr(installer.subprocess,'Popen',capture)
    monkeypatch.setattr(installer.selectors,'DefaultSelector',BrokenSelector)
    with pytest.raises(OSError,match='selector setup'):
        installer._run([sys.executable,'-c','import time; time.sleep(60)'],work)
    assert len(children)==1 and children[0].poll() is not None and closed==[True]


def test_absolute_previous_selector_is_preserved_exactly(tmp_path,monkeypatch):
    base,prefix,_=activation_case(tmp_path,monkeypatch)
    previous=str(base/'releases/old');installer._switch(base,previous)
    result=installer.activate(prefix,base)
    assert result['previous_selector']==previous
    assert installer.rollback(prefix,base)['restored_selector']==previous
    assert str((base/'current').readlink())==previous

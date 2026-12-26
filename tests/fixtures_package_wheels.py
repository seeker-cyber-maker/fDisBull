"""Small deterministic archives for package byte and receipt checks."""
import io
import zipfile


def artifact_bytes(role, fault=None):
    if role not in {'core', 'shared', 'player'}:
        return role.encode('ascii')
    name = {'core': 'fdisbull', 'shared': 'fdisbull-core', 'player': 'fdisbull-player'}[role]
    version = '0.1.0.dev7' if role == 'shared' else '0.35.0'
    info = f"{name.replace('-', '_')}-{version}.dist-info/METADATA"
    meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    pin = "Requires-Dist: fdisbull-core==0.1.0.dev7\n"
    if role == 'core':
        meta += {
            'stale': 'Requires-Dist: fdisbull-core==0.1.0.dev6\n',
            'missing': '',
            'conditional': pin.rstrip() + "; python_version >= '3.12'\n",
            'duplicate': pin + pin,
            'alias': pin + 'Requires-Dist: FDisBull.Core>=0.1\n',
        }.get(fault, pin)
        if fault == 'wrong-path':
            info = 'unrelated-0.35.0.dist-info/METADATA'
    elif role == 'shared' and fault == 'dependency':
        meta += 'Requires-Dist: unexpected-package==1.0\n'
    elif role == 'player':
        if fault == 'wrong-version':
            meta = meta.replace('0.35.0', '0.34.0')
        elif fault == 'wrong-name':
            meta = meta.replace('fdisbull-player', 'unrelated')
        elif fault == 'ambiguous-name':
            meta += 'Name: unrelated\n'
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr(zipfile.ZipInfo(info), meta)
        if role == 'core' and fault == 'extra-metadata':
            archive.writestr(zipfile.ZipInfo('extra-1.dist-info/METADATA'), meta)
    return data.getvalue()

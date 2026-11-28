"""Bundle the already installed comtypes runtime and static UIA typelib wrappers.

No package installation or foreign DLL is involved. The original Python runtime
is validated by bundle_monitor_runtime before this tool runs in the builder.
"""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ensure_runtime(root):
    import comtypes
    import comtypes.client
    # Generate once on the development machine. Runtime imports only these
    # shipped wrappers, never writing a generated cache into the installation.
    comtypes.client.GetModule('UIAutomationCore.dll')
    package = Path(comtypes.__file__).parent
    internal = Path(root).resolve() / '_internal'
    manifest = internal / 'comtypes' / 'babby-runtime.json'
    old = json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    owned = old.get('files', {})
    sources = {f'comtypes/{path.relative_to(package).as_posix()}': path
               for path in package.rglob('*.py')
               if not {'test', '__pycache__'} & set(path.relative_to(package).parts)}
    if not any('gen/UIAutomationClient.py' in name for name in sources):
        raise RuntimeError('Installed comtypes has no generated UI Automation wrapper')
    # Packaging metadata contains the licence even when the import package does
    # not. Preserve it alongside the runtime distribution.
    import importlib.metadata
    distribution = importlib.metadata.distribution('comtypes')
    for item in distribution.files or ():
        if 'LICENSE' in item.name.upper():
            sources[f'comtypes/{item.name}'] = Path(distribution.locate_file(item))
    hashes = {name: _digest(source) for name, source in sources.items()}
    pending = []
    for name, source in sources.items():
        destination = internal / name
        if not destination.resolve().is_relative_to(internal):
            raise RuntimeError('COM runtime destination escapes _internal')
        if destination.exists():
            current = _digest(destination)
            if current == hashes[name]:
                continue
            if owned.get(name) != current:
                raise RuntimeError(f'Preserving unrecognised runtime file: {name}')
        pending.append((source, destination))
    for source, destination in pending:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            shutil.copyfile(source, temporary)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
    content = json.dumps({'version': comtypes.__version__, 'files': hashes}, sort_keys=True, indent=2) + '\n'
    if not manifest.exists() or manifest.read_text(encoding='utf-8') != content:
        manifest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=manifest.parent,
                                         delete=False, newline='\n') as stream:
            temporary = Path(stream.name)
            stream.write(content)
        try:
            temporary.replace(manifest)
        finally:
            temporary.unlink(missing_ok=True)
    return tuple(internal / name for name in sorted(sources)) + (manifest,)


if __name__ == '__main__':
    for item in ensure_runtime(Path(__file__).resolve().parents[1]):
        print(item.name)

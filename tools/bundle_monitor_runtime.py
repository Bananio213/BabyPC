"""Supply the stdlib ctypes files absent from the original frozen application.

The host must contain the exact same python311.dll as the shipped runtime.
Only this tool's recorded files may be updated; unrelated files are preserved.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        shutil.copyfile(source, temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def ensure_runtime(root):
    """Bundle matching ctypes + libffi; return the paths needed by deployment."""
    root = Path(root).resolve()
    internal = root / '_internal'
    host = Path(sys.base_prefix)
    dll_name = f'python{sys.version_info.major}{sys.version_info.minor}.dll'
    bundled_python, host_python = internal / dll_name, host / dll_name
    if (sys.platform != 'win32' or sys.version_info[:2] != (3, 11)
            or not bundled_python.is_file() or not host_python.is_file()
            or _digest(bundled_python) != _digest(host_python)):
        raise RuntimeError('Use the Windows Python 3.11 installation matching _internal/python311.dll exactly')

    package = host / 'Lib' / 'ctypes'
    sources = {f'ctypes/{path.name}': path for path in sorted(package.glob('*.py'))}
    sources['ctypes/LICENSE.txt'] = host / 'LICENSE.txt'
    sources['_ctypes.pyd'] = host / 'DLLs' / '_ctypes.pyd'
    ffi = sorted((host / 'DLLs').glob('libffi*.dll'))
    if not ffi:
        raise RuntimeError('Matching Python installation has no libffi DLL')
    sources.update({path.name: path for path in ffi})
    if not {'ctypes/__init__.py', 'ctypes/_endian.py', 'ctypes/wintypes.py'} <= sources.keys():
        raise RuntimeError('Matching Python installation has an incomplete ctypes package')
    if any(not path.is_file() for path in sources.values()):
        raise RuntimeError('Matching Python installation is missing ctypes or its licence')

    manifest = internal / 'ctypes' / 'babby-runtime.json'
    previous = json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    owned = previous.get('files', {})
    desired = {name: _digest(path) for name, path in sources.items()}
    pending = []
    # Validate every destination before making any changes.
    for name, source in sources.items():
        target = internal / name
        if not target.resolve().is_relative_to(internal.resolve()):
            raise RuntimeError(f'Runtime destination escapes _internal: {name}')
        if target.exists():
            current = _digest(target)
            if current == desired[name]:
                continue
            if owned.get(name) != current:
                raise RuntimeError(f'Preserving unrecognised existing runtime file: {name}')
        pending.append((source, target))
    for source, target in pending:
        _atomic_copy(source, target)
    content = json.dumps({'python_dll_sha256': _digest(host_python), 'files': desired},
                         sort_keys=True, indent=2) + '\n'
    if not manifest.exists() or manifest.read_text(encoding='utf-8') != content:
        manifest.parent.mkdir(parents=True, exist_ok=True)
        # No absolute host paths or timestamps enter the reproducible manifest.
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', nargs='?', type=Path, default=Path(__file__).resolve().parents[1])
    arguments = parser.parse_args()
    for bundled in ensure_runtime(arguments.root):
        print(bundled.relative_to(arguments.root.resolve()))

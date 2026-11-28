"""Small offline gate for optional models; installed by the executable entry point."""

import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile


_KEY_DIGESTS = {
    'version2': 'ec0011820c30ee0697d0c02a4808406e86969dd66bd3364e323d53d38c6c0679',
    'liza': 'a75157b15d017cdf6c4df7005f591d766f3396cd243adb66647da0ccfc26ea9b',
}
_enforced = False
_unlocked = set()


def activation_path():
    from app.config import config_path

    return Path(config_path()).with_name('model-access.json')


def install():
    """Enable the gate and reload activation, failing closed for unreadable files."""
    global _enforced, _unlocked
    _enforced = True
    _unlocked = set()
    try:
        data = json.loads(activation_path().read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('version') != 1:
            return
        models = data.get('models')
        if not isinstance(models, dict):
            return
        _unlocked = {identity for identity, digest in _KEY_DIGESTS.items()
                     if models.get(identity) == digest}
    except (OSError, ValueError):
        return


def available(profile_id):
    """Read cached state only; safe to call on every animation tick."""
    return not _enforced or profile_id == 'classic' or profile_id in _unlocked


def is_unlocked(profile_id):
    return available(profile_id)


def activate(profile_id, key):
    """Persist a matching key before granting access; propagate write failures."""
    expected = _KEY_DIGESTS.get(profile_id)
    if expected is None or not isinstance(key, str):
        return False
    normalized = ''.join(key.split()).upper()
    digest = hashlib.sha256(normalized.encode('utf-8')).hexdigest()
    if not hmac.compare_digest(digest, expected):
        return False
    unlocked = _unlocked | {profile_id}
    data = {'version': 1, 'models': {identity: _KEY_DIGESTS[identity]
                                    for identity in sorted(unlocked)}}
    destination = activation_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                         dir=destination.parent, prefix='.model-access-',
                                         suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    _unlocked.add(profile_id)
    return True

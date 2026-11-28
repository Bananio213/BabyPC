"""Offline model keys persist independently and fail closed on invalid state."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


TEST_KEYS = {'version2': 'BABBY-NASTYA-TEST-AAAA-BBBB-CCCC',
             'liza': 'BABBY-LIZA-TEST-DDDD-EEEE-FFFF'}


@pytest.fixture
def access(tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[1] / 'app/model_access.py'
    spec = importlib.util.spec_from_file_location('isolated_model_access', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, '_KEY_DIGESTS', {
        identity: hashlib.sha256(key.encode()).hexdigest() for identity, key in TEST_KEYS.items()
    })
    monkeypatch.setattr(module, 'activation_path', lambda: tmp_path / 'model-access.json')
    return module


def test_install_locks_optional_models_and_unknown_ids(access):
    assert access.available('liza')  # Source-only callers opt into enforcement.
    access.install()
    assert access.available('classic')
    assert not access.available('version2')
    assert not access.available('liza')
    assert not access.available('unknown')


def test_keys_are_independent_and_persist_across_installs(access):
    access.install()
    assert not access.activate('version2', TEST_KEYS['liza'])
    assert not access.activate('liza', TEST_KEYS['version2'])
    assert not access.activate('unknown', TEST_KEYS['liza'])
    assert not access.activation_path().exists()
    assert access.activate('version2', '  ' + TEST_KEYS['version2'].lower() + '\n')
    assert access.is_unlocked('version2')
    assert not access.is_unlocked('liza')
    access.install()
    assert access.available('version2')
    assert not access.available('liza')
    assert access.activate('liza', TEST_KEYS['liza'])
    stored = access.activation_path().read_text(encoding='utf-8')
    assert all(key not in stored for key in TEST_KEYS.values())
    access.install()
    assert access.available('version2') and access.available('liza')
    access.activation_path().unlink()
    access.install()
    assert not access.available('version2') and not access.available('liza')


@pytest.mark.parametrize('contents', ['not json', '[]', 'null', '{"version":1,"models":[]}',
                                   '{"version":2,"models":{}}',
                                   '{"version":1,"models":{"liza":"bad"}}'])
def test_corrupt_or_invalid_activation_stays_locked(access, contents):
    access.activation_path().write_text(contents, encoding='utf-8')
    access.install()
    assert not access.available('version2') and not access.available('liza')


def test_invalid_utf8_and_read_permission_errors_stay_locked(access, monkeypatch):
    access.activation_path().write_bytes(b'\xff')
    access.install()
    assert not access.available('liza')

    def denied(*args, **kwargs):
        raise PermissionError('denied')

    monkeypatch.setattr(Path, 'read_text', denied)
    access.install()
    assert not access.available('liza')


def test_availability_never_reads_disk_after_install(access, monkeypatch):
    access.install()
    assert access.activate('liza', TEST_KEYS['liza'])

    def unexpected_read():
        raise AssertionError('availability must use cached state')

    monkeypatch.setattr(access, 'activation_path', unexpected_read)
    assert access.available('liza')
    assert not access.available('version2')


def test_wrong_key_does_not_modify_saved_state(access):
    access.install()
    assert access.activate('liza', TEST_KEYS['liza'])
    previous = access.activation_path().read_bytes()
    assert not access.activate('liza', 'wrong')
    assert not access.activate('version2', None)
    assert access.activation_path().read_bytes() == previous
    assert access.available('liza')


def test_failed_atomic_replace_preserves_file_cache_and_cleans_temporary(access, monkeypatch):
    access.install()
    assert access.activate('liza', TEST_KEYS['liza'])
    previous = access.activation_path().read_bytes()

    def denied(*args):
        raise PermissionError('denied')

    monkeypatch.setattr(access.os, 'replace', denied)
    with pytest.raises(OSError, match='denied'):
        access.activate('version2', TEST_KEYS['version2'])
    assert access.activation_path().read_bytes() == previous
    assert access.available('liza') and not access.available('version2')
    assert list(access.activation_path().parent.iterdir()) == [access.activation_path()]
    assert json.loads(previous)['models'] == {'liza': access._KEY_DIGESTS['liza']}

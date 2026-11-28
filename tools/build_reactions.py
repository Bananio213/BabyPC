"""Install source extensions while preserving the shipped application's payloads.

Uses the installed PyInstaller archive reader/writer; all original archive entry
payloads, including PYZ and main, and the PE bootloader prefix remain unchanged.
"""

import hashlib
import marshal
from pathlib import Path
import shutil
import sys
import tempfile

from PyInstaller.archive.readers import CArchiveReader
from PyInstaller.archive.writers import CArchiveWriter
from bundle_monitor_runtime import ensure_runtime
from bundle_screen_runtime import ensure_runtime as ensure_screen_runtime

ROOT = Path(__file__).resolve().parents[1]
ensure_runtime(ROOT)
ensure_screen_runtime(ROOT)
EXE = ROOT / "BabbyPC.exe"
BACKUP = ROOT / "verification" / "BabbyPC.exe.before-reactions"
if not BACKUP.exists():
    shutil.copy2(EXE, BACKUP)
original = CArchiveReader(str(BACKUP))
blob = BACKUP.read_bytes()
assert sys.version_info[:2] == (3, 11), "The archived bytecode targets Python3.11"
assert original._end_offset == len(blob), "Unexpected extra PE overlay; do not rebuild"
source = (ROOT / "app" / "reactions.py").read_text(encoding="utf-8-sig")
hook = marshal.dumps(compile(source + "\ninstall()\n", "app/reactions.py", "exec"))
extensions = []
for module_name in ("animation_continuity", "activities", "wardrobe", "quick_reply",
                    "character_profiles", "model_access", "monitor_topology", "profiles", "profile_settings", "monitor_runtime",
                    "screen_world", "screen_geometry", "screen_poses", "screen_attachment", "screen_drop_hint", "screen_runtime",
                    "liza_presentation", "liza_runtime", "animation_clock"):
    extension_source = (ROOT / "app" / f"{module_name}.py").read_text(encoding="utf-8-sig")
    bootstrap = (
        "import types as _extension_types\n"
        "import sys as _extension_sys\n"
        "_extension_sys.dont_write_bytecode = True\n"
        f"_extension_module = _extension_types.ModuleType('app.{module_name}')\n"
        f"_extension_module.__file__ = 'app/{module_name}.py'\n"
        f"_extension_sys.modules['app.{module_name}'] = _extension_module\n"
        f"exec(compile({extension_source!r}, 'app/{module_name}.py', 'exec'), _extension_module.__dict__)\n"
        "if hasattr(_extension_module, 'install'):\n"
        "    _extension_module.install()\n"
    )
    extensions.append((f"babby_{module_name}", marshal.dumps(compile(
        bootstrap, f"{module_name}_startup.py", "exec")), True, "s"))
entries = []
for name, metadata in original.toc.items():
    if name == "main":
        helper_source = (ROOT / 'app/screen_geometry.py').read_text(encoding='utf-8-sig')
        helper_bootstrap = (
            "import sys as _helper_sys\n"
            "if '--screen-uia-helper' in _helper_sys.argv:\n"
            "    _helper_sys.dont_write_bytecode = True\n"
            "    if _helper_sys.stdin is None or _helper_sys.stdout is None:\n"
            "        import ctypes as _helper_ctypes, msvcrt as _helper_msvcrt, os as _helper_os\n"
            "        _helper_kernel = _helper_ctypes.WinDLL('kernel32', use_last_error=True)\n"
            "        _helper_kernel.GetStdHandle.argtypes = (_helper_ctypes.c_ulong,)\n"
            "        _helper_kernel.GetStdHandle.restype = _helper_ctypes.c_void_p\n"
            "        for _helper_name, _helper_number, _helper_mode, _helper_flags in (('stdin', -10, 'r', _helper_os.O_RDONLY), ('stdout', -11, 'w', _helper_os.O_WRONLY)):\n"
            "            _helper_handle = _helper_kernel.GetStdHandle(_helper_number & 0xffffffff)\n"
            "            _helper_fd = _helper_msvcrt.open_osfhandle(_helper_handle, _helper_flags)\n"
            "            setattr(_helper_sys, _helper_name, _helper_os.fdopen(_helper_fd, _helper_mode, encoding='utf-8', buffering=1))\n"
            "    _helper_namespace = {'__name__': '_screen_uia_helper', '__file__': 'app/screen_geometry.py'}\n"
            f"    exec(compile({helper_source!r}, 'app/screen_geometry.py', 'exec'), _helper_namespace)\n"
            "    _helper_namespace['run_helper']()\n"
            "    raise SystemExit(0)\n"
        )
        entries.append(('babby_screen_helper', marshal.dumps(compile(
            helper_bootstrap, 'screen_helper_startup.py', 'exec')), True, 's'))
        entries.append(("babby_reactions", hook, True, "s"))
        entries.extend(extensions)
        if any(flag in sys.argv for flag in ("--native-check", "--character2-check", "--profiles-check", "--style-check", "--monitors-check", "--screen-check", "--sprites-check", "--messages-check", "--liza-check", "--access-check")):
            qa_filename = ("native_model_access_check.py" if "--access-check" in sys.argv else
                           "native_liza_check.py" if "--liza-check" in sys.argv else
                           "native_sprite_check.py" if "--sprites-check" in sys.argv else
                           "native_message_check.py" if "--messages-check" in sys.argv else
                           "native_screen_check.py" if "--screen-check" in sys.argv else
                           "native_monitors_check.py" if "--monitors-check" in sys.argv else
                           "native_nastya_style_check.py" if "--style-check" in sys.argv else
                           "native_profiles_check.py" if "--profiles-check" in sys.argv else
                           "native_character2_check.py" if "--character2-check" in sys.argv else
                           "native_reaction_check.py")
            qa = (ROOT / "verification" / qa_filename).read_text(
                encoding="utf-8-sig"
            )
            entries.append(
                (
                    "babby_native_check",
                    marshal.dumps(compile(qa, qa_filename, "exec")),
                    True,
                    "s",
                )
            )
    entries.append((name, original.extract(name), bool(metadata[3]), metadata[4]))
entries.extend((option, b"", False, "o") for option in original.options)


class PreservedWriter(CArchiveWriter):
    def _write_entry(self, fp, entry):
        name, data, compress, typecode = entry
        return self._write_blob(fp, data, name, typecode, compress=compress)


candidate = ROOT / (
    "BabbyPC.reactions-check.exe"
    if any(flag in sys.argv for flag in ("--native-check", "--character2-check", "--profiles-check", "--style-check", "--monitors-check", "--screen-check", "--sprites-check", "--messages-check", "--liza-check", "--access-check"))
    else "BabbyPC.reactions.exe"
)
with tempfile.TemporaryDirectory(prefix="babby-build-") as temporary:
    archive = Path(temporary) / "reactions.pkg"
    PreservedWriter(str(archive), entries, "python311.dll")
    candidate.write_bytes(blob[: original._start_offset] + archive.read_bytes())
rebuilt = CArchiveReader(str(candidate))
for name in original.toc:
    assert rebuilt.extract(name) == original.extract(name), (
        f"Original payload changed:{name}"
    )
assert (
    candidate.read_bytes()[: original._start_offset] == blob[: original._start_offset]
)
assert "babby_reactions" in rebuilt.toc
assert "babby_quick_reply" in rebuilt.toc
assert all(name in rebuilt.toc for name, *_ in extensions)
print("Candidate:", candidate)
print("Preserved original entries:", len(original.toc))
print("New startup source SHA256:", hashlib.sha256(source.encode()).hexdigest())

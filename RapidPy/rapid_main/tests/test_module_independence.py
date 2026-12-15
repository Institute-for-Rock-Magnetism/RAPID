"""Every module repository must import with rapid_main absent.

RAPID Main depends on the modules and on rapidpy_common, never the reverse. The
old rapid_main names for code that moved to rapidpy_common must stay aliases of
the same module object.
"""
import importlib
import json
import os
from pathlib import Path
import re
import unittest

from hardware_guard import run_guarded_python

RAPIDPY = Path(__file__).resolve().parents[2]
MODULES = re.findall(r"path = RapidPy/(\S+)", (RAPIDPY.parent / ".gitmodules").read_text(encoding="utf-8"))

_IMPORT_ALL = r'''
import importlib, json, sys, traceback
from pathlib import Path

class NoRapidMain:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] == "rapid_main":
            raise ModuleNotFoundError("rapid_main is blocked for this check", name=name)

sys.meta_path.insert(0, NoRapidMain())
root, module = Path(sys.argv[1]), sys.argv[2]
package = root / module / module
if not package.is_dir():
    package = root / module
failures, count = {}, 0
for path in sorted(package.rglob("*.py")):
    parts = path.relative_to(package).with_suffix("").parts
    if parts[-1] in ("main", "__main__") or {"tests", "tools", "assets"} & set(parts):
        continue
    name = ".".join((module, *(parts[:-1] if parts[-1] == "__init__" else parts)))
    count += 1
    try:
        importlib.import_module(name)
    except Exception:
        failures[name] = traceback.format_exc(limit=-3)
print(json.dumps({"count": count, "failures": failures}))
'''

# One entry per place the shared code went: package, subpackage and renamed file.
_ALIASES = {
    "rapid_main.config": "rapidpy_common.config",
    "rapid_main.data_model": "rapidpy_common.data_model",
    "rapid_main.glass_theme": "rapidpy_common.glass_theme",
    "rapid_main.io.measurement_bundle": "rapidpy_common.io.measurement_bundle",
    "rapid_main.io.specimen_reader": "rapidpy_common.io.specimen_reader",
    "rapid_main.panels.twin_cutaway": "rapidpy_common.twin_cutaway",
    "rapid_main.panels.twin_presenter": "rapidpy_common.twin_presenter",
    "rapid_main.queue_station": "rapidpy_common.queue_station",
    "rapid_main.twin.geometry": "rapidpy_common.twin.geometry",
    "rapid_main.twin.model": "rapidpy_common.twin.model",
}


class ModuleIndependenceTests(unittest.TestCase):
    def test_every_module_imports_without_rapid_main(self):
        self.assertIn("rapidpy_common", MODULES)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=os.pathsep.join(
            [str(RAPIDPY / name) for name in MODULES if (RAPIDPY / name / name).is_dir()] + [str(RAPIDPY)]))
        for module in MODULES:
            with self.subTest(module=module):
                done = run_guarded_python(["-c", _IMPORT_ALL, str(RAPIDPY), module],
                                          env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(done.returncode, 0, done.stderr)
                report = json.loads(done.stdout.splitlines()[-1])
                self.assertGreater(report["count"], 0)
                self.assertEqual(report["failures"], {})

    def test_old_names_alias_the_shared_modules(self):
        for old, new in _ALIASES.items():
            with self.subTest(old=old):
                self.assertIs(importlib.import_module(old), importlib.import_module(new))


if __name__ == "__main__":
    unittest.main()

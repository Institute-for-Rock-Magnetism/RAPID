"""Check the Windows build inventory without importing or launching any apps."""

import ast
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
import re
import runpy
import shutil
import sys
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[3]
RAPIDPY = ROOT / "RapidPy"
INSTALLER = ROOT / "tools/install_windows_apps.ps1"

def setUpModule():
    """Started from PowerShell 7, Windows PowerShell inherits its module path and can't load its own modules."""
    environment = patch.dict(os.environ)
    environment.start()
    unittest.addModuleCleanup(environment.stop)
    os.environ.pop("PSModulePath", None)


POWERSHELL = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]


def read_ast(path):
    return ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))


def assignment(tree, name):
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in statement.targets
        ):
            return ast.literal_eval(statement.value)
    raise AssertionError(f"Missing assignment to {name}")


def app_entries(*, active_only=False):
    manifest = (ROOT / "tools/windows_apps.psd1").read_text(encoding="utf-8")
    rows = re.findall(r"(?m)^\s*(\w+)\s*=\s*@\{(.+)\}\s*$", manifest)
    entries = {}
    for name, values in rows:
        row = dict(re.findall(r"(\w+)\s*=\s*'([^']+)'", values))
        if re.search(r"Retired\s*=\s*\$true", values, re.I):
            if active_only:
                continue
            row["Retired"] = True
        entries[name] = row
    return entries


def suite_entries():
    entries = app_entries(active_only=True)
    entries.pop("install_fwbell_drivers")
    return entries


class WindowsInstallerInventoryTests(unittest.TestCase):
    def test_all_app_entry_points_match_their_startup_app_ids(self):
        entries = app_entries()
        modules = {path.parent.name for path in RAPIDPY.glob("*/main.py")}
        self.assertEqual(set(entries), modules | {"install_fwbell_drivers"})
        project = tomllib.loads((RAPIDPY / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertLessEqual({entry.split(".")[0] for entry in project["project"]["scripts"].values()}, modules)

        ui = read_ast(RAPIDPY / "rapidpy_common/ui.py")
        icon_helper = next(node for node in ui.body if isinstance(node, ast.FunctionDef) and node.name == "set_app_icon")
        identity = next(
            node.value for node in ast.walk(icon_helper) if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "identity" for target in node.targets)
        )
        self.assertEqual(ast.unparse(identity), """app_id or f'RapidPy.{Path(icon_name).stem}'""")

        for module in sorted(modules):
            with self.subTest(module=module):
                app_path = RAPIDPY / module / module / "app.py"
                if not app_path.is_file():
                    app_path = RAPIDPY / module / "app.py"
                app = read_ast(app_path)
                starts = [
                    node for node in ast.walk(app)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "set_app_icon"
                    and isinstance(node.args[0], ast.Name) and node.args[0].id == "app"
                ]
                self.assertEqual(len(starts), 1)
                call = starts[0]
                explicit = next((keyword.value for keyword in call.keywords if keyword.arg == "app_id"), None)
                if explicit is None:
                    icon = call.args[1]
                    icon = assignment(app, icon.id) if isinstance(icon, ast.Name) else ast.literal_eval(icon)
                    expected = f"RapidPy.{Path(icon).stem}"
                elif isinstance(explicit, ast.Name):
                    expected = assignment(read_ast(app_path.with_name("branding.py")), explicit.id)
                else:
                    expected = ast.literal_eval(explicit)
                self.assertEqual(entries[module]["Aumid"], expected)

        driver = read_ast(ROOT / "installer/install_fwbell_drivers.py")
        self.assertEqual(entries["install_fwbell_drivers"]["Aumid"], assignment(driver, "APP_USER_MODEL_ID"))
        self.assertTrue(any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "SetCurrentProcessExplicitAppUserModelID"
            and ast.unparse(node.args[0]) == "APP_USER_MODEL_ID"
            for node in ast.walk(driver)
        ))

    def test_all_specs_and_batch_builds_are_registered(self):
        entries = app_entries()
        specs = {p.name for p in (ROOT / "installer").glob("*.spec")}
        self.assertEqual(specs, {"rapidpy_suite.spec", "install_fwbell_drivers.spec"})
        tree = read_ast(ROOT / "installer/rapidpy_suite.spec")
        calls = [node.func.id for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
        self.assertEqual(calls.count("Analysis"), 1)
        self.assertEqual(calls.count("COLLECT"), 1)
        project = tomllib.loads((RAPIDPY / "pyproject.toml").read_text(encoding="utf-8"))
        entries.pop("install_fwbell_drivers")
        active = suite_entries()
        retired = set(entries) - set(active)
        self.assertEqual(retired, {"updown_control", "changer_xy_control"})
        self.assertEqual(len(active), 17)
        self.assertEqual(active["xyz_control"]["Exe"], "RapidPyXYZ")
        self.assertEqual(entries["updown_control"]["Link"], "RapidPy Up-Down Control")
        self.assertEqual(entries["rapid_main"]["Console"], "RapidPyMainConsole")
        self.assertEqual(len({row["Exe"] for row in entries.values()}), len(entries))
        for module in entries:
            self.assertIn(module, project["tool"]["setuptools"]["packages"])
            self.assertTrue(list((RAPIDPY / module / "assets").glob("*.ico")))
        for batch in RAPIDPY.glob("*/build_windows.bat"):
            script = batch.read_text(encoding="utf-8")
            if batch.parent.name in retired:
                self.assertIn(r'call "%~dp0..\xyz_control\build_windows.bat"', script)
                self.assertNotIn("-App", script)
            else:
                self.assertIn(batch.parent.name, active)
                self.assertIn(f'build_rapid_main.ps1" -App {batch.parent.name}', script)
            self.assertIn("exit /b %errorlevel%", script.lower())
            self.assertNotIn("PyInstaller", script)
        builder = (ROOT / "installer/build_rapid_main.ps1").read_text()
        self.assertIn("RAPIDPY_BUILD_PYTHON", builder)
        self.assertIn("RAPIDPY_SKIP_INSTALL", builder)
        self.assertIn("install_windows_apps.ps1", builder)

    def test_retired_metadata_cannot_package_dispatch_or_check_a_launcher(self):
        # Exercise only the spec's launcher loop. No PyInstaller imports or builds.
        entries = app_entries()
        entries.pop("install_fwbell_drivers")
        loop = next(node for node in read_ast(ROOT / "installer/rapidpy_suite.spec").body
                    if isinstance(node, ast.For) and ast.unparse(node.iter) == "sorted(apps.items())")
        expected = {row[key] for row in suite_entries().values()
                    for key in ("Exe", "Console") if key in row}
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp)
            runtime = bundle / "_internal"
            for name in suite_entries():
                (runtime / name).mkdir(parents=True)
                (runtime / name / "app.py").touch()
            launchers = []
            exec(compile(ast.Module([loop], []), "<launcher loop>", "exec"),
                 dict(root=ROOT, apps=entries, packages=runtime, datas=[], launchers=launchers))
            self.assertEqual({item[0] for item in launchers}, expected)
            for name in expected:
                (bundle / (name + ".exe")).touch()
            inventory = runtime / "launchers.json"
            inventory.write_text(json.dumps(entries), encoding="utf-8")
            check = runpy.run_path(str(ROOT / "installer/check_suite.py"))["check"]
            targets = {row[key]: ("rapid_main.__main__:console_main" if module == "rapid_main"
                                  else f"{module}.app:main")
                       for module, row in suite_entries().items() for key in ("Exe", "Console") if key in row}

            def fake_check(command, *, env, **kwargs):
                Path(env["RAPIDPY_SELF_CHECK_REPORT"]).write_text(targets[command[0].stem])
                return SimpleNamespace(returncode=0)

            with patch("subprocess.run", side_effect=fake_check) as run, patch("builtins.print"):
                check(bundle)
                self.assertEqual(run.call_count, len(expected))
                (bundle / "RapidPyUpDown.exe").touch()
                with self.assertRaisesRegex(RuntimeError, "differ"):
                    check(bundle)
            entry = runpy.run_path(str(ROOT / "installer/suite_entry.py"))["entry_point"]
            for name in ("RapidPyUpDown", "RapidPyChangerXY", "RapidPyXYZ"):
                with (inventory.open("rb") as stream,
                      patch.object(sys, "_rapidpy_version_handle", stream, create=True),
                      patch.object(sys, "executable", str(bundle / (name + ".exe"))),
                      patch.dict(entry.__globals__, import_module=Mock()) as namespace):
                    importer = namespace["import_module"]
                    if name == "RapidPyXYZ":
                        self.assertIs(entry(), importer.return_value.main)
                        importer.assert_called_once_with("xyz_control.app")
                    else:
                        with self.assertRaises(ValueError):
                            entry()
                        importer.assert_not_called()

    def test_pin_runtime_resolves_only_the_executable_once(self):
        hook = ROOT / "installer/pin_runtime.py"
        code = compile(hook.read_bytes(), str(hook), "exec")
        current = ROOT / "current"
        version = ROOT / "versions" / "first"
        exe = current / "RapidPyMain.exe"
        runtime = version / "_internal"
        old = current / "_internal"
        unrelated = ROOT / "current-other"
        frozen = SimpleNamespace(executable=str(exe), _MEIPASS=str(old),
                                 path=list(map(str, (old, old / "base_library.zip", current, unrelated))))
        dll = Mock()
        with (patch.dict(sys.modules, sys=frozen, ctypes=SimpleNamespace(windll=SimpleNamespace(kernel32=dll))),
              patch.object(os.path, "realpath", side_effect=[str(version / exe.name)]) as resolve,
              patch("builtins.open") as inventory):
            exec(code, {})
        resolve.assert_called_once_with(str(exe), strict=True)
        self.assertEqual(frozen.executable, str(version / exe.name))
        self.assertEqual(frozen._base_executable, frozen.executable)
        inventory.assert_called_once_with(str(runtime / "launchers.json"), "rb")
        self.assertIs(frozen._rapidpy_version_handle, inventory.return_value)
        self.assertEqual(frozen.path, list(map(str, (runtime, runtime / "base_library.zip", version, unrelated))))
        for attr in ("_MEIPASS", "_stdlib_dir", "prefix", "exec_prefix", "base_prefix", "base_exec_prefix"):
            self.assertEqual(getattr(frozen, attr), str(runtime))
        dll.SetDllDirectoryW.assert_called_once_with(str(runtime))

    def test_registration_uses_installed_copy(self):
        script = INSTALLER.read_text()
        registration = script.split("function Set-AppRegistration")[1].split("$properties =")[0]
        self.assertIn("$uninstallScript", registration)
        self.assertNotIn("$PSCommandPath", registration)


@unittest.skipUnless(os.name == "nt", "Windows junctions require Windows")
class SuiteLayoutTests(unittest.TestCase):
    def test_default_root_and_unavailable_shell_in_dry_run(self):
        # Load the helpers via -WhatIf. Never run the installer without a
        # scratch root, create a COM object or use real Windows links.
        with tempfile.TemporaryDirectory(dir=os.getenv("RAPIDPY_INSTALL_TEST_DIR")) as temp:
            sentinel = Path(temp) / "sentinel.txt"
            sentinel.write_bytes(b"untouched")
            result = subprocess.run(
                [*POWERSHELL, "-Command", """
                    $ErrorActionPreference = 'Stop'
                    . $env:INSTALL_SCRIPT -InstallRoot $env:TEST_ROOT -NoDesktop -WhatIf -Uninstall
                    foreach ($bad in @($null, '', '  ', 'relative')) {
                        $env:LOCALAPPDATA = $bad
                        try { Get-DefaultInstallRoot; throw 'Accepted invalid path' }
                        catch { if ($_.Exception.Message -notlike 'LOCALAPPDATA must*') { throw } }
                    }
                    function New-Object { throw 'Mock shell unavailable' }
                    $file = Get-Item -LiteralPath (Join-Path $env:TEST_ROOT 'sentinel.txt')
                    try { Remove-TaskbarPin $file; throw 'Unexpected successful unpin' }
                    catch { if ($_.Exception.Message -notlike 'Keeping taskbar pin*sentinel.txt*') { throw } }
                    exit 0
                """],
                env={**os.environ, "INSTALL_SCRIPT": str(INSTALLER), "TEST_ROOT": temp},
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Mock shell unavailable", " ".join(result.stdout.split()))
            self.assertEqual(sentinel.read_bytes(), b"untouched")

    def test_retired_shell_cleanup_is_scoped_and_unpin_is_best_effort(self):
        with tempfile.TemporaryDirectory(dir=os.getenv("RAPIDPY_INSTALL_TEST_DIR")) as temp:
            root = Path(temp)
            dest = root / "install"
            current = dest / "current"
            current.mkdir(parents=True)
            (current / "RapidPyMain.exe").touch()
            start, desktop, paths = root / "start", root / "desktop", root / "paths"
            pins = root / "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar"
            xy = "RapidPyChangerXY.exe"
            z = "RapidPyUpDown.exe"
            for folder in (start, desktop, paths, pins):
                folder.mkdir(parents=True)
            keep = {
                start / "unrelated.lnk": current / "Other.exe",
                start / "RapidPy AF Tuner.lnk": root / "install-other/current/RapidPyAFTuner.exe",
                desktop / "RapidPy AF Tuner.lnk": current / "Unrelated.exe",
                start / "escaped.lnk": dest / "../elsewhere" / xy,
                start / "other install.lnk": root / "install-other/current" / xy,
                desktop / "from dist.lnk": root / "dist/RapidPy" / z,
                pins / "other.lnk": root / "install-other" / z,
                paths / z: root / "install-other/current" / z,
            }
            remove = {
                start / "renamed.lnk": current / xy,
                desktop / "lift.lnk": dest / "updown_control" / z,
                desktop / "old.lnk": dest / "versions/older" / xy,
                pins / "remove.lnk": current / xy,
                paths / xy: current / xy,
            }
            failed = pins / "blocked.lnk"
            fixtures = {**keep, **remove, failed: current / z}
            for file, target in fixtures.items():
                file.write_text(str(target), encoding="utf-8")

            def simulate(mode):
                # Load functions with -WhatIf and replace every shell and registry
                # boundary before exercising the normal post-activation function.
                result = subprocess.run([*POWERSHELL, "-Command", r"""
                    $ErrorActionPreference = 'Stop'
                    $opts = @{InstallRoot = "$env:TEST_ROOT\install"; DistDir = "$env:TEST_ROOT\dist"}
                    . $env:INSTALL_SCRIPT @opts -WhatIf -NoDesktop:($env:MODE -eq 'no-desktop')
                    if ($env:MODE -eq 'preview') { exit 0 }
                    $startMenu = "$env:TEST_ROOT\start"
                    $desktop = "$env:TEST_ROOT\desktop"
                    $appPathsRoot = "$env:TEST_ROOT\paths"
                    $uninstallRoot = "$env:TEST_ROOT\uninstall"
                    $pins = [Collections.Generic.List[string]]::new()
                    function Get-ShortcutInfo($File) { @{Target = [IO.File]::ReadAllText($File.FullName)} }
                    function New-AppShortcut($Path, $Target) { [IO.File]::WriteAllText($Path, $Target) }
                    function Get-Registration($Key) { @{Target = [IO.File]::ReadAllText($Key)} }
                    function Set-AppRegistration($Key, $Name, $Location, $Metadata, $Version, $Executables) {
                        [IO.File]::WriteAllLines("$env:TEST_ROOT\registered", [string[]]$Executables)
                    }
                    function Remove-TaskbarPin($File) {
                        if ($File.Name -eq 'blocked.lnk') { throw 'Explorer refused' }
                        [IO.File]::Delete($File.FullName)
                    }
                    Update-SuiteIntegration
                """], cwd=root, env={**os.environ, "INSTALL_SCRIPT": str(INSTALLER),
                                     "TEST_ROOT": temp, "APPDATA": temp, "MODE": mode},
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return " ".join(result.stdout.split())

            plan = simulate("preview")
            self.assertIn("Remove retired", plan)
            for file, target in fixtures.items():
                self.assertEqual(file.read_text(encoding="utf-8"), str(target))
            self.assertFalse((root / "registered").exists())
            simulate("no-desktop")
            self.assertTrue((desktop / "lift.lnk").exists())
            self.assertFalse((desktop / "RapidPy XYZ Control.lnk").exists())
            self.assertFalse((start / "renamed.lnk").exists())
            self.assertFalse((paths / xy).exists())
            for file, target in remove.items():
                file.write_text(str(target), encoding="utf-8")
            output = simulate("normal")
            self.assertIn("WARNING: Could not remove retired pin", output)
            self.assertIn("Keeping unrelated shortcut", output)
            self.assertTrue(failed.exists())
            for file, target in keep.items():
                self.assertEqual(file.read_text(encoding="utf-8"), str(target))
            for file in remove:
                self.assertFalse(file.exists(), file)
            for folder in (start, desktop):
                self.assertEqual((folder / "RapidPy XYZ Control.lnk").read_text(), str(current / "RapidPyXYZ.exe"))
                self.assertFalse((folder / "RapidPy Up-Down Control.lnk").exists())
                self.assertFalse((folder / "RapidPy Changer XY Control.lnk").exists())
            self.assertEqual(set((root / "registered").read_text().splitlines()),
                             {row[key] + ".exe" for row in suite_entries().values()
                              for key in ("Exe", "Console") if key in row})

    def test_build_all_selects_only_active_shortcuts(self):
        with tempfile.TemporaryDirectory(dir=os.getenv("RAPIDPY_INSTALL_TEST_DIR")) as temp:
            root = Path(temp)
            (root / "tools").mkdir()
            (root / "installer").mkdir()
            for name in ("build_and_install_all.ps1", "windows_apps.psd1"):
                shutil.copyfile(ROOT / "tools" / name, root / "tools" / name)
            # Capture the request instead of running any build or install commands.
            (root / "installer/build_rapid_main.ps1").write_text(
                "param($Python, $App, [switch]$NoDesktop, [switch]$IncludeDriver)\n"
                "$App | ConvertTo-Json\n")
            (root / "unused.cmd").write_text("@exit /b 1\n")
            result = subprocess.run([*POWERSHELL, "-File", "tools/build_and_install_all.ps1",
                                     "-Python", str(root / "unused.cmd")], cwd=root, capture_output=True,
                                    text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(set(json.loads(result.stdout)), set(app_entries(active_only=True)))

    def test_failed_launcher_check_blocks_wrapper_install_and_artifact_build(self):
        # A scratch checkout uses a fake interpreter and a marker in place of
        # the installer. No compiler, packaged executable or shell integration.
        with tempfile.TemporaryDirectory(dir=os.getenv("RAPIDPY_INSTALL_TEST_DIR")) as temp:
            root = Path(temp)
            for relative in ("installer/build_rapid_main.ps1", "installer/portable_bundle.psm1",
                             "tools/build_and_install_all.ps1", "tools/windows_apps.psd1"):
                (root / relative).parent.mkdir(exist_ok=True)
                shutil.copyfile(ROOT / relative, root / relative)
            (root / "docs").mkdir()
            for name in ("docs/rapid-main-portable-release.md", "docs/rapid_hardware_acceptance_procedure_2026-08-29.md",
                         "installer/verify_rapid_main.ps1"):
                (root / name).touch()
            (root / "tools/install_windows_apps.ps1").write_text("Set-Content installed yes")
            (root / "python.cmd").write_text(f'@"{sys.executable}" "%~dp0fake.py" %*\n')
            (root / "fake.py").write_text("""
from pathlib import Path
import sys
args = sys.argv[1:]
if '--wheel-dir' in args:
    wheel = Path(args[args.index('--wheel-dir') + 1])
    wheel.mkdir(parents=True)
    (wheel / 'berkeley_rapidpy-test.whl').touch()
elif '--target' in args:
    Path(args[args.index('--target') + 1]).mkdir()
elif 'PyInstaller' in args:
    Path('dist/RapidPy').mkdir(parents=True, exist_ok=True)
elif Path(args[0]).name == 'check_suite.py':
    assert Path(args[1]) == Path.cwd() / 'dist/RapidPy'
    Path('checked').touch()
    sys.exit(9)
else:
    sys.exit(2)
""")
            for skip in ("0", "1"):
                result = subprocess.run(
                    [*POWERSHELL, "-File", "tools/build_and_install_all.ps1", "-NoDesktop",
                     "-Python", str(root / "python.cmd"), "-Skip", "install_fwbell_drivers"],
                    cwd=root, env={**os.environ, "RAPIDPY_SKIP_INSTALL": skip},
                    capture_output=True, text=True, timeout=30,
                )
                self.assertTrue((root / "checked").exists(), result.stdout + result.stderr)
                inventories = list((root / ".tmp").glob("*/packages/launchers.json"))
                self.assertTrue(inventories)
                for path in inventories:
                    self.assertEqual(json.loads(path.read_text(encoding="utf-8-sig")), suite_entries())
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("self-check failed", result.stderr)
                self.assertFalse((root / "installed").exists())
                self.assertFalse((root / "dist/RapidPy/build_manifest.json").exists())
                (root / "checked").unlink()

    def test_switch_verify_locks_migration_prune_and_uninstall(self):
        # The child installer is always filesystem-only, even for -WhatIf.
        with tempfile.TemporaryDirectory(dir=os.getenv("RAPIDPY_INSTALL_TEST_DIR")) as temp:
            root = Path(temp)
            dist = root / "dist" / "RapidPy"
            dest = root / "install"
            current = dest / "current"
            versions = dest / "versions"
            entries = suite_entries()
            files = [row[key] + ".exe" for row in entries.values()
                     for key in ("Exe", "Console") if key in row]
            files.extend(["OperatorGuide.md", "Verify-RapidPy.ps1", "portable_bundle.psm1",
                          "_internal/runtime.dll", "_internal/launchers.json"])
            inventory = []
            for name in files:
                path = dist / name
                path.parent.mkdir(parents=True, exist_ok=True)
                payload = name.encode()
                path.write_bytes(payload)
                inventory.append(dict(path=name, size_bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest()))
            (dist / "build_manifest.json").write_text(json.dumps(
                dict(schema="rapidpy.portable_build.v2", files=inventory)))

            def install(*args, success=True, script=INSTALLER):
                result = subprocess.run([
                    *POWERSHELL, "-File", str(script), "-FilesOnly", "-NoDesktop",
                    "-InstallRoot", str(dest), "-DistDir", str(dist.parent), "-App", "RapidPyAFTuner", *args,
                ], capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
                return result.stdout + result.stderr

            def add_retired_launcher(folder):
                launcher = folder / "RapidPyChangerXY.exe"
                launcher.write_bytes(b"old")
                row = dict(path=launcher.name, size_bytes=3, sha256=hashlib.sha256(b"old").hexdigest())
                (folder / "build_manifest.json").write_text(json.dumps(
                    dict(schema="rapidpy.portable_build.v2", files=[*inventory, row])))
                return launcher

            install("-WhatIf")
            self.assertFalse(dest.exists())
            manifest = dist / "build_manifest.json"
            original = manifest.read_bytes()
            stale = add_retired_launcher(dist)
            self.assertIn("retired launcher", install(success=False))
            self.assertFalse(current.exists())
            stale.unlink()
            manifest.write_bytes(original)
            install()
            first = current.resolve(strict=True)
            self.assertEqual(first.parent, versions)
            self.assertTrue((first / "RapidPyMainConsole.exe").is_file())
            self.assertTrue((first / "RapidPyXYZ.exe").is_file())
            self.assertFalse((first / "RapidPyUpDown.exe").exists())
            self.assertFalse((first / "RapidPyChangerXY.exe").exists())
            local_script = dest / "installer" / INSTALLER.name
            for source in (INSTALLER, ROOT / "tools/windows_apps.psd1", ROOT / "installer/portable_bundle.psm1"):
                self.assertEqual((local_script.parent / source.name).read_bytes(), source.read_bytes())
            history = dest / "activation.json"
            first_activation = history.read_bytes()
            stage = versions / "99990101000000000-abcdef01.tmp"
            stage.mkdir()
            (stage / "unfinished").touch()
            damaged = dist / "_internal/runtime.dll"
            damaged.write_bytes(b"changed")
            install(success=False)
            self.assertEqual(current.resolve(), first)
            self.assertEqual(history.read_bytes(), first_activation)
            self.assertEqual(list(versions.iterdir()), [first])
            damaged.write_bytes(b"_internal/runtime.dll")
            orphan = versions / "99990101000000000-abcdef02"
            shutil.copytree(first, orphan)
            legacy = dest / "updown_control/RapidPyUpDown.exe"
            legacy.parent.mkdir()
            legacy.write_bytes(b"legacy")
            # Simulate an earlier version with a still-running retired launcher.
            old_launcher = add_retired_launcher(first)
            with old_launcher.open("rb"), legacy.open("rb"):
                self.assertIn("Keeping busy legacy", install())
                second = current.resolve(strict=True)
                self.assertNotEqual(first, second)
                self.assertFalse(orphan.exists())
                self.assertEqual(json.loads(history.read_bytes()), dict(active=second.name, previous=first.name))
                self.assertIn("Keeping busy", install())
                self.assertEqual(len(list(versions.iterdir())), 3)
                self.assertTrue((first / "RapidPyMain.exe").is_file())
                self.assertTrue(legacy.exists())
                self.assertTrue(old_launcher.exists())
            install()
            self.assertEqual(len(list(versions.iterdir())), 2)
            self.assertFalse(first.exists())
            self.assertFalse(legacy.parent.exists())
            # If current is lost, activation history still identifies the live
            # build. A later orphan must not displace it.
            last_active = current.resolve(strict=True)
            shutil.copytree(last_active, orphan)
            current.rmdir()
            install()
            self.assertFalse(orphan.exists())
            self.assertTrue(last_active.exists())
            self.assertEqual(json.loads(history.read_bytes())["previous"], last_active.name)
            # Put user files in the rollback version, then age it out.
            rollback = versions / json.loads(history.read_bytes())["previous"]
            extra = [rollback / "VB6/Defaults.ini", rollback / "_internal/notes.txt"]
            for path in extra:
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"operator")
            stage.mkdir()
            locked = stage / "partial"
            locked.touch()
            with locked.open("rb"):
                output = install()
                self.assertTrue(locked.exists())
                for path in extra:
                    self.assertIn(path.name, output)
            output = install("-Uninstall", script=local_script)
            self.assertFalse(stage.exists())
            self.assertFalse(current.exists())
            self.assertFalse(history.exists())
            for path in extra:
                self.assertIn(path.name, output)
                self.assertEqual(path.read_bytes(), b"operator")
                path.unlink()
            install("-Uninstall")
            self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()

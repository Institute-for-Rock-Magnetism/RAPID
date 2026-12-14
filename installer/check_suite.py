"""Import each packaged app under the hardware guard without invoking its UI."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


def check(bundle: Path) -> None:
    inventory = json.loads((bundle / "_internal/launchers.json").read_text(encoding="utf-8-sig"))
    expected = {}
    for module, info in inventory.items():
        if info.get("Retired"):
            continue
        target = "rapid_main.__main__:console_main" if module == "rapid_main" else f"{module}.app:main"
        for key in ("Exe", "Console"):
            if key in info:
                expected[info[key] + ".exe"] = target
    if {p.name for p in bundle.glob("*.exe")} != expected.keys():
        raise RuntimeError("Suite executables differ from the launcher inventory")
    with tempfile.TemporaryDirectory() as temp:
        for name, target in sorted(expected.items()):
            report = Path(temp) / (name + ".txt")
            result = subprocess.run([bundle / name, "--self-check"], cwd=temp, timeout=60,
                                    env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
                                         "RAPIDPY_SELF_CHECK_REPORT": str(report)})
            actual = report.read_text(encoding="utf-8") if report.exists() else "no report"
            if result.returncode or actual != target:
                raise RuntimeError(f"{name} expected {target}, got {actual} (exit {result.returncode})")
            print(f"{name} -> {actual}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, nargs="?", default=Path(__file__).resolve().parents[1] / "dist/RapidPy")
    check(parser.parse_args().bundle.absolute())

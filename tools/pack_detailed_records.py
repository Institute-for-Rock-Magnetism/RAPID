"""Pack a project's finished detailed records into one small file, as RAPID does during a queue run.

    python tools/pack_detailed_records.py <RAPID_data>/fulltray

The sample folders are removed only after the packed file was read back and every file matched.
Close RAPID first.
"""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'RapidPy'))
from rapidpy_common.io.record_archive import PackReport, pack_records  # noqa: E402
from rapidpy_common.specimen_paths import RECORDS_DIRECTORY  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('project', type=Path, help='The folder that holds the .sam file')
    records = parser.parse_args().project.resolve() / RECORDS_DIRECTORY
    if not records.is_dir():
        print(f'There is no {records}.', file=sys.stderr)
        return 1
    try:
        report = PackReport()
        written, removed = pack_records(records, report=report)
    except (OSError, ValueError) as exc:
        print(f'Stopped, and no record was lost: {exc}', file=sys.stderr)
        return 1
    print(f'{removed} sample folders packed.')
    for archive in written:
        print(f'{archive}, {archive.stat().st_size / 1e6:.2f} MB')
    for name, reason in (*report.unreadable.items(), *report.left.items()):
        print(f'{name}: {reason}', file=sys.stderr)
    left = [path.name for path in records.iterdir() if path.is_dir() and not path.name.startswith('.')]
    if left:
        print(f"Still in their folders: {', '.join(sorted(left))}")
    return 1 if report.left else 0


if __name__ == '__main__':
    raise SystemExit(main())

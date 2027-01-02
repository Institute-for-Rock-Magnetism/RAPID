"""Get the original files back from one packed detailed record file.

    python tools/unpack_detailed_records.py <RAPID_data>/fulltray/detailed_records/detailed_001_TT200_2026-12-31.tar.xz

They go into a new folder beside it, or into the folder given as the second argument. Every file is
checked against the SHA-256 saved when it was packed. The packed file is not changed.
"""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'RapidPy'))
from rapidpy_common.io.record_archive import SUFFIX, unpack_records  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('archive', type=Path)
    parser.add_argument('target', type=Path, nargs='?')
    chosen = parser.parse_args()
    archive = chosen.archive.resolve()
    target = (chosen.target or archive.parent.parent / archive.name.removesuffix(SUFFIX)).resolve()
    if target.exists():
        print(f'{target} exists already.', file=sys.stderr)
        return 1
    try:
        count = unpack_records(archive, target)
    except (OSError, ValueError) as exc:
        print(f'Stopped: {exc}', file=sys.stderr)
        return 1
    print(f'{count} records written to {target}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

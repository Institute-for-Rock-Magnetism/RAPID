"""Move a sample set's detailed records from an older RAPID's folder into the project's own folder.

    python tools/move_detailed_records.py <RAPID_data>/fulltray-ff2e35c0ad1c <RAPID_data>/fulltray

Copies the records to <project>/detailed_records under their ``detailed_`` names and checks every
file. The older folder is deleted only with --remove-old, after the same check. Close RAPID first.

File contents stay as they were. Only each sample's artifact index is rewritten, because it lists the
file names. RAPID keeps using an older folder for as long as it exists.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'RapidPy'))
from rapidpy_common.paths import absolute_io_path  # noqa: E402
from rapidpy_common.specimen_paths import RECORD_PREFIX, RECORDS_DIRECTORY  # noqa: E402

INDEX = 'artifact_index.json'
_FINISHED = {'.rapidpy-acquisitions', '.rapidpy-steps.json', '.rapidpy-publication.operation.lock',
             '.rapidpy-history', '.rapidpy-attempts'}


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _new_name(name: str) -> str:
    """Files at the top of a sample's folder get the prefix. RAPID's hidden files and subfolders keep their names."""
    return name if '/' in name or name.startswith('.') else RECORD_PREFIX + name


def _planned(sample: Path) -> dict[str, bytes]:
    """Every file of one sample's record, under its new name."""
    for entry in sample.iterdir():
        # Anything else can belong to an unfinished, paired or practice run.
        if entry.name.startswith('.') and entry.name not in _FINISHED or entry.name == 'SIMULATED':
            raise ValueError(f'{sample.name} has {entry.name}, which this tool does not move.')
    files = {path.relative_to(sample).as_posix(): path.read_bytes() for path in sample.rglob('*') if path.is_file()}
    index = json.loads(files[INDEX])
    if index['sample'] != sample.name or index['aborted'] is not False or index.get('diagnostics_pending'):
        raise ValueError(f'{sample.name} has no finished measurement.')
    for entry in index['artifacts']:
        name = entry['relative_path']
        if entry['exists'] and (name not in files or _digest(files[name]) != entry['sha256']):
            raise ValueError(f"{sample.name}: {name} is missing or differs from RAPID's index.")
        entry['relative_path'] = _new_name(name)
    files[INDEX] = (json.dumps(index, indent=2, sort_keys=True) + '\n').encode('utf-8')
    return {_new_name(name): data for name, data in files.items()}


def _check(records: Path, planned: dict[str, dict[str, bytes]]) -> None:
    found = {path.relative_to(records).as_posix() for path in records.rglob('*') if path.is_file()}
    expected = {f'{sample}/{name}': data for sample, files in planned.items() for name, data in files.items()}
    if found != set(expected) or any((records / name).read_bytes() != data for name, data in expected.items()):
        raise ValueError(f'{records} differs from the older records. Nothing was deleted.')


def move_records(older: Path, project: Path, *, remove_old: bool = False) -> tuple[int, int]:
    """Return the number of samples and files now in the project's folder."""
    older, project = absolute_io_path(older), absolute_io_path(project)
    if not older.is_dir() or not list(project.glob('*.sam')):
        raise ValueError('Give the older records folder, then the project folder that holds the .sam file.')
    samples = sorted(older.iterdir())
    if not samples or not all(path.is_dir() for path in samples):
        raise ValueError(f'{older} should contain only one folder per sample.')
    planned = {path.name: _planned(path) for path in samples}
    records = project / RECORDS_DIRECTORY
    if not records.exists():
        part = project / f'{RECORDS_DIRECTORY}.part'
        part.mkdir()
        try:
            for sample, files in planned.items():
                for path in (older / sample).rglob('*'):
                    if path.is_file():
                        name = path.relative_to(older / sample).as_posix()
                        target = part / sample / _new_name(name)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(path, target)
                        if name == INDEX:
                            target.write_bytes(files[_new_name(INDEX)])
            _check(part, planned)
            part.rename(records)
        except BaseException:
            shutil.rmtree(part, ignore_errors=True)  # only this run's copies
            raise
    _check(records, planned)
    if remove_old:
        shutil.rmtree(older)
    return len(planned), sum(map(len, planned.values()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('older', type=Path)
    parser.add_argument('project', type=Path)
    parser.add_argument('--remove-old', action='store_true', help='Delete the older folder after checking the new one')
    args = parser.parse_args()
    try:
        samples, files = move_records(args.older, args.project, remove_old=args.remove_old)
    except (OSError, ValueError, KeyError) as exc:
        print(f'Stopped: {exc}', file=sys.stderr)
        return 1
    print(f'{samples} samples, {files} files checked in {args.project / RECORDS_DIRECTORY}. '
          f"The older folder was {'deleted' if args.remove_old else 'kept'}.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

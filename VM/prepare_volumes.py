"""Initialize the result volume for the image's unprivileged scanner user."""
from pathlib import Path
import os
import stat
import sys


def prepare_volume(path: Path, uid: int, gid: int) -> None:
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError(f'{path} must be a mounted volume directory.')
    current = path.stat()
    empty = not any(path.iterdir())
    if (current.st_uid, current.st_gid) != (uid, gid):
        if not empty:
            raise RuntimeError(f'{path} has data owned by a different user; review ownership before starting.')
        os.chown(path, uid, gid)
    if stat.S_IMODE(current.st_mode) != 0o700:
        path.chmod(0o700)
    if empty:
        # Docker can copy image ownership back onto an empty volume on its next mount.
        marker = path / '.volume-initialized'
        marker.touch(mode=0o600, exist_ok=False)
        os.chown(marker, uid, gid)


def main() -> None:
    if sys.platform != 'linux' or os.geteuid() != 0:
        raise RuntimeError('Run only in the VM profile volume-preparation container.')
    import pwd

    owner = pwd.getpwnam('scanner')
    prepare_volume(Path('/results'), owner.pw_uid, owner.pw_gid)
    print('Result storage is ready.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, KeyError, RuntimeError) as error:
        raise SystemExit(f'Volume preparation failed: {error}') from None

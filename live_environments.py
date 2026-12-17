"""Plaintext environment storage, POSIX only; Windows fails closed.

LIVE_ENVIRONMENTS_DIR may override the private storage directory. Directory
components must not be symlinks. Existing storage directories and files must
already be private and owned by the current user; their modes are not changed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import stat


def directory():
    value = os.environ.get('LIVE_ENVIRONMENTS_DIR')
    path = Path(value).expanduser() if value else Path.home() / '.local' / 'share' / 'praxis-projekt'
    if not path.is_absolute() or '..' in path.parts:
        raise OSError('storage directory must be absolute')
    return path


def _open_directory(create):
    if os.name != 'posix' or not all(hasattr(os, x) for x in ('getuid', 'O_NOFOLLOW', 'O_DIRECTORY')):
        raise OSError('secure environment storage requires POSIX')
    path = directory()
    if path == Path('/'):
        raise OSError('unsafe storage directory')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open('/', flags)
    try:
        parts = path.parts[1:]
        for index, part in enumerate(parts):
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.getuid()):
                raise OSError('unsafe storage parent')
            mode = stat.S_IMODE(info.st_mode)
            if index == len(parts) - 1:
                if info.st_uid != os.getuid() or mode & 0o077:
                    raise OSError('storage directory must be private')
            elif mode & 0o022 and not mode & stat.S_ISVTX:
                raise OSError('writable storage parent')
        return fd
    except BaseException:
        os.close(fd)
        raise


def read():
    try:
        dfd = _open_directory(False)
    except FileNotFoundError:
        return {'active': None, 'environments': {}, 'revision': 0}
    try:
        try:
            fd = os.open('environments.json', os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dfd)
        except FileNotFoundError:
            return {'active': None, 'environments': {}, 'revision': 0}
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > 2_000_000):
                raise OSError('unsafe storage file')
            with os.fdopen(fd, 'r', encoding='utf-8') as f:
                fd = -1
                return json.load(f, object_pairs_hook=_unique)
        finally:
            if fd != -1:
                os.close(fd)
    finally:
        os.close(dfd)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def write(data):
    dfd = _open_directory(True)
    name = '.environments-' + secrets.token_hex(16)
    try:
        # Refuse to replace an unsafe pre-existing target (including a symlink).
        try:
            target = os.stat('environments.json', dir_fd=dfd, follow_symlinks=False)
        except FileNotFoundError:
            target = None
        if target is not None and (not stat.S_ISREG(target.st_mode) or target.st_uid != os.getuid()
                                   or stat.S_IMODE(target.st_mode) & 0o077):
            raise OSError('unsafe storage file')
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, 'environments.json', src_dir_fd=dfd, dst_dir_fd=dfd)
        os.fsync(dfd)
    finally:
        try:
            os.unlink(name, dir_fd=dfd)
        except FileNotFoundError:
            pass
        finally:
            os.close(dfd)


def acquire_lock():
    """Non-blocking interprocess advisory lock, held for the whole live operation.

    Cooperating UI processes must use the same directory. External writers and
    filesystems without working POSIX flock semantics are not supported.
    """
    import fcntl
    dfd = _open_directory(True)
    fd = None
    try:
        try:
            fd = os.open('.lock', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
            os.fchmod(fd, 0o600)
        except FileExistsError:
            fd = os.open('.lock', os.O_RDWR | os.O_NOFOLLOW, dir_fd=dfd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise OSError('unsafe lock file')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        if fd is not None:
            os.close(fd)
        raise
    finally:
        os.close(dfd)


def release_lock(fd):
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)

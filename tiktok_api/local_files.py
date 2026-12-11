"""Bounded local reads on POSIX/Windows without following links or junctions.

POSIX modes are enforced where available. Windows inherits filesystem ACLs;
chmod is not a replacement for a private Windows user-profile directory.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat


def reject_links(path):
    """Reject symlinks and Windows reparse points in every existing component."""
    path = Path(path).absolute()
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise OSError('Linked paths are not allowed')
    return path


def read_local(path, limit):
    """Read at most limit bytes, rejecting special files and changed identities."""
    path = reject_links(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
        raise OSError('Expected a bounded regular file')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, 'rb') as handle:
        opened = os.fstat(handle.fileno())
        if (not stat.S_ISREG(opened.st_mode)
                or (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino)):
            raise OSError('Local file identity changed')
        reject_links(path)
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise OSError('Local file exceeds size limit')
    return data

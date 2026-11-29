#!/usr/bin/env python3
"""keylock.py — owner-only key files on POSIX and Windows.

POSIX: chmod 0600 (enforced by the filesystem, asserted via stat).
Windows: icacls strips inheritance and grants the current user only;
stat cannot express this (always 0444/0666), so ownership is asserted
by parsing the ACL instead. Loud on failure, never silently open.
"""
from __future__ import annotations

import os
import re
import stat as statmod


def _current_user() -> str:
    import getpass
    return getpass.getuser()


def lock_key_file(path) -> None:
    """Restrict a key file to the current user. Raises on failure."""
    p = str(path)
    if os.name == "posix":
        os.chmod(p, 0o600)
        return
    import subprocess
    user = _current_user()
    subprocess.run(["icacls", p, "/inheritance:r", "/grant:r",
                    user + ":(F)"],
                   check=True, capture_output=True, text=True)


def key_owner_only(path) -> bool:
    """True when only the current user can read the key file."""
    p = str(path)
    if os.name == "posix":
        return statmod.S_IMODE(os.stat(p).st_mode) == 0o600
    import subprocess
    user = _current_user().lower()
    out = subprocess.run(["icacls", p], check=True, capture_output=True,
                         text=True).stdout
    aces = [a.strip() for line in out.splitlines()
            for a in re.findall(r"([^:\n]+?):\([A-Z][A-Z0-9]*\)", line)]
    aces = [a for a in aces if a]
    if not aces:
        return False
    return all(a.lower() == user or a.lower().endswith("\\" + user)
               for a in aces)

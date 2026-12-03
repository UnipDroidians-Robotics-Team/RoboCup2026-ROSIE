"""Locations for visible official PDFs and private recording/diagnostic data."""

import os
import re
from pathlib import Path


def desktop_directory():
    """Read XDG's Desktop location as data, never execute user-dirs.dirs."""
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    try:
        contents = (config / "user-dirs.dirs").read_text()
    except OSError:
        contents = ""
    match = re.search(r'^XDG_DESKTOP_DIR="([^"]+)"\s*$', contents, re.MULTILINE)
    if match:
        value = match[1].replace("${HOME}", str(home)).replace("$HOME", str(home))
        if "$" not in value and Path(value).is_absolute():
            return Path(value)
    return home / "Desktop"


def official_reports_directory(recording_directory=None):
    override = os.environ.get("ROSIE_OFFICIAL_REPORT_DIR")
    if override:
        return Path(override).expanduser()
    # Explicit recorder directories keep isolated tests and custom installations
    # self-contained. The normal robot launch writes real files on the Desktop.
    if recording_directory is not None:
        return Path(recording_directory).expanduser() / "official"
    return desktop_directory() / "ROSIE PDFs Oficiais"

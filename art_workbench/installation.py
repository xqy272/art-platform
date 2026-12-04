"""Locate program files for source and frozen desktop installations."""
from pathlib import Path
import sys


def installation_root():
    if not getattr(sys, 'frozen', False):
        return Path(__file__).resolve().parent.parent
    package = Path(sys.executable).resolve().parent
    parent = package.parent
    if (parent / 'start.cmd').is_file() and (parent / 'art_workbench').is_dir():
        return parent
    return package

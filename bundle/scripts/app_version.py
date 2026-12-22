"""Single source of truth for the Tennis Coach Local application version."""

from pathlib import Path

_DEFAULT_VERSION = "0.9.0"


def read_version():
    candidates = [
        Path(__file__).resolve().parent.parent / "VERSION",
        Path(__file__).resolve().parent / "VERSION",
    ]
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
        except OSError:
            continue
    return _DEFAULT_VERSION


APP_VERSION = read_version()

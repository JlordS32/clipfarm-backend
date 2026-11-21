import os
import re
from pathlib import Path

LOCAL_ENV_FILE = ".env"
CLIPFARM_SETTING = re.compile(r"CLIPFARM_[A-Z0-9_]+")


def load_local_environment(directory: Path) -> None:
    try:
        lines = (directory / LOCAL_ENV_FILE).read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return

    for line in lines:
        name, separator, value = line.partition("=")
        name = name.strip()
        if not separator or not CLIPFARM_SETTING.fullmatch(name):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] in {"'", '"'} and value[-1] == value[0]:
            value = value[1:-1]
        os.environ.setdefault(name, value)

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

CredentialMode = Literal["shared", "dedicated"]
CLI_ENVIRONMENT = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMDATA",
        "OS",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "HOME",
        "LANG",
        "LC_ALL",
        "PYTHONIOENCODING",
    }
)


@dataclass(frozen=True)
class CredentialProfile:
    setting: str
    cli_variable: str
    default_folder: str
    provider_folder: str

    @property
    def mode(self) -> CredentialMode:
        return "dedicated" if os.environ.get(self.setting) else "shared"

    def dedicated_directory(self, mode: CredentialMode | None = None) -> Path | None:
        if (mode or self.mode) == "shared":
            return None
        override = os.environ.get(self.setting)
        path = (
            Path(override).expanduser()
            if override
            else Path.home() / ".clipfarm" / "providers" / self.provider_folder
        )
        if not path.is_absolute():
            raise ValueError(f"{self.setting} must be an absolute path")
        directory = path.resolve()
        default = (Path.home() / self.default_folder).resolve()
        shared = Path(os.environ.get(self.cli_variable) or default).expanduser().resolve()
        if directory in {default, shared}:
            raise ValueError(f"{self.setting} must use a folder separate from the terminal login")
        return directory

    def environment(self, mode: CredentialMode | None = None) -> dict[str, str]:
        environment = {
            key: value for key, value in os.environ.items() if key.upper() in CLI_ENVIRONMENT
        }
        directory = self.dedicated_directory(mode)
        if directory is not None:
            environment[self.cli_variable] = str(directory)
        elif shared := os.environ.get(self.cli_variable):
            environment[self.cli_variable] = str(Path(shared).expanduser().resolve())
        return environment


CODEX_CREDENTIALS = CredentialProfile("CLIPFARM_CODEX_HOME", "CODEX_HOME", ".codex", "codex")
CLAUDE_CREDENTIALS = CredentialProfile(
    "CLIPFARM_CLAUDE_CONFIG_DIR", "CLAUDE_CONFIG_DIR", ".claude", "claude"
)

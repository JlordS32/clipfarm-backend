"""Where this machine keeps the master key that encrypts stored secrets. Never in the database."""

import base64
import binascii
import os
import stat
import sys
from pathlib import Path
from typing import Literal, Protocol

from .crypto import KEY_BYTES

SOURCE_VARIABLE = "CLIPFARM_SECRETS_KEY_SOURCE"
KEY_VARIABLE = "CLIPFARM_SECRETS_KEY"
KEY_FILE_VARIABLE = "CLIPFARM_SECRETS_KEY_FILE"
SourceName = Literal["keyring", "file", "env"]


class MasterKeyUnavailable(RuntimeError):
    """The configured source cannot provide or keep a key. The message tells the owner how to fix it."""


class MasterKeySource(Protocol):
    name: SourceName

    def load(self, version: int) -> bytes | None: ...

    def save(self, version: int, key: bytes) -> None: ...

    def forget(self, version: int) -> None: ...


def encode_key(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).decode("ascii")


def decode_key(text: str) -> bytes:
    try:
        key = base64.urlsafe_b64decode(text.strip().encode("ascii"))
    except (binascii.Error, ValueError, UnicodeError):
        raise MasterKeyUnavailable("The secrets key is not valid base64") from None
    if len(key) != KEY_BYTES:
        raise MasterKeyUnavailable("The secrets key must be 32 bytes")
    return key


class KeyringSource:
    """The OS credential store: Windows Credential Manager, macOS Keychain or Linux Secret Service."""

    name: SourceName = "keyring"
    service = "clipfarm"

    def _entry(self, version: int) -> str:
        # One entry per version, so rotation can write the new key before the old one is retired.
        return f"secrets-master-key-v{version}"

    def load(self, version: int) -> bytes | None:
        import keyring
        from keyring.errors import KeyringError

        try:
            text = keyring.get_password(self.service, self._entry(version))
        except KeyringError as error:
            raise MasterKeyUnavailable(_keyring_help(error)) from None
        return decode_key(text) if text else None

    def save(self, version: int, key: bytes) -> None:
        import keyring
        from keyring.errors import KeyringError

        try:
            keyring.set_password(self.service, self._entry(version), encode_key(key))
        except KeyringError as error:
            raise MasterKeyUnavailable(_keyring_help(error)) from None

    def forget(self, version: int) -> None:
        import keyring
        from keyring.errors import KeyringError, PasswordDeleteError

        try:
            keyring.delete_password(self.service, self._entry(version))
        except PasswordDeleteError:
            pass
        except KeyringError as error:
            raise MasterKeyUnavailable(_keyring_help(error)) from None


def _keyring_help(error: Exception) -> str:
    return (
        f"The OS credential store is unavailable ({type(error).__name__}). "
        f"On a server, set {SOURCE_VARIABLE}=file with {KEY_FILE_VARIABLE}, or {SOURCE_VARIABLE}=env."
    )


class FileSource:
    """A key file such as a Docker, Kubernetes or systemd secret. Holds one key; the operator installs it."""

    name: SourceName = "file"

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self, version: int) -> bytes | None:
        if not self.path.is_file():
            return None
        # Other users being able to read the file would defeat keeping the key out of the database.
        if sys.platform != "win32" and stat.S_IMODE(self.path.stat().st_mode) & 0o077:
            raise MasterKeyUnavailable(
                f"{KEY_FILE_VARIABLE} must be readable only by its owner (chmod 600)"
            )
        return decode_key(self.path.read_text(encoding="ascii"))

    def save(self, version: int, key: bytes) -> None:
        if self.path.exists():
            raise MasterKeyUnavailable(
                f"{KEY_FILE_VARIABLE} already holds a key; replace the file yourself"
            )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(encode_key(key))

    def forget(self, version: int) -> None:
        raise MasterKeyUnavailable("A key file is replaced by the operator, not by ClipFarm")


class EnvironmentSource:
    """CLIPFARM_SECRETS_KEY. The simplest and weakest source; the operator supplies the key."""

    name: SourceName = "env"

    def load(self, version: int) -> bytes | None:
        text = os.getenv(KEY_VARIABLE, "")
        return decode_key(text) if text else None

    def save(self, version: int, key: bytes) -> None:
        raise MasterKeyUnavailable(f"Set {KEY_VARIABLE} to this key in the host's environment")

    def forget(self, version: int) -> None:
        raise MasterKeyUnavailable(f"Change {KEY_VARIABLE} in the host's environment")


def configured_source() -> MasterKeySource:
    """The configured source, else env or file when their variable is set, else the OS keyring."""
    chosen = os.getenv(SOURCE_VARIABLE, "").strip().lower()
    key_file = os.getenv(KEY_FILE_VARIABLE, "").strip()
    if not chosen:
        chosen = "env" if os.getenv(KEY_VARIABLE) else "file" if key_file else "keyring"
    if chosen == "keyring":
        return KeyringSource()
    if chosen == "env":
        return EnvironmentSource()
    if chosen == "file":
        if not key_file:
            raise MasterKeyUnavailable(f"{SOURCE_VARIABLE}=file needs {KEY_FILE_VARIABLE}")
        return FileSource(Path(key_file).expanduser())
    raise MasterKeyUnavailable(f"{SOURCE_VARIABLE} must be keyring, file or env")

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clip_factory.features.credentials.crypto import new_master_key
from clip_factory.features.credentials.master_key import (
    EnvironmentSource,
    FileSource,
    KeyringSource,
    MasterKeyUnavailable,
    configured_source,
    decode_key,
    encode_key,
)


class MasterKeySourceTests(unittest.TestCase):
    def test_source_selection(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsInstance(configured_source(), KeyringSource)
        with patch.dict(
            os.environ, {"CLIPFARM_SECRETS_KEY": encode_key(new_master_key())}, clear=True
        ):
            self.assertIsInstance(configured_source(), EnvironmentSource)
        with patch.dict(os.environ, {"CLIPFARM_SECRETS_KEY_FILE": "key"}, clear=True):
            self.assertIsInstance(configured_source(), FileSource)
        with (
            patch.dict(os.environ, {"CLIPFARM_SECRETS_KEY_SOURCE": "file"}, clear=True),
            self.assertRaises(MasterKeyUnavailable),
        ):
            configured_source()
        with (
            patch.dict(os.environ, {"CLIPFARM_SECRETS_KEY_SOURCE": "vault"}, clear=True),
            self.assertRaises(MasterKeyUnavailable),
        ):
            configured_source()

    def test_keys_must_be_32_bytes_of_base64(self) -> None:
        key = new_master_key()
        self.assertEqual(decode_key(encode_key(key) + "\n"), key)
        for text in ("not base64!", encode_key(b"short")):
            with self.assertRaises(MasterKeyUnavailable):
                decode_key(text)

    def test_environment_source_reads_but_never_writes(self) -> None:
        key = new_master_key()
        with patch.dict(os.environ, {"CLIPFARM_SECRETS_KEY": encode_key(key)}):
            self.assertEqual(EnvironmentSource().load(1), key)
            with self.assertRaises(MasterKeyUnavailable):
                EnvironmentSource().save(2, new_master_key())

    def test_file_source_creates_once_and_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            source = FileSource(Path(folder) / "secrets" / "master.key")
            self.assertIsNone(source.load(1))
            key = new_master_key()
            source.save(1, key)
            self.assertEqual(source.load(1), key)
            with self.assertRaises(MasterKeyUnavailable):
                source.save(2, new_master_key())

    @unittest.skipIf(sys.platform == "win32", "POSIX permission bits")
    def test_file_source_refuses_a_file_other_users_can_read(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "master.key"
            path.write_text(encode_key(new_master_key()), encoding="ascii")
            path.chmod(0o644)
            with self.assertRaises(MasterKeyUnavailable):
                FileSource(path).load(1)


if __name__ == "__main__":
    unittest.main()

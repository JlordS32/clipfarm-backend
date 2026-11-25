import json
import unittest

from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.features.credentials import (
    SECRET_GROUPS,
    CheckOutcome,
    ManagedValue,
    SecretRefused,
    SecretService,
    SecretStore,
    SecretsUnavailable,
)
from clip_factory.features.credentials.crypto import (
    SecretDecryptionError,
    new_master_key,
    seal,
    unseal,
)
from clip_factory.features.credentials.master_key import MasterKeyUnavailable, encode_key

TWITCH = SECRET_GROUPS["twitch"]
CLIENT_ID = "abcdefghij0123456789abcdefghij"
CLIENT_SECRET = "s3cr3t-value-that-must-never-leak-0123"


class MemorySource:
    """A machine's key source, kept in memory so tests never touch the real OS keyring."""

    name = "keyring"

    def __init__(self, keys: dict[int, bytes] | None = None, *, writable: bool = True) -> None:
        self.keys = dict(keys or {})
        self.writable = writable

    def load(self, version: int) -> bytes | None:
        return self.keys.get(version)

    def save(self, version: int, key: bytes) -> None:
        if not self.writable:
            raise MasterKeyUnavailable("read-only source")
        self.keys[version] = key

    def forget(self, version: int) -> None:
        self.keys.pop(version, None)


def passing(values: dict[str, str]) -> CheckOutcome:
    return CheckOutcome(
        "Twitch accepted these credentials", {"app_token": ManagedValue("token-" + "x" * 20)}
    )


class SealTests(unittest.TestCase):
    def test_round_trip_and_name_binding(self) -> None:
        key = new_master_key()
        nonce, ciphertext = seal(key, "twitch.client_secret", CLIENT_SECRET)
        self.assertNotIn(CLIENT_SECRET.encode(), ciphertext)
        self.assertEqual(unseal(key, "twitch.client_secret", nonce, ciphertext), CLIENT_SECRET)
        with self.assertRaises(SecretDecryptionError):
            unseal(key, "twitch.client_id", nonce, ciphertext)
        with self.assertRaises(SecretDecryptionError):
            unseal(new_master_key(), "twitch.client_secret", nonce, ciphertext)

    def test_each_seal_uses_a_fresh_nonce(self) -> None:
        key = new_master_key()
        self.assertNotEqual(seal(key, "a.b", "same")[0], seal(key, "a.b", "same")[0])


@requires_postgres
class SecretStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("secrets_test")
        self.source = MemorySource()
        self.store = SecretStore(self.isolated.db, lambda: self.source)
        self.service = SecretService(self.store, {"twitch": passing})

    def tearDown(self) -> None:
        self.isolated.close()

    def save_twitch(self) -> None:
        self.service.save("twitch", {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET})

    def test_first_save_creates_the_key_and_stores_only_ciphertext(self) -> None:
        self.assertEqual(self.store.key_state()[0], "uninitialized")
        self.save_twitch()
        self.assertEqual(self.store.key_state()[0], "ready")
        self.assertIn(1, self.source.keys)
        self.assertEqual(
            self.store.read(TWITCH),
            {
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "app_token": "token-" + "x" * 20,
            },
        )
        with self.isolated.db.connection() as connection:
            dump = json.dumps(
                [
                    dict(row)
                    for row in connection.execute("SELECT * FROM stored_secrets").fetchall()
                ],
                default=lambda value: value.hex() if isinstance(value, bytes) else str(value),
            )
        self.assertNotIn(CLIENT_SECRET, dump)
        self.assertNotIn(CLIENT_SECRET.encode().hex(), dump)

    def test_summaries_show_status_but_never_secret_values(self) -> None:
        self.save_twitch()
        summary = next(item for item in self.store.summaries() if item["group"] == "twitch")
        rendered = json.dumps(summary, default=str)
        self.assertNotIn(CLIENT_SECRET, rendered)
        self.assertNotIn("token-" + "x" * 20, rendered)
        fields = {item["name"]: item for item in summary["fields"]}
        self.assertEqual(fields["client_id"]["value"], CLIENT_ID)
        self.assertEqual(fields["client_secret"]["last_four"], CLIENT_SECRET[-4:])
        self.assertNotIn("value", fields["client_secret"])
        self.assertTrue(summary["configured"])
        self.assertTrue(summary["check"]["ok"])

    def test_a_failed_check_stores_nothing(self) -> None:
        def refuse(values: dict[str, str]) -> CheckOutcome:
            raise SecretRefused("Twitch refused this client ID and secret")

        with self.assertRaises(SecretRefused):
            SecretService(self.store, {"twitch": refuse}).save(
                "twitch", {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}
            )
        self.assertFalse(next(item for item in self.store.summaries())["configured"])

    def test_one_field_can_be_replaced_and_bad_input_is_refused(self) -> None:
        self.save_twitch()
        self.service.save("twitch", {"client_secret": "a-new-secret-value-0123456789"})
        self.assertEqual(self.store.read(TWITCH)["client_id"], CLIENT_ID)
        with self.assertRaises(SecretRefused):
            self.service.save("twitch", {"client_secret": "has spaces in it"})
        with self.assertRaises(SecretRefused):
            self.service.save("twitch", {"api_key": "x"})
        with self.assertRaises(LookupError):
            self.service.save("myspace", {"key": "x"})

    def test_a_machine_without_the_key_or_with_another_key_cannot_read(self) -> None:
        self.save_twitch()
        elsewhere = SecretStore(self.isolated.db, lambda: MemorySource())
        self.assertEqual(elsewhere.key_state()[0], "locked")
        with self.assertRaises(SecretsUnavailable):
            elsewhere.read(TWITCH)
        stranger = SecretStore(self.isolated.db, lambda: MemorySource({1: new_master_key()}))
        self.assertEqual(stranger.key_state()[0], "mismatched")
        with self.assertRaises(SecretsUnavailable):
            stranger.save(TWITCH, {"client_id": "x"}, CheckOutcome("ok"))

    def test_importing_a_key_accepts_only_the_database_key(self) -> None:
        self.save_twitch()
        target = MemorySource()
        machine = SecretStore(self.isolated.db, lambda: target)
        with self.assertRaises(SecretsUnavailable):
            machine.import_key(encode_key(new_master_key()))
        machine.import_key(self.store.export_key() + "\n")
        self.assertEqual(machine.read(TWITCH)["client_secret"], CLIENT_SECRET)

    def test_rotation_re_encrypts_and_retires_the_old_key(self) -> None:
        self.save_twitch()
        old_key = self.source.keys[1]
        self.assertEqual(self.store.rotate_key(), 2)
        self.assertNotIn(1, self.source.keys)
        self.assertNotEqual(self.source.keys[2], old_key)
        self.assertEqual(self.store.read(TWITCH)["client_secret"], CLIENT_SECRET)
        stale = SecretStore(self.isolated.db, lambda: MemorySource({1: old_key}))
        self.assertEqual(stale.key_state()[0], "locked")

    def test_a_read_only_source_cannot_be_rotated(self) -> None:
        self.save_twitch()
        self.source.writable = False
        with self.assertRaises(SecretsUnavailable):
            self.store.rotate_key()
        self.assertEqual(self.store.read(TWITCH)["client_secret"], CLIENT_SECRET)

    def test_deleting_removes_the_group_including_managed_values(self) -> None:
        self.save_twitch()
        self.service.delete("twitch")
        self.assertEqual(self.store.read(TWITCH), {})
        with self.assertRaises(LookupError):
            self.service.delete("twitch")


if __name__ == "__main__":
    unittest.main()

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from clip_factory.infrastructure.database import Database

from .contracts import (
    LAST_FOUR_MINIMUM_LENGTH,
    SECRET_GROUPS,
    CheckOutcome,
    KeyState,
    ManagedValue,
    SecretGroup,
    SecretsUnavailable,
)
from .crypto import key_fingerprint, new_master_key, seal, unseal, value_fingerprint
from .master_key import (
    MasterKeySource,
    MasterKeyUnavailable,
    configured_source,
    decode_key,
    encode_key,
)

Row = dict[str, Any]
# Advisory lock namespace for secret writers, so one refresher runs per secret across machines.
_LOCK_NAMESPACE = 27_001


class SecretStore:
    """Encrypted credentials in PostgreSQL, readable only with this machine's copy of the master key."""

    def __init__(
        self, database: Database, source: Callable[[], MasterKeySource] | None = None
    ) -> None:
        self.db = database
        self._source_factory = source or configured_source

    # Master key

    def key_state(self) -> tuple[KeyState, str]:
        try:
            with self.db.connection() as connection:
                self._key(connection, create=False)
        except SecretsUnavailable as error:
            return error.state, str(error)
        return "ready", "Secrets key ready"

    def initialize(self) -> str:
        """Create the master key for a new database. Returns the source it was saved to."""
        with self.db.connection() as connection:
            if self._check_row(connection) is not None:
                raise SecretsUnavailable(
                    "ready", "This database already has a secrets key; import it instead"
                )
            self._key(connection, create=True)
        return self._source().name

    def export_key(self) -> str:
        with self.db.connection() as connection:
            _, key = self._key(connection, create=False)
        return encode_key(key)

    def import_key(self, text: str) -> str:
        """Save a key copied from another machine, only if it is the one this database was sealed with."""
        key = decode_key(text)
        with self.db.connection() as connection:
            check = self._check_row(connection)
            if check is None:
                raise SecretsUnavailable(
                    "uninitialized", "This database has no secrets key yet; run init instead"
                )
            if key_fingerprint(key) != check["fingerprint"]:
                raise SecretsUnavailable(
                    "mismatched", "This key does not match the database's secrets key"
                )
            source = self._source()
            try:
                source.save(check["key_version"], key)
            except MasterKeyUnavailable as error:
                raise SecretsUnavailable("unavailable", str(error)) from None
        return source.name

    def rotate_key(self) -> int:
        """Re-encrypt every secret under a new key. The new key is saved before the database moves to it."""
        source = self._source()
        with self.db.connection() as connection:
            version, old_key = self._key(connection, create=False, lock=True)
            new_version, new_key = version + 1, new_master_key()
            try:
                source.save(new_version, new_key)
            except MasterKeyUnavailable as error:
                raise SecretsUnavailable("unavailable", str(error)) from None
            rows = connection.execute(
                "SELECT name,nonce,ciphertext FROM stored_secrets FOR UPDATE"
            ).fetchall()
            for row in rows:
                value = unseal(old_key, row["name"], row["nonce"], row["ciphertext"])
                nonce, ciphertext = seal(new_key, row["name"], value)
                connection.execute(
                    "UPDATE stored_secrets SET nonce=%s,ciphertext=%s,key_version=%s,fingerprint=%s "
                    "WHERE name=%s",
                    (
                        nonce,
                        ciphertext,
                        new_version,
                        value_fingerprint(new_key, value),
                        row["name"],
                    ),
                )
            connection.execute(
                "UPDATE secrets_key_check SET key_version=%s,fingerprint=%s,rotated_at=now() WHERE id=1",
                (new_version, key_fingerprint(new_key)),
            )
        try:
            source.forget(version)
        except MasterKeyUnavailable:
            pass
        return new_version

    # Secrets

    def read(self, group: SecretGroup) -> dict[str, str]:
        """The group's stored values by field name, decrypted. Missing fields are absent."""
        with self.db.connection() as connection:
            _, key = self._key(connection, create=False)
            rows = connection.execute(
                "SELECT name,nonce,ciphertext FROM stored_secrets WHERE name = ANY(%s)",
                (group.stored_names(),),
            ).fetchall()
        prefix = group.name + "."
        return {
            row["name"].removeprefix(prefix): unseal(
                key, row["name"], row["nonce"], row["ciphertext"]
            )
            for row in rows
        }

    def expiry(self, group: SecretGroup, field_name: str) -> datetime | None:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT expires_at FROM stored_secrets WHERE name=%s",
                (group.stored_name(field_name),),
            ).fetchone()
        return row["expires_at"] if row else None

    def save(self, group: SecretGroup, values: dict[str, str], outcome: CheckOutcome) -> None:
        """Store a checked group in one transaction. Managed values from an earlier secret are replaced."""
        with self.db.connection() as connection:
            version, key = self._key(connection, create=True)
            for field_name, value in values.items():
                self._put(
                    connection, version, key, group.stored_name(field_name), value, None, outcome
                )
            connection.execute(
                "DELETE FROM stored_secrets WHERE name = ANY(%s)",
                (
                    [
                        group.stored_name(name)
                        for name in group.managed
                        if name not in outcome.managed
                    ],
                ),
            )
            for name, managed in outcome.managed.items():
                self._put(
                    connection,
                    version,
                    key,
                    group.stored_name(name),
                    managed.value,
                    managed.expires_at,
                    outcome,
                )

    def save_managed(self, group: SecretGroup, field_name: str, managed: ManagedValue) -> None:
        with self.db.connection() as connection:
            version, key = self._key(connection, create=False)
            self._put(
                connection,
                version,
                key,
                group.stored_name(field_name),
                managed.value,
                managed.expires_at,
                None,
            )

    def record_check(
        self, group: SecretGroup, outcome: CheckOutcome | None, refusal: str | None = None
    ) -> None:
        result = {
            "ok": refusal is None,
            "message": refusal or (outcome.message if outcome else ""),
        }
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE stored_secrets SET checked_at=now(),check_result=%s WHERE name = ANY(%s)",
                (Jsonb(result), [group.stored_name(name) for name in group.field_names()]),
            )

    def delete(self, group: SecretGroup) -> bool:
        with self.db.connection() as connection:
            deleted = connection.execute(
                "DELETE FROM stored_secrets WHERE name = ANY(%s)", (group.stored_names(),)
            ).rowcount
        return deleted > 0

    # Single values owned by another feature, such as one refresh token per connected channel. Their prefix is
    # never a credential group, so they stay out of the owner's credential summaries.

    def put_value(self, name: str, value: str, expires_at: datetime | None = None) -> None:
        self._owned_name(name)
        with self.db.connection() as connection:
            version, key = self._key(connection, create=True)
            self._put(connection, version, key, name, value, expires_at, None)

    def get_value(self, name: str) -> str | None:
        self._owned_name(name)
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT nonce,ciphertext FROM stored_secrets WHERE name=%s", (name,)
            ).fetchone()
            if row is None:
                return None
            _, key = self._key(connection, create=False)
        return unseal(key, name, row["nonce"], row["ciphertext"])

    def delete_values(self, names: list[str]) -> None:
        for name in names:
            self._owned_name(name)
        with self.db.connection() as connection:
            connection.execute("DELETE FROM stored_secrets WHERE name = ANY(%s)", (names,))

    @staticmethod
    def _owned_name(name: str) -> None:
        if name.partition(".")[0] in SECRET_GROUPS:
            raise ValueError("Owned values cannot use a credential group's name")

    @contextmanager
    def exclusive(self, group: SecretGroup, field_name: str) -> Iterator[None]:
        """Hold a cross-machine lock on one secret, so only one process refreshes it at a time."""
        with self.db.connection() as connection:
            connection.execute(
                "SELECT pg_advisory_xact_lock(%s, hashtext(%s))",
                (_LOCK_NAMESPACE, group.stored_name(field_name)),
            )
            yield

    def summaries(self) -> list[Row]:
        """What the owner may see: status, the last four characters of secrets, and plain non-secret values."""
        with self.db.connection() as connection:
            rows = {
                row["name"]: row
                for row in connection.execute(
                    "SELECT name,nonce,ciphertext,last_four,fingerprint,expires_at,checked_at,"
                    "check_result,updated_at FROM stored_secrets"
                ).fetchall()
            }
            try:
                _, key = self._key(connection, create=False)
            except SecretsUnavailable:
                key = None
        return [self._summary(group, rows, key) for group in SECRET_GROUPS.values()]

    # Internals

    def _summary(self, group: SecretGroup, rows: dict[str, Row], key: bytes | None) -> Row:
        fields = []
        for item in group.fields:
            row = rows.get(group.stored_name(item.name))
            shown: Row = {
                "name": item.name,
                "label": item.label,
                "secret": item.secret,
                "optional": item.optional,
                "configured": row is not None,
            }
            if row is not None:
                shown["last_four"] = row["last_four"] or None
                shown["fingerprint"] = row["fingerprint"]
                shown["updated_at"] = row["updated_at"]
                if key is not None and (not item.secret or item.optional):
                    value = unseal(key, row["name"], row["nonce"], row["ciphertext"])
                    if not item.secret:
                        shown["value"] = value
                    # An optional secret saved blank says so, rather than looking like a hidden value.
                    shown["empty"] = value == ""

            fields.append(shown)
        managed = []
        for name in group.managed:
            row = rows.get(group.stored_name(name))
            if row is None:
                continue
            entry: Row = {"name": name, "configured": True, "expires_at": row["expires_at"]}
            if name in group.public_managed and key is not None:
                entry["value"] = unseal(key, row["name"], row["nonce"], row["ciphertext"])
            managed.append(entry)
        first = rows.get(group.stored_name(group.fields[0].name))
        return {
            "group": group.name,
            "label": group.label,
            "configured": all(item["configured"] for item in fields),
            "fields": fields,
            "managed": managed,
            "checked_at": first["checked_at"] if first else None,
            "check": first["check_result"] if first else None,
        }

    def _put(
        self,
        connection: Connection[Row],
        version: int,
        key: bytes,
        name: str,
        value: str,
        expires_at: datetime | None,
        outcome: CheckOutcome | None,
    ) -> None:
        nonce, ciphertext = seal(key, name, value)
        last_four = value[-4:] if len(value) >= LAST_FOUR_MINIMUM_LENGTH else ""
        checked = Jsonb({"ok": True, "message": outcome.message}) if outcome else None
        connection.execute(
            "INSERT INTO stored_secrets(name,ciphertext,nonce,key_version,last_four,fingerprint,"
            "expires_at,checked_at,check_result) VALUES(%s,%s,%s,%s,%s,%s,%s,"
            "CASE WHEN %s::jsonb IS NULL THEN NULL ELSE now() END,%s) "
            "ON CONFLICT(name) DO UPDATE SET ciphertext=EXCLUDED.ciphertext,nonce=EXCLUDED.nonce,"
            "key_version=EXCLUDED.key_version,last_four=EXCLUDED.last_four,"
            "fingerprint=EXCLUDED.fingerprint,expires_at=EXCLUDED.expires_at,"
            "checked_at=COALESCE(EXCLUDED.checked_at,stored_secrets.checked_at),"
            "check_result=COALESCE(EXCLUDED.check_result,stored_secrets.check_result),"
            "updated_at=now()",
            (
                name,
                ciphertext,
                nonce,
                version,
                last_four,
                value_fingerprint(key, value),
                expires_at,
                checked,
                checked,
            ),
        )

    def _source(self) -> MasterKeySource:
        try:
            return self._source_factory()
        except MasterKeyUnavailable as error:
            raise SecretsUnavailable("unavailable", str(error)) from None

    @staticmethod
    def _check_row(connection: Connection[Row], lock: bool = False) -> Row | None:
        return connection.execute(
            "SELECT key_version,fingerprint FROM secrets_key_check WHERE id=1"
            + (" FOR UPDATE" if lock else "")
        ).fetchone()

    def _key(
        self, connection: Connection[Row], *, create: bool, lock: bool = False
    ) -> tuple[int, bytes]:
        """This machine's master key, verified against the database. Created on first use when allowed."""
        source = self._source()
        check = self._check_row(connection, lock)
        try:
            if check is None:
                if not create:
                    raise SecretsUnavailable("uninitialized", "No secrets have been saved yet")
                # Serialise first-time creation, so two machines cannot each create a different key.
                connection.execute("LOCK TABLE secrets_key_check IN EXCLUSIVE MODE")
                check = self._check_row(connection)
                if check is None:
                    # A key this machine already holds (say, for a recreated database) is reused.
                    existing = source.load(1)
                    key = existing or new_master_key()
                    if existing is None:
                        source.save(1, key)
                    connection.execute(
                        "INSERT INTO secrets_key_check(id,key_version,fingerprint) VALUES(1,1,%s)",
                        (key_fingerprint(key),),
                    )
                    return 1, key
            version = check["key_version"]
            loaded = source.load(version)
        except MasterKeyUnavailable as error:
            raise SecretsUnavailable("unavailable", str(error)) from None
        if loaded is None:
            raise SecretsUnavailable(
                "locked",
                "This machine has no secrets key. Copy it here with clipfarm secrets import-key",
            )
        if key_fingerprint(loaded) != check["fingerprint"]:
            raise SecretsUnavailable(
                "mismatched", "This machine's secrets key does not match the database"
            )
        return version, loaded

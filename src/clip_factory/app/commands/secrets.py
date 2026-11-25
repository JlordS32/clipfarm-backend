"""clipfarm secrets: the master key for stored credentials, and moving old .env values into the store."""

import argparse
import json
import logging
import os
import sys

from clip_factory.features.credentials import (
    SecretRefused,
    SecretService,
    SecretStore,
    SecretsUnavailable,
)
from clip_factory.features.providers import twitch_checker
from clip_factory.infrastructure.database import Database
from clip_factory.infrastructure.logging import log_event

logger = logging.getLogger(__name__)
# Variables from before the store. They are read only by import-env, and otherwise ignored.
LEGACY_TWITCH_VARIABLES = {
    "client_id": "CLIPFARM_TWITCH_CLIENT_ID",
    "client_secret": "CLIPFARM_TWITCH_CLIENT_SECRET",
}
IGNORED_VARIABLES = (*LEGACY_TWITCH_VARIABLES.values(), "CLIPFARM_TWITCH_APP_TOKEN")


def configure_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="secrets_action", required=True)
    actions.add_parser("status", help="Show whether this machine can read the stored secrets")
    actions.add_parser("init", help="Create the secrets key for a new database")
    export = actions.add_parser(
        "export-key", help="Print the secrets key, to copy to another machine"
    )
    export.add_argument("--yes", action="store_true", help="Confirm printing the key")
    actions.add_parser("import-key", help="Save a secrets key read from standard input")
    actions.add_parser("rotate-key", help="Re-encrypt every stored secret under a new key")
    actions.add_parser("import-env", help="Check and store credentials still set in .env")


def warn_ignored_environment() -> None:
    present = [name for name in IGNORED_VARIABLES if os.getenv(name)]
    if present:
        log_event(
            logger,
            logging.WARNING,
            "secrets.environment_ignored",
            variables=",".join(present),
            hint="run clipfarm secrets import-env, then remove them from .env",
        )


def run(args: argparse.Namespace, database: Database) -> None:
    store = SecretStore(database)
    try:
        result = _run(args, store)
    except (SecretsUnavailable, SecretRefused) as error:
        raise SystemExit(str(error)) from None
    if result is not None:
        print(json.dumps(result))


def _run(args: argparse.Namespace, store: SecretStore) -> object:
    action = args.secrets_action
    if action == "status":
        state, message = store.key_state()
        return {"key_state": state, "message": message}
    if action == "init":
        return {"key_source": store.initialize()}
    if action == "export-key":
        if not args.yes:
            raise SystemExit(
                "This prints the key that decrypts every stored secret. Re-run with --yes"
            )
        print(store.export_key())
        return None
    if action == "import-key":
        # Standard input, never an argument: arguments are visible in process lists and shell history.
        return {"key_source": store.import_key(sys.stdin.readline())}
    if action == "rotate-key":
        return {"key_version": store.rotate_key()}
    values = {
        name: os.getenv(variable, "").strip() for name, variable in LEGACY_TWITCH_VARIABLES.items()
    }
    if not all(values.values()):
        return {
            "imported": [],
            "message": "Set both CLIPFARM_TWITCH_CLIENT_ID and CLIPFARM_TWITCH_CLIENT_SECRET to import, "
            "or enter them in Night Studio Settings",
        }
    SecretService(store, {"twitch": twitch_checker()}).save("twitch", values)
    return {"imported": ["twitch"], "message": "Stored. Remove the Twitch lines from .env"}

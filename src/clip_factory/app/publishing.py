import hashlib
from collections.abc import Callable
from pathlib import Path

from clip_factory.app.settings import ServiceSettings
from clip_factory.features.credentials import (
    SECRET_GROUPS,
    CheckOutcome,
    SecretRefused,
    SecretStore,
    SecretsUnavailable,
)
from clip_factory.features.publishing import (
    ClientMode,
    OAuthClient,
    PublicationRunner,
    PublishingError,
    PublishingService,
    PublishingStore,
    YouTubePublisher,
)
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.infrastructure.database import Database

OWN_CLIENT = SECRET_GROUPS["youtube"]
# Enough of a digest to tell projects apart in quota counts without storing the client ID twice.
CLIENT_KEY_CHARACTERS = 12


def oauth_clients(
    settings: ServiceSettings, secrets: SecretStore
) -> Callable[[ClientMode], OAuthClient | None]:
    """ClipFarm's own Google project comes from the install's settings; a power user's from their saved keys."""

    def resolve(mode: ClientMode) -> OAuthClient | None:
        if mode == "clipfarm":
            if not settings.youtube_client_id or not settings.youtube_client_secret:
                return None
            return OAuthClient(
                settings.youtube_client_id, settings.youtube_client_secret, "clipfarm", "clipfarm"
            )
        try:
            values = secrets.read(OWN_CLIENT)
        except SecretsUnavailable:
            return None
        client_id, client_secret = values.get("client_id"), values.get("client_secret")
        if not client_id or not client_secret:
            return None
        digest = hashlib.sha256(client_id.encode()).hexdigest()[:CLIENT_KEY_CHARACTERS]
        return OAuthClient(client_id, client_secret, "own", f"own:{digest}")

    return resolve


def youtube_client_checker(
    publisher: YouTubePublisher,
) -> Callable[[dict[str, str]], CheckOutcome]:
    def check(values: dict[str, str]) -> CheckOutcome:
        try:
            publisher.check_client(values["client_id"], values["client_secret"])
        except PublishingError as error:
            raise SecretRefused(str(error)) from None
        return CheckOutcome("Google accepted this OAuth client")

    return check


def build_publishing_service(
    database: Database, settings: ServiceSettings, secrets: SecretStore, publisher: YouTubePublisher
) -> PublishingService:
    return PublishingService(
        PublishingStore(database),
        secrets,
        publisher,
        oauth_clients(settings, secrets),
        lambda: settings.publishing_daily_cap,
    )


def build_publication_runner(database: Database, settings: ServiceSettings) -> PublicationRunner:
    secrets = SecretStore(database)
    artifacts = FilesystemArtifactStore(settings.artifact_root, settings.storage_limit_bytes)

    def locate(artifact_id: str) -> Path | None:
        path = artifacts.path_for(artifact_id)
        return path if path.is_file() else None

    publisher = YouTubePublisher()
    service = build_publishing_service(database, settings, secrets, publisher)
    return PublicationRunner(
        PublishingStore(database),
        secrets,
        publisher,
        oauth_clients(settings, secrets),
        locate,
        settings.publishing_daily_cap,
        queue_automatic=service.queue_automatic,
    )

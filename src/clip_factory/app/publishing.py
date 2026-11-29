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
    FacebookPublisher,
    InstagramPublisher,
    MetaSignIn,
    OAuthClient,
    PublicationRunner,
    Publisher,
    PublishingError,
    PublishingService,
    PublishingStore,
    SignIn,
    TikTokPublisher,
    YouTubePublisher,
)
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.infrastructure.database import Database

OWN_CLIENT = SECRET_GROUPS["youtube"]
# Enough of a digest to tell projects apart in quota counts without storing the client ID twice.
CLIENT_KEY_CHARACTERS = 12
# Where each platform's app keys are saved, and the names of its ID and secret there.
APP_KEYS = {
    "tiktok": ("tiktok", "client_key", "client_secret"),
    "meta": ("meta", "app_id", "app_secret"),
    "facebook": ("meta", "app_id", "app_secret"),
    "instagram": ("meta", "app_id", "app_secret"),
}


def oauth_clients(
    settings: ServiceSettings, secrets: SecretStore
) -> Callable[[str, ClientMode], OAuthClient | None]:
    """ClipFarm's own Google project comes from the install's settings; every other app from the owner's keys."""

    def saved(group: str, id_field: str, secret_field: str) -> tuple[str, str] | None:
        try:
            values = secrets.read(SECRET_GROUPS[group])
        except SecretsUnavailable:
            return None
        client_id, client_secret = values.get(id_field), values.get(secret_field)
        return (client_id, client_secret) if client_id and client_secret else None

    def resolve(provider: str, mode: ClientMode) -> OAuthClient | None:
        if provider in APP_KEYS:
            keys = saved(*APP_KEYS[provider])
            # Each TikTok or Meta account is its own quota key, set when it connects.
            return OAuthClient(keys[0], keys[1], "own", APP_KEYS[provider][0]) if keys else None
        if mode == "clipfarm":
            if not settings.youtube_client_id or not settings.youtube_client_secret:
                return None
            return OAuthClient(
                settings.youtube_client_id, settings.youtube_client_secret, "clipfarm", "clipfarm"
            )
        keys = saved("youtube", "client_id", "client_secret")
        if keys is None:
            return None
        digest = hashlib.sha256(keys[0].encode()).hexdigest()[:CLIENT_KEY_CHARACTERS]
        return OAuthClient(keys[0], keys[1], "own", f"own:{digest}")

    return resolve


class Platforms:
    """One client per platform, shared by the API's sign-ins and checks and by the publisher process."""

    def __init__(self) -> None:
        self.youtube = YouTubePublisher()
        self.tiktok = TikTokPublisher()
        self.meta = MetaSignIn()
        self.publishers: dict[str, Publisher] = {
            "youtube": self.youtube,
            "tiktok": self.tiktok,
            "facebook": FacebookPublisher(),
            "instagram": InstagramPublisher(),
        }
        self.sign_ins: dict[str, SignIn] = {
            "youtube": self.youtube,
            "tiktok": self.tiktok,
            "meta": self.meta,
        }


def client_checker(
    sign_in: SignIn, id_field: str, secret_field: str, accepted: str
) -> Callable[[dict[str, str]], CheckOutcome]:
    def check(values: dict[str, str]) -> CheckOutcome:
        try:
            sign_in.check_client(values[id_field], values[secret_field])
        except PublishingError as error:
            raise SecretRefused(str(error)) from None
        return CheckOutcome(accepted)

    return check


def build_publishing_service(
    database: Database, settings: ServiceSettings, secrets: SecretStore, platforms: Platforms
) -> PublishingService:
    return PublishingService(
        PublishingStore(database),
        secrets,
        platforms.publishers,
        platforms.sign_ins,
        oauth_clients(settings, secrets),
        lambda: settings.publishing_daily_cap,
        channel_cap=lambda: settings.youtube_channel_daily_cap,
    )


def build_publication_runner(database: Database, settings: ServiceSettings) -> PublicationRunner:
    secrets = SecretStore(database)
    artifacts = FilesystemArtifactStore(settings.artifact_root, settings.storage_limit_bytes)

    def locate(artifact_id: str) -> Path | None:
        path = artifacts.path_for(artifact_id)
        return path if path.is_file() else None

    platforms = Platforms()
    service = build_publishing_service(database, settings, secrets, platforms)
    return PublicationRunner(
        PublishingStore(database),
        secrets,
        platforms.publishers,
        oauth_clients(settings, secrets),
        locate,
        settings.publishing_daily_cap,
        queue_automatic=service.queue_automatic,
        channel_cap=settings.youtube_channel_daily_cap,
    )

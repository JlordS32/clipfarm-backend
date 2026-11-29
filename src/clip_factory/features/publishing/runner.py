import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from clip_factory.features.credentials import SecretStore
from clip_factory.infrastructure.logging import log_event

from .contracts import (
    AccessToken,
    ChannelLimitReached,
    OAuthClient,
    OutcomeUnknown,
    Publisher,
    QuotaExceeded,
    ReconnectRequired,
    Refused,
    SessionExpired,
    Unavailable,
    VideoMetadata,
)
from .service import (
    DEFAULT_CHANNEL_CAP,
    ClientResolver,
    channel_caps,
    daily_caps,
    quota_day,
    refresh_secret,
    session_secret,
)
from .store import LeaseLost, PublishingStore, Row

# Chunks must be multiples of 256 KiB for YouTube's resumable protocol.
CHUNK_BYTES = 32 * 256 * 1024
LEASE_SECONDS = 600.0
PROCESSING_POLL = timedelta(seconds=30)
# YouTube does not say when a channel's own upload limit lifts; the channel tries again after this.
CHANNEL_LIMIT_RETRY = timedelta(hours=6)
# YouTube may sit on a video for a long time; after this the publication is settled with what it reports.
PROCESSING_PATIENCE = timedelta(hours=2)
RETRY_BASE_SECONDS = 30
RETRY_MAXIMUM_SECONDS = 30 * 60
MAXIMUM_ATTEMPTS = 10
TOKEN_MARGIN = timedelta(minutes=1)
# YouTube's reasons for refusing a finished upload, said for the owner.
_REJECTIONS = {
    "duplicate": "YouTube rejected it as a duplicate of another video",
    "copyright": "YouTube rejected it for copyright",
    "claim": "YouTube rejected it because of a copyright claim",
    "length": "YouTube rejected it as too long",
    "inappropriate": "YouTube rejected it as inappropriate",
    "termsOfUse": "YouTube rejected it under its terms of use",
    "deleted": "The video was deleted on YouTube",
    "uploadAborted": "YouTube stopped the upload",
    "codec": "YouTube could not read the video",
    "conversion": "YouTube could not process the video",
}
FileLocator = Callable[[str], Path | None]
logger = logging.getLogger(__name__)


class PublicationRunner:
    """Uploads one publication at a time. A crash never sends a second copy: the session is saved before any
    byte is sent, and an outcome it cannot prove is handed to the owner as unconfirmed."""

    def __init__(
        self,
        store: PublishingStore,
        secret_store: SecretStore,
        publishers: Mapping[str, Publisher],
        resolve_client: ClientResolver,
        locate_file: FileLocator,
        daily_cap: int,
        *,
        chunk_bytes: int = CHUNK_BYTES,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        queue_automatic: Callable[[], int] | None = None,
        channel_cap: int = DEFAULT_CHANNEL_CAP,
    ) -> None:
        self.channel_cap = channel_cap
        self.queue_automatic = queue_automatic
        self.store = store
        self.secrets = secret_store
        self.publishers = publishers
        self.resolve_client = resolve_client
        self.locate_file = locate_file
        self.daily_cap = daily_cap
        self.chunk_bytes = chunk_bytes
        self.clock = clock
        self._tokens: dict[int, AccessToken] = {}

    def run_once(self, worker_id: str) -> bool:
        # Clips approved for channels with auto-publish on join the queue before the next claim.
        if self.queue_automatic is not None:
            self.queue_automatic()
        now = self.clock()
        day_start, next_day = quota_day(now)
        claim = self.store.claim(
            worker_id,
            LEASE_SECONDS,
            day_start,
            daily_caps(self.daily_cap),
            channel_caps(self.channel_cap),
        )
        if claim is None:
            return False
        channel = self.store.channel(int(claim["channel_id"]))
        assert channel is not None
        publisher = self.publishers[channel["provider"]]
        try:
            client = self.resolve_client(channel["provider"], channel["client_mode"])
            if client is None:
                raise ReconnectRequired(f"This channel's {publisher.label} app is no longer set up")
            token = self._token(channel, client, publisher)
            if claim["state"] == "processing":
                self._check_processing(claim, token, publisher)
            else:
                self._upload(claim, token, publisher)
        except LeaseLost:
            log_event(logger, logging.WARNING, "publishing.lease.lost", publication=claim["id"])
        except ReconnectRequired:
            self._tokens.pop(int(channel["id"]), None)
            self.store.set_channel_state(int(channel["id"]), "reconnect_required")
            self.store.release(claim, self.clock())
        except ChannelLimitReached:
            # Only this channel is held back; other channels on the same project keep uploading.
            retry_at = now + CHANNEL_LIMIT_RETRY
            self.store.pause_channel(int(channel["id"]), retry_at, "channel_upload_limit")
            self.store.release(claim, retry_at)
        except QuotaExceeded:
            self.store.pause_project(channel["client_key"], next_day, "quota_exceeded")
            self.store.release(claim, next_day)
        except OutcomeUnknown as error:
            self.store.settle(
                claim,
                "unconfirmed",
                "publication_unconfirmed",
                error_code=error.code,
                error_message=str(error)[:500],
            )
        except Refused as error:
            self._fail(claim, error.code, str(error)[:500], publisher.label)
        except Unavailable as error:
            self._tokens.pop(int(channel["id"]), None)
            self._back_off(claim, error, publisher.label)
        except (KeyError, TypeError, ValueError) as error:
            # A platform answered in a shape it does not document; this is retried like an outage.
            log_event(
                logger, logging.WARNING, "publishing.answer.unexpected", reason=type(error).__name__
            )
            self._back_off(
                claim, Unavailable(f"{publisher.label} gave an unexpected answer"), publisher.label
            )
        return True

    # Uploading

    def _upload(self, claim: Row, token: str, publisher: Publisher) -> None:
        name = session_secret(int(claim["id"]))
        session = self.secrets.get_value(name)
        offset = 0
        if session is None and claim["final_chunk_sent"]:
            # The last bytes went out on a session that is gone, so a video may already exist.
            self._session_lost(claim, publisher.label)
            return
        # A session that already holds every byte finishes without the file, so it is asked first.
        if session is not None:
            try:
                progress = publisher.resume(token, session, int(claim["size_bytes"] or 0))
            except SessionExpired:
                self._session_lost(claim, publisher.label)
                return
            if progress.video_id:
                self._uploaded(claim, progress.video_id, int(claim["size_bytes"] or 0))
                return
            offset = progress.received_bytes
        path = self.locate_file(claim["artifact_id"])
        if path is None:
            raise Refused("The clip file is gone, so it cannot be uploaded")
        size = path.stat().st_size
        if session is None:
            metadata = VideoMetadata.model_validate(claim["metadata"])
            session = publisher.start_upload(token, size, metadata)
            # Saved before any byte is sent, so a crash resumes this session instead of starting a second video.
            self.secrets.put_value(name, session)
            self.store.update(
                claim,
                state="uploading",
                size_bytes=size,
                bytes_sent=0,
                final_chunk_sent=False,
                # Every new session spends a full upload of the project's daily quota.
                upload_started_at=self.clock(),
            )
            claim["final_chunk_sent"] = False
        while True:
            length = publisher.chunk_length(offset, size, self.chunk_bytes)
            final = offset + length >= size
            if final and not claim["final_chunk_sent"]:
                self.store.update(claim, final_chunk_sent=True)
                claim["final_chunk_sent"] = True
            try:
                progress = publisher.send_chunk(token, session, path, offset, length, size)
            except SessionExpired:
                self._session_lost(claim, publisher.label)
                return
            if progress.video_id:
                self._uploaded(claim, progress.video_id, size)
                return
            offset = progress.received_bytes
            # The platform still waits for bytes, so no video can exist yet. Progress clears earlier failed tries.
            self.store.update(claim, bytes_sent=offset, final_chunk_sent=False, attempts=0)
            claim["attempts"] = 0
            claim["final_chunk_sent"] = False
            self.store.extend(claim, LEASE_SECONDS)

    def _session_lost(self, claim: Row, label: str) -> None:
        # The publication moves on before its session is forgotten, so a crash between the two is harmless.
        if claim["final_chunk_sent"]:
            self.store.settle(
                claim,
                "unconfirmed",
                "publication_unconfirmed",
                error_code="session_expired",
                error_message=f"The upload ended without a clear answer from {label}",
            )
        else:
            # The platform never had every byte, so no video was made and a fresh session is safe.
            self.store.release(claim, self.clock(), bytes_sent=0)
        self.secrets.delete_values([session_secret(int(claim["id"]))])

    def _uploaded(self, claim: Row, video_id: str, size: int) -> None:
        now = self.clock()
        self.store.release(
            claim,
            now + PROCESSING_POLL,
            state="processing",
            video_id=video_id,
            bytes_sent=size,
            processing_since=now,
        )
        self.secrets.delete_values([session_secret(int(claim["id"]))])
        log_event(logger, logging.INFO, "publishing.uploaded", publication=claim["id"])

    # Processing

    def _check_processing(self, claim: Row, token: str, publisher: Publisher) -> None:
        status = publisher.status(token, claim["video_id"])
        label = publisher.label
        if status.failure:
            self.store.settle(
                claim,
                "failed",
                "publication_failed",
                error_code=f"{label.lower()}_{status.failure}"[:100],
                error_message=(
                    status.failure_message
                    or _REJECTIONS.get(status.failure)
                    or f"{label} did not accept the video"
                )[:500],
            )
            return
        waited = self.clock() - (claim["processing_since"] or self.clock())
        if not status.processed and waited < PROCESSING_PATIENCE:
            self.store.release(claim, self.clock() + PROCESSING_POLL)
            return
        if not status.found or status.published is False:
            self.store.settle(
                claim,
                "unconfirmed",
                "publication_unconfirmed",
                error_code="video_not_found" if not status.found else "not_published",
                error_message=(
                    f"{label} does not show this video"
                    if not status.found
                    else f"{label} had not published this video after two hours"
                ),
            )
            return
        requested = VideoMetadata.model_validate(claim["metadata"]).visibility
        self.store.settle(
            claim,
            "published",
            "publication_published",
            applied_privacy=status.privacy or None,
            # The platform kept it private whatever was asked for (a channel's own setting, for example).
            private_locked=requested != "private" and status.privacy == "private",
            published_at=self.clock(),
            video_id=status.video_id or claim["video_id"],
            public_url=status.url,
        )

    # Internals

    def _token(self, channel: Row, client: OAuthClient, publisher: Publisher) -> str:
        channel_id = int(channel["id"])
        cached = self._tokens.get(channel_id)
        if cached is not None and cached.expires_at - TOKEN_MARGIN > self.clock():
            return cached.value
        name = refresh_secret(channel_id)
        refresh = self.secrets.get_value(name)
        if refresh is None:
            raise ReconnectRequired("This channel needs to be connected again")
        token = publisher.access_token(client, refresh)
        # A rotated refresh token is saved at once: the old one no longer works.
        if token.refresh_token and token.refresh_token != refresh:
            self.secrets.put_value(name, token.refresh_token)
        self._tokens[channel_id] = token
        return token.value

    def _fail(
        self, claim: Row, code: str, message: str, label: str = "YouTube", **fields: object
    ) -> None:
        """Gives up on a publication. Once the last bytes went out a video may exist, so the owner is asked
        instead of a retry that could upload it twice."""
        if claim["final_chunk_sent"] and claim["state"] != "processing":
            self.store.settle(
                claim,
                "unconfirmed",
                "publication_unconfirmed",
                error_code=code,
                error_message=f"The upload ended without a clear answer from {label}",
                **fields,
            )
            return
        self.store.settle(
            claim, "failed", "publication_failed", error_code=code, error_message=message, **fields
        )

    def _back_off(self, claim: Row, error: Unavailable, label: str) -> None:
        attempts = int(claim["attempts"]) + 1
        if attempts >= MAXIMUM_ATTEMPTS:
            self._fail(
                claim,
                error.code,
                f"{label} could not be reached after several tries",
                label,
                attempts=attempts,
            )
            return
        delay = min(RETRY_BASE_SECONDS * 2 ** (attempts - 1), RETRY_MAXIMUM_SECONDS)
        self.store.release(
            claim,
            self.clock() + timedelta(seconds=delay),
            attempts=attempts,
            error_code=error.code,
            error_message=str(error)[:500],
        )

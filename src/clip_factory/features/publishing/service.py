import base64
import hashlib
import logging
import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from clip_factory.features.credentials import SecretStore
from clip_factory.infrastructure.logging import log_event

from .contracts import (
    DESCRIPTION_MAXIMUM,
    TAG_COUNT_MAXIMUM,
    TAG_MAXIMUM,
    TAGS_TOTAL_MAXIMUM,
    TITLE_MAXIMUM,
    ChannelDefaults,
    ClientMode,
    OAuthClient,
    Publisher,
    PublishingError,
    VideoMetadata,
)
from .store import PublishingStore, Row

# YouTube's daily quota resets at midnight Pacific time.
QUOTA_ZONE = ZoneInfo("America/Los_Angeles")
ATTEMPT_LIFETIME = timedelta(minutes=10)
UNCONFIRMED_SHOWN = 20
# How far ahead an upload may be scheduled, and how many approved clips auto-publish queues per pass.
SCHEDULE_HORIZON = timedelta(days=183)
AUTOMATIC_BATCH = 20
# YouTube ignores every hashtag in a description that has too many; three is its guidance.
HASHTAGS_SHOWN = 3
CALLBACK_PATH = "/oauth/youtube/callback"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
ClientResolver = Callable[[ClientMode], OAuthClient | None]
logger = logging.getLogger(__name__)


def quota_day(now: datetime) -> tuple[datetime, datetime]:
    """Start of the current quota day and of the next one."""
    local = now.astimezone(QUOTA_ZONE)
    start = datetime.combine(local.date(), time(), QUOTA_ZONE)
    following = datetime.combine(local.date() + timedelta(days=1), time(), QUOTA_ZONE)
    return start.astimezone(UTC), following.astimezone(UTC)


def refresh_secret(channel_id: int) -> str:
    return f"publishing.channel_{channel_id}_refresh"


def session_secret(publication_id: int) -> str:
    return f"publishing.publication_{publication_id}_session"


def verifier_secret(attempt_id: int) -> str:
    return f"publishing.attempt_{attempt_id}_verifier"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _owner_text(value: str) -> str:
    """Provenance shown inside a description, without characters YouTube refuses."""
    return value.replace("<", "").replace(">", "").strip()


def suggested_tags(candidates: list[object]) -> list[str]:
    """Tags in order of trust (the owner's defaults, the streamer, then the editor's), cleaned, without repeats
    and cut to YouTube's limits so the form never opens with tags it would refuse."""
    tags: list[str] = []
    seen: set[str] = set()
    total = 0
    for candidate in candidates:
        tag = " ".join(_owner_text(str(candidate)).replace("#", "").split())[:TAG_MAXIMUM]
        if not tag or tag.lower() in seen:
            continue
        # YouTube counts a tag with a space as if it were quoted.
        cost = len(tag) + (2 if " " in tag else 0) + (1 if tags else 0)
        if len(tags) == TAG_COUNT_MAXIMUM or total + cost > TAGS_TOTAL_MAXIMUM:
            break
        tags.append(tag)
        seen.add(tag.lower())
        total += cost
    return tags


def hashtag_line(hashtags: object) -> str:
    """Up to three hashtags as YouTube reads them: one word each, after a #. #Shorts is left to the template,
    which carries it by default, so it never appears twice."""
    words: list[str] = []
    for item in hashtags if isinstance(hashtags, list) else []:
        word = re.sub(r"[^\w]", "", str(item))
        if word and word.lower() not in {"shorts", *(existing.lower() for existing in words)}:
            words.append(word)
    return " ".join(f"#{word}" for word in words[:HASHTAGS_SHOWN])


def attribution(creator: str | None, original_url: str | None) -> str:
    who = _owner_text(creator or "") or "the original creator"
    line = f"Clip from {who}'s stream"
    return f"{line}: {_owner_text(original_url)}" if original_url else line


def validated_redirect(redirect_uri: str) -> str:
    """Google sends the sign-in back to Night Studio on this machine, never to another host."""
    parts = urlsplit(redirect_uri)
    if (
        parts.scheme != "http"
        or parts.hostname not in LOOPBACK_HOSTS
        or parts.path != CALLBACK_PATH
        or parts.query
        or parts.fragment
        or parts.username
    ):
        raise ValueError("Sign-in must return to Night Studio on this computer")
    return redirect_uri


class PublishingService:
    def __init__(
        self,
        store: PublishingStore,
        secret_store: SecretStore,
        publisher: Publisher,
        resolve_client: ClientResolver,
        daily_cap: Callable[[], int],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self.secrets = secret_store
        self.publisher = publisher
        self.resolve_client = resolve_client
        self.daily_cap = daily_cap
        self.clock = clock

    # Channels

    def overview(self) -> dict[str, Any]:
        start, resets_at = quota_day(self.clock())
        return {
            "clients": {
                mode: self.resolve_client(mode) is not None for mode in ("clipfarm", "own")
            },
            "daily_cap": self.daily_cap(),
            "resets_at": resets_at,
            "channels": self.store.channels(start),
            "unconfirmed": self.store.unconfirmed(UNCONFIRMED_SHOWN),
        }

    def connect(self, client_mode: ClientMode, redirect_uri: str) -> dict[str, str]:
        client = self._client(client_mode)
        redirect = validated_redirect(redirect_uri)
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        expires_at = self.clock() + ATTEMPT_LIFETIME
        attempt, purged = self.store.create_attempt(
            _digest(state), client_mode, redirect, expires_at
        )
        if purged:
            self.secrets.delete_values([verifier_secret(item) for item in purged])
        self.secrets.put_value(verifier_secret(attempt), verifier, expires_at)
        return {"url": self.publisher.connect_url(client, redirect, state, challenge)}

    def complete(self, code: str, state: str) -> Row:
        attempt = self.store.take_attempt(_digest(state))
        if attempt is None:
            raise ValueError("This sign-in expired or was already used. Connect again")
        name = verifier_secret(int(attempt["id"]))
        verifier = self.secrets.get_value(name)
        self.secrets.delete_values([name])
        if verifier is None:
            raise ValueError("This sign-in expired or was already used. Connect again")
        client = self._client(attempt["client_mode"])
        try:
            channel = self.publisher.complete(client, attempt["redirect_uri"], code, verifier)
        except PublishingError as error:
            raise ValueError(str(error)) from None
        row = self.store.save_channel(channel, client)
        self.secrets.put_value(refresh_secret(int(row["id"])), channel.refresh_token)
        log_event(logger, logging.INFO, "publishing.channel.connected", channel=row["id"])
        return row

    def update_channel(
        self,
        channel_id: int,
        defaults: ChannelDefaults | None,
        profile_ids: list[str] | None,
        auto_publish: bool | None = None,
    ) -> Row:
        self.store.update_channel(channel_id, defaults, profile_ids, auto_publish)
        return self._channel(channel_id)

    def disconnect(self, channel_id: int) -> Row:
        self._channel(channel_id)
        name = refresh_secret(channel_id)
        token = self.secrets.get_value(name)
        if token is not None:
            try:
                self.publisher.revoke(token)
            except PublishingError as error:
                # The local copy is deleted either way; Google forgets an unused token by itself.
                log_event(logger, logging.WARNING, "publishing.revoke.failed", reason=error.code)
        self.secrets.delete_values([name])
        self.store.disconnect(channel_id)
        return self._channel(channel_id)

    # Publications

    def draft(self, run_id: str) -> dict[str, Any]:
        """What the Publish panel starts from: the approved revision, a proposed channel and its metadata."""
        source = self._source(run_id)
        channels = [
            channel
            for channel in self.store.channels(quota_day(self.clock())[0])
            if channel["state"] != "disconnected"
        ]
        routed = self.store.routed_channel(source["profile_id"])
        title = (source["title"] or "").strip()[:TITLE_MAXIMUM] or "Clip"
        credit = attribution(source["creator"], source["original_url"])
        drafts = []
        for channel in channels:
            defaults = ChannelDefaults.model_validate(channel["defaults"] or {})
            body = self._description(defaults.description_template, source)
            drafts.append(
                {
                    "channel_id": channel["id"],
                    "metadata": {
                        "title": _owner_text(title),
                        # The credit is part of the description the owner edits, never added after they submit.
                        "description": f"{body}\n\n{credit}" if body else credit,
                        "tags": suggested_tags(
                            [*defaults.tags, source["streamer"] or "", *source["tags"]]
                        ),
                        "visibility": defaults.visibility,
                    },
                }
            )
        published = self.store.publications_for_run(run_id)
        return {
            "run_id": run_id,
            "revision_id": source["revision_id"],
            "suggested_channel_id": routed,
            "attribution": credit,
            "drafts": drafts,
            "channel_ids_used": sorted(
                {
                    row["channel_id"]
                    for row in published
                    if row["revision_id"] == source["revision_id"] and row["state"] != "cancelled"
                }
            ),
        }

    def queue(
        self,
        *,
        run_id: str,
        revision_id: int,
        channel_id: int,
        metadata: dict[str, Any],
        idempotency_key: str,
        allow_other_channel: bool,
        publish_at: datetime | None = None,
    ) -> Row:
        source = self._source(run_id)
        now = self.clock()
        if publish_at is not None and not now <= publish_at <= now + SCHEDULE_HORIZON:
            raise ValueError("Choose a time from now up to six months ahead")
        if source["revision_id"] != revision_id:
            raise ValueError("Only the approved version of a clip can be published")
        channel = self._channel(channel_id)
        if channel["state"] == "disconnected":
            raise ValueError("Connect this channel again before publishing to it")
        if not allow_other_channel and self.store.other_channels(revision_id, channel_id):
            raise ValueError("This clip is already going to another channel")
        try:
            # Sent exactly as the owner left it: YouTube's policies forbid adding text after they submit.
            final = VideoMetadata.model_validate(metadata)
        except ValidationError as error:
            first = error.errors()[0]
            raise ValueError(
                str(first.get("msg", "Invalid details")).removeprefix("Value error, ")
            ) from None
        return self.store.queue(
            source=source,
            channel_id=channel_id,
            idempotency_key=f"{idempotency_key}:{run_id}:{channel_id}",
            metadata=final.model_dump(mode="json"),
            scheduled_for=publish_at,
        )

    def reschedule(self, publication_id: int, publish_at: datetime | None) -> Row:
        """Move a queued upload to another time, or to now, before it starts sending."""
        now = self.clock()
        if publish_at is not None and not now <= publish_at <= now + SCHEDULE_HORIZON:
            raise ValueError("Choose a time from now up to six months ahead")
        found = self.store.publication(publication_id)
        if found is not None and found["upload_started_at"] is not None:
            raise ValueError("This upload has already started")
        return self.store.owner_action(
            publication_id,
            ("queued",),
            scheduled_for=publish_at,
            available_at=publish_at or now,
        )

    def queue_automatic(self, limit: int = AUTOMATIC_BATCH) -> int:
        """Queue approved clips for channels with auto-publish on, with each channel's suggested details."""
        queued = 0
        for candidate in self.store.automatic_candidates(limit):
            try:
                draft = self.draft(candidate["run_id"])
                metadata = next(
                    item["metadata"]
                    for item in draft["drafts"]
                    if item["channel_id"] == candidate["channel_id"]
                )
                self.queue(
                    run_id=candidate["run_id"],
                    revision_id=candidate["revision_id"],
                    channel_id=candidate["channel_id"],
                    metadata=metadata,
                    idempotency_key=f"auto:{candidate['revision_id']}",
                    allow_other_channel=False,
                )
                queued += 1
            except (LookupError, ValueError, StopIteration) as error:
                log_event(
                    logger,
                    logging.WARNING,
                    "publishing.auto.skipped",
                    run=candidate["run_id"],
                    reason=error,
                )
        return queued

    def publications(self, run_id: str) -> list[Row]:
        return self.store.publications_for_run(run_id)

    def retry(self, publication_id: int) -> Row:
        # A failed upload made no usable video, so a retry is a fresh upload on a new session.
        found = self.store.publication(publication_id)
        if found is not None and found["final_chunk_sent"] and found["video_id"] is None:
            raise ValueError("This upload may already be on YouTube. Check your channel first")
        row = self.store.owner_action(
            publication_id,
            ("failed",),
            state="queued",
            attempts=0,
            bytes_sent=0,
            final_chunk_sent=False,
            video_id=None,
            processing_since=None,
            upload_started_at=None,
            available_at=self.clock(),
            error_code=None,
            error_message=None,
        )
        # Forgotten only once the publication is known to have moved, so a refused retry keeps a live session.
        self.secrets.delete_values([session_secret(publication_id)])
        return row

    def cancel(self, publication_id: int) -> Row:
        # Only an upload that has not started sending, or one that failed, can be called off.
        return self.store.owner_action(publication_id, ("queued", "failed"), state="cancelled")

    def confirm(self, publication_id: int, published: bool, video_id: str | None) -> Row:
        """The owner resolves an upload whose outcome ClipFarm could not prove, after checking the channel."""
        if published:
            return self.store.owner_action(
                publication_id,
                ("unconfirmed",),
                state="published",
                video_id=video_id,
                published_at=self.clock(),
                error_code=None,
                error_message=None,
            )
        row = self.store.owner_action(
            publication_id,
            ("unconfirmed",),
            state="queued",
            attempts=0,
            bytes_sent=0,
            final_chunk_sent=False,
            video_id=None,
            processing_since=None,
            upload_started_at=None,
            available_at=self.clock(),
            error_code=None,
            error_message=None,
        )
        self.secrets.delete_values([session_secret(publication_id)])
        return row

    # Internals

    def _client(self, mode: ClientMode) -> OAuthClient:
        client = self.resolve_client(mode)
        if client is None:
            raise ValueError(
                "ClipFarm's YouTube sign-in is not set up on this install"
                if mode == "clipfarm"
                else "Add your Google project's OAuth client under Keys first"
            )
        return client

    def _channel(self, channel_id: int) -> Row:
        channel = self.store.channel(channel_id)
        if channel is None:
            raise LookupError("Channel not found")
        return channel

    def _source(self, run_id: str) -> Row:
        source = self.store.publish_source(run_id)
        if source is None:
            raise LookupError("Clip not found")
        if source["revision_id"] is None:
            raise ValueError("Approve this clip before publishing it")
        return source

    @staticmethod
    def _description(template: str, source: Row) -> str:
        title = _owner_text(source["title"] or "")
        values = {
            # A clip made without the editor has no caption, so its title stands in.
            "caption": _owner_text(source["caption"] or "") or title,
            "hashtags": hashtag_line(source["hashtags"]),
            "title": title,
            "creator": _owner_text(source["creator"] or ""),
            "source_url": _owner_text(source["original_url"] or ""),
        }
        text = template
        for name, value in values.items():
            text = text.replace("{" + name + "}", value)
        # Placeholders that came out empty leave no run of blank lines behind.
        text = re.sub(r"\n{3,}", "\n\n", _owner_text(text))
        return text.strip()[: DESCRIPTION_MAXIMUM // 2]

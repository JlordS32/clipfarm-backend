import hashlib
import logging
import re
import secrets
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, time, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from clip_factory.features.credentials import SecretStore
from clip_factory.infrastructure.logging import log_event

from .contracts import (
    DESCRIPTION_MAXIMUM,
    PROVIDER_LABELS,
    TAG_COUNT_MAXIMUM,
    TAG_MAXIMUM,
    TAGS_TOTAL_MAXIMUM,
    TITLE_MAXIMUM,
    ChannelDefaults,
    ClientMode,
    OAuthClient,
    Publisher,
    PublishingError,
    SignIn,
    SignInProvider,
    VideoMetadata,
    Visibility,
)
from .store import PublishingStore, Row

# YouTube's daily quota resets at midnight Pacific time.
QUOTA_ZONE = ZoneInfo("America/Los_Angeles")
ATTEMPT_LIFETIME = timedelta(minutes=10)
UNCONFIRMED_SHOWN = 20
# How far ahead an upload may be scheduled, and how many approved clips auto-publish queues per pass.
SCHEDULE_HORIZON = timedelta(days=183)
AUTOMATIC_BATCH = 20
PUBLICATION_PAGE = 50
# YouTube ignores every hashtag in a description that has too many; three is its guidance.
HASHTAGS_SHOWN = 3
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# Which app a channel signs in with: its platform and, for YouTube, ClipFarm's project or the owner's own.
ClientResolver = Callable[[str, ClientMode], OAuthClient | None]
# Posts a day each account may make through the API: Facebook's 30 Reels per Page, the lower of Instagram's two
# published figures, and a margin under TikTok's anti-spam limit. YouTube's cap is the project's, from settings.
PROVIDER_DAILY_CAPS = {"tiktok": 15, "instagram": 50, "facebook": 30}
# YouTube limits each channel's uploads too, lower for new or unverified channels and without saying how far;
# ten in 24 hours is where a new channel was refused on 29 November 2026.
DEFAULT_CHANNEL_CAP = 10
# TikTok, Instagram and Facebook take the description as the caption, up to 2,200 characters.
CAPTION_MAXIMUM = 2200
# What each platform can show a post as. TikTok's "unlisted" is friends only; Meta's Reels are always public.
PLATFORM_VISIBILITY: dict[str, tuple[Visibility, ...]] = {
    "youtube": ("private", "unlisted", "public"),
    "tiktok": ("private", "unlisted", "public"),
    "facebook": ("public",),
    "instagram": ("public",),
}
# Before TikTok's audit of the owner's app, only "Only me" posts are accepted.
DEFAULT_VISIBILITY: dict[str, Visibility] = {
    "youtube": "private",
    "tiktok": "private",
    "facebook": "public",
    "instagram": "public",
}
# #Shorts only means something on YouTube.
CAPTION_TEMPLATE = "{caption}\n\n{hashtags}"
# The link a pasted post must point at, when the owner confirms an upload by hand.
PLATFORM_HOSTS = {
    "tiktok": ("tiktok.com",),
    "facebook": ("facebook.com", "fb.watch"),
    "instagram": ("instagram.com",),
}
# The 11-character ID inside any YouTube video link the owner might paste.
VIDEO_ID = re.compile(r"(?:v=|youtu\.be/|shorts/|^)([A-Za-z0-9_-]{11})(?:[?&#/]|$)")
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


def channel_caps(youtube_cap: int) -> dict[str, int]:
    return {"youtube": youtube_cap}


def daily_caps(youtube_cap: int) -> dict[str, int]:
    return {**PROVIDER_DAILY_CAPS, "youtube": youtube_cap}


def validated_redirect(redirect_uri: str, provider: str = "youtube") -> str:
    """The platform sends the sign-in back to Night Studio on this machine, never to another host."""
    parts = urlsplit(redirect_uri)
    if (
        parts.scheme != "http"
        or parts.hostname not in LOOPBACK_HOSTS
        or parts.path != f"/oauth/{provider}/callback"
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ValueError("Sign-in must return to Night Studio on this computer")
    return redirect_uri


class PublishingService:
    def __init__(
        self,
        store: PublishingStore,
        secret_store: SecretStore,
        publishers: Mapping[str, Publisher],
        sign_ins: Mapping[str, SignIn],
        resolve_client: ClientResolver,
        daily_cap: Callable[[], int],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        channel_cap: Callable[[], int] = lambda: DEFAULT_CHANNEL_CAP,
    ) -> None:
        self.channel_cap = channel_cap
        self.store = store
        self.secrets = secret_store
        self.publishers = publishers
        self.sign_ins = sign_ins
        self.resolve_client = resolve_client
        self.daily_cap = daily_cap
        self.clock = clock

    # Channels

    def overview(self) -> dict[str, Any]:
        start, resets_at = quota_day(self.clock())
        return {
            "clients": {
                mode: self.resolve_client("youtube", mode) is not None
                for mode in ("clipfarm", "own")
            },
            # Whether the owner's TikTok and Meta apps are saved, so Night Studio offers their sign-ins.
            "platforms": {
                provider: self.resolve_client(provider, "own") is not None
                for provider in ("tiktok", "meta")
            },
            "daily_cap": self.daily_cap(),
            "daily_caps": daily_caps(self.daily_cap()),
            # Uploads each YouTube channel may start in any 24 hours, under YouTube's own per-channel limit.
            "channel_caps": channel_caps(self.channel_cap()),
            "resets_at": resets_at,
            "channels": self.store.channels(start),
            "unconfirmed": self.store.unconfirmed(UNCONFIRMED_SHOWN),
        }

    def connect(
        self, client_mode: ClientMode, redirect_uri: str, provider: SignInProvider = "youtube"
    ) -> dict[str, str]:
        # Only YouTube has ClipFarm's own app; TikTok and Meta always use the owner's.
        mode: ClientMode = client_mode if provider == "youtube" else "own"
        client = self._client(provider, mode)
        redirect = validated_redirect(redirect_uri, provider)
        state = secrets.token_urlsafe(32)
        # PKCE for every platform that takes it; each derives its own challenge from the verifier.
        verifier = secrets.token_urlsafe(64)
        expires_at = self.clock() + ATTEMPT_LIFETIME
        attempt, purged = self.store.create_attempt(
            _digest(state), mode, redirect, expires_at, provider
        )
        if purged:
            self.secrets.delete_values([verifier_secret(item) for item in purged])
        self.secrets.put_value(verifier_secret(attempt), verifier, expires_at)
        return {"url": self.sign_ins[provider].connect_url(client, redirect, state, verifier)}

    def complete(self, code: str, state: str) -> dict[str, Any]:
        attempt = self.store.take_attempt(_digest(state))
        if attempt is None:
            raise ValueError("This sign-in expired or was already used. Connect again")
        name = verifier_secret(int(attempt["id"]))
        verifier = self.secrets.get_value(name)
        self.secrets.delete_values([name])
        if verifier is None:
            raise ValueError("This sign-in expired or was already used. Connect again")
        provider = attempt["provider"]
        client = self._client(provider, attempt["client_mode"])
        try:
            connected = self.sign_ins[provider].complete(
                client, attempt["redirect_uri"], code, verifier
            )
        except PublishingError as error:
            raise ValueError(str(error)) from None
        except (KeyError, TypeError, ValueError):
            raise ValueError(
                f"{PROVIDER_LABELS[provider]} gave an unexpected answer. Try connecting again"
            ) from None
        rows = []
        for channel in connected:
            # A YouTube project's quota is shared by its channels; every other account has its own limits.
            key = (
                client.key
                if channel.provider == "youtube"
                else f"{channel.provider}:{_digest(channel.channel_id)[:12]}"
            )
            row = self.store.save_channel(channel, client.mode, key)
            self.secrets.put_value(refresh_secret(int(row["id"])), channel.refresh_token)
            log_event(logger, logging.INFO, "publishing.channel.connected", channel=row["id"])
            rows.append(row)
        return {"channels": rows}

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
        channel = self._channel(channel_id)
        name = refresh_secret(channel_id)
        token = self.secrets.get_value(name)
        client = self.resolve_client(channel["provider"], channel["client_mode"])
        if token is not None and client is not None:
            try:
                self.publishers[channel["provider"]].revoke(client, token)
            except PublishingError as error:
                # The local copy is deleted either way; the platform forgets an unused token by itself.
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
            provider = channel["provider"]
            saved = channel["defaults"] or {}
            defaults = ChannelDefaults.model_validate(saved)
            youtube = provider == "youtube"
            # A channel's own saved template and visibility win; otherwise each platform starts from its own.
            template = saved.get("description_template") or (
                defaults.description_template if youtube else CAPTION_TEMPLATE
            )
            visibility = saved.get("visibility") or DEFAULT_VISIBILITY[provider]
            if visibility not in PLATFORM_VISIBILITY[provider]:
                visibility = DEFAULT_VISIBILITY[provider]
            body = self._description(template, source)
            if not youtube:
                # The credit line must survive the caption limit, so the body gives way.
                body = body[: max(0, CAPTION_MAXIMUM - len(credit) - 2)].rstrip()
            description = f"{body}\n\n{credit}" if body else credit
            drafts.append(
                {
                    "channel_id": channel["id"],
                    "provider": provider,
                    "visibility_options": list(PLATFORM_VISIBILITY[provider]),
                    "metadata": {
                        "title": _owner_text(title),
                        # The credit is part of the description the owner edits, never added after they submit.
                        "description": description if youtube else description[:CAPTION_MAXIMUM],
                        "tags": suggested_tags(
                            [*defaults.tags, source["streamer"] or "", *source["tags"]]
                        )
                        if youtube
                        else [],
                        "visibility": visibility,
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
        provider = channel["provider"]
        label = PROVIDER_LABELS[provider]
        if final.visibility not in PLATFORM_VISIBILITY[provider]:
            raise ValueError(f"{label} doesn't offer this visibility")
        if provider != "youtube":
            if len(final.description) > CAPTION_MAXIMUM:
                raise ValueError(f"Keep the caption to {CAPTION_MAXIMUM} characters for {label}")
            # Only YouTube takes tags; elsewhere they would be dropped silently.
            final = final.model_copy(update={"tags": ()})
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

    def all_publications(
        self,
        states: list[str] | None = None,
        provider: str | None = None,
        channel_id: int | None = None,
        limit: int = PUBLICATION_PAGE,
        before_id: int | None = None,
    ) -> list[Row]:
        return self.store.all_publications(states, provider, channel_id, limit, before_id)

    def publication_counts(self) -> dict[str, int]:
        return self.store.publication_counts()

    def retry(self, publication_id: int) -> Row:
        # A failed upload made no usable video, so a retry is a fresh upload on a new session.
        found = self.store.publication(publication_id)
        if found is not None and found["final_chunk_sent"] and found["video_id"] is None:
            label = PROVIDER_LABELS[self._channel(int(found["channel_id"]))["provider"]]
            raise ValueError(f"This upload may already be on {label}. Check your channel first")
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

    def confirm(self, publication_id: int, published: bool, video_url: str | None) -> Row:
        """The owner resolves an upload whose outcome ClipFarm could not prove, after checking the channel."""
        if published:
            video_id, public_url = self._pasted_post(publication_id, video_url)
            return self.store.owner_action(
                publication_id,
                ("unconfirmed",),
                state="published",
                video_id=video_id,
                public_url=public_url,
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

    def _pasted_post(
        self, publication_id: int, video_url: str | None
    ) -> tuple[str | None, str | None]:
        """The post the owner found, from its link: a YouTube video ID, or another platform's page."""
        if not video_url:
            return None, None
        found = self.store.publication(publication_id)
        if found is None:
            raise LookupError("Publication not found")
        provider = self._channel(int(found["channel_id"]))["provider"]
        link = video_url.strip()
        if provider == "youtube":
            match = VIDEO_ID.search(link)
            if match is None:
                raise ValueError("Paste the link of the Short on YouTube")
            return match.group(1), None
        parts = urlsplit(link)
        host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
        if parts.scheme != "https" or not any(
            host == allowed or host.endswith(f".{allowed}") for allowed in PLATFORM_HOSTS[provider]
        ):
            raise ValueError(f"Paste the link of the post on {PROVIDER_LABELS[provider]}")
        return None, link[:500]

    def _client(self, provider: str, mode: ClientMode) -> OAuthClient:
        client = self.resolve_client(provider, mode)
        if client is None:
            if provider == "youtube":
                raise ValueError(
                    "ClipFarm's YouTube sign-in is not set up on this install"
                    if mode == "clipfarm"
                    else "Add your Google project's OAuth client under Keys first"
                )
            raise ValueError(
                f"Add your {PROVIDER_LABELS[provider]} app's keys in Settings → Publishing first"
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

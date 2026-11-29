"""Facebook Pages and their linked Instagram professional accounts, over Facebook Login and the Graph API's
resumable Reels uploads, so every request can be stubbed."""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx2 as httpx

from clip_factory.infrastructure.logging import log_event

from .contracts import (
    AccessToken,
    ConnectedChannel,
    OAuthClient,
    OutcomeUnknown,
    PublishingError,
    QuotaExceeded,
    ReconnectRequired,
    Refused,
    SessionExpired,
    Unavailable,
    UploadProgress,
    VideoMetadata,
    VideoStatus,
)
from .platform_http import CHUNK_TIMEOUT_SECONDS, PlatformHttp, TokenRejected, json_body

GRAPH_VERSION = "v27.0"
DIALOG_URL = f"https://www.facebook.com/{GRAPH_VERSION}/dialog/oauth"
GRAPH_URL = f"https://graph.facebook.com/{GRAPH_VERSION}"
UPLOAD_HOST = "https://rupload.facebook.com"
SCOPES = (
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_posts",
    "instagram_basic",
    "instagram_content_publish",
    "business_management",
)
# A Page token made from a long-lived user token does not expire; this only keeps it cached a while.
TOKEN_CACHE = timedelta(days=1)
PAGE_LIMIT = 100
# Graph error codes: an expired or revoked token, a missing permission, and the throttles.
TOKEN_INVALID = 190
PERMISSION_CODES = {10, 200, 3}
RATE_CODES = {4, 17, 32, 613, 80001, 80002}
# Instagram's "publishing limit reached" subcode.
PUBLISH_LIMIT_SUBCODE = 2207042
logger = logging.getLogger(__name__)


def _error(body: dict[str, Any]) -> dict[str, Any]:
    error = body.get("error")
    return error if isinstance(error, dict) else {}


def _raise_for(response: httpx.Response, action: str, label: str) -> dict[str, Any]:
    """The answer's body, or the error the queue acts on."""
    body = json_body(response)
    if response.is_success and not _error(body):
        return body
    error = _error(body)
    code, subcode = error.get("code"), error.get("error_subcode")
    log_event(
        logger,
        logging.WARNING,
        "publishing.meta.refused",
        platform=label,
        action=action,
        status=response.status_code,
        code=code,
        subcode=subcode,
    )
    if subcode == PUBLISH_LIMIT_SUBCODE:
        raise QuotaExceeded(f"{label}'s posting limit for this account has been reached")
    if response.status_code >= 500 or code in RATE_CODES or error.get("is_transient"):
        raise Unavailable(f"{label} is busy right now")
    if code == TOKEN_INVALID:
        raise ReconnectRequired(f"This {label} account needs to be connected again")
    if code in PERMISSION_CODES:
        raise ReconnectRequired(f"Connect Meta again and allow ClipFarm to post to {label}")
    if response.status_code == 401:
        raise TokenRejected(f"{label} asked to sign in again")
    # Meta's own message says what was wrong with the video (length, size, aspect ratio).
    message = str(error.get("error_user_msg") or error.get("message") or "").strip()
    raise Refused(f"{label} refused to {action}" + (f": {message}"[:300] if message else ""))


class MetaSignIn(PlatformHttp):
    """One Facebook Login connects each Page the owner chose and the Instagram account linked to it."""

    label = "Meta"

    def connect_url(self, client: OAuthClient, redirect_uri: str, state: str, verifier: str) -> str:
        query = {
            "client_id": client.client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "response_type": "code",
            "scope": ",".join(SCOPES),
        }
        return f"{DIALOG_URL}?{urlencode(query)}"

    def complete(
        self, client: OAuthClient, redirect_uri: str, code: str, verifier: str
    ) -> list[ConnectedChannel]:
        short = self._send(
            "GET",
            f"{GRAPH_URL}/oauth/access_token",
            "finish signing in",
            params={
                "client_id": client.client_id,
                "client_secret": client.client_secret,
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )
        if short.status_code == 400:
            raise Refused("Meta did not accept this sign-in. Try connecting again")
        user_token = str(_raise_for(short, "finish signing in", "Meta")["access_token"])
        # Page tokens made from a long-lived user token never expire, so the runner needs no refresh.
        long = self._send(
            "GET",
            f"{GRAPH_URL}/oauth/access_token",
            "keep you signed in",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": client.client_id,
                "client_secret": client.client_secret,
                "fb_exchange_token": user_token,
            },
        )
        user_token = str(_raise_for(long, "keep you signed in", "Meta")["access_token"])
        pages = self._send(
            "GET",
            f"{GRAPH_URL}/me/accounts",
            "read your Pages",
            params={
                "fields": "id,name,access_token,picture{url},"
                "instagram_business_account{id,username,profile_picture_url}",
                "limit": PAGE_LIMIT,
            },
            headers=_authorization(user_token),
        )
        channels: list[ConnectedChannel] = []
        listed = _raise_for(pages, "read your Pages", "Meta").get("data")
        for page in listed if isinstance(listed, list) else []:
            if not isinstance(page, dict):
                continue
            token = page.get("access_token")
            if not token or not page.get("id"):
                continue
            picture = ((page.get("picture") or {}).get("data") or {}).get("url")
            channels.append(
                ConnectedChannel(
                    str(page["id"]),
                    str(page.get("name") or "Facebook Page")[:200],
                    str(picture)[:1000] if picture else None,
                    str(token),
                    provider="facebook",
                )
            )
            account = page.get("instagram_business_account") or {}
            if account.get("id"):
                handle = account.get("username")
                channels.append(
                    ConnectedChannel(
                        str(account["id"]),
                        (f"@{handle}" if handle else "Instagram account")[:200],
                        str(account["profile_picture_url"])[:1000]
                        if account.get("profile_picture_url")
                        else None,
                        # Instagram is reached through its Page's token, and needs its own account ID.
                        _instagram_credential(str(account["id"]), str(token)),
                        provider="instagram",
                    )
                )
        if not channels:
            raise Refused(
                "This Facebook account shares no Pages with ClipFarm. Choose a Page on Meta's page, or "
                "create one and link your Instagram professional account to it"
            )
        return channels

    def check_client(self, client_id: str, client_secret: str) -> None:
        """An app access token proves the app ID and secret belong together, signing nobody in."""
        response = self._send(
            "GET",
            f"{GRAPH_URL}/oauth/access_token",
            "check the app",
            params={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "client_credentials",
            },
        )
        body = json_body(response)
        if response.is_success and "access_token" in body:
            return
        if response.status_code >= 500:
            raise Unavailable("Meta is busy right now")
        raise Refused("Meta does not recognise this app ID and secret")


def _authorization(token: str) -> dict[str, str]:
    return {"Authorization": f"OAuth {token}"}


def _instagram_credential(account_id: str, page_token: str) -> str:
    return json.dumps({"account": account_id, "token": page_token})


def _instagram(credential: str) -> tuple[str, str]:
    saved = json.loads(credential)
    return str(saved["account"]), str(saved["token"])


def _field(body: dict[str, Any], name: str) -> dict[str, Any]:
    value = body.get(name)
    return value if isinstance(value, dict) else {}


class _MetaPublisher(PlatformHttp):
    def access_token(self, client: OAuthClient, refresh_token: str) -> AccessToken:
        # The stored token is the long-lived one itself.
        return AccessToken(refresh_token, datetime.now(UTC) + TOKEN_CACHE)

    def revoke(self, client: OAuthClient, refresh_token: str) -> None:
        # Page tokens are not revoked one by one; the owner removes ClipFarm's app in their Facebook settings.
        return None

    def chunk_length(self, start: int, size_bytes: int, preferred: int) -> int:
        # Meta's upload host takes the rest of the file in one request from any offset.
        return size_bytes - start

    def _upload(self, url: str, token: str, file: Path, start: int, size_bytes: int) -> None:
        with file.open("rb") as source:
            source.seek(start)
            body = source.read()
        response = self._send(
            "POST",
            url,
            "upload the clip",
            content=body,
            headers={
                "Authorization": f"OAuth {token}",
                "offset": str(start),
                "file_size": str(size_bytes),
                "Content-Type": "application/octet-stream",
            },
            timeout=CHUNK_TIMEOUT_SECONDS,
        )
        if response.status_code in {404, 410}:
            raise SessionExpired("The upload session expired")
        _raise_for(response, "upload the clip", self.label)


class FacebookPublisher(_MetaPublisher):
    """Reels on a Facebook Page: start a session, send the file, then finish to publish it."""

    label = "Facebook"

    def start_upload(self, token: str, size_bytes: int, metadata: VideoMetadata) -> str:
        response = self._send(
            "POST",
            f"{GRAPH_URL}/me/video_reels",
            "start the upload",
            json={"upload_phase": "start", "access_token": token},
        )
        video_id = _raise_for(response, "start the upload", self.label).get("video_id")
        if not video_id:
            raise Unavailable("Facebook did not start the upload")
        # The caption travels with the session, because the finishing call publishes it.
        return json.dumps(
            {
                "video_id": str(video_id),
                "title": metadata.title,
                "description": metadata.description,
            }
        )

    def send_chunk(
        self, token: str, session: str, file: Path, start: int, length: int, size_bytes: int
    ) -> UploadProgress:
        saved = json.loads(session)
        self._upload(
            f"{UPLOAD_HOST}/video-upload/{GRAPH_VERSION}/{saved['video_id']}",
            token,
            file,
            start,
            size_bytes,
        )
        self._finish(token, saved)
        return UploadProgress(size_bytes, saved["video_id"])

    def resume(self, token: str, session: str, size_bytes: int) -> UploadProgress:
        saved = json.loads(session)
        status = self._status(token, saved["video_id"])
        video_state = str(status.get("video_status") or "")
        if video_state in {"error", "expired", "upload_failed"}:
            raise SessionExpired("Facebook dropped the upload")
        publishing = str(_field(status, "publishing_phase").get("publish_status") or "")
        if publishing in {"published", "scheduled"}:
            return UploadProgress(size_bytes, saved["video_id"])
        received = _field(status, "uploading_phase").get("bytes_transfered")
        received = int(received) if isinstance(received, int) else 0
        if received >= size_bytes or video_state in {"upload_complete", "processing", "ready"}:
            # Every byte arrived but the crash came before publishing, so it is finished now.
            self._finish(token, saved)
            return UploadProgress(size_bytes, saved["video_id"])
        return UploadProgress(received)

    def status(self, token: str, video_id: str) -> VideoStatus:
        status = self._status(token, video_id)
        video_state = str(status.get("video_status") or "")
        if video_state in {"error", "upload_failed", "expired"}:
            return VideoStatus(
                processed=False,
                privacy="",
                failure=video_state,
                failure_message="Facebook could not process the video",
            )
        publishing = str(_field(status, "publishing_phase").get("publish_status") or "")
        published = publishing == "published"
        return VideoStatus(
            processed=video_state == "ready" and published,
            privacy="public",
            url=f"https://www.facebook.com/reel/{video_id}" if published else None,
            published=published,
        )

    def _finish(self, token: str, saved: dict[str, str]) -> None:
        response = self._send(
            "POST",
            f"{GRAPH_URL}/me/video_reels",
            "publish the reel",
            json={
                "upload_phase": "finish",
                "video_id": saved["video_id"],
                "video_state": "PUBLISHED",
                "title": saved["title"],
                "description": saved["description"],
                "access_token": token,
            },
        )
        _raise_for(response, "publish the reel", self.label)

    def _status(self, token: str, video_id: str) -> dict[str, Any]:
        response = self._send(
            "GET",
            f"{GRAPH_URL}/{video_id}",
            "check the reel",
            params={"fields": "status"},
            headers=_authorization(token),
        )
        status = _raise_for(response, "check the reel", self.label).get("status") or {}
        return status if isinstance(status, dict) else {}


class InstagramPublisher(_MetaPublisher):
    """Reels on an Instagram professional account: a container takes the file, then is published once ready."""

    label = "Instagram"

    def start_upload(self, token: str, size_bytes: int, metadata: VideoMetadata) -> str:
        account, page_token = _instagram(token)
        response = self._send(
            "POST",
            f"{GRAPH_URL}/{account}/media",
            "start the upload",
            data={
                "media_type": "REELS",
                "upload_type": "resumable",
                "caption": metadata.description or metadata.title,
                "share_to_feed": "true",
                "access_token": page_token,
            },
        )
        container = _raise_for(response, "start the upload", self.label).get("id")
        if not container:
            raise Unavailable("Instagram did not start the upload")
        return json.dumps({"container": str(container)})

    def send_chunk(
        self, token: str, session: str, file: Path, start: int, length: int, size_bytes: int
    ) -> UploadProgress:
        container = json.loads(session)["container"]
        self._upload(
            f"{UPLOAD_HOST}/ig-api-upload/{GRAPH_VERSION}/{container}",
            _instagram(token)[1],
            file,
            start,
            size_bytes,
        )
        return UploadProgress(size_bytes, container)

    def resume(self, token: str, session: str, size_bytes: int) -> UploadProgress:
        container = json.loads(session)["container"]
        code = str(self._container(token, container).get("status_code") or "")
        if code in {"ERROR", "EXPIRED"}:
            raise SessionExpired("Instagram dropped the upload")
        # A container that is processing or ready already holds the file.
        if code in {"IN_PROGRESS", "FINISHED", "PUBLISHED"}:
            return UploadProgress(size_bytes, container)
        return UploadProgress(0)

    def status(self, token: str, video_id: str) -> VideoStatus:
        container = self._container(token, video_id)
        code = str(container.get("status_code") or "")
        if code in {"ERROR", "EXPIRED"}:
            return VideoStatus(
                processed=False,
                privacy="",
                failure=code.lower(),
                failure_message=(
                    "Instagram could not process the video"
                    + (f": {container['status']}" if container.get("status") else "")
                )[:500],
            )
        if code == "PUBLISHED":
            # Published by an earlier pass that stopped before saving the post's ID.
            return VideoStatus(processed=True, privacy="public", published=True)
        if code != "FINISHED":
            return VideoStatus(processed=False, privacy="", published=False)
        account, page_token = _instagram(token)
        try:
            published = self._send(
                "POST",
                f"{GRAPH_URL}/{account}/media_publish",
                "publish the reel",
                data={"creation_id": video_id},
                headers=_authorization(page_token),
            )
            media_id = str(_raise_for(published, "publish the reel", self.label).get("id") or "")
        except QuotaExceeded:
            # Meta refused for the account's daily limit, so nothing was posted.
            raise
        except PublishingError as error:
            # The container may now be published even though the answer was lost, so publishing it again
            # could post twice; the owner checks the account instead.
            raise OutcomeUnknown(f"Instagram did not confirm the post ({error.code})") from None
        link = None
        if media_id:
            permalink = self._send(
                "GET",
                f"{GRAPH_URL}/{media_id}",
                "read the post link",
                params={"fields": "permalink"},
                headers=_authorization(page_token),
            )
            found = json_body(permalink).get("permalink") if permalink.is_success else None
            link = found if isinstance(found, str) else None
        return VideoStatus(
            processed=True,
            privacy="public",
            video_id=media_id or None,
            url=str(link)[:500] if link else None,
            published=True,
        )

    def _container(self, token: str, container: str) -> dict[str, Any]:
        response = self._send(
            "GET",
            f"{GRAPH_URL}/{container}",
            "check the upload",
            params={"fields": "status_code,status"},
            headers=_authorization(_instagram(token)[1]),
        )
        return _raise_for(response, "check the upload", self.label)

"""TikTok over Login Kit for Desktop and the Content Posting API's Direct Post, so every request can be stubbed."""

import hashlib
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

AUTHORIZE_URL = "https://www.tiktok.com/v2/auth/authorize/"
API_URL = "https://open.tiktokapis.com/v2"
SCOPES = ("user.info.basic", "user.info.profile", "video.publish")
PUBLISH_SCOPE = "video.publish"
MEGABYTE = 1024 * 1024
# TikTok takes 5-64 MB chunks; a file up to 64 MB goes whole, and the last chunk takes the remainder.
SINGLE_UPLOAD_MAXIMUM = 64 * MEGABYTE
CHUNK_BYTES = 10 * MEGABYTE
CAPTION_MAXIMUM = 2200
# What each ClipFarm visibility asks TikTok for, best first, among the options the account offers.
PRIVACY_LEVELS = {
    "private": ("SELF_ONLY",),
    "unlisted": ("MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR"),
    "public": ("PUBLIC_TO_EVERYONE", "FOLLOWER_OF_CREATOR"),
}
UPLOAD_ACCEPTED = 201
UPLOAD_PARTIAL = 206
FINISHED_UPLOAD = {"PROCESSING_DOWNLOAD", "SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"}
logger = logging.getLogger(__name__)

# TikTok's error codes, said the way the owner can act on them.
_REFUSALS = {
    "unaudited_client_can_only_post_to_private_accounts": (
        "TikTok only takes posts from an app it hasn't audited yet when your account is private and the "
        "post is Only me. Choose Private, or request TikTok's audit of your app"
    ),
    "privacy_level_option_mismatch": "TikTok doesn't offer this visibility for your account",
    "spam_risk_user_banned_from_posting": "TikTok has stopped this account from posting",
    "reached_active_user_cap": "Your TikTok app has reached its limit of accounts posting today",
    "invalid_param": "TikTok refused the post's details",
}
_QUOTA_CODES = {"spam_risk_too_many_posts"}
_RECONNECT_CODES = {"scope_not_authorized", "access_token_invalid_scope"}


def _code(body: dict[str, Any]) -> str:
    error = body.get("error")
    if isinstance(error, dict):
        return str(error.get("code") or "")
    return str(error or "")


def _raise_for(response: httpx.Response, action: str) -> dict[str, Any]:
    """The answer's body, or the error the queue acts on. TikTok reports failure in `error.code`."""
    body = json_body(response)
    code = _code(body)
    if response.is_success and code in {"", "ok"}:
        return body
    log_event(
        logger,
        logging.WARNING,
        "publishing.tiktok.refused",
        action=action,
        status=response.status_code,
        reason=code or "none",
    )
    if code in _QUOTA_CODES:
        raise QuotaExceeded("TikTok's posting limit for this account has been reached")
    if response.status_code == 429 or response.status_code >= 500 or code == "rate_limit_exceeded":
        raise Unavailable("TikTok is busy right now")
    if code in _RECONNECT_CODES:
        raise ReconnectRequired("Connect TikTok again and allow ClipFarm to post videos")
    if response.status_code == 401 or code == "access_token_invalid":
        raise TokenRejected("TikTok asked to sign in again")
    raise Refused(_REFUSALS.get(code, f"TikTok refused to {action}"))


def _expiry(seconds: object, default: int) -> datetime:
    return datetime.now(UTC) + timedelta(
        seconds=int(seconds) if isinstance(seconds, int) else default
    )


def _chunk_size(size_bytes: int) -> int:
    return size_bytes if size_bytes <= SINGLE_UPLOAD_MAXIMUM else CHUNK_BYTES


class TikTokPublisher(PlatformHttp):
    label = "TikTok"

    # Signing in

    def connect_url(self, client: OAuthClient, redirect_uri: str, state: str, verifier: str) -> str:
        # TikTok's desktop PKCE takes the hex SHA-256 of the verifier, not base64.
        challenge = hashlib.sha256(verifier.encode("ascii")).hexdigest()
        query = {
            "client_key": client.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": ",".join(SCOPES),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    def complete(
        self, client: OAuthClient, redirect_uri: str, code: str, verifier: str
    ) -> list[ConnectedChannel]:
        response = self._send(
            "POST",
            f"{API_URL}/oauth/token/",
            "finish signing in",
            data={
                "client_key": client.client_id,
                "client_secret": client.client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        body = json_body(response)
        if not response.is_success or body.get("error") or "access_token" not in body:
            log_event(
                logger, logging.WARNING, "publishing.tiktok.sign_in_refused", reason=_code(body)
            )
            raise Refused("TikTok did not accept this sign-in. Try connecting again")
        granted = str(body.get("scope", "")).split(",")
        if PUBLISH_SCOPE not in granted:
            raise Refused("Allow ClipFarm to post videos on TikTok's page to connect an account")
        user = self._user(str(body["access_token"]))
        open_id = user.get("open_id") or body.get("open_id")
        if not open_id or not body.get("refresh_token"):
            raise Refused("TikTok did not say which account signed in. Try connecting again")
        return [
            ConnectedChannel(
                str(open_id),
                str(user.get("display_name") or user.get("username") or "TikTok account")[:200],
                str(user["avatar_url"])[:1000] if user.get("avatar_url") else None,
                str(body["refresh_token"]),
                _expiry(body.get("refresh_expires_in"), int(timedelta(days=180).total_seconds())),
                provider="tiktok",
            )
        ]

    def _user(self, token: str) -> dict[str, Any]:
        response = self._send(
            "GET",
            f"{API_URL}/user/info/",
            "read your account",
            params={"fields": "open_id,display_name,avatar_url,username"},
            headers={"Authorization": f"Bearer {token}"},
        )
        user = (_raise_for(response, "read your account").get("data") or {}).get("user") or {}
        return user if isinstance(user, dict) else {}

    def access_token(self, client: OAuthClient, refresh_token: str) -> AccessToken:
        response = self._send(
            "POST",
            f"{API_URL}/oauth/token/",
            "refresh sign-in",
            data={
                "client_key": client.client_id,
                "client_secret": client.client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )
        body = json_body(response)
        # A busy TikTok is not a revoked sign-in.
        if (
            response.status_code == 429
            or response.status_code >= 500
            or _code(body) == "rate_limit_exceeded"
        ):
            raise Unavailable("TikTok is busy right now")
        if response.status_code in {400, 401} or body.get("error") or "access_token" not in body:
            log_event(
                logger, logging.WARNING, "publishing.tiktok.refresh_refused", reason=_code(body)
            )
            raise ReconnectRequired("This TikTok account needs to be connected again")
        return AccessToken(
            str(body["access_token"]),
            _expiry(body.get("expires_in"), 7200),
            str(body["refresh_token"]) if body.get("refresh_token") else None,
        )

    def revoke(self, client: OAuthClient, refresh_token: str) -> None:
        # TikTok revokes with an access token, so one is fetched from the refresh token first.
        token = self.access_token(client, refresh_token).value
        response = self._send(
            "POST",
            f"{API_URL}/oauth/revoke/",
            "disconnect",
            data={
                "client_key": client.client_id,
                "client_secret": client.client_secret,
                "token": token,
            },
        )
        _raise_for(response, "disconnect")

    def check_client(self, client_id: str, client_secret: str) -> None:
        """A client-credentials grant proves the client key and secret belong together, signing nobody in."""
        response = self._send(
            "POST",
            f"{API_URL}/oauth/token/",
            "check the app",
            data={
                "client_key": client_id,
                "client_secret": client_secret,
                "grant_type": "client_credentials",
            },
        )
        body = json_body(response)
        if response.is_success and "access_token" in body:
            return
        if response.status_code >= 500 or response.status_code == 429:
            raise Unavailable("TikTok is busy right now")
        raise Refused("TikTok does not recognise this client key and secret")

    # Uploading

    def chunk_length(self, start: int, size_bytes: int, preferred: int) -> int:
        chunk = _chunk_size(size_bytes)
        remaining = size_bytes - start
        # The last chunk carries what is left over, so every chunk is at least TikTok's minimum.
        return remaining if remaining < 2 * chunk else chunk

    def start_upload(self, token: str, size_bytes: int, metadata: VideoMetadata) -> str:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
        }
        creator = self._send(
            "POST",
            f"{API_URL}/post/publish/creator_info/query/",
            "read posting options",
            headers=headers,
        )
        options = _raise_for(creator, "read posting options").get("data") or {}
        offered = options.get("privacy_level_options") or []
        privacy = next(
            (level for level in PRIVACY_LEVELS[metadata.visibility] if level in offered), None
        )
        if privacy is None:
            raise Refused(_REFUSALS["privacy_level_option_mismatch"])
        chunk = _chunk_size(size_bytes)
        caption = (metadata.description or metadata.title)[:CAPTION_MAXIMUM]
        response = self._send(
            "POST",
            f"{API_URL}/post/publish/video/init/",
            "start the upload",
            headers=headers,
            json={
                "post_info": {
                    "title": caption,
                    "privacy_level": privacy,
                    # The account's own settings for comments, duets and stitches are kept.
                    "disable_comment": bool(options.get("comment_disabled")),
                    "disable_duet": bool(options.get("duet_disabled")),
                    "disable_stitch": bool(options.get("stitch_disabled")),
                },
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": size_bytes,
                    "chunk_size": chunk,
                    "total_chunk_count": max(1, size_bytes // chunk),
                },
            },
        )
        data = _raise_for(response, "start the upload").get("data") or {}
        if not data.get("publish_id") or not data.get("upload_url"):
            raise Unavailable("TikTok did not start the upload")
        return json.dumps(
            {
                "publish_id": str(data["publish_id"]),
                "upload_url": str(data["upload_url"]),
                "privacy": privacy,
            }
        )

    def send_chunk(
        self, token: str, session: str, file: Path, start: int, length: int, size_bytes: int
    ) -> UploadProgress:
        saved = json.loads(session)
        with file.open("rb") as source:
            source.seek(start)
            body = source.read(length)
        end = start + len(body) - 1
        response = self._send(
            "PUT",
            saved["upload_url"],
            "upload the clip",
            content=body,
            headers={
                "Content-Type": "video/mp4",
                "Content-Length": str(len(body)),
                "Content-Range": f"bytes {start}-{end}/{size_bytes}",
            },
            timeout=CHUNK_TIMEOUT_SECONDS,
        )
        # The upload URL lasts one hour; after that TikTok forgets the upload.
        if response.status_code in {403, 404}:
            raise SessionExpired("The upload session expired")
        if response.status_code == UPLOAD_ACCEPTED:
            return UploadProgress(size_bytes, saved["publish_id"])
        if response.status_code == UPLOAD_PARTIAL:
            return UploadProgress(end + 1)
        if response.status_code == 416:
            # TikTok holds a different part than expected; resuming asks it where it is.
            raise Unavailable("TikTok lost track of the upload's progress")
        _raise_for(response, "upload the clip")
        raise Unavailable("TikTok gave an unexpected answer to the upload")

    def resume(self, token: str, session: str, size_bytes: int) -> UploadProgress:
        saved = json.loads(session)
        data = self._publish_status(token, saved["publish_id"])
        state = str(data.get("status") or "")
        if state in FINISHED_UPLOAD:
            return UploadProgress(size_bytes, saved["publish_id"])
        if state == "FAILED":
            raise SessionExpired("TikTok dropped the upload")
        received = data.get("uploaded_bytes")
        held = int(received) if isinstance(received, int) else 0
        # TikTok already holds every byte; sending an empty chunk would only be refused.
        if held >= size_bytes:
            return UploadProgress(size_bytes, saved["publish_id"])
        return UploadProgress(held)

    def status(self, token: str, video_id: str) -> VideoStatus:
        data = self._publish_status(token, video_id)
        state = str(data.get("status") or "")
        if state == "FAILED":
            reason = str(data.get("fail_reason") or "failed")
            return VideoStatus(
                processed=False,
                privacy="",
                failure=reason[:80],
                failure_message=f"TikTok did not post the video ({reason})"[:500],
            )
        if state != "PUBLISH_COMPLETE":
            return VideoStatus(processed=False, privacy="", published=False)
        # TikTok lists a public post's ID only once moderation passes; private posts never get one.
        public_ids = data.get("publicaly_available_post_id")
        url = None
        if isinstance(public_ids, list) and public_ids:
            # The post is live either way; without the username it just has no link.
            try:
                username = self._user(token).get("username")
            except PublishingError:
                username = None
            if username:
                url = f"https://www.tiktok.com/@{username}/video/{public_ids[0]}"
        return VideoStatus(processed=True, privacy="", url=url, published=True)

    def _publish_status(self, token: str, publish_id: str) -> dict[str, Any]:
        response = self._send(
            "POST",
            f"{API_URL}/post/publish/status/fetch/",
            "check the post",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            json={"publish_id": publish_id},
        )
        data = _raise_for(response, "check the post").get("data") or {}
        return data if isinstance(data, dict) else {}

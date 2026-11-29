"""YouTube over its documented REST, OAuth and resumable-upload protocols, so every request can be stubbed."""

import base64
import hashlib
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx2 as httpx

from clip_factory.infrastructure.logging import log_event

from .contracts import (
    AccessToken,
    ChannelLimitReached,
    ConnectedChannel,
    OAuthClient,
    QuotaExceeded,
    ReconnectRequired,
    Refused,
    SessionExpired,
    Unavailable,
    UploadProgress,
    VideoMetadata,
    VideoStatus,
)

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API_URL = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
READ_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
CLIENT_ID_SUFFIX = ".apps.googleusercontent.com"
REQUEST_TIMEOUT_SECONDS = 30.0
CHUNK_TIMEOUT_SECONDS = 300.0
# Google answers an unfinished resumable upload with 308 and the byte range it holds.
RESUME_INCOMPLETE = 308
logger = logging.getLogger(__name__)

# YouTube's error reasons, said the way the owner can act on them.
_REFUSALS = {
    "invalidTitle": "YouTube refused the title",
    "invalidDescription": "YouTube refused the description",
    "invalidTags": "YouTube refused the tags",
    "invalidCategoryId": "YouTube refused the video category",
    "youtubeSignupRequired": "This Google account needs a YouTube channel first",
    "forbidden": "YouTube does not allow this account to upload",
    "mediaBodyRequired": "The clip file was empty",
}
# The project's daily quota, shared by every channel signed in through it.
_QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded"}
_RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "backendError"}


class TokenRejected(Unavailable):
    """An access token stopped working early. A fresh one is fetched before trying again."""

    code = "token_rejected"


def _reason(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, str):
        return error
    if isinstance(error, dict):
        details = error.get("errors") or [{}]
        return str(details[0].get("reason") or error.get("status") or "")
    return ""


def _raise_for(response: httpx.Response, action: str) -> None:
    """Turns a failed YouTube answer into the error the queue acts on."""
    if response.is_success or response.status_code == RESUME_INCOMPLETE:
        return
    reason = _reason(response)
    log_event(
        logger,
        logging.WARNING,
        "publishing.youtube.refused",
        action=action,
        status=response.status_code,
        reason=reason or "none",
    )
    if reason == "uploadLimitExceeded":
        raise ChannelLimitReached(
            "This channel reached YouTube's own upload limit, which is lower for new or unverified channels"
        )
    if reason in _QUOTA_REASONS:
        raise QuotaExceeded("The Google project's daily YouTube quota has been used up")
    if response.status_code == 429 or response.status_code >= 500 or reason in _RATE_REASONS:
        raise Unavailable("YouTube is busy right now")
    if response.status_code == 401:
        raise TokenRejected("YouTube asked to sign in again")
    raise Refused(_REFUSALS.get(reason, f"YouTube refused to {action}"))


def _expiry(body: dict[str, Any]) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=int(body.get("expires_in", 3600)))


def _progress(response: httpx.Response) -> UploadProgress:
    if response.status_code == RESUME_INCOMPLETE:
        # "bytes=0-524287" means the first 524288 bytes arrived; no header means none did.
        held = response.headers.get("Range", "")
        received = int(held.rpartition("-")[2]) + 1 if held else 0
        return UploadProgress(received)
    try:
        video_id = response.json()["id"]
    except (ValueError, KeyError, TypeError):
        raise Unavailable("YouTube finished the upload without naming the video") from None
    return UploadProgress(-1, str(video_id))


class YouTubePublisher:
    label = "YouTube"

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.http = httpx.Client(transport=transport, timeout=REQUEST_TIMEOUT_SECONDS)

    def _send(self, method: str, url: str, action: str, **options: Any) -> httpx.Response:
        try:
            return self.http.request(method, url, **options)
        except httpx.TransportError as error:
            log_event(
                logger,
                logging.WARNING,
                "publishing.youtube.unreachable",
                action=action,
                reason=type(error).__name__,
            )
            raise Unavailable("Could not reach YouTube") from None

    # Signing in

    def connect_url(self, client: OAuthClient, redirect_uri: str, state: str, verifier: str) -> str:
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        query = {
            "client_id": client.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": f"{UPLOAD_SCOPE} {READ_SCOPE}",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            # Offline access with consent is what returns a refresh token on every sign-in.
            "access_type": "offline",
            "prompt": "consent select_account",
        }
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    def complete(
        self, client: OAuthClient, redirect_uri: str, code: str, verifier: str
    ) -> list[ConnectedChannel]:
        response = self._send(
            "POST",
            TOKEN_URL,
            "finish signing in",
            data={
                "client_id": client.client_id,
                "client_secret": client.client_secret,
                "code": code,
                "code_verifier": verifier,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            },
        )
        if response.status_code == 400:
            raise Refused("Google did not accept this sign-in. Try connecting again")
        _raise_for(response, "finish signing in")
        body = response.json()
        granted = str(body.get("scope", "")).split()
        log_event(
            logger,
            logging.INFO,
            "publishing.youtube.granted",
            upload=UPLOAD_SCOPE in granted,
            read=READ_SCOPE in granted,
        )
        if UPLOAD_SCOPE not in granted:
            raise Refused("Allow ClipFarm to upload videos on Google's page to connect a channel")
        # Without it the channel cannot be read, so the sign-in would fail with a vaguer refusal below.
        if READ_SCOPE not in granted:
            raise Refused(
                "Allow ClipFarm to see your YouTube account on Google's page to connect a channel"
            )
        refresh = body.get("refresh_token")
        if not refresh:
            raise Refused("Google did not allow ClipFarm to stay signed in. Try connecting again")
        channels = self._send(
            "GET",
            f"{API_URL}/channels",
            "read your channel",
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {body['access_token']}"},
        )
        _raise_for(channels, "read your channel")
        items = channels.json().get("items") or []
        if not items:
            self.revoke(client, refresh)
            raise Refused("This Google account has no YouTube channel")
        snippet = items[0].get("snippet") or {}
        avatar = ((snippet.get("thumbnails") or {}).get("default") or {}).get("url")
        lifetime = body.get("refresh_token_expires_in")
        return [
            ConnectedChannel(
                str(items[0]["id"]),
                str(snippet.get("title") or "YouTube channel")[:200],
                str(avatar)[:1000] if avatar else None,
                str(refresh),
                _expiry({"expires_in": lifetime})
                if isinstance(lifetime, int) and lifetime > 0
                else None,
            )
        ]

    def access_token(self, client: OAuthClient, refresh_token: str) -> AccessToken:
        response = self._send(
            "POST",
            TOKEN_URL,
            "refresh sign-in",
            data={
                "client_id": client.client_id,
                "client_secret": client.client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if response.status_code in {400, 401}:
            reason = _reason(response)
            log_event(logger, logging.WARNING, "publishing.youtube.refresh_refused", reason=reason)
            if reason in {"invalid_grant", "invalid_client", "unauthorized_client"}:
                raise ReconnectRequired("This channel needs to be connected again")
        _raise_for(response, "refresh sign-in")
        body = response.json()
        return AccessToken(str(body["access_token"]), _expiry(body))

    def revoke(self, client: OAuthClient, refresh_token: str) -> None:
        response = self._send("POST", REVOKE_URL, "disconnect", data={"token": refresh_token})
        # A token Google already forgot needs no revoking.
        if response.status_code != 400:
            _raise_for(response, "disconnect")

    def check_client(self, client_id: str, client_secret: str) -> None:
        """Proves a client ID and secret belong together without signing anyone in: Google judges the client
        before the code, so a made-up code fails as invalid_grant only for a real client."""
        if not client_id.endswith(CLIENT_ID_SUFFIX):
            raise Refused(f"An OAuth client ID ends with {CLIENT_ID_SUFFIX}")
        response = self._send(
            "POST",
            TOKEN_URL,
            "check the client",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": "clipfarm-client-check",
                "grant_type": "authorization_code",
                "redirect_uri": "http://127.0.0.1",
            },
        )
        reason = _reason(response)
        if reason == "invalid_grant":
            return
        if reason in {"invalid_client", "unauthorized_client"}:
            raise Refused("Google does not recognise this client ID and secret")
        _raise_for(response, "check the client")
        raise Refused("Google gave an unexpected answer")

    # Uploading

    def start_upload(self, token: str, size_bytes: int, metadata: VideoMetadata) -> str:
        response = self._send(
            "POST",
            UPLOAD_URL,
            "start the upload",
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={
                "Authorization": f"Bearer {token}",
                "X-Upload-Content-Length": str(size_bytes),
                "X-Upload-Content-Type": "video/mp4",
            },
            json={
                "snippet": {
                    "title": metadata.title,
                    "description": metadata.description,
                    "tags": list(metadata.tags),
                    "categoryId": metadata.category_id,
                },
                "status": {
                    "privacyStatus": metadata.visibility,
                    "selfDeclaredMadeForKids": False,
                },
            },
        )
        _raise_for(response, "start the upload")
        session = response.headers.get("Location")
        if not session:
            raise Unavailable("YouTube did not start the upload")
        return str(session)

    def chunk_length(self, start: int, size_bytes: int, preferred: int) -> int:
        return min(preferred, size_bytes - start)

    def send_chunk(
        self, token: str, session: str, file: Path, start: int, length: int, size_bytes: int
    ) -> UploadProgress:
        session_url = session
        with file.open("rb") as source:
            source.seek(start)
            body = source.read(length)
        end = start + len(body) - 1
        response = self._send(
            "PUT",
            session_url,
            "upload the clip",
            content=body,
            headers={"Content-Range": f"bytes {start}-{end}/{size_bytes}"},
            timeout=CHUNK_TIMEOUT_SECONDS,
        )
        if response.status_code in {404, 410}:
            raise SessionExpired("The upload session expired")
        _raise_for(response, "upload the clip")
        return _progress(response)

    def resume(self, token: str, session: str, size_bytes: int) -> UploadProgress:
        response = self._send(
            "PUT",
            session,
            "resume the upload",
            content=b"",
            headers={"Content-Range": f"bytes */{size_bytes}"},
        )
        if response.status_code in {404, 410}:
            raise SessionExpired("The upload session expired")
        _raise_for(response, "resume the upload")
        return _progress(response)

    def status(self, token: str, video_id: str) -> VideoStatus:
        response = self._send(
            "GET",
            f"{API_URL}/videos",
            "check the video",
            params={"part": "status", "id": video_id},
            headers={"Authorization": f"Bearer {token}"},
        )
        _raise_for(response, "check the video")
        items = response.json().get("items") or []
        if not items:
            return VideoStatus(processed=False, privacy="", found=False)
        status = items[0].get("status") or {}
        upload = status.get("uploadStatus")
        failure = None
        if upload == "failed":
            failure = status.get("failureReason") or "failed"
        elif upload == "rejected":
            failure = status.get("rejectionReason") or "rejected"
        elif upload == "deleted":
            failure = "deleted"
        return VideoStatus(
            processed=upload == "processed",
            privacy=str(status.get("privacyStatus") or ""),
            failure=failure,
        )

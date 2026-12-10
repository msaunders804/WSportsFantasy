"""The Facebook Page client: the only code that talks to Meta's Graph API.

One call, `post_photo`: Facebook fetches the picture from a public address of ours and publishes
it on the Page with a caption (Pages API, `POST /{page-id}/photos` with `url` and `caption`).
The Page access token travels in the request body, never in the address, so it cannot end up in
a log line. The job takes a `Page` by interface, so tests use a fake and never touch the network.
"""

from typing import Protocol

import httpx

GRAPH_URL = "https://graph.facebook.com/v27.0"
TOKEN_ERROR = 190  # "Invalid OAuth 2.0 Access Token": expired, revoked, or mistyped
PERMISSION_ERRORS = (10, 200, 283)  # the token is real but may not post to this Page


class FacebookError(Exception):
    """A post that Facebook refused or that never reached it. `needs_owner` is true when
    retrying cannot help until someone fixes the token or its permissions."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code

    @property
    def needs_owner(self) -> bool:
        return self.code == TOKEN_ERROR or self.code in PERMISSION_ERRORS


class Page(Protocol):
    def post_photo(self, image_url: str, caption: str) -> str:
        """Publish one photo post; returns Facebook's id for the post."""


class FacebookPage:
    def __init__(self, page_id: str, token: str, client: httpx.Client | None = None) -> None:
        self.page_id = page_id
        self._token = token
        self._client = client

    def post_photo(self, image_url: str, caption: str) -> str:
        client = self._client or httpx.Client(timeout=30)
        try:
            response = client.post(
                f"{GRAPH_URL}/{self.page_id}/photos",
                data={"url": image_url, "caption": caption, "access_token": self._token},
            )
        except httpx.HTTPError as exc:
            # The exception text can carry the request; say only what kind of failure it was.
            raise FacebookError(f"could not reach Facebook ({type(exc).__name__})") from None
        finally:
            if self._client is None:
                client.close()
        try:
            body = response.json()
        except ValueError:
            body = {}
        error = body.get("error") if isinstance(body, dict) else None
        if error or response.status_code >= 400:
            error = error if isinstance(error, dict) else {}
            message = str(error.get("message") or f"HTTP {response.status_code}")
            code = error.get("code")
            raise FacebookError(message, code if isinstance(code, int) else None)
        post_id = body.get("post_id") or body.get("id")
        if not post_id:
            raise FacebookError("Facebook answered without a post id")
        return str(post_id)

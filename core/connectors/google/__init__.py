"""Google connector (Drive, Gmail)."""

from core.auth.oauth2 import OAuth2Config
from core.connectors import register

CONNECTOR_ID = "google"

# Read-only first (PRD: least-privilege defaults). Callers opt in to more.
DEFAULT_SCOPES = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
]

MANIFEST = {
    "id": CONNECTOR_ID,
    "name": "Google",
    "auth": "oauth2",
    "capabilities": ["FileStore", "MailBox"],
    "default_scopes": DEFAULT_SCOPES,
}


def oauth2_config(client_id: str, client_secret: str, redirect_uri: str, scopes: list[str] | None = None) -> OAuth2Config:
    return OAuth2Config(
        connector_id=CONNECTOR_ID,
        client_id=client_id,
        client_secret=client_secret,
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        redirect_uri=redirect_uri,
        revoke_url="https://oauth2.googleapis.com/revoke",
        display_name="Google",
        scopes=scopes or DEFAULT_SCOPES,
        # offline + consent => Google always returns a refresh_token.
        extra_authorize_params={"access_type": "offline", "prompt": "consent"},
    )


@register(CONNECTOR_ID)
class GoogleConnector:
    manifest = MANIFEST
    oauth2_config = staticmethod(oauth2_config)

    @staticmethod
    def file_store(session):
        from core.connectors.google.drive import GoogleDriveFileStore

        return GoogleDriveFileStore(session)

    @staticmethod
    def mail_box(session):
        from core.connectors.google.gmail import GmailMailBox

        return GmailMailBox(session)

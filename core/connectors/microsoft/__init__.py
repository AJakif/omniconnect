"""Microsoft connector (OneDrive, Outlook) over Microsoft Graph."""

from core.auth.oauth2 import OAuth2Config
from core.connectors import register

CONNECTOR_ID = "microsoft"

# Read-only first (PRD: least-privilege defaults). offline_access yields a refresh token.
DEFAULT_SCOPES = ["offline_access", "Files.Read", "Mail.Read"]

MANIFEST = {
    "id": CONNECTOR_ID,
    "name": "Microsoft",
    "auth": "oauth2",
    "capabilities": ["FileStore", "MailBox"],
    "default_scopes": DEFAULT_SCOPES,
}


def oauth2_config(
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    scopes: list[str] | None = None,
    *,
    ms_tenant: str = "common",
) -> OAuth2Config:
    base = f"https://login.microsoftonline.com/{ms_tenant}/oauth2/v2.0"
    return OAuth2Config(
        connector_id=CONNECTOR_ID,
        client_id=client_id,
        client_secret=client_secret,
        authorize_url=f"{base}/authorize",
        token_url=f"{base}/token",
        redirect_uri=redirect_uri,
        revoke_url=None,  # Microsoft has no token-revocation endpoint; we delete locally.
        display_name="Microsoft",
        scopes=scopes or DEFAULT_SCOPES,
    )


@register(CONNECTOR_ID)
class MicrosoftConnector:
    manifest = MANIFEST
    oauth2_config = staticmethod(oauth2_config)

    @staticmethod
    def file_store(session):
        from core.connectors.microsoft.onedrive import OneDriveFileStore

        return OneDriveFileStore(session)

    @staticmethod
    def mail_box(session):
        from core.connectors.microsoft.outlook import OutlookMailBox

        return OutlookMailBox(session)

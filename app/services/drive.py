"""Google Drive service using a service-account or user OAuth credentials.

For the PayLens use case we store files in the user's own Drive via
credentials obtained during the OAuth consent flow. The access_token from
Google is passed in on each call so we don't need to manage refresh tokens
server-side (the Flutter app holds the refresh token).
"""
import io
import json
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload, MediaIoBaseDownload
from google.oauth2.credentials import Credentials
from fastapi import HTTPException, status


PAYLENS_FOLDER_NAME = "PayLens"


def _drive_service(access_token: str):
    creds = Credentials(token=access_token)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def get_or_create_paylens_folder(access_token: str) -> str:
    """Return the Drive folder ID for the PayLens folder, creating it if absent."""
    service = _drive_service(access_token)

    query = (
        f"name='{PAYLENS_FOLDER_NAME}' and mimeType='application/vnd.google-apps.folder' "
        "and trashed=false"
    )
    results = service.files().list(q=query, fields="files(id)").execute()
    files = results.get("files", [])
    if files:
        return files[0]["id"]

    folder_meta = {
        "name": PAYLENS_FOLDER_NAME,
        "mimeType": "application/vnd.google-apps.folder",
    }
    folder = service.files().create(body=folder_meta, fields="id").execute()
    return folder["id"]


def upload_file_to_drive(
    access_token: str,
    folder_id: str,
    filename: str,
    content: bytes,
    mime_type: str = "application/pdf",
) -> str:
    """Upload bytes to Drive and return the file ID."""
    service = _drive_service(access_token)
    file_meta = {"name": filename, "parents": [folder_id]}
    media = MediaIoBaseUpload(io.BytesIO(content), mimetype=mime_type)
    file = service.files().create(body=file_meta, media_body=media, fields="id").execute()
    return file["id"]


def download_file_from_drive(access_token: str, file_id: str) -> bytes:
    """Download a Drive file and return its raw bytes."""
    service = _drive_service(access_token)
    try:
        request = service.files().get_media(fileId=file_id)
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        return buf.getvalue()
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not fetch file from Drive: {e}",
        )


def upload_json_snapshot(
    access_token: str,
    folder_id: str,
    filename: str,
    data: dict,
) -> str:
    """Store a JSON backup of parsed transaction data alongside the PDF."""
    content = json.dumps(data, ensure_ascii=False, default=str).encode()
    return upload_file_to_drive(
        access_token, folder_id, filename, content, mime_type="application/json"
    )

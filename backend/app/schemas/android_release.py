"""`GET /api/public/mobile/android-latest` (decisions §708)."""

from pydantic import BaseModel, Field


class AndroidReleaseManifest(BaseModel):
    """The website APK's release manifest, schema 1 (decisions §707), as the
    API validated it: the same field names the release workflow writes, so
    the web page and the app parse one shape."""

    schema_: int = Field(default=1, alias="schema")
    version: str
    version_code: int
    tag: str | None = None
    published_at: str | None = None
    apk_url: str
    sha256: str
    size_bytes: int | None = None

    model_config = {"populate_by_name": True}

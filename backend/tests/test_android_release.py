"""`GET /api/public/mobile/android-latest` (decisions §708).

The server reads the website APK's release manifest from GitHub so no
visitor's browser or phone does. Covered here: no credential needed, the
strict validation and APK-URL allowlist, the ten-minute cache, the fallback to
the last good copy (or 503) on an upstream failure, the per-IP rate limit, the
boot-time refusal of a manifest URL off this repo, and that local dev never
reaches GitHub.
"""

from __future__ import annotations

import httpx
import pytest

from app.config import ANDROID_RELEASE_MANIFEST_URL, Settings, settings
from app.main import app
from app.services import android_release as svc

URL = "/api/public/mobile/android-latest"
SHA = "3f" * 32
APK = (
    "https://github.com/jaredhoward-dev/feohledger/releases/download/"
    "mobile-v1.2.3/feohledger-1.2.3.apk"
)
GOOD = {
    "schema": 1,
    "version": "1.2.3",
    "version_code": 7,
    "tag": "mobile-v1.2.3",
    "published_at": "2026-12-07T12:00:00Z",
    "apk_url": APK,
    "sha256": SHA,
    "size_bytes": 31457280,
}


class Upstream:
    """A scripted GitHub: each read pops the next answer (the last one repeats)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(svc.time, "monotonic", c)
    return c


@pytest.fixture
def upstream(monkeypatch):
    """Turn the route on against a scripted upstream; never the network."""

    def _install(*answers) -> Upstream:
        up = Upstream(*answers)
        monkeypatch.setattr(svc, "_transport", httpx.MockTransport(up))
        return up

    monkeypatch.setattr(settings, "android_release_manifest_url", ANDROID_RELEASE_MANIFEST_URL)
    svc.reset_cache_for_tests()
    yield _install
    svc.reset_cache_for_tests()


async def _get(**headers) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(URL, headers=headers)


@pytest.mark.asyncio
async def test_serves_the_validated_manifest_with_no_credentials(upstream, clock):
    up = upstream(GOOD)
    response = await _get()
    assert response.status_code == 200
    assert response.json() == GOOD
    assert response.headers["cache-control"] == "public, max-age=60"
    # The server read the fixed URL, carrying nothing of the visitor's.
    assert [str(r.url) for r in up.requests] == [ANDROID_RELEASE_MANIFEST_URL]
    sent = up.requests[0].headers
    assert "authorization" not in sent and "cookie" not in sent
    assert "x-forwarded-for" not in sent


@pytest.mark.asyncio
async def test_the_answer_is_rebuilt_never_echoed(upstream, clock):
    upstream({**GOOD, "extra": "<script>", "tag": "evil", "size_bytes": -1, "published_at": 5})
    body = (await _get()).json()
    assert "extra" not in body
    assert body["tag"] is None and body["size_bytes"] is None and body["published_at"] is None


@pytest.mark.asyncio
async def test_cached_for_ten_minutes(upstream, clock):
    newer = {
        **GOOD,
        "version": "1.2.4",
        "version_code": 8,
        "apk_url": APK.replace("1.2.3", "1.2.4"),
    }
    up = upstream(GOOD, newer)
    assert (await _get()).json()["version_code"] == 7
    clock.now += svc.FRESH_SECONDS - 1
    assert (await _get()).json()["version_code"] == 7
    assert len(up.requests) == 1
    clock.now += 2
    assert (await _get()).json()["version_code"] == 8
    assert len(up.requests) == 2


@pytest.mark.parametrize(
    "label, manifest",
    [
        ("another schema", {**GOOD, "schema": 2}),
        ("schema as a string", {**GOOD, "schema": "1"}),
        ("a version that is not X.Y.Z", {**GOOD, "version": "1.2"}),
        ("a version with markup", {**GOOD, "version": "1.2.3<b>"}),
        ("a missing version code", {k: v for k, v in GOOD.items() if k != "version_code"}),
        ("a boolean version code", {**GOOD, "version_code": True}),
        ("a fractional version code", {**GOOD, "version_code": 7.5}),
        ("a zero version code", {**GOOD, "version_code": 0}),
        ("a short checksum", {**GOOD, "sha256": "abc"}),
        ("an upper-case checksum", {**GOOD, "sha256": "A" * 64}),
        ("a missing checksum", {k: v for k, v in GOOD.items() if k != "sha256"}),
        ("not an object", [GOOD]),
    ],
)
@pytest.mark.asyncio
async def test_refuses_a_malformed_manifest(upstream, clock, label, manifest):
    upstream(manifest)
    response = await _get()
    assert response.status_code == 503, label
    assert response.json()["detail"]["code"] == "android_release_unavailable"


@pytest.mark.parametrize(
    "apk_url",
    [
        APK.replace("https:", "http:"),
        "https://github.com/someone/else/releases/download/v1/app.apk",
        "https://github.com/jaredhoward-dev/feohledger/releases/download/../../../evil/app.apk",
        "https://github.com/jaredhoward-dev/feohledger/releases/download/%2e%2e/evil/app.apk",
        "https://github.com/jaredhoward-dev/feohledger/releases/download/mobile-v1.2.3/a/b.apk",
        # Another release: a web release's tag, or another mobile version's asset.
        "https://github.com/jaredhoward-dev/feohledger/releases/download/v1.2.3/feohledger-1.2.3.apk",
        "https://github.com/jaredhoward-dev/feohledger/releases/download/mobile-v1.2.2/feohledger-1.2.2.apk",
        "https://github.com/jaredhoward-dev/feohledger/releases/download/.../app.apk",
        "https://github.com/jaredhoward-dev/feohledger/releases/download/mobile-v1.2.3/app.zip",
        APK + "?x=1",
        APK + "#frag",
        "https://github.com.evil.example/jaredhoward-dev/feohledger/releases/download/v/app.apk",
        "https://evil.example/https://github.com/jaredhoward-dev/feohledger/releases/download/v/a.apk",
        "javascript:alert(1)",
        None,
    ],
)
def test_apk_url_allowlist(apk_url):
    assert svc.validate_manifest({**GOOD, "apk_url": apk_url}) is None


def test_this_repos_release_download_is_accepted():
    assert svc.validate_manifest(GOOD) == GOOD


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectTimeout("slow"),
        httpx.ConnectError("down"),
        httpx.Response(500, text="oops"),
        httpx.Response(200, text="not json"),
        httpx.Response(302, headers={"location": "https://evil.example/latest.json"}),
        httpx.Response(200, json={**GOOD, "apk_url": "https://evil.example/app.apk"}),
        httpx.Response(200, content=b" " * (svc.MAX_MANIFEST_BYTES + 1)),
    ],
)
@pytest.mark.asyncio
async def test_upstream_failure_serves_the_last_good_copy(upstream, clock, failure):
    up = upstream(GOOD, failure)
    assert (await _get()).status_code == 200
    clock.now += svc.FRESH_SECONDS + 1
    response = await _get()
    assert response.status_code == 200
    assert response.json() == GOOD
    assert len(up.requests) == 2
    # The failure is remembered briefly: no refetch on every request.
    clock.now += svc.FAILURE_BACKOFF_SECONDS - 1
    assert (await _get()).json() == GOOD
    assert len(up.requests) == 2


@pytest.mark.asyncio
async def test_upstream_failure_with_no_good_copy_is_503(upstream, clock):
    up = upstream(httpx.ConnectTimeout("slow"), GOOD)
    response = await _get()
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "android_release_unavailable"
    assert response.headers["retry-after"] == "60"
    # Backed off, then retried.
    clock.now += svc.FAILURE_BACKOFF_SECONDS + 1
    assert (await _get()).status_code == 200
    assert len(up.requests) == 2


@pytest.mark.asyncio
async def test_nothing_published_yet_is_404(upstream, clock):
    upstream(httpx.Response(404, text="Not Found"))
    response = await _get()
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "android_release_not_published"


@pytest.mark.asyncio
async def test_a_404_after_a_good_read_keeps_the_good_copy(upstream, clock):
    upstream(GOOD, httpx.Response(404, text="Not Found"))
    await _get()
    clock.now += svc.FRESH_SECONDS + 1
    response = await _get()
    assert response.status_code == 200 and response.json() == GOOD


@pytest.mark.asyncio
async def test_rate_limited_per_ip(upstream, clock, monkeypatch):
    upstream(GOOD)
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "android_release_rate_limit_per_minute", 3)
    for _ in range(3):
        assert (await _get()).status_code == 200
    response = await _get()
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "rate_limited"


@pytest.mark.asyncio
async def test_off_in_local_dev_and_never_reaches_github(monkeypatch):
    """Unset outside a deployed environment means off: 'not published', no fetch."""

    def _no_network(request):  # pragma: no cover - failing is the assertion
        raise AssertionError(f"fetched {request.url}")

    monkeypatch.setattr(settings, "android_release_manifest_url", None)
    monkeypatch.setattr(svc, "_transport", httpx.MockTransport(_no_network))
    svc.reset_cache_for_tests()
    assert not settings.is_deployed
    response = await _get()
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "android_release_not_published"


def test_deployed_default_is_the_real_manifest_and_empty_turns_it_off():
    deployed = Settings.model_construct(environment="production", android_release_manifest_url=None)
    assert deployed.android_release_manifest_source == ANDROID_RELEASE_MANIFEST_URL
    local = Settings.model_construct(environment="development", android_release_manifest_url=None)
    assert local.android_release_manifest_source == ""
    off = Settings.model_construct(environment="production", android_release_manifest_url=" ")
    assert off.android_release_manifest_source == ""


@pytest.mark.parametrize(
    "url",
    [
        "http://raw.githubusercontent.com/jaredhoward-dev/feohledger/mobile-releases/android/latest.json",
        "https://raw.githubusercontent.com/someone/else/main/latest.json",
        "https://raw.githubusercontent.com/jaredhoward-dev/feohledger/../../x/latest.json",
        "https://169.254.169.254/latest/meta-data",
        "https://raw.githubusercontent.com.evil.example/jaredhoward-dev/feohledger/a/b.json",
        "https://raw.githubusercontent.com/jaredhoward-dev/feohledger/a/b.json?x=1",
    ],
)
def test_a_manifest_url_off_this_repo_refuses_to_boot(url):
    with pytest.raises(ValueError, match="FEOH_ANDROID_RELEASE_MANIFEST_URL"):
        Settings(android_release_manifest_url=url)

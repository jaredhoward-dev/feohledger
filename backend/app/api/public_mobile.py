"""Public facts the website and the mobile app need before anyone signs in.

``GET /api/public/mobile/android-latest`` — the current website APK's release
manifest (decisions §707), read by the SERVER from GitHub and served from here
so a visitor's browser or phone never contacts GitHub in the background
(decisions §708). Public by design: the ``/download`` page is for people who
have not signed in, and the app's update check runs before and regardless of
sign-in. It carries no identity, no tenant and no personal data, takes no
parameters, and is bounded by a per-IP rate limit. Listed in
``tests/test_rbac.py::PUBLIC_BY_DESIGN``.

Answers: 200 with the validated manifest; 404 ``android_release_not_published``
when nothing is published (or the feature is off, as in local dev); 503
``android_release_unavailable`` when GitHub cannot be read and no good copy is
cached. Never an unvalidated value (``services/android_release.py``).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.config import settings
from app.schemas.android_release import AndroidReleaseManifest
from app.services.android_release import latest_android_release
from app.services.rate_limit import check_rate_limit

router = APIRouter(prefix="/public/mobile", tags=["public"])

ANDROID_RELEASE_NOT_PUBLISHED = "android_release_not_published"
ANDROID_RELEASE_UNAVAILABLE = "android_release_unavailable"

#: Browsers and the app may reuse an answer briefly; the server's own cache
#: is what bounds GitHub traffic.
_CACHE_CONTROL = "public, max-age=60"


@router.get(
    "/android-latest",
    response_model=AndroidReleaseManifest,
    responses=refusal_responses({404: "No Android release is published yet."}),
)
async def android_latest(request: Request, response: Response) -> AndroidReleaseManifest:
    await check_rate_limit(
        "android_release",
        request,
        limit=settings.android_release_rate_limit_per_minute,
        window_seconds=60,
    )
    read = await latest_android_release()
    if read.outcome == "ready" and read.manifest is not None:
        response.headers["Cache-Control"] = _CACHE_CONTROL
        return AndroidReleaseManifest.model_validate(read.manifest)
    if read.outcome == "none":
        raise HTTPException(
            status_code=404,
            detail=coded_refusal(
                ANDROID_RELEASE_NOT_PUBLISHED,
                "No Android release has been published yet.",
            ),
            headers={"Cache-Control": _CACHE_CONTROL},
        )
    raise HTTPException(
        status_code=503,
        detail=coded_refusal(
            ANDROID_RELEASE_UNAVAILABLE,
            "The latest Android release could not be checked. Try again shortly.",
        ),
        headers={"Cache-Control": "no-store", "Retry-After": "60"},
    )

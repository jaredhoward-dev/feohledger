"""Where Claude runs a tenant's requests (`inference_geo`, decisions §1011).

The ONE place that turns a tenant's data-residency choice
(``settings.residency.region``, `services/data_residency`) into the Messages
API's per-request ``inference_geo``. Every Claude call sends
:func:`inference_geo_param`; `tests/test_inference_geo.py` fails on one that
does not.

What the API offers (platform.claude.com/docs/en/manage-claude/data-residency,
checked 2026-12-26): ``"us"`` (US infrastructure only, every token price
x 1.1) and ``"global"`` (the default). There is no EU, UK, Canadian or
Australian value. Claude 4.6 and later accept the field; an earlier model, or a
value outside the workspace's ``allowed_inference_geos``, is a 400.

So:

* **``us`` chosen** → ``inference_geo="us"``, on FeohLedger's key and on a BYOK
  org's own Anthropic key alike: the choice is about the tenant's data, not
  about who pays for the call.
* **no region chosen, or no tenant** (the post-deploy smoke) → the field is
  omitted, and the Anthropic workspace's own default applies. The platform
  default region (``DEFAULT_REGION``) is NOT a choice and pins nothing.
* **a region the API does not offer** → omitted too, never the nearest value.
  :func:`inference_status` says so to the tenant's admin.
* **a model that predates the field** → omitted and logged, because sending it
  would fail every read; :func:`inference_status` reports the pin as not held.

A refusal of the value is never retried without it: that would run the request
somewhere the tenant ruled out.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass

from app.config import settings
from app.services.data_residency import chosen_region

logger = logging.getLogger(__name__)

#: Residency region → the API's `inference_geo`. A region missing here is one
#: Claude cannot be limited to. Add a row only when the docs list the value.
REGION_INFERENCE_GEO: dict[str, str] = {"us": "us"}

#: Models that answer 400 to the field: everything before Claude 4.6. The old
#: ids are a closed set, so a newer id is sent the field without a list to
#: maintain here.
_MODELS_WITHOUT_GEO = re.compile(
    r"^claude-(?:instant|[123](?:[-.]|$)|(?:opus|sonnet|haiku)-4(?:-[015])?(?:-\d{8}|-latest)?$)"
)

STATUS_PINNED = "pinned"
STATUS_NOT_PINNED = "not_pinned"

# Why requests are not pinned. Stable tokens; the UI maps them to copy.
REASON_NO_REGION_CHOSEN = "no_region_chosen"
REASON_REGION_NOT_OFFERED = "region_not_offered"
REASON_MODEL_UNSUPPORTED = "model_unsupported"


def inference_geo_for(org_settings: Mapping | None) -> str | None:
    """The ``inference_geo`` this tenant's choice asks for, or ``None``."""
    return REGION_INFERENCE_GEO.get(chosen_region(org_settings) or "")


def model_takes_inference_geo(model: str) -> bool:
    return _MODELS_WITHOUT_GEO.match(model.strip().lower()) is None


def inference_geo_param(inference_geo: str | None, model: str) -> dict[str, str]:
    """The keyword to merge into a Messages call: ``{"inference_geo": …}`` or ``{}``."""
    if not inference_geo:
        return {}
    if not model_takes_inference_geo(model):
        logger.warning(
            "Claude inference_geo '%s' not sent: model '%s' does not support it",
            inference_geo,
            model,
        )
        return {}
    return {"inference_geo": inference_geo}


@dataclass(frozen=True)
class InferenceStatus:
    """What the tenant's choice does to its Claude requests today."""

    status: str
    inference_geo: str | None
    reason: str | None = None


def _claude_models(org_settings: Mapping | None) -> set[str]:
    """Every Claude model this tenant's requests may go to."""
    # The assistant is always FeohLedger's own Claude, whatever the org brings.
    models = {settings.assistant_model or settings.extraction_model}
    extraction = (org_settings or {}).get("extraction")
    if not isinstance(extraction, Mapping) or extraction.get("program_type") != "byok":
        return models | {
            settings.extraction_model,
            settings.audit_summary_model or settings.extraction_model,
        }
    if extraction.get("provider") == "claude_vision":
        own = extraction.get("model")
        models |= (
            {str(own)}
            if own
            else {
                settings.extraction_model,
                settings.audit_summary_model or settings.extraction_model,
            }
        )
    return models


def inference_status(org_settings: Mapping | None) -> InferenceStatus:
    """Whether this tenant's Claude requests are pinned, and if not, why.

    About Claude only: another provider a BYOK org connected takes no
    instruction from here.
    """
    if chosen_region(org_settings) is None:
        return InferenceStatus(STATUS_NOT_PINNED, None, REASON_NO_REGION_CHOSEN)
    geo = inference_geo_for(org_settings)
    if geo is None:
        return InferenceStatus(STATUS_NOT_PINNED, None, REASON_REGION_NOT_OFFERED)
    if not all(model_takes_inference_geo(m) for m in _claude_models(org_settings)):
        return InferenceStatus(STATUS_NOT_PINNED, None, REASON_MODEL_UNSUPPORTED)
    return InferenceStatus(STATUS_PINNED, geo)

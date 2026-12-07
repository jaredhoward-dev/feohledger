// Settings suspended because a partner's team member who last wrote them left
// the partner or the partner stopped managing this workspace (decisions §703).
// A suspended item works as if it were not configured until the workspace's
// owner or one of its own (independent) admins confirms it again. Backend:
// `backend/app/api/organization_suspended_config.py`.
import { api } from "#lib/api.ts";
import { withSensitiveStepUp } from "#lib/stores/sensitiveStepUp.svelte.ts";

export type SuspendedConfigKind =
  "sso" | "credential" | "webhook" | "custom_domain" | "email_intake";

export interface SuspendedConfigItem {
  id: string;
  kind: SuspendedConfigKind;
  item_key: string;
  /** On-screen name (a provider block, a webhook's host, a domain). */
  label: string | null;
  written_by_id: string | null;
  suspended_at: string;
  /** `partner_staff_removed` | `partner_detached`. */
  reason: string | null;
}

export interface SuspendedConfigList {
  items: SuspendedConfigItem[];
  /** The caller is the owner or an independent admin. */
  can_confirm: boolean;
}

const BASE = "/api/organization/suspended-config";

export const listSuspendedConfig = () => api.get<SuspendedConfigList>(BASE);

/** Confirm one item again (second factor via the root step-up prompt; a
 *  cancel rejects with `StepUpCancelled`). Answers the remaining list. */
export const reconfirmSuspendedConfig = (id: string) =>
  withSensitiveStepUp("config_reconfirm", (stepUp) =>
    api.post<SuspendedConfigList>(
      `${BASE}/${id}/confirm`,
      stepUp ? { step_up: stepUp } : {},
    ),
  );

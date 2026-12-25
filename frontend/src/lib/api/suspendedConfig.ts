// Settings suspended because a partner's team member who last wrote them left
// the partner or the partner stopped managing this workspace (decisions §703).
// A suspended item works as if it were not configured until the workspace's
// owner or one of its own (independent) admins confirms it again. Backend:
// `backend/app/api/organization_suspended_config.py`.
import { api } from "#lib/api.ts";
import { withSensitiveStepUp } from "#lib/stores/sensitiveStepUp.svelte.ts";
import type { MoneyString } from "#lib/utils/money.ts";

export type SuspendedConfigKind =
  | "sso"
  | "credential"
  | "webhook"
  | "custom_domain"
  | "email_intake"
  | "control";

/** Where payments or cards go now, in parts for the page to label. */
export interface ControlRail {
  rail: "payments" | "cards";
  /** The provider's key; null when none is chosen. */
  provider: string | null;
  /** Picked by the card region rather than chosen. */
  provider_auto?: boolean;
  environment: "sandbox" | "live";
  mode?: "processor" | "record_only" | null;
  program?: "platform" | "byok" | null;
  /** The country code cards are issued in. */
  region?: string | null;
}

export interface SuspendedConfigItem {
  id: string;
  kind: SuspendedConfigKind;
  item_key: string;
  /** On-screen name (a provider block, a webhook's host, a domain, a
   *  workflow or a role). */
  label: string | null;
  /** What it points at: the IdP, the domain, the webhook URL, the
   *  credential's provider, the intake address. For a control, its present
   *  value: `on` / `off` or the masked accounts (`amount` and `rails` hold
   *  the others). */
  target: string | null;
  /** The CFO threshold and the currency it is in (null: unknown). */
  amount?: MoneyString | null;
  currency?: string | null;
  /** The payment and card provider control. */
  rails?: ControlRail[];
  /** Who last changed it, as the roster shows them to admins. */
  written_by_id: string | null;
  written_by_name: string | null;
  written_by_email: string | null;
  /** Null for a live item that only needs confirming (`suspended` false). */
  suspended_at: string | null;
  /** False: it works, but someone who is not one of the workspace's own
   *  admins wrote it or part of it. Confirmed the same way; never discarded
   *  from here. */
  suspended: boolean;
  /** A payment control (`kind` "control") whose writer left: still in force,
   *  listed for review (decisions §948). The two segregation opt-outs
   *  alone are treated as on meanwhile. */
  flagged?: boolean;
  /** `partner_staff_removed` | `partner_detached`. */
  reason: string | null;
}

export interface SuspendedConfigList {
  items: SuspendedConfigItem[];
  /** The caller is the owner or an independent admin. */
  can_confirm: boolean;
  /** The workspace's owner, who can always confirm (null: no owner). */
  owner_name: string | null;
  owner_email: string | null;
  /** Payments paid here still waiting to be written to the ERP while its
   *  credential is suspended (decisions §703); null when unreadable. */
  deferred_erp_writebacks?: number | null;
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

/** Delete one item instead of turning it back on (the same people and the
 *  same second factor as confirming). Answers the remaining list. */
export const discardSuspendedConfig = (id: string) =>
  withSensitiveStepUp("config_discard", (stepUp) =>
    api.post<SuspendedConfigList>(
      `${BASE}/${id}/discard`,
      stepUp ? { step_up: stepUp } : {},
    ),
  );

/** Whether this page's own host is a paused custom domain, and its
 *  workspace's platform address (public; asked on a vanity host only). */
export interface CustomDomainStatus {
  paused: boolean;
  platform_url: string | null;
}

export const getCustomDomainStatus = () =>
  api.get<CustomDomainStatus>("/api/custom-domain-status");

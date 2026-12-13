/**
 * A workspace's policy for the phone's device session
 * (`settings.security.device_sessions`, decisions §796, §818).
 *
 * The phone app stays signed in on a device session for the platform's idle
 * and absolute limits. A workspace may turn that off, or shorten either limit
 * (never lengthen it). Read and written by Organization → Security through
 * `PATCH /api/organization`; the backend validates the same rule
 * (`services/device_session_policy.validate_policy`).
 */

/** The stored block. `null` limit: the platform's own applies. */
export interface DeviceSessionPolicy {
  enabled: boolean;
  idle_days: number | null;
  absolute_days: number | null;
}

/** The platform's limits, which a workspace may shorten but not exceed. */
export interface DeviceSessionLimits {
  idle_days: number;
  absolute_days: number;
}

/** `settings.security` as the admin read returns it. */
export interface SecuritySettings {
  device_sessions?: Partial<DeviceSessionPolicy> | null;
  /** Advisory, admin read only, never stored. */
  device_session_limits?: DeviceSessionLimits;
}

/** The form's state: limits as typed, blank for "the platform's". */
export interface DeviceSessionForm {
  enabled: boolean;
  idleDays: string;
  absoluteDays: string;
}

function dayCount(value: unknown): string {
  return typeof value === "number" && Number.isInteger(value) && value >= 1
    ? String(value)
    : "";
}

/** The form a stored block (or none: on, the platform's limits) reads as. */
export function deviceSessionForm(
  security: SecuritySettings | null | undefined,
): DeviceSessionForm {
  const stored = security?.device_sessions;
  return {
    enabled: stored?.enabled !== false,
    idleDays: dayCount(stored?.idle_days),
    absoluteDays: dayCount(stored?.absolute_days),
  };
}

/** Which limit field is out of range, or `null` when the form can be saved. */
export function deviceSessionFormError(
  form: DeviceSessionForm,
  limits: DeviceSessionLimits | undefined,
): "idleDays" | "absoluteDays" | null {
  if (!form.enabled) return null;
  const fields: ["idleDays" | "absoluteDays", number | undefined][] = [
    ["idleDays", limits?.idle_days],
    ["absoluteDays", limits?.absolute_days],
  ];
  for (const [field, ceiling] of fields) {
    const raw = form[field].trim();
    if (raw === "") continue;
    if (!/^\d+$/.test(raw)) return field;
    const value = Number(raw);
    if (value < 1 || (ceiling !== undefined && value > ceiling)) return field;
  }
  return null;
}

/** The block a save sends. Off keeps no limits; blank sends null. */
export function deviceSessionPatch(
  form: DeviceSessionForm,
): DeviceSessionPolicy {
  if (!form.enabled)
    return { enabled: false, idle_days: null, absolute_days: null };
  const days = (raw: string) => (raw.trim() === "" ? null : Number(raw.trim()));
  return {
    enabled: true,
    idle_days: days(form.idleDays),
    absolute_days: days(form.absoluteDays),
  };
}

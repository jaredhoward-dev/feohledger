// Two single-key organization controls with their own audited writers
// (`backend/app/api/organization_controls.py`, decisions §502): the
// line-total reconciliation check and the exception-agent autonomy level.

import type { MessageKey } from '#lib/i18n/messages.ts';
import type { MoneyString } from '#lib/utils/money.ts';

/** `settings.fraud_rules` key owned by `PUT /api/organization/line-total-check`. */
export const LINE_TOTAL_RULE = 'line_total_mismatch_enabled';

/** Mirrors `organization_controls.AutonomyLevel`, safest first. */
export const AUTONOMY_LEVELS = ['conservative', 'balanced', 'aggressive'] as const;
export type AutonomyLevel = (typeof AUTONOMY_LEVELS)[number];

export interface LineTotalCheckSetting {
	enabled: boolean;
}

export interface AutonomySetting {
	autonomy_level: AutonomyLevel;
}

/**
 * `GET/PUT /api/organization/close-materiality` (decisions §919): the vendor
 * close-readiness threshold. Amounts are exact decimal strings. `materiality`
 * and `currency` are `null` while the platform default applies; `currency`
 * differs from `reporting_currency` when that changed after the figure was set.
 */
export interface CloseMaterialitySetting {
	materiality: MoneyString | null;
	currency: string | null;
	/** What a new figure is set in; `''` when it is misconfigured. */
	reporting_currency: string;
	platform_default: MoneyString;
}

/**
 * `GET/PUT /api/organization/privacy-contact` (decisions §950): the address
 * told of sub-processor changes beside the administrators, or `null`.
 */
export interface PrivacyContactSetting {
	email: string | null;
}

/**
 * The fraud-rules block as the generic `PATCH /api/organization` should carry
 * it: without the key the line-total panel owns. The Fraud Detection form is
 * filled from the defaults, so its copy of that key can be stale after the
 * line-total panel saves; omitting it lets the server carry the stored value
 * instead of refusing a mismatch.
 */
export function withoutOwnedFraudKeys<T extends object>(rules: T): T {
	const copy = { ...rules } as Record<string, unknown>;
	delete copy[LINE_TOTAL_RULE];
	return copy as T;
}

const LABEL_KEYS: Record<AutonomyLevel, MessageKey> = {
	conservative: 'org.agentAutonomy.conservative',
	balanced: 'org.agentAutonomy.balanced',
	aggressive: 'org.agentAutonomy.aggressive'
};

const HINT_KEYS: Record<AutonomyLevel, MessageKey> = {
	conservative: 'org.agentAutonomy.conservativeHint',
	balanced: 'org.agentAutonomy.balancedHint',
	aggressive: 'org.agentAutonomy.aggressiveHint'
};

export function autonomyLabelKey(level: AutonomyLevel): MessageKey {
	return LABEL_KEYS[level];
}

export function autonomyHintKey(level: AutonomyLevel): MessageKey {
	return HINT_KEYS[level];
}

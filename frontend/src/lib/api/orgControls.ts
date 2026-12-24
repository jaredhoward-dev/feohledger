/**
 * The single-setting organization controls (admin only) —
 * `backend/app/api/organization_controls.py`, decisions §502, and
 * `organization_close_materiality.py`, §919, and
 * `organization_privacy_contact.py`, §950. Each GET reads
 * the effective value; each PUT is audited and answers 503 with nothing saved
 * when the audit row cannot be written.
 */
import { api } from '#lib/api.ts';
import type {
	AutonomyLevel,
	AutonomySetting,
	CloseMaterialitySetting,
	LineTotalCheckSetting,
	PrivacyContactSetting
} from '#lib/types/orgControls.ts';
import type { MoneyString } from '#lib/utils/money.ts';

const LINE_TOTAL = '/api/organization/line-total-check';
const AUTONOMY = '/api/organization/exception-agents/autonomy';
const CLOSE_MATERIALITY = '/api/organization/close-materiality';
const PRIVACY_CONTACT = '/api/organization/privacy-contact';

export function getLineTotalCheck(): Promise<LineTotalCheckSetting> {
	return api.get<LineTotalCheckSetting>(LINE_TOTAL);
}

export function saveLineTotalCheck(enabled: boolean): Promise<LineTotalCheckSetting> {
	return api.put<LineTotalCheckSetting>(LINE_TOTAL, { enabled });
}

export function getAgentAutonomy(): Promise<AutonomySetting> {
	return api.get<AutonomySetting>(AUTONOMY);
}

export function saveAgentAutonomy(level: AutonomyLevel): Promise<AutonomySetting> {
	return api.put<AutonomySetting>(AUTONOMY, { autonomy_level: level });
}

export function getCloseMateriality(): Promise<CloseMaterialitySetting> {
	return api.get<CloseMaterialitySetting>(CLOSE_MATERIALITY);
}

/** Set the figure, naming the currency it was typed in, or clear it (`null`). */
export function saveCloseMateriality(
	figure: { materiality: MoneyString; currency: string } | null
): Promise<CloseMaterialitySetting> {
	return api.put<CloseMaterialitySetting>(CLOSE_MATERIALITY, figure ?? { materiality: null });
}

export function getPrivacyContact(): Promise<PrivacyContactSetting> {
	return api.get<PrivacyContactSetting>(PRIVACY_CONTACT);
}

/** Set the address, or remove it (`null`). */
export function savePrivacyContact(email: string | null): Promise<PrivacyContactSetting> {
	return api.put<PrivacyContactSetting>(PRIVACY_CONTACT, { email });
}

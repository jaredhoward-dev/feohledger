/**
 * The supplier portal's bank form: which fields a destination country needs,
 * and the field-coded errors the backend answers with.
 *
 * Mirrors `backend/app/schemas/portal.py` (`portal_bank_layout`,
 * `PORTAL_BANK_LAYOUT_FIELDS`, `portal_bank_field_errors`). The backend is the
 * authority and re-checks everything; this copy only lets the form ask for the
 * right fields and say what is missing before a round trip.
 * `backend/tests/test_portal_bank_form_rules.py` pins `IBAN_COUNTRIES` and the
 * layout table to the backend's.
 */

export type BankLayout = 'us' | 'gb' | 'iban' | 'swift';

export type BankField =
	| 'bank_name'
	| 'country'
	| 'account_number'
	| 'routing_number'
	| 'wire_routing_number'
	| 'sort_code'
	| 'iban'
	| 'swift_bic';

/** `required` | `invalid` | `country_mismatch`, as the backend codes them. */
export type BankFieldError = 'required' | 'invalid' | 'country_mismatch';

export const LAYOUT_FIELDS: Record<BankLayout, BankField[]> = {
	us: ['routing_number', 'account_number'],
	gb: ['sort_code', 'account_number'],
	iban: ['iban', 'swift_bic'],
	swift: ['swift_bic', 'account_number'],
};

/** Every country with a registered IBAN length (`app/utils/banking._IBAN_LENGTHS`). */
export const IBAN_COUNTRIES: ReadonlySet<string> = new Set([
	'AD', 'AE', 'AL', 'AT', 'AZ', 'BA', 'BE', 'BG', 'BH', 'BR', 'BY', 'CH', 'CR', 'CY', 'CZ',
	'DE', 'DK', 'DO', 'EE', 'EG', 'ES', 'FI', 'FO', 'FR', 'GB', 'GE', 'GI', 'GL', 'GR', 'GT',
	'HR', 'HU', 'IE', 'IL', 'IQ', 'IS', 'IT', 'JO', 'KW', 'KZ', 'LB', 'LC', 'LI', 'LT', 'LU',
	'LV', 'MC', 'MD', 'ME', 'MK', 'MR', 'MT', 'MU', 'NL', 'NO', 'PK', 'PL', 'PS', 'PT', 'QA',
	'RO', 'RS', 'SA', 'SC', 'SE', 'SI', 'SK', 'SM', 'ST', 'SV', 'TL', 'TN', 'TR', 'UA', 'VA',
	'VG', 'XK',
]);

/** ISO 3166-1 alpha-2 codes offered in the country select. Names come from
 *  `Intl.DisplayNames` in the reader's language. */
export const COUNTRY_CODES: readonly string[] = (
	'AD AE AF AG AI AL AM AO AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR ' +
	'BS BT BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ ' +
	'EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GT GU GW ' +
	'GY HK HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY ' +
	'KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU ' +
	'MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT ' +
	'PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SK SL SM SN SO SR SS ST SV SX SY SZ TC TD ' +
	'TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS XK YE ' +
	'YT ZA ZM ZW'
).split(' ');

export function bankLayout(country: string): BankLayout | null {
	const code = country.trim().toUpperCase();
	if (!/^[A-Z]{2}$/.test(code)) return null;
	if (code === 'US') return 'us';
	if (code === 'GB') return 'gb';
	if (IBAN_COUNTRIES.has(code)) return 'iban';
	return 'swift';
}

/** The fields this layout shows, in form order. `wire_routing_number` is
 *  optional and US-only. */
export function visibleFields(layout: BankLayout | null): BankField[] {
	switch (layout) {
		case 'us':
			return ['bank_name', 'routing_number', 'wire_routing_number', 'account_number'];
		case 'gb':
			return ['bank_name', 'sort_code', 'account_number'];
		case 'iban':
			return ['bank_name', 'iban', 'swift_bic'];
		case 'swift':
			return ['bank_name', 'swift_bic', 'account_number'];
		default:
			return [];
	}
}

/** The payload for the visible fields only, trimmed, blanks dropped, so a
 *  field left over from another country's layout is never sent. */
export function bankPayload(
	country: string,
	values: Partial<Record<BankField, string>>
): Record<string, string> {
	const layout = bankLayout(country);
	const out: Record<string, string> = {};
	if (country.trim()) out.country = country.trim().toUpperCase();
	for (const field of visibleFields(layout)) {
		const value = (values[field] ?? '').trim();
		if (value) out[field] = value;
	}
	return out;
}

/** The missing required fields, before submitting. Format checks are the
 *  backend's; it answers them by field too. */
export function missingFields(
	country: string,
	values: Partial<Record<BankField, string>>
): Partial<Record<BankField, BankFieldError>> {
	const layout = bankLayout(country);
	if (!layout) return { country: country.trim() ? 'invalid' : 'required' };
	const errors: Partial<Record<BankField, BankFieldError>> = {};
	for (const field of LAYOUT_FIELDS[layout]) {
		if (!(values[field] ?? '').trim()) errors[field] = 'required';
	}
	return errors;
}

/** The `params.fields` map of a `bank_details_invalid` refusal, keeping only
 *  known fields and codes; `null` for any other error. */
export function serverFieldErrors(
	err: unknown
): Partial<Record<BankField, BankFieldError>> | null {
	const e = err as { code?: unknown; params?: { fields?: unknown } } | null;
	if (!e || e.code !== 'bank_details_invalid') return null;
	const fields = e.params?.fields;
	if (!fields || typeof fields !== 'object') return null;
	const out: Partial<Record<BankField, BankFieldError>> = {};
	for (const [field, code] of Object.entries(fields as Record<string, unknown>)) {
		if (code === 'required' || code === 'invalid' || code === 'country_mismatch') {
			out[field as BankField] = code;
		}
	}
	return out;
}

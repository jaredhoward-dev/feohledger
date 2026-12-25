import type { MessageKey } from '#lib/i18n/messages.ts';
import type { SanctionsCheck } from '#lib/types/vendor.ts';

type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;

/** The note a screening-history row carries when the check may not be this
 *  vendor's own (a merge moved it here, decisions §946), or null when it is. */
export function screenedVendorNote(
	check: Pick<SanctionsCheck, 'screened' | 'screened_vendor_name'>,
	t: Translate
): string | null {
	if (check.screened === 'this') return null;
	if (check.screened !== 'merged') return t('vendors.screening.history.unknown');
	return check.screened_vendor_name
		? t('vendors.screening.history.merged', { name: check.screened_vendor_name })
		: t('vendors.screening.history.mergedDeleted');
}

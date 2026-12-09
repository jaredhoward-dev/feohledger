import type { Page } from '@playwright/test';
import { API_BASE, authedTenantHeaders, deleteVendorsWhere, expect } from '../fixtures/helpers';

/**
 * Shared by the /vendors **Portal users** specs (`portal-user-reset.spec.ts`,
 * `portal-user-deactivate.spec.ts`): a fresh vendor with one invited portal
 * login for the length of a test body, and the dialog that lists it.
 */

export interface PortalUserFixture {
	vendorId: string;
	vendorUserId: string;
	vendorName: string;
	email: string;
	fullName: string;
}

/**
 * Create the vendor and its portal login, run `body`, then remove the vendor
 * whatever `body` did (`deleteVendorsWhere` owns the vendors graph, and
 * `vendor_users` cascades).
 */
export async function withVendorPortalUser(
	page: Page,
	label: string,
	body: (fixture: PortalUserFixture) => Promise<void>
): Promise<void> {
	const stamp = Date.now();
	const headers = await authedTenantHeaders(page);
	const vendorName = `E2E Portal ${label} ${stamp}`;
	const email = `e2e-portal-${label.toLowerCase()}-${stamp}@example.test`;
	const fullName = `E2E ${label} Contact`;
	const created = await page.request.post(`${API_BASE}/api/vendors`, {
		headers,
		data: { name: vendorName }
	});
	expect(created.status()).toBe(201);
	const vendorId = (await created.json()).id as string;
	const invited = await page.request.post(`${API_BASE}/api/vendors/${vendorId}/portal-users`, {
		headers,
		data: { email, full_name: fullName }
	});
	try {
		expect(invited.status()).toBe(201);
		const vendorUserId = (await invited.json()).user.id as string;
		await body({ vendorId, vendorUserId, vendorName, email, fullName });
	} finally {
		deleteVendorsWhere(`id='${vendorId}'`);
	}
}

export async function openPortalUsers(page: Page, vendorName: string) {
	await page.goto(`/vendors?search=${encodeURIComponent(vendorName)}`);
	const row = page.locator('table tbody tr', { hasText: vendorName });
	await expect(row).toHaveCount(1);
	await row.getByRole('button', { name: `Portal users for ${vendorName}` }).click();
	const dialog = page.getByRole('dialog', { name: 'Supplier portal users' });
	await expect(dialog).toBeVisible();
	return dialog;
}

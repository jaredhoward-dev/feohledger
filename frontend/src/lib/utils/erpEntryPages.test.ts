import { describe, expect, it } from 'vitest';
import {
	erpReconnectSettingsPath,
	isErpConnectPage,
	isPublicErpPage,
	readReconnectIntent,
	withoutReconnectIntent
} from './erpEntryPages.ts';

// QuickBooks' Disconnect and Connect/Reconnect URLs (decisions §692).
describe('erpEntryPages', () => {
	it('knows its two pages, with or without a trailing slash', () => {
		expect(isPublicErpPage('/erp/quickbooks/disconnected')).toBe(true);
		expect(isPublicErpPage('/erp/quickbooks/disconnected/')).toBe(true);
		expect(isPublicErpPage('/erp/quickbooks/connect')).toBe(false);
		expect(isErpConnectPage('/erp/quickbooks/connect/')).toBe(true);
		expect(isErpConnectPage('/erp/quickbooks/connected')).toBe(false);
	});

	it('builds the settings path with the reconnect intent', () => {
		expect(erpReconnectSettingsPath()).toBe('/organization?section=erp&erp_reconnect=quickbooks_online');
	});

	it('reads only a key-shaped intent', () => {
		expect(readReconnectIntent(new URLSearchParams('erp_reconnect=quickbooks_online'))).toBe(
			'quickbooks_online'
		);
		for (const bad of ['', 'QuickBooks', '../x', 'a'.repeat(65)]) {
			expect(readReconnectIntent(new URLSearchParams({ erp_reconnect: bad }))).toBeNull();
		}
	});

	it('strips the intent and keeps the rest of the URL', () => {
		expect(
			withoutReconnectIntent('http://x.test/organization?section=erp&erp_reconnect=quickbooks_online#a')
		).toBe('/organization?section=erp#a');
		expect(withoutReconnectIntent('http://x.test/organization?section=erp')).toBeNull();
	});
});

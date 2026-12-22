import { describe, expect, it } from 'vitest';
import { tenantWebhookUrl } from './webhookUrl.ts';

describe('tenantWebhookUrl', () => {
	it('builds the per-tenant card route on the API origin (decisions §830)', () => {
		expect(
			tenantWebhookUrl('https://api.example.com', 'https://acme.example.com', 'cards', 'acme', 'lithic')
		).toBe('https://api.example.com/api/cards/webhook/acme/lithic');
		expect(
			tenantWebhookUrl('https://api.example.com', 'https://acme.example.com', 'cards', 'acme', 'nium')
		).toBe('https://api.example.com/api/cards/webhook/acme/nium');
	});

	it('builds the payment route the same way', () => {
		expect(
			tenantWebhookUrl('https://api.example.com', 'x', 'payments', 'acme', 'modern_treasury')
		).toBe('https://api.example.com/api/payments/webhook/acme/modern_treasury');
	});

	it('falls back to the page origin on a vanity host (same-origin API)', () => {
		expect(tenantWebhookUrl('', 'https://ap.acme.test', 'cards', 'acme', 'lithic')).toBe(
			'https://ap.acme.test/api/cards/webhook/acme/lithic'
		);
	});

	it('names the tenant in the path only, never as a second sub-domain', () => {
		const url = tenantWebhookUrl('', 'http://acme.localhost:7777', 'payments', 'acme', 'modern_treasury');
		expect(url).toBe('http://acme.localhost:7777/api/payments/webhook/acme/modern_treasury');
		expect(url).not.toContain('acme.acme.');
	});

	it('never doubles a trailing slash', () => {
		expect(tenantWebhookUrl('http://localhost:8000/', 'x', 'cards', 'acme', 'lithic')).toBe(
			'http://localhost:8000/api/cards/webhook/acme/lithic'
		);
	});

	it('is empty until the slug, the provider and an origin are all known', () => {
		expect(tenantWebhookUrl('https://api.example.com', 'x', 'cards', '', 'lithic')).toBe('');
		expect(tenantWebhookUrl('https://api.example.com', 'x', 'cards', 'acme', '')).toBe('');
		expect(tenantWebhookUrl('', '', 'cards', 'acme', 'lithic')).toBe('');
	});
});

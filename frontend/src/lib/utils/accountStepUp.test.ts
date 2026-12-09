import { describe, expect, it } from 'vitest';
import {
	buildAccountProof,
	initialNeeds,
	isWrongProof,
	needsFromRefusal,
	proofReady
} from './accountStepUp.ts';

function refusal(code: string, extra: Record<string, unknown> = {}): Error {
	return Object.assign(new Error(code), { code, params: {}, ...extra });
}

describe('initialNeeds', () => {
	it('asks a password account without MFA for the password only', () => {
		expect(
			initialNeeds({ has_password: true, password_sign_in_closed: false, mfa_enabled: false })
		).toEqual(['password']);
	});

	it('asks a password account with an authenticator for both', () => {
		expect(
			initialNeeds({ has_password: true, password_sign_in_closed: false, mfa_enabled: true })
		).toEqual(['password', 'second_factor']);
	});

	it('asks an account with no usable password for its second factor', () => {
		expect(
			initialNeeds({ has_password: false, password_sign_in_closed: false, mfa_enabled: false })
		).toEqual(['second_factor']);
		expect(
			initialNeeds({ has_password: true, password_sign_in_closed: true, mfa_enabled: true })
		).toEqual(['second_factor']);
	});

	it('asks for the password while the account has not loaded', () => {
		expect(initialNeeds(null)).toEqual(['password']);
	});
});

describe('needsFromRefusal', () => {
	it('reads `needs` off the raw detail', () => {
		const err = refusal('account_step_up_required', {
			detail: { code: 'account_step_up_required', message: 'x', needs: ['password', 'second_factor'] }
		});
		expect(needsFromRefusal(err)).toEqual(['password', 'second_factor']);
	});

	it('reads `needs` from params too, and drops a proof this build does not know', () => {
		const err = refusal('account_step_up_required', {
			params: { needs: ['second_factor', 'retina_scan', 'second_factor'] }
		});
		expect(needsFromRefusal(err)).toEqual(['second_factor']);
	});

	it('is null for another refusal, or one naming nothing usable', () => {
		expect(needsFromRefusal(refusal('workspace_has_admin'))).toBeNull();
		expect(
			needsFromRefusal(refusal('account_step_up_required', { detail: { needs: [] } }))
		).toBeNull();
		expect(needsFromRefusal(new Error('network'))).toBeNull();
	});
});

describe('isWrongProof', () => {
	it('is a wrong password or code, not an SSO-only refusal', () => {
		expect(isWrongProof(refusal('step_up_failed'))).toBe(true);
		expect(isWrongProof(refusal('sensitive_step_up_failed'))).toBe(true);
		expect(isWrongProof(refusal('step_up_sso_only'))).toBe(false);
		expect(isWrongProof(refusal('account_step_up_required'))).toBe(false);
	});
});

describe('proofReady', () => {
	it('needs every field shown, and a whole code', () => {
		expect(proofReady(['password'], '', '')).toBe(false);
		expect(proofReady(['password'], 'pw', '')).toBe(true);
		expect(proofReady(['password', 'second_factor'], 'pw', '123')).toBe(false);
		expect(proofReady(['password', 'second_factor'], 'pw', '123456')).toBe(true);
		expect(proofReady(['second_factor'], '', '12345678')).toBe(true);
	});
});

describe('buildAccountProof', () => {
	it('sends only the proofs asked for', () => {
		expect(buildAccountProof(['password'], { password: 'pw', code: '123456' })).toEqual({
			password: 'pw'
		});
		expect(buildAccountProof(['password', 'second_factor'], { password: 'pw', code: '123456' })).toEqual(
			{ password: 'pw', code: '123456' }
		);
	});

	it('prefers a passkey assertion over a typed code', () => {
		const assertion = { id: 'cred' };
		expect(
			buildAccountProof(['password', 'second_factor'], { password: 'pw', code: '123456', assertion })
		).toEqual({ password: 'pw', assertion });
	});

	it('never sends an empty field', () => {
		expect(buildAccountProof(['password', 'second_factor'], { password: '', code: '' })).toEqual({});
	});
});

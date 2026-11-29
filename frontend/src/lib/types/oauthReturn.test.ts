import { describe, expect, it } from 'vitest';
import {
	oauthReturnParamList,
	readOAuthReturnParams,
	withoutOAuthReturnParams
} from './oauthReturn';

const names = { connected: 'x_connected', error: 'x_error' };

describe('the shared OAuth callback return', () => {
	it('lists only the parameters a section names', () => {
		expect(oauthReturnParamList(names)).toEqual(['x_connected', 'x_error']);
		expect(oauthReturnParamList({ ...names, choose: 'x_choose' })).toEqual([
			'x_connected',
			'x_error',
			'x_choose'
		]);
	});

	it('reads a choose return only for a section that has one', () => {
		const params = new URLSearchParams('x_choose=p');
		expect(readOAuthReturnParams(params, names)).toBeNull();
		expect(readOAuthReturnParams(params, { ...names, choose: 'x_choose' })).toEqual({
			kind: 'choose',
			provider: 'p'
		});
	});

	it('leaves another section\'s parameters in place', () => {
		expect(
			withoutOAuthReturnParams(new URL('https://a.test/o?erp_error=e&x_error=f'), names)
		).toBe('/o?erp_error=e');
	});
});

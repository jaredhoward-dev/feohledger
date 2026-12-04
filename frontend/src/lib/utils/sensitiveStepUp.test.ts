import { describe, expect, it } from 'vitest';
import {
	runWithStepUp,
	StepUpCancelled,
	isStepUpCancelled,
	type StepUpPrompter
} from './sensitiveStepUp.ts';
import type { StepUpProof } from '#lib/stores/auth.svelte.ts';

function refusal(code: string, message = code): Error & { code: string } {
	return Object.assign(new Error(message), { code });
}

/** A prompter that answers each `ask` from a script and records the calls. */
function scripted(answers: (StepUpProof | null)[]) {
	const log: string[] = [];
	const errors: (string | null)[] = [];
	const prompter: StepUpPrompter = {
		async ask(operation, error) {
			log.push(`ask:${operation}`);
			errors.push(error);
			return answers.shift() ?? null;
		},
		busy(on) {
			log.push(`busy:${on}`);
		},
		close() {
			log.push('close');
		}
	};
	return { prompter, log, errors };
}

const describeFailure = (err: unknown) => `failed: ${(err as Error).message}`;

describe('runWithStepUp', () => {
	it('never prompts when the server does not ask', async () => {
		const { prompter, log } = scripted([]);
		const sent: (StepUpProof | undefined)[] = [];
		const result = await runWithStepUp(
			'api_key_create',
			async (stepUp) => {
				sent.push(stepUp);
				return 'ok';
			},
			prompter,
			describeFailure
		);
		expect(result).toBe('ok');
		expect(sent).toEqual([undefined]);
		expect(log).toEqual([]);
	});

	it('prompts on sensitive_step_up_required and resends with the proof', async () => {
		const { prompter, log } = scripted([{ code: '123456' }]);
		const sent: (StepUpProof | undefined)[] = [];
		const result = await runWithStepUp(
			'admin_role_grant',
			async (stepUp) => {
				sent.push(stepUp);
				if (!stepUp) throw refusal('sensitive_step_up_required');
				return 'granted';
			},
			prompter,
			describeFailure
		);
		expect(result).toBe('granted');
		expect(sent).toEqual([undefined, { code: '123456' }]);
		expect(log).toEqual(['ask:admin_role_grant', 'busy:true', 'close', 'busy:false']);
	});

	it('keeps the prompt open with the reason when a proof does not verify', async () => {
		const { prompter, errors } = scripted([{ code: '000000' }, { code: '654321' }]);
		const result = await runWithStepUp(
			'sso_settings_update',
			async (stepUp) => {
				if (!stepUp) throw refusal('sensitive_step_up_required');
				if (stepUp.code === '000000') throw refusal('sensitive_step_up_failed', 'bad code');
				return 'saved';
			},
			prompter,
			describeFailure
		);
		expect(result).toBe('saved');
		expect(errors).toEqual([null, 'failed: bad code']);
	});

	it('closes and rethrows any other refusal unchanged', async () => {
		const { prompter, log } = scripted([{ code: '123456' }]);
		const noFactor = refusal('sensitive_step_up_no_factor');
		await expect(
			runWithStepUp(
				'provider_credentials_update',
				async (stepUp) => {
					if (!stepUp) throw refusal('sensitive_step_up_required');
					throw noFactor;
				},
				prompter,
				describeFailure
			)
		).rejects.toBe(noFactor);
		expect(log).toContain('close');
	});

	it('does not prompt for a first refusal that is not the step-up', async () => {
		const { prompter, log } = scripted([]);
		const validation = refusal('validation_error');
		await expect(
			runWithStepUp(
				'api_key_create',
				async () => {
					throw validation;
				},
				prompter,
				describeFailure
			)
		).rejects.toBe(validation);
		expect(log).toEqual([]);
	});

	it('rejects with StepUpCancelled, carrying the localized sentence, on cancel', async () => {
		const { prompter, log } = scripted([null]);
		let calls = 0;
		const err = await runWithStepUp(
			'api_key_create',
			async () => {
				calls += 1;
				throw refusal('sensitive_step_up_required');
			},
			prompter,
			describeFailure,
			'Not saved.'
		).catch((e: unknown) => e);
		expect(err).toBeInstanceOf(StepUpCancelled);
		expect(isStepUpCancelled(err)).toBe(true);
		expect((err as Error).message).toBe('Not saved.');
		expect(calls).toBe(1);
		expect(log).toEqual(['ask:api_key_create', 'close']);
	});
});

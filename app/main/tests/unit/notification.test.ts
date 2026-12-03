import { describe, expect, test, vi } from 'vitest';
import { ensureNotificationPermission } from '../../src/vue_lib/notification';

describe('Notification permission', () => {
	test('Given existing permission When initialized Then no new prompt is requested', async () => {
		const check = vi.fn(async () => true);
		const request = vi.fn(async () => 'granted');

		await ensureNotificationPermission(check, request);

		expect(check).toHaveBeenCalledTimes(1);
		expect(request).not.toHaveBeenCalled();
	});

	test.each(['granted', 'denied', 'prompt', 'prompt-with-rationale'])(
		'Given no permission When the request resolves as %s Then initialization awaits it exactly once',
		async (decision) => {
			let resolveRequest!: (value: string) => void;
			const pending = new Promise<string>(resolve => {
				resolveRequest = resolve;
			});
			const check = vi.fn(async () => false);
			const request = vi.fn(() => pending);
			const completed = vi.fn();

			const initialization = ensureNotificationPermission(check, request).then(completed);
			await Promise.resolve();
			await Promise.resolve();

			expect(check).toHaveBeenCalledTimes(1);
			expect(request).toHaveBeenCalledTimes(1);
			expect(check.mock.invocationCallOrder[0]).toBeLessThan(request.mock.invocationCallOrder[0]);
			expect(completed).not.toHaveBeenCalled();

			resolveRequest(decision);
			await initialization;

			expect(completed).toHaveBeenCalledExactlyOnceWith(undefined);
			expect(request).toHaveBeenCalledTimes(1);
		}
	);

	test('Given a failed permission check When initialized Then the failure propagates without prompting', async () => {
		const error = new Error('Permission check failed');
		const check = vi.fn().mockRejectedValue(error);
		const request = vi.fn(async () => 'granted');

		await expect(ensureNotificationPermission(check, request)).rejects.toBe(error);
		expect(check).toHaveBeenCalledTimes(1);
		expect(request).not.toHaveBeenCalled();
	});

	test('Given a failed permission request When initialized Then the original failure propagates', async () => {
		const error = new Error('Permission request failed');
		const check = vi.fn(async () => false);
		const request = vi.fn().mockRejectedValue(error);

		await expect(ensureNotificationPermission(check, request)).rejects.toBe(error);
		expect(check).toHaveBeenCalledTimes(1);
		expect(request).toHaveBeenCalledTimes(1);
	});
});

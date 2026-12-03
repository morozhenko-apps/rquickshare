export async function ensureNotificationPermission(
	isGranted: () => Promise<boolean>,
	request: () => Promise<unknown>,
): Promise<void> {
	if (!await isGranted()) {
		await request();
	}
}

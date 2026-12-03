import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import process from 'node:process';
import { expect, test } from 'vitest';

test('Given nested JS files and EditorConfig When beautified Then glob expansion and indentation are preserved', () => {
	const root = mkdtempSync(join(tmpdir(), 'rqs-beautifier-'));
	try {
		const require = createRequire(import.meta.url);
		const fromTestUtils = createRequire(require.resolve('@vue/test-utils'));
		const packagePath = fromTestUtils.resolve('js-beautify/package.json');
		const manifest = JSON.parse(readFileSync(packagePath, 'utf8'));
		const cli = join(dirname(packagePath), manifest.bin['js-beautify']);
		mkdirSync(join(root, 'src', 'nested folder'), { recursive: true });
		writeFileSync(join(root, '.editorconfig'), 'root = true\n[*.js]\nindent_style = space\nindent_size = 2\nend_of_line = lf\n');
		const files = [join(root, 'src', 'a.js'), join(root, 'src', 'nested folder', 'b.js')];
		for (const file of files) writeFileSync(file, 'function example(){return 1;}');
		const untouched = join(root, 'src', 'untouched.txt');
		writeFileSync(untouched, '  original  ');
		const result = spawnSync(process.execPath, [cli, '--editorconfig', '--replace', 'src/**/*.js'], {
			cwd: root,
			encoding: 'utf8',
			timeout: 10000,
		});
		expect(result.error).toBeUndefined();
		expect(result.status, result.stderr).toBe(0);
		for (const file of files) {
			expect(readFileSync(file, 'utf8').trim()).toBe('function example() {\n  return 1;\n}');
		}
		expect(readFileSync(untouched, 'utf8')).toBe('  original  ');
	} finally {
		rmSync(root, { recursive: true, force: true });
	}
}, 15000);

const test = require('node:test');
const assert = require('node:assert');
const { execFileSync, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const SCRIPT = path.join(__dirname, '..', 'scripts', 'cortex_ingest.js');

function buildCleanEnv(extraBin) {
    const parts = (process.env.PATH || '').split(path.delimiter).filter((p) => {
        if (!p) return false;
        return !['qmd', 'qmd.exe', 'qmd.cmd'].some((bin) => fs.existsSync(path.join(p, bin)));
    });
    if (extraBin) parts.unshift(extraBin);
    return { ...process.env, PATH: parts.join(path.delimiter) };
}

function makeFakeQmd(binDir) {
    if (process.platform === 'win32') {
        const shim = path.join(binDir, 'qmd.cmd');
        fs.writeFileSync(shim, '@echo off\r\necho {"status":"indexed"}\r\n', 'utf-8');
        return;
    }
    const shim = path.join(binDir, 'qmd');
    fs.writeFileSync(shim, '#!/bin/sh\necho \'{"status":"indexed"}\'\n', 'utf-8');
    fs.chmodSync(shim, 0o755);
}

test('cortex_ingest outputs exact BLAST_RADIUS XML and exits non-zero without --force', () => {
    try {
        execFileSync(process.execPath, [SCRIPT], { encoding: 'utf-8' });
        assert.fail('Expected non-zero exit code when --force is omitted');
    } catch (e) {
        assert.notStrictEqual(e.status, 0);
        assert.match(e.stdout || '', /<BLAST_RADIUS>[\s\S]*<\/BLAST_RADIUS>/);
        assert.match(e.stdout || '', /<TARGET>.*<\/TARGET>/);
        assert.match(e.stdout || '', /<REVERSIBILITY>.*<\/REVERSIBILITY>/);
        assert.match(e.stdout || '', /<WORST_CASE_IMPACT>.*<\/WORST_CASE_IMPACT>/);
    }
});

test('cortex_ingest uses execFileSync and rejects CWE-78 shell metacharacters in --workflow', () => {
    const src = fs.readFileSync(SCRIPT, 'utf-8');
    assert.match(src, /execFileSync/);
    assert.doesNotMatch(src, /\bexecSync\s*\(/);
    try {
        execFileSync(
            process.execPath,
            [SCRIPT, '--force', '--workflow', 'bad;echo_pwned', '--file', SCRIPT],
            { encoding: 'utf-8' }
        );
        assert.fail('Expected non-zero exit code on invalid --workflow namespace');
    } catch (e) {
        assert.notStrictEqual(e.status, 0);
        assert.match((e.stderr || '') + (e.stdout || ''), /Invalid --workflow/i);
    }
});

test('cortex_ingest routes static docs to qmd with tri-state TOOL_UNAVAILABLE and --strict-tools', () => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'cortex-qmd-'));
    try {
        const docsDir = path.join(tmp, 'docs');
        fs.mkdirSync(docsDir);
        fs.writeFileSync(path.join(docsDir, 'guide.md'), '# Guide\n\nStatic architecture notes.\n', 'utf-8');

        const strictRes = spawnSync(
            process.execPath,
            [SCRIPT, docsDir, '--workflow=test_wf', '--mode=qmd', '--force', '--json', '--strict-tools'],
            { encoding: 'utf-8', env: buildCleanEnv(null) }
        );
        assert.strictEqual(strictRes.status, 1, strictRes.stdout + strictRes.stderr);
        const strictOut = JSON.parse(strictRes.stdout);
        assert.strictEqual(strictOut.status, 'TOOL_UNAVAILABLE');
        assert.ok(strictOut.adapters.some((a) => a.tool === 'qmd' && a.status === 'TOOL_UNAVAILABLE'));

        const binDir = path.join(tmp, 'bin');
        fs.mkdirSync(binDir);
        makeFakeQmd(binDir);
        const okRes = spawnSync(
            process.execPath,
            [SCRIPT, docsDir, '--workflow=test_wf', '--mode=qmd', '--force', '--json'],
            { encoding: 'utf-8', env: buildCleanEnv(binDir) }
        );
        assert.strictEqual(okRes.status, 0, okRes.stdout + okRes.stderr);
        const okOut = JSON.parse(okRes.stdout);
        assert.strictEqual(okOut.status, 'PASS');
        assert.strictEqual(okOut.route, 'qmd');
    } finally {
        fs.rmSync(tmp, { recursive: true, force: true });
    }
});

test('cortex_ingest batches MarkItDown + Chonkie docs into a single import_memories payload', () => {
    const src = fs.readFileSync(SCRIPT, 'utf-8');
    assert.doesNotMatch(src, /save\.py/);
    assert.match(src, /import_memories/);

    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'cortex-batch-'));
    try {
        const docsDir = path.join(tmp, 'mixed');
        fs.mkdirSync(docsDir);
        const para = 'Section content explaining batched memory chunking and provenance tracking.\n\n';
        fs.writeFileSync(path.join(docsDir, 'notes.md'), para.repeat(20), 'utf-8');
        const outFile = path.join(tmp, 'batch_payload.json');

        const batchRes = spawnSync(
            process.execPath,
            [
                SCRIPT, docsDir, '--workflow=test_batch', '--mode=batch',
                '--force', '--dry-run', '--json', '--output-json', outFile,
            ],
            { encoding: 'utf-8', env: buildCleanEnv(null) }
        );
        assert.strictEqual(batchRes.status, 0, batchRes.stdout + batchRes.stderr);
        const receipt = JSON.parse(batchRes.stdout);
        assert.strictEqual(receipt.route, 'import_memories');
        assert.strictEqual(receipt.batchCount, 1);
        assert.ok(Array.isArray(receipt.adapters));
        assert.ok(receipt.adapters.some((a) => a.tool === 'markitdown'));
        assert.ok(receipt.adapters.some((a) => a.tool === 'chonkie'));

        const payload = JSON.parse(fs.readFileSync(outFile, 'utf-8'));
        assert.strictEqual(payload.tool, 'import_memories');
        assert.strictEqual(payload.namespace, 'test_batch');
        assert.ok(Array.isArray(payload.memories) && payload.memories.length >= 2);
    } finally {
        fs.rmSync(tmp, { recursive: true, force: true });
    }
});


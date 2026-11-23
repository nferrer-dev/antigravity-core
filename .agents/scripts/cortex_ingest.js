const fs = require('fs');
const path = require('path');
const { execFileSync, spawnSync } = require('child_process');

if (!process.argv.includes('--force')) {
    console.log(`
<BLAST_RADIUS>
  <TARGET>Cortex Database (~/.cortex/cortex.db)</TARGET>
  <REVERSIBILITY>Low</REVERSIBILITY>
  <WORST_CASE_IMPACT>High</WORST_CASE_IMPACT>
</BLAST_RADIUS>
`);
    console.log('Authorization required. Rerun with --force to mutate the database.');
    process.exit(1);
}

function parseArgs(argv) {
    const opts = { target: null, workflow: null, mode: 'auto', dryRun: false, json: false, strictTools: false, outputJson: null };
    for (let i = 0; i < argv.length; i++) {
        const arg = argv[i];
        if (arg.startsWith('--workflow=')) opts.workflow = arg.slice(11);
        else if (arg === '--workflow' && i + 1 < argv.length) opts.workflow = argv[++i];
        else if (arg.startsWith('--file=')) opts.target = arg.slice(7);
        else if (arg === '--file' && i + 1 < argv.length) opts.target = argv[++i];
        else if (arg.startsWith('--mode=')) opts.mode = arg.slice(7);
        else if (arg === '--mode' && i + 1 < argv.length) opts.mode = argv[++i];
        else if (arg.startsWith('--output-json=')) opts.outputJson = arg.slice(14);
        else if (arg === '--output-json' && i + 1 < argv.length) opts.outputJson = argv[++i];
        else if (arg === '--dry-run') opts.dryRun = true;
        else if (arg === '--json') opts.json = true;
        else if (arg === '--strict-tools') opts.strictTools = true;
        else if (arg !== '--force' && !arg.startsWith('--')) opts.target = arg;
    }
    return opts;
}

function findBinary(name) {
    const exts = process.platform === 'win32' ? ['.exe', '.cmd', '.bat', ''] : [''];
    for (const dir of (process.env.PATH || '').split(path.delimiter)) {
        if (!dir) continue;
        for (const ext of exts) {
            const full = path.join(dir, name + ext);
            if (fs.existsSync(full) && fs.statSync(full).isFile()) return full;
        }
    }
    return null;
}

function collectFiles(targetPath) {
    const stat = fs.statSync(targetPath);
    if (stat.isFile()) return [targetPath];
    const out = [];
    for (const entry of fs.readdirSync(targetPath, { withFileTypes: true })) {
        if (entry.name === '.git' || entry.name === 'node_modules') continue;
        const full = path.join(targetPath, entry.name);
        if (entry.isDirectory()) out.push(...collectFiles(full));
        else if (entry.isFile()) out.push(full);
    }
    return out;
}

function chunkTextFallback(text, sourcePath, workflow) {
    const chunks = [];
    const paras = text.split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
    let buf = '';
    for (const para of paras) {
        if (buf.length + para.length > 700 && buf.length > 0) {
            chunks.push({ content: buf.trim(), namespace: workflow, category: 'textbook', importance: 1.0, source: sourcePath });
            buf = '';
        }
        buf += (buf ? '\n\n' : '') + para;
    }
    if (buf.trim()) chunks.push({ content: buf.trim(), namespace: workflow, category: 'textbook', importance: 1.0, source: sourcePath });
    return chunks;
}

function probePythonMod(modName) {
    const res = spawnSync(
        'python',
        ['-c', 'import importlib.util, sys; sys.exit(0 if importlib.util.find_spec(sys.argv[1]) else 1)', modName],
        { encoding: 'utf-8' }
    );
    return res.status === 0;
}

function execBinarySafe(binPath, args) {
    if (process.platform === 'win32' && /\.(?:cmd|bat)$/i.test(binPath)) {
        for (const a of args) {
            if (/[&|<>^;\r\n]/.test(String(a))) {
                throw new Error(`Unsafe shell metacharacter in Windows wrapper argument: ${a}`);
            }
        }
        return execFileSync(process.env.ComSpec || 'cmd.exe', ['/d', '/c', binPath, ...args], { encoding: 'utf-8' });
    }
    return execFileSync(binPath, args, { encoding: 'utf-8' });
}

function runQmdRoute(opts) {
    const qmdBin = findBinary('qmd');
    if (!qmdBin) {
        const receipt = { status: 'TOOL_UNAVAILABLE', route: 'qmd', adapters: [{ tool: 'qmd', status: 'TOOL_UNAVAILABLE', engine: 'unavailable' }] };
        return { exitCode: opts.strictTools ? 1 : 0, receipt };
    }
    if (!opts.dryRun) {
        execBinarySafe(qmdBin, ['collection', 'add', path.resolve(opts.target), '--name', opts.workflow]);
    }
    return { exitCode: 0, receipt: { status: 'PASS', route: 'qmd', adapters: [{ tool: 'qmd', status: 'PASS', engine: 'qmd' }] } };
}

function runBatchPythonTransform(files, workflow, hasMd, hasCh) {
    const pyBatch = [
        'import json, sys',
        'cfg = json.load(sys.stdin)',
        'md = None',
        'ch = None',
        'if cfg["hasMd"]:',
        '    from markitdown import MarkItDown',
        '    md = MarkItDown()',
        'if cfg["hasCh"]:',
        '    from chonkie import TokenChunker',
        '    ch = TokenChunker(chunk_size=512, chunk_overlap=64)',
        'out = []',
        'for fp in cfg["files"]:',
        '    txt = md.convert(fp).text_content if md else open(fp, encoding="utf-8", errors="replace").read()',
        '    parts = [c.text for c in ch.chunk(txt)] if ch else [p for p in txt.split("\\n\\n") if p.strip()]',
        '    for p in parts:',
        '        out.append({"content": p.strip(), "namespace": cfg["workflow"], "category": "textbook", "importance": 1.0, "source": fp})',
        'sys.stdout.write(json.dumps(out))',
    ].join('\n');
    const stdout = execFileSync('python', ['-c', pyBatch], {
        input: JSON.stringify({ files, workflow, hasMd, hasCh }),
        encoding: 'utf-8',
    });
    return JSON.parse(stdout);
}

function runBatchRoute(opts, files) {
    const hasMd = probePythonMod('markitdown');
    const hasCh = probePythonMod('chonkie');
    const adapters = [
        { tool: 'markitdown', status: hasMd ? 'PASS' : 'TOOL_UNAVAILABLE', engine: hasMd ? 'markitdown' : 'unavailable' },
        { tool: 'chonkie', status: hasCh ? 'PASS' : 'TOOL_UNAVAILABLE', engine: hasCh ? 'chonkie' : 'unavailable' },
    ];
    if (opts.strictTools && (!hasMd || !hasCh)) {
        return { exitCode: 1, receipt: { status: 'TOOL_UNAVAILABLE', route: 'import_memories', batchCount: 0, adapters } };
    }
    const memories = (hasMd || hasCh)
        ? runBatchPythonTransform(files, opts.workflow, hasMd, hasCh)
        : files.flatMap((file) => chunkTextFallback(fs.readFileSync(file, 'utf-8'), file, opts.workflow));
    const batchPayload = { tool: 'import_memories', namespace: opts.workflow, memories };
    if (opts.outputJson) {
        fs.writeFileSync(opts.outputJson, JSON.stringify(batchPayload, null, 2) + '\n', 'utf-8');
    }
    if (!opts.dryRun) {
        const bridge = path.join(process.env.USERPROFILE || process.env.HOME || '', '.cortex', 'import_memories.py');
        if (fs.existsSync(bridge)) {
            execFileSync('python', [bridge], { input: JSON.stringify(batchPayload), encoding: 'utf-8' });
        }
    }
    return { exitCode: 0, receipt: { status: 'PASS', route: 'import_memories', batchCount: 1, memoryCount: memories.length, adapters } };
}

const opts = parseArgs(process.argv.slice(2));
if (!opts.workflow || !opts.target) {
    console.error('Usage: node cortex_ingest.js <target> --workflow=<name> [--mode=auto|qmd|batch] [--force]');
    process.exit(1);
}
if (!/^[a-zA-Z0-9_-]{1,64}$/.test(opts.workflow)) {
    console.error(`Invalid --workflow namespace: ${opts.workflow}`);
    process.exit(1);
}
const files = collectFiles(opts.target);
const staticOnly = files.length > 0 && files.every((f) => /\.(md|txt|rst)$/i.test(f));
const useQmd = opts.mode === 'qmd' || (opts.mode === 'auto' && staticOnly);
const result = useQmd ? runQmdRoute(opts) : runBatchRoute(opts, files);
if (opts.json) {
    console.log(JSON.stringify(result.receipt, null, 2));
} else {
    console.log(`Cortex ingest (${result.receipt.route}): status=${result.receipt.status}`);
}
process.exit(result.exitCode);

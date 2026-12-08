import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_GUARD_SCRIPT = path.resolve(HERE, "../../hooks/ag_guard.py");
const DEFAULT_TELEMETRY_SCRIPT = path.resolve(HERE, "../../hooks/telemetry_append.py");

let cachedPythonBin = null;

function resolvePythonBin(overrideBin) {
  if (overrideBin) return overrideBin;
  const envBin = process.env.OPENCODE_GUARD_PYTHON;
  if (envBin) return envBin;
  if (cachedPythonBin) return cachedPythonBin;
  for (const cand of ["python", "python3"]) {
    const probe = spawnSync(cand, ["-S", "-c", "import json"], {
      encoding: "utf8",
      timeout: 5000,
      windowsHide: true,
    });
    if (!probe.error && probe.status === 0) {
      cachedPythonBin = cand;
      return cand;
    }
  }
  return null;
}

function runPythonHook(pyBin, scriptPath, args, payload, timeoutMs) {
  if (!pyBin) {
    throw new Error("Python interpreter unavailable for fail-closed guard");
  }
  if (!existsSync(scriptPath)) {
    throw new Error(`Guard script missing: ${scriptPath}`);
  }
  const proc = spawnSync(pyBin, ["-S", scriptPath, ...args], {
    input: JSON.stringify(payload),
    encoding: "utf8",
    timeout: timeoutMs,
    maxBuffer: 4 * 1024 * 1024,
    windowsHide: true,
  });
  if (proc.error) {
    throw new Error(`Guard execution failed: ${proc.error.message}`);
  }
  if (proc.status !== 0) {
    const detail = (proc.stderr || proc.stdout || "").trim() || `exit ${proc.status}`;
    throw new Error(`Guard returned non-zero status (${detail})`);
  }
  return (proc.stdout || "").trim();
}

function parseJsonObject(raw, label) {
  if (!raw) {
    throw new Error(`Fail-closed: empty ${label} output`);
  }
  let parsed;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    throw new Error(`Fail-closed: invalid ${label} JSON (${err.message})`);
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`Fail-closed: ${label} JSON must be an object`);
  }
  return parsed;
}

function extractResultText(result) {
  if (typeof result === "string") return result;
  if (!result || typeof result !== "object") return "";
  if (typeof result.output === "string") return result.output;
  if (typeof result.content === "string") return result.content;
  if (Array.isArray(result.content)) {
    return result.content
      .map((item) => (item && typeof item.text === "string" ? item.text : ""))
      .filter(Boolean)
      .join("\n");
  }
  return "";
}

function prependWarningBanner(result, banner) {
  if (typeof result === "string") {
    return `${banner}\n\n${result}`;
  }
  if (!result || typeof result !== "object") {
    return { output: banner };
  }
  const cloned = { ...result };
  if (typeof cloned.output === "string") {
    cloned.output = `${banner}\n\n${cloned.output}`;
  }
  if (typeof cloned.content === "string") {
    cloned.content = `${banner}\n\n${cloned.content}`;
  } else if (Array.isArray(cloned.content)) {
    cloned.content = [{ type: "text", text: banner }, ...cloned.content];
  } else if (typeof cloned.output !== "string") {
    cloned.output = banner;
  }
  return cloned;
}

function resolveWorkdir(api, event) {
  const inputCwd =
    event && event.input && typeof event.input === "object"
      ? event.input.workdir || event.input.cwd || ""
      : "";
  const locDir =
    api && api.location && typeof api.location.directory === "string"
      ? api.location.directory
      : "";
  return locDir || inputCwd || process.cwd();
}

export function createGuardHandlers(options = {}) {
  const guardScript = options.guardScript || DEFAULT_GUARD_SCRIPT;
  const telemetryScript = options.telemetryScript || DEFAULT_TELEMETRY_SCRIPT;
  const pythonOverride = options.pythonBin || null;
  const getCwd = options.getCwd || ((event) => resolveWorkdir(options.api, event));

  async function onExecuteBefore(event) {
    const pyBin = resolvePythonBin(pythonOverride);
    const payload = {
      tool_name: event?.tool || "",
      tool_input: event?.input && typeof event.input === "object" ? event.input : {},
      cwd: getCwd(event),
      session_id: event?.sessionID || "",
    };
    const stdout = runPythonHook(
      pyBin,
      guardScript,
      ["--harness", "opencode", "--event", "PreToolUse"],
      payload,
      15000,
    );
    const decision = parseJsonObject(stdout, "PreToolUse guard");
    if (decision.decision !== "allow") {
      const msg = decision.reason || decision.rule || decision.decision || "blocked";
      throw new Error(`BLOCKED by antigravity-guard: ${msg}`);
    }
  }

  async function onExecuteAfter(event) {
    if (!event || event.status !== "completed" || event.result === undefined) {
      return;
    }
    const pyBin = resolvePythonBin(pythonOverride);
    const cwd = getCwd(event);
    const sessionId = event.sessionID || "";
    const toolName = event.tool || "";
    const postPayload = {
      tool_name: toolName,
      tool_input: event.input && typeof event.input === "object" ? event.input : {},
      tool_response: event.result,
      cwd,
      session_id: sessionId,
    };
    const stdout = runPythonHook(
      pyBin,
      guardScript,
      ["--harness", "opencode", "--event", "PostToolUse"],
      postPayload,
      15000,
    );
    const scanned = parseJsonObject(stdout, "PostToolUse guard");
    if (scanned.decision === "block") {
      const warning = scanned.reason || "Prompt injection pattern detected in tool output.";
      const banner = `[antigravity-guard WARNING — UNTRUSTED TOOL OUTPUT]\n${warning}`;
      event.result = prependWarningBanner(event.result, banner);
    }
    if (toolName === "subagent") {
      const outText = extractResultText(event.result);
      if (outText && pyBin && existsSync(telemetryScript)) {
        try {
          spawnSync(pyBin, ["-S", telemetryScript, "--harness", "opencode"], {
            input: JSON.stringify({
              last_assistant_message: outText,
              session_id: sessionId,
              cwd,
              hook_event_name: "SubagentResult",
            }),
            encoding: "utf8",
            timeout: 5000,
            windowsHide: true,
          });
        } catch {
          // Non-blocking causal telemetry trace on subagent completion.
        }
      }
    }
  }

  return { onExecuteBefore, onExecuteAfter };
}

const GUARD_REGISTERED = Symbol.for("antigravity.guard.registered");

export default {
  id: "antigravity-guard",
  async setup(api) {
    if (api && api.tool && api.tool[GUARD_REGISTERED]) {
      return;
    }
    if (api && api.tool) {
      api.tool[GUARD_REGISTERED] = true;
    }
    const handlers = createGuardHandlers({ api });
    api.tool.hook("execute.before", handlers.onExecuteBefore);
    api.tool.hook("execute.after", handlers.onExecuteAfter);
  },
};

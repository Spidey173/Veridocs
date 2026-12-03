#!/usr/bin/env node
/**
 * Cross-platform script runner for Veridocs (macOS, Linux, Windows).
 * Avoids POSIX-only inline env syntax (VAR=1 cmd) and hardcoded .venv/bin/python paths.
 */
const { spawnSync } = require("child_process");
const path = require("path");
const fs = require("fs");

const rootDir = path.resolve(__dirname, "..");
const backendDir = path.join(rootDir, "backend");
const isWin = process.platform === "win32";

function resolvePython() {
  const venvPython = isWin
    ? path.join(rootDir, ".venv", "Scripts", "python.exe")
    : path.join(rootDir, ".venv", "bin", "python");
  if (fs.existsSync(venvPython)) {
    return venvPython;
  }
  return isWin ? "python" : "python3";
}

function run(cmd, args, options = {}) {
  const result = spawnSync(cmd, args, {
    stdio: "inherit",
    cwd: options.cwd || rootDir,
    env: { ...process.env, ...(options.env || {}) },
    shell: options.shell ?? isWin,
  });
  if (result.error) {
    console.error(`Failed to execute ${cmd}:`, result.error.message);
    process.exit(1);
  }
  process.exit(result.status ?? 0);
}

const task = process.argv[2];
const extraArgs = process.argv.slice(3);

if (task === "build") {
  const nextBin = path.join(rootDir, "node_modules", ".bin", isWin ? "next.cmd" : "next");
  run(nextBin, ["build", "--webpack", ...extraArgs], {
    env: { NEXT_TELEMETRY_DISABLED: "1" },
  });
} else if (task === "dev:backend") {
  const port = process.env.PORT || "8000";
  const host = process.env.HOST || "0.0.0.0";
  run(
    resolvePython(),
    ["-m", "uvicorn", "backend.main:app", "--host", host, "--port", port, "--reload", "--reload-dir", "backend", ...extraArgs],
    {
      shell: false,
      env: {
        PYTHONPATH: [backendDir, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter),
      },
    }
  );
} else if (task === "test:backend") {
  run(resolvePython(), ["-m", "pytest", "backend/tests/", "-v", ...extraArgs], {
    shell: false,
    env: {
      PYTHONPATH: [backendDir, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter),
    },
  });
} else {
  console.error(`Unknown task "${task || ""}". Expected one of: build, dev:backend, test:backend`);
  process.exit(1);
}

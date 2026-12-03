#!/usr/bin/env node
const { spawn, execSync } = require("child_process");
const path = require("path");
const fs = require("fs");

const rootDir = path.resolve(__dirname, "..");
const backendDir = path.join(rootDir, "backend");
const backendPort = process.env.PORT || "8000";
const frontendPort = process.env.FRONTEND_PORT || "3000";
const apiUrl = process.env.NEXT_PUBLIC_API_URL || `http://localhost:${backendPort}`;

console.log("==========================================================");
console.log("  🚀 Starting Veridocs (Frontend + Backend)");
console.log(`  - Web App: http://localhost:${frontendPort}`);
console.log(`  - API:     ${apiUrl}`);
console.log(`  - Docs:    ${apiUrl}/docs`);
console.log("==========================================================\n");

const isWin = process.platform === "win32";
const npmCmd = isWin ? "npm.cmd" : "npm";
const venvDir = path.join(rootDir, ".venv");
const venvPython = isWin
  ? path.join(venvDir, "Scripts", "python.exe")
  : path.join(venvDir, "bin", "python");
const venvPip = isWin
  ? path.join(venvDir, "Scripts", "pip.exe")
  : path.join(venvDir, "bin", "pip");

// 1. Ensure .venv exists and has requirements installed
if (!fs.existsSync(venvPython)) {
  console.log("Creating Python virtual environment in .venv...");
  let systemPython = isWin ? "python" : "python3";
  if (!isWin) {
    const candidates = ["python3.11", "python3.12", "python3"];
    for (const cand of candidates) {
      try {
        execSync(`command -v ${cand}`, { stdio: "ignore" });
        systemPython = cand;
        break;
      } catch {
        // try next candidate
      }
    }
  }

  try {
    execSync(`${systemPython} -m venv "${venvDir}"`, { stdio: "inherit", cwd: rootDir });
    console.log("Installing backend dependencies from requirements.txt...");
    execSync(`"${venvPip}" install --upgrade pip`, { stdio: "inherit", cwd: rootDir });
    execSync(`"${venvPip}" install -r requirements.txt`, { stdio: "inherit", cwd: rootDir });
  } catch (err) {
    console.error("Failed to set up Python virtual environment:", err);
    process.exit(1);
  }
}

// 2. Ensure .env exists
const envFile = path.join(rootDir, ".env");
const envExample = path.join(rootDir, ".env.example");
if (!fs.existsSync(envFile) && fs.existsSync(envExample)) {
  console.log("Creating .env from .env.example...");
  fs.copyFileSync(envExample, envFile);
}

// 3. Spawn FastAPI backend using .venv python
const backend = spawn(
  venvPython,
  ["-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", backendPort, "--reload", "--reload-dir", backendDir],
  {
    cwd: backendDir,
    stdio: "inherit",
    env: {
      ...process.env,
      PYTHONPATH: [backendDir, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter),
    },
  }
);

// 4. Spawn Next.js frontend
const frontend = spawn(npmCmd, ["run", "dev:frontend", "--", "-p", frontendPort], {
  cwd: rootDir,
  stdio: "inherit",
  shell: isWin,
  env: {
    ...process.env,
    NEXT_PUBLIC_API_URL: apiUrl,
  },
});

function cleanup() {
  console.log("\nShutting down Veridocs...");
  try {
    backend.kill(isWin ? undefined : "SIGINT");
  } catch {
    // ignore
  }
  try {
    frontend.kill(isWin ? undefined : "SIGINT");
  } catch {
    // ignore
  }
  process.exit(0);
}

process.on("SIGINT", cleanup);
process.on("SIGTERM", cleanup);
process.on("exit", cleanup);

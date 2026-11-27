#!/usr/bin/env node

/**
 * Nemo DevOps CLI - Universal Node.js Runner
 * Seamlessly bootstraps and executes the Nemo AI DevOps engine.
 */

const { spawn, spawnSync } = require('child_process');
const path = require('path');
const fs = require('fs');

const args = process.argv.slice(2);

function commandExists(cmd) {
  try {
    const isWin = process.platform === 'win32';
    const checkCmd = isWin ? 'where' : 'which';
    const res = spawnSync(checkCmd, [cmd], { stdio: 'ignore' });
    return res.status === 0;
  } catch (e) {
    return false;
  }
}

function findPython() {
  const candidates = ['python3', 'python', 'py'];
  for (const c of candidates) {
    if (commandExists(c)) {
      return c;
    }
  }
  return null;
}

function resolveCmd(cmd) {
  if (process.platform === 'win32') {
    const exts = ['.cmd', '.exe', '.bat', ''];
    for (const ext of exts) {
      const candidate = cmd + ext;
      if (commandExists(candidate)) {
        return candidate;
      }
    }
  }
  return cmd;
}

function runExecutable(cmd, cmdArgs) {
  const resolved = resolveCmd(cmd);
  const child = spawn(resolved, cmdArgs, {
    stdio: 'inherit',
    shell: false,
  });

  child.on('exit', (code, signal) => {
    if (signal) {
      process.kill(process.pid, signal);
    } else {
      process.exit(code || 0);
    }
  });

  child.on('error', (err) => {
    console.error(`[nemo-devops] Error executing ${cmd}:`, err.message);
    process.exit(1);
  });
}

function main() {
  // 1. If running inside local Nemo repository, run directly via local uv or python
  const localProjectRoot = path.resolve(__dirname, '..', '..');
  const localPyproject = path.join(localProjectRoot, 'pyproject.toml');

  if (fs.existsSync(localPyproject)) {
    if (commandExists('uv')) {
      return runExecutable('uv', ['run', '--project', localProjectRoot, 'nemo', ...args]);
    }
    const py = findPython();
    if (py) {
      return runExecutable(py, ['-m', 'nemo', ...args]);
    }
  }

  // 2. Global / npx execution: Check for uv (fastest zero-install runtime)
  if (commandExists('uvx')) {
    return runExecutable('uvx', [
      '--from',
      'git+https://github.com/Omkar-Hundre/Nemo.git',
      'nemo',
      ...args,
    ]);
  }

  // 3. Fallback to native python
  const pythonBin = findPython();
  if (pythonBin) {
    // Run via pipx if installed
    if (commandExists('pipx')) {
      return runExecutable('pipx', ['run', '--spec', 'git+https://github.com/Omkar-Hundre/Nemo.git', 'nemo', ...args]);
    }
    // Direct python module invocation
    return runExecutable(pythonBin, ['-m', 'nemo', ...args]);
  }

  console.error('\x1b[31m[nemo-devops] Error: Python 3.11+ or Astral uv is required to run Nemo.\x1b[0m');
  console.error('\nTo install uv (recommended for instant startup):');
  if (process.platform === 'win32') {
    console.error('  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"');
  } else {
    console.error('  curl -LsSf https://astral.sh/uv/install.sh | sh');
  }
  console.error('\nOr install Python from: https://www.python.org/downloads/');
  process.exit(1);
}

main();

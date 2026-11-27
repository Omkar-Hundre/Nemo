# nemo-devops

> **AI-Native Autonomous DevOps, Infrastructure & SRE Reliability Engineering CLI Agent**

[![npm version](https://img.shields.io/npm/v/nemo-devops.svg)](https://www.npmjs.com/package/nemo-devops)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)

Nemo is a terminal-native autonomous DevOps and Site Reliability Engineering assistant that provisions cloud environments, manages multi-cloud databases, continuously intercepts server crashes and exceptions in real time, and synthesizes exhaustive test suites with threshold/stress benchmarking.

---

## ⚡ Instant Run (Zero Setup)

Run Nemo instantly without global installation:

```bash
npx nemo-devops --help
```

Or install globally:

```bash
npm install -g nemo-devops
```

---

## 🚀 Key Commands

### 1. Cloud & Credential Automation (`nemo cloud`)
```bash
nemo cloud status               # Audit AWS and Supabase credentials
nemo cloud setup aws            # Authenticate AWS and discover RDS instances
nemo cloud setup supabase       # Wire Supabase keys and database connection into .env
```

### 2. Universal Multi-Cloud Database Assistant (`nemo db`)
```bash
nemo db inspect                 # List tables, PKs, and row estimates
nemo db inspect --table users   # Deep schema: column types, nullability, FKs, indexes
nemo db query "SELECT * FROM users LIMIT 10"  # Execute read-only queries with grid formatting
nemo db drift                   # Check schema drift between code ORMs and live cloud DB
```

### 3. Continuous SRE Terminal Watcher (`nemo watch`)
```bash
nemo watch "npm run dev"        # Supervise dev servers in real-time
nemo watch "uvicorn main:app"   # Catch tracebacks, 500s, and auto-diagnose root causes
```

### 4. Autonomous Testing & Stress Benchmarking (`nemo test`)
```bash
nemo test generate <file.py>    # Synthesize pytest suite covering targets + hard edge cases
nemo test threshold --url <url> # Detect breaking point RPS and saturation limits
nemo test stress --url <url>    # High-throughput load test with p50/p95/p99 latency
nemo test load-balance --ports 8001,8002 # Verify replica traffic distribution
```

---

## 📦 Requirements

* **Node.js**: `>=16.0.0`
* **Python**: `>=3.11` (or [Astral uv](https://astral.sh/uv) for instant execution)

---

## 📄 License

MIT © [Omkar Hundre](https://github.com/Omkar-Hundre)

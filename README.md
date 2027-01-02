# SYNAPSE-CLS

**Sparse Yielding Neuromorphic-Adaptive Predictive Semantic-Episodic Complementary Learning System**

**Release:** `v6.10.0` Local-First Cognitive Architecture, Bi-Temporal Memory, Tenant/ACL Isolation, Local Bridges & Observatory Desktop

SYNAPSE-CLS is a bio-inspired, model-agnostic long-term memory and continual-learning architecture for AI agents. Instead of relying on static vector databases or naive RAG pipelines, it combines **Complementary Learning Systems (CLS)**, **8,192-bit Sparse Distributed Representations (SDRs)**, **quantum-inspired unitary phasor algebra**, **neuromodulated plasticity**, **source monitoring**, and **4%-guarded synaptic pruning** to enable continual adaptation without catastrophic forgetting or silent hallucinations.

> **Engineering Stance:** SYNAPSE-CLS uses neuroscience and quantum-inspired linear algebra as algorithmic tools, not as a 1:1 biophysical simulation. It is built for **adaptability, sub-5ms sparse retrieval, auditability, and deterministic unlearning**.

---

## Desktop app (not released yet)

* **Own window instead of a browser tab:** `synapse-cls.exe` without arguments (or `--mode desktop`) opens SYNAPSE in its own window (WebView2, part of Windows 11). A loading screen appears at once while the database opens; then the Observatory loads, already signed in. Closing the window ends SYNAPSE and frees the port.
* **Behaves like a Windows app:** dark native title bar with Snap Layouts, size, position and maximized state are restored on the next start, a second double-click brings the open window to the front, *In eigenes Fenster lösen* and `Alt+N` open real windows, and exports use the Save dialog.
* **Server without a window:** `--mode api` (as before). `--browser` (old name `--desktop`) opens the Observatory in the browser instead. Without the WebView2 runtime SYNAPSE says so and falls back to the browser.
* **MCP unchanged:** Hermes and Claude keep starting the same EXE with `--mode mcp`; that mode never loads the window library.
* **Program folder instead of a single file:** The Windows release now comes as `synapse-cls-windows-x64.zip`: `synapse-cls.exe` plus the folder `_internal-<version>` next to it. SYNAPSE no longer unpacks about 136 MB to `%TEMP%` at every start, so the window and every MCP start of Claude and Hermes come much sooner. Keep both in the same folder; Claude and Hermes keep using the path of `synapse-cls.exe`.
* **Updates of the program folder:** *Einstellungen → Programm-Update* unpacks the folder of the new version next to the old one, starts it once as a test and then replaces only `synapse-cls.exe`. Running MCP processes of Claude and Hermes keep their folder until their next start; SYNAPSE deletes folders nobody uses at its next start. An installation that is still a single `synapse-cls.exe` updates as before (the release keeps a single-file `synapse-cls.exe` for the transition) and then offers *Auf schnellen Start umstellen*.

## Corrections (not released yet)

* **A correction replaces the old note:** `remember(text=..., corrects=<record_id>)` takes the wrong note out of recall, session start and vault for every connected program, also for free sentences. Before, both versions came back.
* **Nothing is deleted:** The old note stays in the history, and `undo_correction` brings it back. Programs cannot replace notes from a more trusted source, such as notes written by hand in Obsidian.

## Memory rules (not released yet)

* **When to save:** Every connected program receives the same short rules over MCP: save corrections at once, save the most important lesson at the end of a task, never save passwords.
* **Instruction files:** With one click under *Integrationen*, SYNAPSE also writes them into the global instruction file of Claude Code, Gemini CLI and Antigravity (shared file), VS Code Copilot, Codex and Hermes. Only the marked section changes, and the file is backed up first. Claude Desktop, Cursor and LM Studio have no such file; copy the text there by hand.
* **Session start:** The excerpt for Claude Code and the agent briefing now show corrections, lessons (tag `erfahrung`) and failed approaches before the newest notes.
* **Last saved:** *Integrationen* shows for each connected program when it last saved a note, and highlights programs that have been silent for a week.

## What's New in `v6.10.0`

**Better order of search results, measured with public questions.** Rare words shared with the question now count more than many common ones, and a half match no longer hides other hits. Nothing has to be reinstalled or re-indexed.

LongMemEval-S, 230 questions that were not used for tuning, about 245 notes per question, without the language model:

| | v6.9.0 | v6.10.0 |
| :--- | ---: | ---: |
| Right session in first place | 76.5 % | 85.2 % |
| At least one right session in the top 5 | 90.9 % | 96.1 % |
| All right sessions in the top 5 | 60.9 % | 81.3 % |

- With the language model (80 other questions): all right sessions in the top 5 rose from 90.0 % to 93.8 %. The German calibration questions stayed the same.
- A stronger bonus for shared words was tried and dropped, because it made paraphrased short notes worse. A second model for re-ranking was not added; there is little left to gain for its extra memory and waiting time.
- The figures say whether the right note is found, not whether an agent answers correctly. They are not comparable with other projects, which split the conversations differently.
- Repeat it yourself: `python scripts/longmemeval.py longmemeval_s_cleaned.json --questions 230 --skip 240`

## What's New in `v6.9.0`

**Shared memory from the first message.**

- *Integrationen → Erinnerungen aus Hermes* copies the sections of Hermes' `MEMORY.md` and `USER.md` into SYNAPSE as notes, after a backup. The files stay unchanged, chat logs are not read. Click again later to add new sections; a section you changed in Hermes is added beside the older note.
- *Integrationen → Wissen am Sitzungsbeginn* adds a SessionStart hook to `~/.claude/settings.json`. Claude Code then starts every session with up to about 6,000 characters: facts about you first, then the newest notes. Notes from unverified sources stay out. The excerpt is sent to Anthropic, so this is off until you switch it on.
- Every connected program now gets a short instruction from SYNAPSE when to recall and when to remember. Whether it is used depends on the program.

## What's New in `v6.8.0`

**Your knowledge in Obsidian.** Choose a vault under *Einstellungen → Wissen in Obsidian* and SYNAPSE keeps every note there as a readable Markdown file, with links between shared terms.

- Changes flow both ways. Text you edit in the `notes` folder replaces the note, a new file there becomes a new note. SYNAPSE waits until a file has been left alone for 20 seconds.
- Your own properties, file names and subfolders stay as they are. The facts below the marker line are generated and get overwritten.
- If you and an agent changed the same note, SYNAPSE keeps its version and puts yours into the `conflicts` folder.
- Deleting a file does not delete the note, the file comes back. Files outside `notes` and `conflicts` are never touched by this sync.
- An existing `00_Synapse_Memory` folder one level below the vault is used instead of creating a second one.
- The database is backed up before a vault is connected. Passwords and keys found in a file are not imported.
- Files are not encrypted. If you sync the vault with a cloud service, your notes go there too.

## What's New in `v6.7.0`

**Backups you can restore with a click.** SYNAPSE now copies the database once a day while it runs (also when only Claude or Hermes started it), before every update, before every restore, and whenever you click *Jetzt sichern* under *Einstellungen → Sicherung*.

- The last 14 daily backups and 5 of each other kind are kept. Every backup passes SQLite's integrity check before an older one is removed.
- Restoring works while other programs use SYNAPSE; they see the restored notes with their next request. The present state is backed up first.
- Permissions of agents stay as they are today, they are not taken back to the old state.
- *Integrationen* now also finds the packaged Claude app on Windows, which keeps its settings under `%LOCALAPPDATA%\Claude-Data`.
- Backups are stored on the same disk and are not encrypted. They do not protect against a broken disk. Notes you delete stay in older backups until those are rotated out.

## What's New in `v6.6.0`

**One menu for all integrations.** The new window *Integrationen* (`Alt+6`) finds Google Antigravity, Hermes Agent, Claude Desktop, Cursor, VS Code, Gemini CLI and LM Studio on your computer and registers SYNAPSE there as an MCP server with one click. The same place switches an entry that still starts another SYNAPSE installation, and removes it again.

- Your other entries, settings and YAML comments stay as they are. Before each change the file is copied to `<file>.vor-synapse-<time>` beside it.
- A file SYNAPSE cannot read without loss, for example JSON with comments, is never touched. Use a template instead.
- Templates to copy exist for Claude Code, OpenAI Codex and any other MCP-capable program (JSON entry or plain command).
- Every program gets its own agent identity. It may store and search notes, but not overwrite or delete them. Existing permissions are not changed.

The old setup generator with sample paths is gone.

## What's New in `v6.5.0`

* **Updates with one click (Windows EXE):** *Einstellungen → Programm-Update* looks for a new release, checks its SHA-256 checksum, starts it once as a test and then replaces `synapse-cls.exe` in place. Name and folder stay the same, so Claude and Hermes keep finding it; they use the new version after their next start. SYNAPSE contacts GitHub only when you click. The checksum detects damaged downloads, not a compromised GitHub account.
* **Independent of the repository name:** The update check uses the fixed repository number, so renaming the repository does not break it.

The step from 6.4.0 to 6.5.0 is the last one by hand, because 6.4.0 does not know this function yet.

## What's New in `v6.4.0`

* **Start by double-click:** `synapse-cls.exe` without arguments opens the Observatory in the browser, already signed in. A second double-click reopens the running instance, and a busy port 8000 is skipped. Other setups use `python -m synapse_cls --desktop`. The browser link carries a one-time code (valid for two minutes) instead of the API token.
* **Search by meaning in the UI:** *Einstellungen → Suche nach Bedeutung* installs the model with a progress bar and switches it on or off. Every running SYNAPSE process on the same data folder follows at once, including MCP servers started by Claude or Hermes.

## What's New in `v6.3.0`

* **Search by meaning (optional):** A local language model (EmbeddingGemma 2, Apache 2.0, about 210 MB download, about 500 MB RAM per running process) finds notes that share no word with the question, also across German and English. Install it once with `synapse-ctl model install` or `synapse-cls.exe --mode install-model`; after that nothing leaves the machine. `SYNAPSE_MEANING_SEARCH=off` switches it off, `synapse-ctl model remove` deletes it.
* **Measured in SYNAPSE:** 45 of 52 paraphrased questions had the right note in first place (2 of 52 without the model), 16 of 16 direct questions stayed correct. A recall takes about 30 ms instead of 3 ms, and about 0.1 s with 10,000 notes (4 cloud CPU cores, no GPU).
* **Similar is not proven:** Closeness shows the same topic, not an answer. Such hits carry `similarity`, never raise the verdict, and stay `rekonstruiert/unsicher` until the words confirm them.

Only the first 512 tokens of a note (roughly 350 words) count for meaning; keyword search still covers the whole text.

## What's New in `v6.2.0`

* **API token by default:** The local REST API no longer accepts requests without a token, so a program that lacks it cannot act as `system_admin`. Own scripts must now send the token (see *Direct CLI commands*); MCP over stdio is unaffected.
* **Honest baseline:** `synapse-ctl eval --suite retrieval_baseline` compares SYNAPSE with ordinary BM25 keyword search on 24 German and English notes. Without an embedding model, SYNAPSE finds as much as BM25 with stemming (16 of 16 direct, 1 of 12 paraphrased questions), not more. Its added value is facts, conflicts, time travel and access rules, not search quality.

## What's New in `v6.1.0`

* **Verdicts follow the question:** `recall` returns `gesichert` only when the record covers the question. Unrelated questions are reported as `rekonstruiert/unsicher`.
* **Subjects from plain text:** "The login service uses port 9443" is stored under "login service", so ports of different services no longer replace each other.
* **Full-text search:** Plain-text notes are also found through SQLite FTS5, and hits include their original text.
* **Windows EXE:** The build works again, and every EXE is started and tested before it is published.

Existing databases are indexed on first open; run `synapse-ctl backup` before updating.

## What's New in `v6.0.0`

* **Schema v8, Storage Protocol & Partition-LRU (`synapse_cls/storage/`, `core/scope.py`, `core/partition_manager.py`):**
  * True write-time isolation across `(tenant_id, project_id, user_id, agent_id)` backed by `ScopeACL` checks, tenant-salted SDR hashing (empty salt for `default/default` preserving 100% v5 compatibility), `PRAGMA secure_delete = ON`, composite primary key `(tenant_id, project_id, bit_low, bit_high)` on `ca3_weights`, LRU-evicted RAM `ScopePartition` instances with cold-reload telemetry, and zero-mutation `synapse-ctl migrate --dry-run`.
* **True Bi-Temporal Time-Travel (`core/temporal_models.py`, `core/services/retrieval.py`, `reasoning.py`):**
  * Separates Event Time (`valid_from_iso`, `valid_to_iso`) from Write Time (`recorded_at_iso`, `superseded_at_iso`) across `/recall`, `/api/timeline`, and MCP `recall` / `query_timeline` via `as_of_event_iso`, `as_of_write_iso`, and `include_history`.
* **Compliance Pre-Filter & Verified GDPR Unlearning (`core/sanitizer.py`, `core/services/retention.py`):**
  * Default-ON `SecretDetectedError` blocker on writes (`block_secrets_on_write=True`) without corrupting normal dev artifacts, strictly opt-in PII redaction (`redact_pii_on_write=False`), and deterministic cascade unlearning emitting a SHA-256 `DeletionCertificate` with post-commit zero-residual verification.
* **Closed-Loop Procedural Action-Outcome Memory (`core/procedural.py`):**
  * Learns from execution outcomes (`record_action_outcome` / `suggest_action_policies`) using signed TD Q-value updates and surfaces `PREFERRED` / `NEUTRAL` / `AVOID` action guidance.
* **Welle-1 Local Memory Bridges (`synapse_cls/bridges/`):**
  * Bidirectional delta sync for `CLAUDE.md`, `MEMORY.md`, and `AGENTS.md` (`CodingAgentMarkdownBridge`, managed HTML comment markers, character budget, Secret-Guard isolation) plus 2-way delta Obsidian sync (`ObsidianDeltaBridge`: SHA-256 skip-unchanged writes, opt-in inbox & `synapse_sync: true` frontmatter import) tracked in `system_kv_state`.
* **Deterministic Eval-Harness & Observatory v6.0 UI (`synapse_cls/eval/`, `src/components/V6ObservabilityPanels.tsx`):**
  * Built-in `synapse-ctl eval --suite all --seed 42` + `/api/eval/latest` + `POST /api/eval/run` for Evidence-Gating, alongside new UI tabs for Bi-Temporal Time-Travel, Scopes & Partition-LRU, Bridges & Procedural Policies, and Eval Metrics.

---

## Architecture Foundations (v5.0 → v6.0)

* **Unified Modular Package & CLI (`synapse_cls/`, Python 3.12+):**
  * Clean architecture under `synapse_cls/` with `python -m synapse_cls --mode api|mcp|selftest` and console script `synapse-cls` (`[project.scripts]` in `synapse_cls/pyproject.toml`).
  * Also distributable as `synapse_cls.zip` via `scripts/package_synapse_cls.py` / CI release artifacts.
* **v6.0 Evidence-Gated Math Defaults & Offline Semantic SDRs:**
  * Semantic encoder (`core/semantic_encoder.py`) with FastEmbed ONNX backend or deterministic Char 3–5-gram + **Low-Rank MPO/SVD projection** (`use_low_rank_projection=False`, opt-in), mapped into **FlyHash** semantic SDR subspaces (`core/sdr.py`).
  * **Unitary Phasor Binding** (`use_phasor_binding=True`), **Online SDR MarginGuard** (`use_sdr_margin_guard=True`), **QUBO Sleep Replay** (`use_qubo_replay=True`), and **Continuous-Time Quantum Walk** (`use_quantum_walk_reasoning=True`) promoted to v6.0 core defaults via deterministic Evidence-Gating (`experimental/quantum_math.py`, `core/services/reasoning.py`).
* **Two-Tier Cognitive Hybrid Architecture (RAM Compute Kernel + SQLite WAL):**
  * Sub-millisecond candidate lookup via an in-memory bit-posting `InvertedSDRIndex` paired with incremental **SQLite WAL** persistence (`SQLiteWALManager`, `WriteTransactionContext` savepoint staging, and consistent-snapshot reader pool).
  * Plain-text recall also uses an **SQLite FTS5** full-text index (BM25), kept in sync by triggers; existing databases are indexed on first open.
* **Background Idle-Sleep Consolidation & Soft-Delete Purging:**
  * FastAPI `lifespan` automatically initializes `SynapseEngine` and manages `BackgroundSleepScheduler`, performing deterministic interleaved sleep replay by default (`enable_sleep_llm=False`, optional opt-in System-2 LLM extraction via `SYNAPSE_SLEEP_LLM_PROVIDER=ollama|claude`), safe hypothesis distillation (`core/sleep_pipeline.py`), and periodic `purge_expired_soft_deletes()` during idle windows.
* **Unified REST & MCP Governance Contract:**
  * Both FastMCP tools and mutating REST endpoints (`POST /remember`, `/reconsolidate`, `/unlearn`, `/prune`, `/sleep`, `/preset`, `/api/obsidian/sync`, `/api/quantum/config`) enforce mandatory `agent_id` checks through `GovernanceService` (`SynapseEngine`), with Bearer-token protection (`SYNAPSE_API_TOKEN`) on by default.
* **Observatory Desktop UI (`src/` + Express OS Bridge):**
  * 6 interactive windows (*Main Observatory — Kognition v6.0*, *Live Dashboard*, *Sessions & Agents*, *Log & Terminal*, *Settings*, *Help & Diagnostics*) aligned directly to `synapse_cls/api/app.py`, with adapters for Standalone Desktop, Hermes Desktop, and Claude Desktop / Claude Code, plus an isolated `LocalMockDataSource` fallback clearly labeled as **Demo / Mock-Modus**.

---

## Architecture Overview

```text
  MCP Clients (Claude Desktop / Code / Hermes)       REST Clients / Observatory UI (Vite + React)
         [python -m synapse_cls --mode mcp]                 [python -m synapse_cls --mode api]
                       │                                               │
                       └───────────────────────┬───────────────────────┘
                                               ▼
                        SynapseEngine (Governance, Rate Limits, Pipeline)
                                               │
          ┌────────────────────────────────────┼────────────────────────────────────┐
          ▼                                    ▼                                    ▼
  SDREncoder (8,192-bit)              RAM Compute Kernel                   SQLiteWALManager
  • Symbol   [0..3072, k=24]          • InvertedSDRIndex (bit postings)    • WAL transactions
  • Semantic [3072..6144, k=24]       • WorkingMemoryBuffer (16 slots)     • WriteTransactionContext
    (ONNX/n-gram + Low-Rank + Fly)    • HippocampalMemorySystem (DG + CA3) • Consistent read pool
  • Context  [6144..8192, k=16]       • NeocorticalSemanticMemory          • Audit log & conflicts
  • Unitary Phasor & MarginGuard      • BasalGangliaProceduralMemory
                                               │
                                               ▼
                     BackgroundSleepScheduler (Interleaved QUBO Replay,
                Hypothesis Sleep Pipeline, 4%-Guarded Pruning & Soft-Delete Purge)
```

---

## Project Structure

```text
.
├── synapse_cls/                         # Primary modular Python package (Python >=3.12)
│   ├── pyproject.toml                   # Metadata, dependencies, [api,mcp,meaning,semantic,llm,dev,all], CLI script
│   ├── synapse_cls/
│   │   ├── __init__.py                  # Public exports (SynapseEngine, SynapseConfig, models, bridges, ops)
│   │   ├── __main__.py                  # CLI entrypoint (--mode api|mcp|selftest, auth & migrations)
│   │   ├── cli.py                       # Production CLI (`synapse-ctl`: init, serve, backup, migrate, sync-obsidian, sync-agent-md, eval, doctor)
│   │   ├── ops.py                       # XDG path separation, online SQLite backups, PRAGMA user_version migrations, path allowlists
│   │   ├── bridges/                     # Welle-1 local bridges (CodingAgentMarkdownBridge, ObsidianDeltaBridge, state manifests)
│   │   ├── eval/                        # Deterministic evaluation harness & Evidence-Gating metrics/suites
│   │   ├── storage/                     # Decoupled StorageRepository / WriteTransactionProtocol interfaces
│   │   ├── config.py                    # Immutable Pydantic SynapseConfig (SDR, Quantum, CA3, WAL, Pruning)
│   │   ├── models.py                    # TrustBucket, ConfidenceVerdict, SemanticTriple, canonical hashing
│   │   ├── core/
│   │   │   ├── sanitizer.py                 # Write-time hard secret blocker & opt-in PII redactor
│   │   │   ├── scope.py                     # ScopeContext & ScopeACL multi-tenant access control
│   │   │   ├── partition_manager.py         # LRU ScopePartition lifecycle & cold-reload telemetry
│   │   │   ├── errors.py                  # Domain errors (DuplicateEpisodeError, GovernanceDeniedError, etc.)
│   │   │   ├── sdr.py                     # FeatureVectorizer, FlyHash projection, SDREncoder, pack/unpack bits
│   │   │   ├── semantic_encoder.py        # CharNGram/FastEmbed semantic vectors + Low-Rank MPO projection
│   │   │   ├── relevance.py               # FTS5 query builder and check that a hit answers the question (Snowball stemming, de/en)
│   │   │   ├── index.py                   # Sub-millisecond RAM InvertedSDRIndex with subspace weights
│   │   │   ├── storage.py                 # SQLiteWALManager, savepoint WriteTransactionContext, audit log
│   │   │   ├── working_memory.py          # Capacity- and TTL-bounded active WorkingMemoryBuffer
│   │   │   ├── hippocampus.py             # DG pattern separation & CA3 attractor pattern completion
│   │   │   ├── semantic.py                # NeocorticalSemanticMemory (prototypes & O(deg) adjacency graph)
│   │   │   ├── procedural.py              # BasalGangliaProceduralMemory (TD updates & policy matching)
│   │   │   ├── temporal_models.py         # Bi-temporal SemanticTriple, Role Presets & MemoryPresetConfig
│   │   │   ├── fast_extractor.py          # Deterministic regex/NLP triple & symbol extraction
│   │   │   ├── sleep_pipeline.py          # SafeMultiPhaseSleepPipeline & opt-in create_sleep_llm_from_env
│   │   │   ├── formatter.py               # Adaptive Markdown / YAML / JSON / TOON context serializer
│   │   │   ├── services/                  # Focused services (governance, ingestion, retrieval, consolidation, reconsolidation, retention, reasoning)
│   │   │   ├── extensions.py              # Facade exports for timeline queries, Multi-Hop/Quantum Walk, Conflict Resolution
│   │   │   └── engine.py                  # SynapseEngine facade coordinating storage, index & domain services
│   │   ├── experimental/
│   │   │   └── quantum_math.py            # UnitaryPhasorSpace, OnlineSDRMarginGuard, QUBO & Quantum Walk math (opt-in)
│   │   ├── api/app.py                     # FastAPI application factory (lifespan, Bearer auth, CORS, unified REST governance)
│   │   └── mcp/server.py                # 23 MCP tools & briefing/health/inspector resources
│   └── tests/                           # 28 pytest suites (WAL, SDR, WM, CLS, bi-temporal, isolation, unlearning, procedural, bridges, eval)
├── scripts/                               # Operational scripts (install.sh, update.sh, uninstall.sh, package_synapse_cls.py) & synapse-worker.mjs
├── docker-compose.yml                   # Container deployment with persistent /data, /vault & mandatory Bearer token
├── .stignore.example                    # Syncthing ignore template for Obsidian vault sync
├── .env.example                         # Environment configuration template (paths, host/port, SYNAPSE_API_TOKEN)
├── src/                                 # React + TypeScript Observatory UI (Vite)
│   ├── adapters/                        # Platform adapters (Standalone, Hermes Desktop, Claude)
│   ├── components/                      # 6 desktop windows + Cognitive visualizations & Claude Setup Panel
│   ├── engine/                          # API client, local engine mirror, Claude/GitHub setup generator
│   └── server/osBridge.ts               # Express OS bridge (processes, file confinement, diagnostics)
├── installers/                          # Windows 10/11 (.ps1/.bat) & macOS/Linux (.sh) launchers
├── .github/workflows/                   # ci.yml (Python/Frontend CI) & release-exe.yml (Windows EXE)
└── package.json / LICENSE               # MIT License (Project-FJP)
```

---

## Quickstart

### 1. Install `synapse_cls` (Python 3.12+)

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e "./synapse_cls[api,mcp,dev]"
```

Optional search by meaning (see *What's New in `v6.3.0`*):

```bash
pip install -e "./synapse_cls[meaning]"
synapse-ctl model install
```

Optional semantic/formatting extras (`fastembed`, `tiktoken`, `pyyaml`):

```bash
pip install -e "./synapse_cls[all,dev]"
```

Run the built-in CLI self-test and pytest suite:

```bash
python -m synapse_cls --mode selftest
pytest synapse_cls/tests -v -m "not benchmark"
```

### 2. Run the FastAPI Daemon or MCP Server

All entrypoints (`synapse-ctl serve`, `python -m synapse_cls --mode api`, `python -m synapse_cls --mode mcp`, and the OS-Bridge workers) share the unified `SYNAPSE_DB_PATH` (default: `~/.local/share/synapse-cls/synapse.db`, or loaded from `~/.config/synapse-cls/.env`):

```bash
# Start FastAPI backend on http://127.0.0.1:8000 (auto-starts BackgroundSleepScheduler)
python -m synapse_cls --mode api --host 127.0.0.1 --port 8000 --db-path ~/.local/share/synapse-cls/synapse.db

# Or serve prebuilt Vite UI from dist/ alongside the API:
npm run build
python -m synapse_cls --mode api --static-dir ./dist

# Or open the UI in its own window (needs `pip install -e "./synapse_cls[api,mcp,desktop]"`):
python -m synapse_cls --mode desktop --static-dir ./dist

# Or start FastMCP stdio server for Claude Desktop / Claude Code (uses same DB):
python -m synapse_cls --mode mcp --db-path ~/.local/share/synapse-cls/synapse.db
```

To connect **Claude Desktop**, click **Integrationen → Claude Desktop → Verbinden** in the Observatory UI, or add this entry to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "synapse-cls": {
      "command": "/absolute/path/to/.venv/bin/python",
      "args": ["-m", "synapse_cls", "--mode", "mcp", "--db-path", "~/.local/share/synapse-cls/synapse.db"],
      "env": {
        "SYNAPSE_DB_PATH": "~/.local/share/synapse-cls/synapse.db"
      }
    }
  }
}
```

### 3. Programmatic Python Usage

```python
from synapse_cls import SemanticTriple, SynapseConfig, SynapseEngine, resolve_runtime_paths
from synapse_cls.api.app import create_app
from synapse_cls.mcp.server import create_mcp_server

paths = resolve_runtime_paths()
engine = SynapseEngine(db_path=paths.db_path, config=SynapseConfig())
engine.initialize(hydrate=True)

engine.encode_episode(
    agent_id="hermes",
    text="Auth service runs on port 9443",
    symbols=["service:auth-service", "port:9443"],
    triples=[SemanticTriple(subject="Auth-Service", predicate="uses_port", object="9443")],
    tags=["infra:prod"],
)

recall = engine.retrieve_and_reconstruct(query_text="Which port does Auth-Service use?")
print(recall.verdict, recall.semantic_triples)

api_app = create_app(engine)
mcp_server = create_mcp_server(engine)
```

### 4. Observatory Frontend (Vite + React + Express OS Bridge)

```bash
npm install
npm run dev      # Starts Observatory UI + Express OS-Bridge on http://localhost:3000
npm run lint     # TypeScript typecheck (tsc --noEmit)
npm run build    # Production bundle (dist/)
```

Run the frontend & OS-Bridge unit tests (or rebuild the `synapse_cls.zip` source bundle):

```bash
npm test
npm run package:python
```

---

## REST API & MCP Reference (`synapse_cls`)

### FastAPI Endpoints (`synapse_cls.api.app.create_app`)

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Engine version, active preset, semantic backend, scheduler status & memory counts |
| `GET` | `/api/state` | Aggregated cognitive subsystem metrics for Observatory overview |
| `GET` | `/api/episodes/recent` | Lists recent active episodic traces mapped with verification status & triples |
| `POST` | `/remember` | Encodes an episode (`text`, `symbols`, `triples`, `context`, `tags`) under trust governance |
| `POST` | `/recall` | Retrieves & reconstructs memories with `ConfidenceVerdict` and provenance chain |
| `POST` | `/reconsolidate` | Labilizes and updates an episode and resolves linked conflicts (trust-gated) |
| `POST` | `/unlearn` | Deterministic cascade deletion by `tag` with optional WAL checkpoint |
| `POST` | `/sleep` | Triggers interleaved offline replay consolidation |
| `POST` | `/prune` | Executes compression / retention pruning guarded by the 4% error circuit breaker |
| `POST` | `/api/policy/select` | Selects matching `BasalGangliaProceduralMemory` policy for cues & goal |
| `GET` | `/policies/procedural` | Lists distilled procedural policies |
| `GET` | `/conflicts` / `/api/conflicts/detailed` | Lists tracked or detailed open `ConflictLink` records |
| `POST` | `/api/conflicts/resolve` | Resolves an open memory conflict (`keep_existing_quarantine_new`, `accept_new_reconsolidate`, `keep_both_separate`) |
| `GET` | `/audit` | Queries the persistent SHA-256 / governance audit log |
| `GET` | `/agents` | Lists all configured agent governance policies |
| `GET` / `PUT` | `/agents/{agent_id}/policy` | Reads or updates per-agent trust ceiling, quarantine, permissions, and rate limits |
| `GET` | `/api/timeline` | Queries bi-temporal event records within `[start_ts, end_ts]` and optional location |
| `POST` | `/api/reason` | Performs multi-hop graph traversal and Quantum Walk interference reasoning |
| `GET` / `POST` | `/api/quantum/status` / `/api/quantum/config` | Inspects or updates v5.0 semantic backend, Low-Rank, Phasor, QUBO & MarginGuard flags |
| `GET` / `POST` | `/preset` | Inspects or switches memory behavior presets (`synapse_cls`, `mem0_add_update`, `graphiti_bitemporal`, `letta_sleep`) |
| `GET` / `POST` | `/api/hypotheses` / `/api/hypotheses/{id}/review` | Lists or approves/rejects sleep-distilled semantic hypotheses |
| `GET` | `/api/briefing`, `/api/export/markdown`, `/api/formatted-export` | Exports agent briefings, Markdown knowledge dumps, or TOON/YAML/JSON/Markdown payloads |
| `GET`/`POST` | `/api/hermes-memory` | Status and import of Hermes' memory files (local requests only) |
| `POST` | `/api/claude-context` | Switches the SessionStart hook of Claude Code on or off (local requests only) |
| `GET`/`POST` | `/api/vault` | Status, connect, sync and disconnect of the Obsidian vault that holds every note (local requests only) |
| `POST` | `/api/obsidian/sync` | Atomically syncs briefings, overview & concept notes (optional 2-way delta import) to `<SYNAPSE_VAULT_DIR>/00_Synapse_Memory/` |
| `POST` / `GET` | `/api/bridges/agent-md/sync` / `/api/bridges/status` | Bidirectional delta sync for `CLAUDE.md`/`MEMORY.md`/`AGENTS.md` and persisted bridge manifest status |
| `GET` / `PUT` | `/api/scopes/acls` & `GET /api/partitions/stats` | Inspects/upserts multi-tenant `ScopeACL` rules and RAM Partition-LRU telemetry |
| `POST` | `/api/procedural/outcome` & `/api/procedural/suggest` | Records closed-loop action outcomes and queries `PREFERRED`/`NEUTRAL`/`AVOID` policies |
| `GET` / `POST` | `/api/eval/latest` & `/api/eval/run` | Reads latest persisted eval report or runs the deterministic evaluation suite |
| `POST` | `/api/shutdown` | Gracefully stops the FastAPI server (loopback requests only) |

### Operations, Backups, Bridges & Eval (`synapse-ctl`)

SYNAPSE-CLS separates **app code** (`~/.local/share/synapse-cls-app`), **config/secrets** (`~/.config/synapse-cls/.env`, `0700`/`0600`), and **persistent user data** (`~/.local/share/synapse-cls/{synapse.db,backups,vault}`):

```bash
# Install into isolated venv + initialize XDG config/data/vault directories
bash scripts/install.sh

# Pre-update backup + WAL truncate + upgrade (user DB & vault untouched)
bash scripts/update.sh

# Remove app venv only (config & user data preserved unless --purge-data confirmed)
bash scripts/uninstall.sh

# Direct CLI commands (synapse-ctl)
synapse-ctl init
synapse-ctl backup --keep-last 14
synapse-ctl migrate --dry-run
synapse-ctl sync-obsidian --vault /path/to/obsidian-vault --bidirectional
synapse-ctl sync-agent-md --file ./CLAUDE.md --agent-id system_admin
synapse-ctl eval --suite all --seed 42 --format markdown
synapse-ctl eval --suite retrieval_baseline --format markdown  # SYNAPSE vs. plain keyword search
synapse-ctl pre-update-check
synapse-ctl doctor
```

The REST API always requires `Authorization: Bearer <token>`, except for minimal `GET /health` and the static UI files:

* On loopback, the server creates a random `SYNAPSE_API_TOKEN` on first start and stores it in `~/.config/synapse-cls/.env` (readable only by your user on Linux and macOS). In a terminal it prints a link such as `http://127.0.0.1:8000/#token=...` that signs the UI in. The desktop UI on port 3000 picks up the token by itself.
* Own scripts read the token from that file, e.g. `curl -H "Authorization: Bearer $SYNAPSE_API_TOKEN" http://127.0.0.1:8000/api/state`.
* Outside loopback (`--host 0.0.0.0`, `docker-compose.yml`), set `SYNAPSE_API_TOKEN` yourself.
* `--no-auth` turns the token off on loopback. Every local program then has full access; only foreign web pages are refused.

**Limit:** Programs running under your own user account can read the token file, and whoever holds the token can choose any `agent_id`, including `system_admin`. The token protects against other users, web pages and accidental access, not against malware in your account. For Syncthing multi-device vault sync, copy `.stignore.example` to `.stignore` inside your Obsidian vault root.

### MCP Tools & Antigravity Plugin (`synapse_cls.mcp.server`, `plugins/synapse-cls/`)

* Core Memory: `remember`, `recall`, `recall_formatted`, `reconsolidate`, `unlearn_tag`
* Procedural Learning: `record_action_outcome`, `suggest_action_policies`
* Temporal & Reasoning: `query_timeline`, `reason_multi_hop`
* Conflict & Governance Triage: `list_open_conflicts`, `resolve_memory_conflict`, `list_hypotheses`, `review_hypothesis`, `get_audit_log`
* Local Bridges, Briefing, Presets, Ops & Telemetry: `sync_agent_markdown`, `list_bridge_status`, `sync_obsidian_vault`, `get_agent_briefing`, `export_knowledge_markdown`, `set_memory_preset`, `trigger_sleep_consolidation`, `get_quantum_status`, `set_quantum_config`
* Resources: `synapse://context/briefing` (`text/markdown`), `synapse://context/health` (`application/json`), `ui://synapse-cls/inspector.html` (`text/html;profile=mcp-app`)
* Antigravity Installer: `node plugins/synapse-cls/scripts/install_plugin.mjs` (see `plugins/synapse-cls/README.md`)
* Claude Code: `claude --plugin-dir plugins/synapse-cls` loads the same skills and MCP server

---

## Testing & CI

* **Python Checks & Modular Suite (`.github/workflows/ci.yml`):**
  * `python -m compileall -q synapse_cls/synapse_cls synapse_cls/tests`
  * `ruff check synapse_cls`
  * `pytest synapse_cls/tests -v -m "not benchmark"`
  * Latency verification after changes to `sdr.py`, `semantic_encoder.py`, `experimental/quantum_math.py`, or `index.py`:
    `pytest synapse_cls/tests -v -m benchmark`
* **Windows Executable Release (`.github/workflows/release-exe.yml`):**
  * Builds `dist/` via Vite, tests `synapse_cls/tests`, and runs `scripts/build_exe.py`, which packages `synapse-cls.exe` (single file, kept for the transition) and `synapse-cls-windows-x64.zip` (program folder) from `synapse_cls/synapse_cls/__main__.py` with the same PyInstaller options; `scripts/smoke_test_exe.py` tests both, including an update while an MCP process runs.
* **Frontend Checks & Cross-Stack Contract Sync:**
  * `npm run lint` (`tsc --noEmit`), `npm test` (all 7 `.test.ts` suites), and `npm run build`.
  * `npm run package:python` regenerates and verifies `synapse_cls.zip` from `synapse_cls/`.
  * Keep schema updates in `synapse_cls/synapse_cls/api/app.py` and `models.py` synchronized with `src/engine/apiClient.ts`, `src/engine/synapseEngine.ts`, and `src/utils/cognitiveSeed.ts`.

---

## License & Attribution

This project is open source under the **MIT License** — see the [LICENSE](LICENSE) file for details.

Contributions, forks, and improvements are welcome! If you use, modify, or build upon **SYNAPSE-CLS**, please credit **Project-FJP**.

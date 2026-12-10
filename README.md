# NIGHT WATCH

**Byte City AI Hackathon — RUET CSE Fest 2K27, Mission 01 (Online Preliminary).**

A real-time banking fraud-detection API. The service receives one event at a
time over HTTP and answers with a decision, the reason codes, the rules it
matched, any account actions, the resulting balance, and the facts the rule
engine read.

---

## Quick start

```bash
pip install -r requirements-dev.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

For production runtime only (without `pytest`/`httpx`), use `pip install -r requirements.txt`.

The service then answers:

| Endpoint | Method | Meaning |
|---|---|---|
| `/health` | `GET` | `{"status": "ok"}` — readiness probe |
| `/decide` | `POST` | one event in, one response out |

Check it is alive:

```bash
curl http://localhost:8000/health
```

### Deploying

Any host that can run a public HTTPS URL works. The grader only speaks HTTP
and only sees the two endpoints above.

* **Docker** — `docker build -t night-watch . && docker run -p 8000:8000 night-watch`
* **Docker Compose (local dev)** — `docker compose up --build`
* **Railway (Persistent HTTPS Service)** — see [DEPLOYMENT.md](DEPLOYMENT.md) and `railway.toml`
* **A PaaS** — build command `pip install -r requirements.txt`, start command
  `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`

Bind to `0.0.0.0`, not `127.0.0.1`, or the platform will not reach it. Keep
`--workers 1` because session state is stored in memory per process.

---

## Tests

```bash
python -m pytest tests -q
```

The suite has four parts:

| Suite | What it covers |
|---|---|
| `tests/test_night0_replay.py` | the complete official Night 0 night, field by field |
| `tests/test_api_contract.py` | endpoint methods, response shape, status codes |
| `tests/test_validation.py` | every documented rejection, one problem per event |
| `tests/test_error_handling.py` | `UNKNOWN_SESSION`, `PAYLOAD_MISMATCH`, `STALE_SEQ`, … |
| `tests/test_rule_engine.py` | rule compilation, operators, the live ruleset |
| `tests/test_banking.py` | the money pipeline, the ledger, holds and freezes |
| `tests/test_spec_gaps.py` | the keyword table and the phrase-parsing edges |
| `tests/test_event_types.py` | every event type's required fields, types and enums |
| `tests/test_performance.py` | response times against the 8 s limit |
| `tests/test_concurrency.py` | out-of-order waves, duplicate storms, races |
| `tests/test_stress.py` | 1/5/10/25/50-way load |
| `tests/test_isolation.py` | no state leaking between nights |

The official dataset (`docs/extracted/problem_set/Night_Watch_Night_0.json`)
is read-only. The replay test reads its expected answers from the file
rather than hardcoding them.

Five standalone check scripts print a readable report:

```bash
python tests/check_compiler.py
python tests/check_compiler_night0.py
python tests/check_feature_matcher.py
python tests/check_eval.py
python tests/check_keyword_table.py
```

`tests/live_smoke.py` exercises a *running* server over real HTTP — the
readiness probe, a whole night, a rule-driven HOLD, and the malformed-JSON,
unknown-session and unknown-type rejections:

```bash
uvicorn app.main:app --port 8099 &
python tests/live_smoke.py http://127.0.0.1:8099
```

---

## How it works

```
POST /decide
      │
      ▼
 validation.py ─── envelope, per-type fields, enums, timestamps
      │
      ▼
 orchestrator.py ─ session lookup, ordering, duplicates, gap waits
      │
      ▼
 pipeline.py ────── money in → frozen? → funds? → rules → hold capacity
      │                                  → freeze → apply
      ▼
 engine/ ────────── compiler.py   English → a compiled condition
                   lexicon.py    the keyword table
                   feature_matcher.py  a phrase → a keyword
                   features.py   the f.* feature engine
                   facts.py      the event.* and built-in facts
                   conditions.py operator semantics
                   evaluator.py  rules → a decision
```

`session.py` holds one night's state: accounts, balances, freezes, holds,
history and the stored responses per sequence number. Nothing is shared
between nights.

### Design notes

* **Ordering.** A night is processed strictly in `seq` order. An event that
  arrives early is held in `pending` until its turn, up to the night's
  `gap_timeout_ms`. A sequence the night has already given up is
  `STALE_SEQ`.
* **Idempotency.** Every response is stored under its `seq`. A duplicate
  repeats the stored answer exactly, so a money event is never applied
  twice.
* **Concurrency.** Each session has its own lock, and the blocking wait for
  an out-of-order gap happens *outside* that lock, so one night's gap wait
  never blocks another night. The handler runs the orchestrator in a worker
  thread, so the event loop is never blocked.
* **Facts.** A response carries only the facts the *enabled* rules of the
  live ruleset actually read. `event.*` fields are never echoed.

---

## Tech stack

* Python 3.10+
* FastAPI + Uvicorn
* pytest + httpx (tests only)

No database, no cache, no external service: the service keeps one night's
state in memory, which is all the specification asks for.

---

## AI tools used

* **Claude Code** (Anthropic) — used during the initial Mission 01 implementation of the rule-language compiler, feature engine, decision pipeline, ledger, and test suite from the official Problem Statement, Rule Language, and Night 0 dataset.
* **Antigravity** (Google DeepMind) — used during production finalization for security auditing and hardening (ReDoS fix, condition depth/size bounds, `GivenUpSet` interval compression, CORS & security headers, session store bounds), production Docker/Railway configuration, static frontend console, health monitoring script, and regression testing.

---

## Credits

* **Byte City AI Hackathon** — RUET CSE Fest 2K27, Mission 01
* **Presented by** Pubali Bank PLC
* **Organised by** Department of CSE, RUET
* Open-source libraries used: FastAPI, Uvicorn, Pydantic, pytest, httpx

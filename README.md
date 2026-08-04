A baseline LLM-driven SQL analytics pipeline to be production-oriented: safer SQL generation/execution, measurable efficiency, and request-level observability. The system stays compatible with the evaluation contract (`PipelineOutput` + typed stage outputs) and all public tests pass. LLM access is via **OpenRouter**: primary model is configurable via `OPENROUTER_MODEL` (e.g. **openai/gpt-4o-mini**); a separate fallback model (`OPENROUTER_FALLBACK_MODEL`, default **openai/gpt-4o-mini**) is used for SQL generation only when the primary returns no usable SQL. They can be the same or different.

## Requirements

- **Python:** 3.13+
- **Dependencies:** `openrouter`, `pandas` (see `requirements.txt`)

### Reliability & correctness
- **Schema-aware SQL generation**: the pipeline introspects the SQLite schema once (`PRAGMA table_info`) and passes a compact schema summary to the model so it uses real columns.
- **Robust SQL extraction**: the client extracts SQL from either JSON (`{"sql": ...}`) or plain text and trims common formatting artifacts.
- **Column normalization**: lightweight normalization for common analytic phrasing differences (e.g. `age_group` → `age`).
- **Case sensitivity**: categorical string literals in generated SQL (e.g. `gender = 'female'`) are normalized to match the DB (e.g. `'Female'`) so queries work regardless of how the LLM capitalizes values; configurable via `COLUMN_CANONICAL_VALUES` in the pipeline.
- **Off-schema question handling**: obvious out-of-scope questions (e.g. “zodiac”) short-circuit to `unanswerable` to avoid misleading “success” answers.

### Safety / validation
- **Read-only guardrails**: validation allows only SELECT/WITH queries, blocks DDL/DML keywords, and enforces queries target the single allowed table (`gaming_mental_health`).
- **Intent-aware blocking**: destructive user intent (e.g. “delete all rows”) is rejected even if the LLM tries to respond with a harmless query.

### Efficiency
- **Token counting**: implemented by reading OpenRouter response `usage` fields (`prompt_tokens`, `completion_tokens`, `total_tokens`).
- **SQL cache**: in-memory LRU-style cache of validated SQL by normalized question to reduce LLM calls and latency on repeated prompts (notably in benchmarks with multiple runs).
- **Fallback model path**: if the primary model returns unusable SQL, retry SQL generation once with `OPENROUTER_FALLBACK_MODEL` (e.g. **openai/gpt-4o-mini**).

### Observability
- **Request-level log line**: each request logs `request_id`, status, stage timings, LLM calls, and tokens.
- **Lightweight in-process metrics**: counters and sums stored on the pipeline instance (`requests_total`, `requests_by_status`, `latency_ms_sum`, `llm_tokens_total`).

### Multi-turn (optional)
- **Session-based follow-ups**: `run(question, request_id=None, session_id=None)`. When `session_id` is provided and the pipeline has prior state for that session, the new question is treated as a follow-up. Previous question, SQL, and a short result summary (columns, row count, sample rows) are passed into the LLM so it can generate context-aware SQL (e.g. “What about males?” → filter by `gender = 'Male'`). Session state is stored in-memory per pipeline instance with a cap of 500 sessions; single-turn behaviour and the output contract are unchanged. A CLI demo is in `scripts/run_multiturn_example.py`: run it to see one initial question and one follow-up (“What about males only?”) using the same session.

### Streamlit Web UI
- **Interactive demo**: `scripts/streamlit_app.py` is a Streamlit app that lets anyone run the pipeline in the browser: enter a question, click Run, and see status, generated SQL, and the answer. A “Use same session (follow-up mode)” checkbox enables multi-turn (same `session_id`), so follow-up questions like “What about females only?” work after an initial question. To run: install dependencies and set `OPENROUTER_API_KEY`, ensure the DB exists (`data/gaming_mental_health.sqlite`), then `streamlit run scripts/streamlit_app.py`. The app depends on the full project (e.g. `src/`, other scripts).

## Measured impact

### Reference baseline from prompt
- Average latency: **2897 ms**
- p50 latency: **2458 ms**
- p95 latency: **4672 ms**
- Avg tokens per request: **~600**

### Current benchmark (local)
Command:
```bash
python scripts/benchmark.py --runs 3
```

Results:
- Success rate: **100%**
- Average latency: **2807.1 ms**
- p50 latency: **2694.54 ms**
- p95 latency: **4331.24 ms**
- Avg tokens per request: **462.8**

## Tradeoffs
- The **SQL cache** improves repeated-query performance but is **in-memory** and per-process; for a real service it would likely be optional and/or backed by Redis with TTLs.
- The **off-schema short-circuit** uses a small indicator set; in production I’d replace this with a more principled schema/entity check (and/or a clarifying question flow).
- Validation is intentionally conservative (production-grade analytics posture). For broader SQL support, we’d expand the policy and add deeper parsing.



## Setup

### Data Setup

The dataset (~160MB) is not included in this repository. Download it before running the pipeline:

1. Go to [Kaggle - Gaming and Mental Health](https://www.kaggle.com/datasets/sharmajicoder/gaming-and-mental-health?select=gaming_mental_health_10M_40features.csv)
2. Download `gaming_mental_health_10M_40features.csv` (select this file from the dataset)
3. Place the file in the `data/` directory
4. **Important:** Ensure you download and use all 39 columns—do not drop any columns during download or import


```bash
python3 -m pip install -r requirements.txt
python3 scripts/gaming_csv_to_db.py
python3 -m unittest discover -s tests -p "test_public.py"
```

### OpenRouter Setup

This project uses [OpenRouter](https://openrouter.ai/) to access LLMs for SQL generation and answer synthesis. OpenRouter provides a unified API for many models across providers. It offers a **free tier** that lets you use certain models at no cost.

To get started:

1. **Create an account** at [openrouter.ai](https://openrouter.ai/)
2. **Create an API key** in your account settings
3. **Set the API key** in your environment (or copy from `.env.example`):

```bash
set OPENROUTER_API_KEY=<your_key>
```

On Linux/macOS: `export OPENROUTER_API_KEY=<your_key>`

## Benchmark
Run:

```bash
python3 scripts/benchmark.py --runs 3
```

# Production Readiness Checklist

**Instructions:** Complete all sections below. Check the box when an item is implemented, and provide descriptions where requested. This checklist is a required deliverable.

---

## Approach

Describe how you approached this assignment and what key problems you identified and solved.

- [x] **System works correctly end-to-end**

**What were the main challenges you identified?**
```
- Baseline pipeline lacked production guardrails: SQL validation was a stub, token counting was missing, and SQL generation often referenced non-existent columns.
- The LLM response format was inconsistent (JSON vs markdown/code fences vs structured content), which broke SQL extraction.
- The pipeline needed to stay compatible with the strict `PipelineOutput`/typed stage contract while improving reliability, efficiency, and observability.
```

**What was your approach?**
```
- Implemented token accounting using OpenRouter response usage fields to make efficiency measurable.
- Added schema-aware SQL generation (introspect SQLite schema once and include it in prompts) to reduce invalid SQL and improve answerability.
- Implemented production-grade SQL guardrails (read-only allowlist + keyword blocking + table restriction + destructive intent checks).
- Improved reliability and efficiency with a fallback model path and an in-memory SQL cache for repeated prompts.
- Added request-level logging + lightweight in-process metrics for observability.
```

---

## Observability

- [x] **Logging**
  - Description:
    - Per-request structured log line emitted from the pipeline including `request_id`, `status`, stage timings, LLM calls, and token usage.

- [x] **Metrics**
  - Description:
    - Lightweight in-process counters/sums on the pipeline instance: `requests_total`, `requests_by_status`, `latency_ms_sum`, `llm_tokens_total`.

- [x] **Tracing**
  - Description:
    - `request_id` is accepted by `run()` and propagated into logs and `PipelineOutput.request_id`; if not provided, a UUID is generated per request.

---

## Validation & Quality Assurance

- [x] **SQL validation**
  - Description:
    - Allows only SELECT/WITH queries, blocks DDL/DML keywords, requires queries target `gaming_mental_health`, and blocks destructive user intent. Case sensitivity for string literals (e.g. gender) is handled by normalizing LLM output to DB casing so `'female'`/`'Female'` both match.

- [x] **Answer quality**
  - Description:
    - Schema-aware prompting reduces hallucinated columns; answers are grounded only in returned SQL rows and handle empty/unanswerable cases consistently.

- [x] **Result consistency**
  - Description:
    - Enforced stable output contract via typed stage outputs and consistent status mapping (`success`/`unanswerable`/`invalid_sql`/`error`).

- [x] **Error handling**
  - Description:
    - Clear failure modes: invalid SQL returns `invalid_sql`; missing columns/tables map to `unanswerable`; other execution errors map to `error`.

---

## Maintainability

- [x] **Code organization**
  - Description:
    - Changes kept within existing modules (`src/pipeline.py`, `src/llm_client.py`) while preserving the evaluation contract.

- [x] **Configuration**
  - Description:
    - Uses environment configuration for model selection (`OPENROUTER_MODEL`) and fallback (`OPENROUTER_FALLBACK_MODEL`). LLM calls go through OpenRouter; typical setup uses **openai/gpt-4o-mini** as primary and fallback (configurable via `.env`).

- [x] **Error handling**
  - Description:
    - Consistent status mapping and structured errors in stage outputs; SQLite connection is always closed.

- [x] **Documentation**
  - Description:
    - Added `SOLUTION_NOTES.md` and completed this checklist with design decisions, tradeoffs, and benchmark results.

---

## LLM Efficiency

- [x] **Token usage optimization**
  - Description:
    - Schema summary is compact; SQL cache removes repeat SQL-generation calls; token usage is measured via OpenRouter `usage`.

- [x] **Efficient LLM requests**
  - Description:
    - Single retry via fallback model only when SQL is missing; otherwise one SQL-generation call + one answer-generation call on cache miss.

---

## Testing

- [ ] **Unit tests**
  - Description:
    - Not added beyond public tests (timeboxed). Public tests cover end-to-end behavior.

- [x] **Integration tests**
  - Description:
    - Public integration tests in `tests/test_public.py` pass with a valid `OPENROUTER_API_KEY`.

- [x] **Performance tests**
  - Description:
    - Used `scripts/benchmark.py` to measure avg/p50/p95 latency, success rate, and avg tokens/request.

- [x] **Edge case coverage**
  - Description:
    - Covered via public tests and pipeline guardrails: destructive prompts (`invalid_sql`), off-schema prompts (`unanswerable`), and empty-result handling.

---

## Optional: Multi-Turn Conversation Support

**Only complete this section if you implemented the optional follow-up questions feature.**

- [x] **Intent detection for follow-ups**
  - Description: Caller passes an optional `session_id`. If that session has prior state (from a previous successful run), the new question is treated as a follow-up: we skip the SQL cache and pass previous question/SQL/result summary into the LLM so it can generate context-aware SQL. No separate classifier; “follow-up” is implied by providing a session_id that already has state.

- [x] **Context-aware SQL generation**
  - Description: When previous_question, previous_sql, and previous_rows_summary are present in context, the LLM receives a dedicated follow-up system prompt and a user prompt that includes the prior question, prior SQL, and a short result summary (columns, row count, sample rows). The model is instructed to produce a new SELECT that answers the follow-up (e.g. filter by subgroup, re-sort, or refine).

- [x] **Context persistence**
  - Description: In-memory `_session_state` (OrderedDict) keyed by `session_id`. After each successful run with a session_id, we store question, sql, rows, rows_summary, and answer. FIFO eviction keeps at most 500 sessions. State is per-pipeline instance (single process).

- [x] **Ambiguity resolution**
  - Description: The LLM resolves references like “what about males?” using the previous question, SQL, and result summary. For example, if the prior query was “addiction level distribution by gender,” the model can generate a query that filters by `gender = 'Male'` or focuses on that subgroup. No separate NER or resolution module; the same context-aware prompt handles it.

**Approach summary:**
```
Optional session_id on pipeline.run(question, request_id=None, session_id=None). When session_id is set and the pipeline has prior state for that session, we attach previous_question, previous_sql, and previous_rows_summary to the context passed to generate_sql(). The LLM uses that to produce follow-up SQL (filter, re-sort, refine). Session state is stored in-memory with a size cap; single pipeline instance. Existing single-turn behavior and the output contract are unchanged.
```

**CLI demo:** `scripts/run_multiturn_example.py` runs a two-turn example (initial question + follow-up “What about males only?”) with the same session; run with `python scripts/run_multiturn_example.py`.

---

## Optional: Streamlit Web UI

- [x] **Streamlit demo app**
  - Description: `scripts/streamlit_app.py` provides a browser UI to run the pipeline interactively. Users enter a natural language question, click Run, and see status, generated SQL (in an expandable section), and the natural language answer. A “Use same session (follow-up mode)” checkbox enables multi-turn: when checked, the next question is sent with the same `session_id` so the pipeline can use prior context (e.g. “What about males only?” after “Which age groups report the highest addiction levels?”). Requires the full repo, `pip install -r requirements.txt`, `OPENROUTER_API_KEY` set, and the DB at `data/gaming_mental_health.sqlite`. Run with: `streamlit run scripts/streamlit_app.py`.

---

## Production Readiness Summary

**What makes your solution production-ready?**
```
- Strong safety posture (read-only SQL, keyword blocking, table restriction, destructive-intent blocking).
- Reliability improvements (schema-aware prompting, robust SQL extraction, fallback model for SQL generation).
- Observability (request logging + request_id propagation + basic metrics).
- Efficiency (token counting + SQL caching + improved benchmark results).
```

**Key improvements over baseline:**
```
- Token counting implemented for real efficiency evaluation.
- SQL validation framework implemented (baseline was a stub).
- Schema-aware prompts to reduce invalid SQL and boost success rate.
- Added SQL cache to reduce latency/tokens on repeated prompts.
```

**Known limitations or future work:**
```
- SQL validation is keyword/policy based; a full SQL parser/AST allowlist would be more robust.
- SQL cache is in-memory and per-process; production would use TTLs and/or shared cache (e.g. Redis).
- Off-schema detection uses a small indicator set; could be replaced with schema/entity matching and clarifying questions.
```

---

## Benchmark Results

Include your before/after benchmark results here.

**Baseline (if you measured):**
- Used the reference metrics from the assignment (no pre-change benchmark run). Values below are as provided.
- Average latency: `2897 ms` (reference baseline provided)
- p50 latency: `2458 ms` (reference baseline provided)
- p95 latency: `4672 ms` (reference baseline provided)
- Success rate: not provided as a reference

**Your solution:**
- Average latency: `2807.1 ms`
- p50 latency: `2694.54 ms`
- p95 latency: `4331.24 ms`
- Success rate: `100 %`

**LLM efficiency:**
- Average tokens per request: `462.8`
- Average LLM calls per request: `~1.5` (2 on cold run, 1 on cache hit; benchmark reports `avg_llm_calls_per_request`). With e.g. 3 runs over the same prompts: first pass = cold (2 calls each), runs 2 and 3 = cache hit (1 call each), so the average across all samples is ~1.5.

---

**Completed by:** Shivam Singla
**Date:** 3/2/2026
**Time spent:** ~4.5 hours (including add-ons such as the Streamlit app and multi-turn demo).
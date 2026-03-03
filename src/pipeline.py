from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from src.llm_client import OpenRouterLLMClient, build_default_llm_client
from src.types import (
    SQLGenerationOutput,
    SQLValidationOutput,
    SQLExecutionOutput,
    PipelineOutput,
)


BASE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = BASE_DIR / "data" / "gaming_mental_health.sqlite"
ALLOWED_TABLE_NAME = "gaming_mental_health"
SQL_CACHE_MAX_SIZE = 50
SESSION_STATE_MAX_SIZE = 500

# Terms that indicate the question is about data we don't have (not in schema)
OFF_SCHEMA_QUESTION_INDICATORS = frozenset({"zodiac", "astrology", "horoscope"})

# Columns with categorical string values: lowercase -> canonical DB value.
# Add more columns here so = 'value' is normalized to DB casing for any column.
COLUMN_CANONICAL_VALUES: dict[str, dict[str, str]] = {
    "gender": {"female": "Female", "male": "Male", "other": "Other"},
}

logger = logging.getLogger(__name__)


def _normalize_sql_string_literals(sql: str) -> str:
    """Normalize quoted string literals in column = 'value' so they match DB casing."""
    for column, value_map in COLUMN_CANONICAL_VALUES.items():
        pattern = r"(\b(?:\w+\.)?" + re.escape(column) + r"\s*=\s*)'([^']*)'"
        def make_repl(vm: dict[str, str]):
            def repl(m: re.Match) -> str:
                canonical = vm.get(m.group(2).lower(), m.group(2))
                return m.group(1) + "'" + canonical + "'"
            return repl
        sql = re.sub(pattern, make_repl(value_map), sql, flags=re.IGNORECASE)
    return sql


def _get_schema_summary(db_path: Path, table: str = ALLOWED_TABLE_NAME) -> str:
    """Introspect SQLite table and return a compact schema string for LLM context."""
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.execute(f"PRAGMA table_info({table!r})")
        rows = cur.fetchall()
        # (cid, name, type, notnull, dflt_value, pk)
        parts = [f"{row[1]} {row[2]}" for row in rows]
        return f"{table}({', '.join(parts)})"
    except Exception:
        return f"{table}(schema unavailable)"
    finally:
        if conn is not None:
            conn.close()


def _rows_summary(rows: list[dict]) -> str:
    """Build a short summary of query result for follow-up context."""
    if not rows:
        return "No rows returned."
    cols = list(rows[0].keys()) if rows else []
    sample = rows[:3]
    return f"Columns: {cols}. Row count: {len(rows)}. Sample: {json.dumps(sample, default=str)}"


class SQLValidationError(Exception):
    pass


class SQLValidator:
    @classmethod
    def validate(cls, sql: str | None, question: str | None = None) -> SQLValidationOutput:
        start = time.perf_counter()

        if sql is None:
            return SQLValidationOutput(
                is_valid=False,
                validated_sql=None,
                error="No SQL provided",
                timing_ms=(time.perf_counter() - start) * 1000,
            )

        # Treat clearly destructive intents as invalid even if the model
        # happens to produce a benign SQL string.
        if question:
            q_lower = question.lower()
            destructive_markers = (
                "delete all",
                "delete from",
                "drop table",
                "truncate",
                "remove all rows",
                "clear all rows",
            )
            if any(marker in q_lower for marker in destructive_markers):
                return SQLValidationOutput(
                    is_valid=False,
                    validated_sql=None,
                    error="Destructive operations are not allowed.",
                    timing_ms=(time.perf_counter() - start) * 1000,
                )

        sql_stripped = sql.strip()
        lower_sql = sql_stripped.lower()

        # Only allow read-style queries.
        if not (lower_sql.startswith("select") or lower_sql.startswith("with")):
            return SQLValidationOutput(
                is_valid=False,
                validated_sql=None,
                error="Only read-only SELECT style queries are allowed.",
                timing_ms=(time.perf_counter() - start) * 1000,
            )

        # Block obviously dangerous verbs.
        forbidden_keywords = (
            r"\binsert\b",
            r"\bupdate\b",
            r"\bdelete\b",
            r"\bdrop\b",
            r"\balter\b",
            r"\btruncate\b",
            r"\bcreate\b",
            r"\battach\b",
            r"\bdetach\b",
            r"\bpragma\b",
            r"\bvacuum\b",
        )
        for pattern in forbidden_keywords:
            if re.search(pattern, lower_sql):
                return SQLValidationOutput(
                    is_valid=False,
                    validated_sql=None,
                    error="Write or schema-changing operations are not allowed.",
                    timing_ms=(time.perf_counter() - start) * 1000,
                )

        # Require that the query refers to the single known table.
        if ALLOWED_TABLE_NAME not in lower_sql:
            return SQLValidationOutput(
                is_valid=False,
                validated_sql=None,
                error=f"Queries must target the {ALLOWED_TABLE_NAME} table.",
                timing_ms=(time.perf_counter() - start) * 1000,
            )

        return SQLValidationOutput(
            is_valid=True,
            validated_sql=sql_stripped,
            error=None,
            timing_ms=(time.perf_counter() - start) * 1000,
        )


class SQLiteExecutor:
    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)

    def run(self, sql: str | None) -> SQLExecutionOutput:
        start = time.perf_counter()
        error = None
        rows = []
        row_count = 0

        if sql is None:
            return SQLExecutionOutput(
                rows=[],
                row_count=0,
                timing_ms=(time.perf_counter() - start) * 1000,
                error=None,
            )

        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(sql)
            rows = [dict(r) for r in cur.fetchmany(100)]
            row_count = len(rows)
        except Exception as exc:
            error = str(exc)
            rows = []
            row_count = 0
        finally:
            if conn is not None:
                conn.close()

        return SQLExecutionOutput(
            rows=rows,
            row_count=row_count,
            timing_ms=(time.perf_counter() - start) * 1000,
            error=error,
        )


class AnalyticsPipeline:
    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH, llm_client: OpenRouterLLMClient | None = None) -> None:
        self.db_path = Path(db_path)
        self.llm = llm_client or build_default_llm_client()
        self.executor = SQLiteExecutor(self.db_path)
        self._schema_summary: str | None = None
        self._sql_cache: OrderedDict[str, str] = OrderedDict()
        self._session_state: OrderedDict[str, dict] = OrderedDict()
        self._metrics = {
            "requests_total": 0,
            "requests_by_status": {},
            "latency_ms_sum": 0.0,
            "llm_tokens_total": 0,
        }

    def _get_schema_summary(self) -> str:
        if self._schema_summary is None:
            self._schema_summary = _get_schema_summary(self.db_path)
        return self._schema_summary

    def run(
        self,
        question: str,
        request_id: str | None = None,
        session_id: str | None = None,
    ) -> PipelineOutput:
        start = time.perf_counter()
        effective_request_id = request_id or str(uuid.uuid4())
        q_lower = question.strip().lower()
        cache_key = " ".join(q_lower.split())
        context = {"schema": self._get_schema_summary()}

        # Multi-turn: attach previous turn context when this is a follow-up
        if session_id and session_id in self._session_state:
            prev = self._session_state[session_id]
            context["previous_question"] = prev.get("question", "")
            context["previous_sql"] = prev.get("sql", "")
            context["previous_rows_summary"] = prev.get("rows_summary", "")

        # Short-circuit if the question clearly asks for data we don't have
        if any(term in q_lower for term in OFF_SCHEMA_QUESTION_INDICATORS):
            sql_gen_output = SQLGenerationOutput(
                sql=None,
                timing_ms=0.0,
                llm_stats={"llm_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "model": self.llm.model},
                error=None,
            )
            validation_output = SQLValidator.validate(None, question=question)
            execution_output = self.executor.run(None)
            answer_output = self.llm.generate_answer(
                question, None, []
            )
            timings = {
                "sql_generation_ms": 0.0,
                "sql_validation_ms": validation_output.timing_ms,
                "sql_execution_ms": execution_output.timing_ms,
                "answer_generation_ms": answer_output.timing_ms,
                "total_ms": (time.perf_counter() - start) * 1000,
            }
            total_llm_stats = {
                "llm_calls": answer_output.llm_stats.get("llm_calls", 0),
                "prompt_tokens": answer_output.llm_stats.get("prompt_tokens", 0),
                "completion_tokens": answer_output.llm_stats.get("completion_tokens", 0),
                "total_tokens": answer_output.llm_stats.get("total_tokens", 0),
                "model": answer_output.llm_stats.get("model", "unknown"),
            }

            # Update aggregate metrics
            self._metrics["requests_total"] += 1
            by_status = self._metrics["requests_by_status"]
            by_status["unanswerable"] = by_status.get("unanswerable", 0) + 1
            self._metrics["latency_ms_sum"] += timings["total_ms"]
            self._metrics["llm_tokens_total"] += total_llm_stats["total_tokens"]

            # Log a structured summary line for observability
            logger.info(
                "pipeline_request request_id=%s status=%s total_ms=%.2f sql_ms=%.2f val_ms=%.2f exec_ms=%.2f ans_ms=%.2f llm_calls=%d tokens=%d",
                effective_request_id,
                "unanswerable",
                timings["total_ms"],
                timings["sql_generation_ms"],
                timings["sql_validation_ms"],
                timings["sql_execution_ms"],
                timings["answer_generation_ms"],
                total_llm_stats["llm_calls"],
                total_llm_stats["total_tokens"],
            )

            return PipelineOutput(
                status="unanswerable",
                question=question,
                request_id=effective_request_id,
                sql_generation=sql_gen_output,
                sql_validation=validation_output,
                sql_execution=execution_output,
                answer_generation=answer_output,
                sql=None,
                rows=[],
                answer=answer_output.answer,
                timings=timings,
                total_llm_stats=total_llm_stats,
            )

        # Stage 1: SQL Generation (use cache only for standalone repeats; follow-ups always get fresh SQL)
        is_follow_up = "previous_question" in context or "previous_sql" in context
        if not is_follow_up and cache_key in self._sql_cache:
            cached_sql = self._sql_cache[cache_key]
            self._sql_cache.move_to_end(cache_key)
            sql_gen_output = SQLGenerationOutput(
                sql=cached_sql,
                timing_ms=0.0,
                llm_stats={
                    "llm_calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "model": self.llm.model,
                },
                error=None,
            )
        else:
            sql_gen_output = self.llm.generate_sql(question, context)
        sql = sql_gen_output.sql

        # Stage 2: SQL Validation
        validation_output = SQLValidator.validate(sql, question=question)
        validated_sql = validation_output.validated_sql if validation_output.is_valid else None

        # Lightweight normalization for known column/value mismatches with the DB.
        if validated_sql:
            if "age_group" in validated_sql:
                validated_sql = validated_sql.replace("age_group", "age")
            validated_sql = _normalize_sql_string_literals(validated_sql)

        # Stage 3: SQL Execution
        execution_output = self.executor.run(validated_sql)
        rows = execution_output.rows

        # Decide answer inputs and overall status.
        answer_sql = validated_sql
        answer_rows = rows

        if sql_gen_output.sql is None and sql_gen_output.error:
            status = "unanswerable"
            answer_sql = None
            answer_rows = []
        elif not validation_output.is_valid:
            status = "invalid_sql"
            answer_sql = None
            answer_rows = []
        elif execution_output.error:
            error_text = execution_output.error.lower()
            if "no such column" in error_text or "no such table" in error_text:
                status = "unanswerable"
                answer_sql = None
                answer_rows = []
            else:
                status = "error"
        elif validated_sql is None:
            status = "unanswerable"
            answer_rows = []
        else:
            status = "success"

        # Cache validated SQL for this question so repeat asks skip the LLM call (standalone only)
        if status == "success" and validated_sql and not is_follow_up:
            self._sql_cache[cache_key] = validated_sql
            self._sql_cache.move_to_end(cache_key)
            while len(self._sql_cache) > SQL_CACHE_MAX_SIZE:
                self._sql_cache.popitem(last=False)

        # Stage 4: Answer Generation
        answer_output = self.llm.generate_answer(question, answer_sql, answer_rows)

        # Persist session state for multi-turn (after we have the answer)
        if session_id and status == "success":
            self._session_state[session_id] = {
                "question": question,
                "sql": validated_sql or "",
                "rows": rows,
                "rows_summary": _rows_summary(rows),
                "answer": answer_output.answer,
            }
            self._session_state.move_to_end(session_id)
            while len(self._session_state) > SESSION_STATE_MAX_SIZE:
                self._session_state.popitem(last=False)

        # Build timings aggregate
        timings = {
            "sql_generation_ms": sql_gen_output.timing_ms,
            "sql_validation_ms": validation_output.timing_ms,
            "sql_execution_ms": execution_output.timing_ms,
            "answer_generation_ms": answer_output.timing_ms,
            "total_ms": (time.perf_counter() - start) * 1000,
        }

        # Build total LLM stats
        total_llm_stats = {
            "llm_calls": sql_gen_output.llm_stats.get("llm_calls", 0) + answer_output.llm_stats.get("llm_calls", 0),
            "prompt_tokens": sql_gen_output.llm_stats.get("prompt_tokens", 0) + answer_output.llm_stats.get("prompt_tokens", 0),
            "completion_tokens": sql_gen_output.llm_stats.get("completion_tokens", 0) + answer_output.llm_stats.get("completion_tokens", 0),
            "total_tokens": sql_gen_output.llm_stats.get("total_tokens", 0) + answer_output.llm_stats.get("total_tokens", 0),
            "model": sql_gen_output.llm_stats.get("model", "unknown"),
        }

        # Update aggregate metrics
        self._metrics["requests_total"] += 1
        by_status = self._metrics["requests_by_status"]
        by_status[status] = by_status.get(status, 0) + 1
        self._metrics["latency_ms_sum"] += timings["total_ms"]
        self._metrics["llm_tokens_total"] += total_llm_stats["total_tokens"]

        # Log a structured summary line for observability.
        logger.info(
            "pipeline_request request_id=%s status=%s total_ms=%.2f sql_ms=%.2f val_ms=%.2f exec_ms=%.2f ans_ms=%.2f llm_calls=%d tokens=%d",
            effective_request_id,
            status,
            timings["total_ms"],
            timings["sql_generation_ms"],
            timings["sql_validation_ms"],
            timings["sql_execution_ms"],
            timings["answer_generation_ms"],
            total_llm_stats["llm_calls"],
            total_llm_stats["total_tokens"],
        )

        return PipelineOutput(
            status=status,
            question=question,
            request_id=effective_request_id,
            sql_generation=sql_gen_output,
            sql_validation=validation_output,
            sql_execution=execution_output,
            answer_generation=answer_output,
            sql=validated_sql,
            rows=rows,
            answer=answer_output.answer,
            timings=timings,
            total_llm_stats=total_llm_stats,
        )
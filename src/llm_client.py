from __future__ import annotations

import json
import os
import time
from typing import Any

from src.types import SQLGenerationOutput, AnswerGenerationOutput

DEFAULT_MODEL = "openai/gpt-5-nano"


class OpenRouterLLMClient:
    """LLM client using the OpenRouter SDK for chat completions."""

    provider_name = "openrouter"

    def __init__(self, api_key: str, model: str | None = None) -> None:
        try:
            from openrouter import OpenRouter
        except ModuleNotFoundError as exc:
            raise RuntimeError("Missing dependency: install 'openrouter'.") from exc
        self.model = model or os.getenv("OPENROUTER_MODEL", DEFAULT_MODEL)
        self.fallback_model = os.getenv("OPENROUTER_FALLBACK_MODEL", "openai/gpt-4o-mini")
        self._client = OpenRouter(api_key=api_key)
        self._stats = {
            "llm_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }

    def _chat(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        model: str | None = None,
    ) -> str:
        res = self._client.chat.send(
            messages=messages,
            model=model or self.model,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
        )

        # Update token accounting based on the SDK's usage field.
        usage = getattr(res, "usage", None)
        self._stats["llm_calls"] += 1
        if usage is not None:
            try:
                prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
                total_tokens = int(
                    getattr(usage, "total_tokens", 0) or (prompt_tokens + completion_tokens)
                )
            except (TypeError, ValueError):
                prompt_tokens = completion_tokens = total_tokens = 0

            self._stats["prompt_tokens"] += prompt_tokens
            self._stats["completion_tokens"] += completion_tokens
            self._stats["total_tokens"] += total_tokens

        choices = getattr(res, "choices", None) or []
        if not choices:
            raise RuntimeError("OpenRouter response contained no choices.")

        message = getattr(choices[0], "message", None)
        content = getattr(message, "content", None)

        # Newer SDKs may return structured content; fall back to a string view.
        if isinstance(content, str):
            text = content
        else:
            text = str(content) if content is not None else ""

        return text.strip()

    @staticmethod
    def _extract_sql(text: str) -> str | None:
        maybe_json = text.strip()
        if maybe_json.startswith("{") and maybe_json.endswith("}"):
            try:
                parsed = json.loads(maybe_json)
                sql = parsed.get("sql")
                if isinstance(sql, str) and sql.strip():
                    return sql.strip()
                return None
            except json.JSONDecodeError:
                pass
        lower = text.lower()
        idx = lower.find("select ")
        if idx >= 0:
            sql_candidate = text[idx:].strip()
            if "```" in sql_candidate:
                sql_candidate = sql_candidate.split("```", 1)[0].strip()
            return sql_candidate
        return None

    def generate_sql(self, question: str, context: dict) -> SQLGenerationOutput:
        if not isinstance(context, dict):
            context = {}
        schema_str = context.get("schema", "")
        prev_q = context.get("previous_question", "")
        prev_sql = context.get("previous_sql", "")
        prev_rows = context.get("previous_rows_summary", "")

        if prev_q and prev_sql:
            system_prompt = (
                "You are a SQL assistant. The user is asking a follow-up question about a previous query. "
                "Use the Schema and the previous question/SQL/result to generate a new SQLite SELECT that answers the follow-up "
                "(e.g. filter by a subgroup, re-sort, or refine). Use only the table and columns from the Schema. "
                "Return ONLY valid JSON: {\"sql\": \"...\"}. No markdown, no code fences."
            )
            user_prompt = (
                f"Schema:\n{schema_str}\n\n"
                f"Previous question: {prev_q}\nPrevious SQL:\n{prev_sql}\nPrevious result summary: {prev_rows}\n\n"
                f"Follow-up question: {question}\n\nGenerate a single SQL query for this follow-up."
            )
        else:
            system_prompt = (
                "You are a SQL assistant. "
                "Generate SQLite SELECT queries from natural language questions. "
                "Use only the table and columns listed in the Schema; do not invent columns. "
                "Return ONLY valid JSON in the form: {\"sql\": \"...\"}. No markdown, no code fences, no extra keys."
            )
            user_prompt = (
                f"Schema:\n{schema_str}\n\nQuestion: {question}\n\n"
                "Generate a SQL query to answer this question."
            )

        start = time.perf_counter()
        error = None
        sql = None

        try:
            text = self._chat(
                messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
                temperature=0.0,
                max_tokens=240,
            )
            sql = self._extract_sql(text)
            if not sql and self.fallback_model and self.fallback_model != self.model:
                text2 = self._chat(
                    messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
                    temperature=0.0,
                    max_tokens=240,
                    model=self.fallback_model,
                )
                sql = self._extract_sql(text2)
        except Exception as exc:
            error = str(exc)

        timing_ms = (time.perf_counter() - start) * 1000
        llm_stats = self.pop_stats()
        llm_stats["model"] = self.model

        return SQLGenerationOutput(
            sql=sql,
            timing_ms=timing_ms,
            llm_stats=llm_stats,
            error=error,
        )

    def generate_answer(self, question: str, sql: str | None, rows: list[dict[str, Any]]) -> AnswerGenerationOutput:
        if not sql:
            return AnswerGenerationOutput(
                answer="I cannot answer this with the available table and schema. Please rephrase using known survey fields.",
                timing_ms=0.0,
                llm_stats={"llm_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "model": self.model},
                error=None,
            )
        if not rows:
            return AnswerGenerationOutput(
                answer="Query executed, but no rows were returned.",
                timing_ms=0.0,
                llm_stats={"llm_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "model": self.model},
                error=None,
            )

        system_prompt = (
            "You are a concise analytics assistant. "
            "Use only the provided SQL results. Do not invent data."
        )
        user_prompt = (
            f"Question:\n{question}\n\nSQL:\n{sql}\n\n"
            f"Rows (JSON):\n{json.dumps(rows[:30], ensure_ascii=True)}\n\n"
            "Write a concise answer in plain English."
        )

        start = time.perf_counter()
        error = None
        answer = ""

        try:
            answer = self._chat(
                messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
                temperature=0.2,
                max_tokens=220,
            )
        except Exception as exc:
            error = str(exc)
            answer = f"Error generating answer: {error}"

        timing_ms = (time.perf_counter() - start) * 1000
        llm_stats = self.pop_stats()
        llm_stats["model"] = self.model

        return AnswerGenerationOutput(
            answer=answer,
            timing_ms=timing_ms,
            llm_stats=llm_stats,
            error=error,
        )

    def pop_stats(self) -> dict[str, Any]:
        out = dict(self._stats or {})
        self._stats = {"llm_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        return out


def build_default_llm_client() -> OpenRouterLLMClient:
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is required.")
    return OpenRouterLLMClient(api_key=api_key)

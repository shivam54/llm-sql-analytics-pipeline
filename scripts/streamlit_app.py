# Minimal Streamlit UI to run the pipeline: type a question, click Run, see SQL and answer.
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st

from src.pipeline import AnalyticsPipeline
from scripts.gaming_csv_to_db import csv_to_sqlite
from scripts.gaming_csv_to_db import DEFAULT_CSV_PATH, DEFAULT_DB_PATH, DEFAULT_TABLE_NAME


def ensure_db() -> Path:
    if not DEFAULT_DB_PATH.exists():
        csv_to_sqlite(DEFAULT_CSV_PATH, DEFAULT_DB_PATH, DEFAULT_TABLE_NAME, if_exists="replace")
    return DEFAULT_DB_PATH


def main() -> None:
    st.set_page_config(page_title="SQL analytics pipeline", page_icon="📊", layout="centered")
    st.title("SQL analytics pipeline")
    st.caption("Ask a natural language question about the gaming mental health dataset. Uses the pipeline under the hood.")

    ensure_db()
    if "pipeline" not in st.session_state:
        st.session_state.pipeline = AnalyticsPipeline(db_path=DEFAULT_DB_PATH)
    if "session_id" not in st.session_state:
        st.session_state.session_id = "streamlit-demo"

    question = st.text_area("Question", placeholder="e.g. What is the addiction level distribution by gender?", height=80)
    use_follow_up = st.checkbox("Use same session (follow-up mode)", value=False, help="Keep session_id so the next question can be a follow-up.")

    if st.button("Run", type="primary"):
        if not (question or "").strip():
            st.warning("Enter a question.")
        else:
            with st.spinner("Running pipeline…"):
                session_id = st.session_state.session_id if use_follow_up else None
                result = st.session_state.pipeline.run(question.strip(), session_id=session_id)

            st.subheader("Result")
            st.metric("Status", result.status)
            if result.sql:
                with st.expander("Generated SQL", expanded=True):
                    st.code(result.sql, language="sql")
            if result.answer:
                st.markdown(result.answer)


if __name__ == "__main__":
    main()

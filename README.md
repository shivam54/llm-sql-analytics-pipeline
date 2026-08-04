## Requirements

- **Python:** 3.13+
- **Dependencies:** `openrouter`, `pandas` (see `requirements.txt`)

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

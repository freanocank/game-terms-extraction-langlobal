# Game Terms Extraction Tool

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.x-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-app-ff4b4b.svg)](https://streamlit.io/)

English | [中文](README_ZH.md)

Build a bilingual glossary from a game script. Start with an XLSX file or a UTF-8 CSV or TSV. An existing XLSX glossary is optional. The default language pair is Simplified Chinese to English.

## First extraction

1. On Windows, run `setup.bat` once, then `run.bat`. For a manual install, use the commands below.
2. In Settings, configure an approved provider and model. Select one target language per run.
3. Upload the text and check the source, ID and optional target columns. The tool pairs translations by row position, so keep the two columns aligned.
4. Review `候选术语_模板.xlsx` before delivery. It has eight columns and keeps the source key. Use `results.xlsx` to investigate a candidate.

[PM guide in Chinese](docs/PM使用指南_游戏术语提取与标注.html) · [Service settings](#api-service-configuration) · [Retry and evaluation](#retry-and-evaluation)

## Where translations come from

Terms are extracted from the source column. An exact glossary match takes priority, followed by a translation the tool can identify in the same row. A translated sentence may omit a term. Choose **Existing translations only** to leave those gaps blank. Otherwise the model can generate missing translations.

## Manual setup and CLI

```bash
pip install -r requirements.txt
python -m streamlit run ui/app.py
```

For the CLI, configure the provider in the environment first. Run one example at a time.

```bash
# CLI: the existing glossary is optional
python cli.py --source source.xlsx
python cli.py --source source.xlsx --glossary glossary.xlsx

# English → German using aligned workbook columns (zero-based indexes)
python cli.py --source source.xlsx --source-lang en --target-lang de \
  --src-col 2 --aligned-target --src-target-col 3 --key-col 0

# English → French from the same workbook
python cli.py --source source.xlsx --source-lang en --target-lang fr \
  --src-col 2 --aligned-target --src-target-col 4 --key-col 0
```

The UI auto-maps headers such as `EN-v2`, `DE-MT`, and `FR-MT`. CLI language codes are normalized and validated; code-level compatibility does not replace linguistic QA for a new language pair.

For non-default source languages, legacy Chinese-specific profile rules are not reused. A profile can add `core_principle_by_source_language`, `extract_examples_by_source_language`, `extraction_notes_by_source_language`, `fewshot_examples_by_language_pair`, and `translation_rules_by_language_pair` mappings keyed by normalized codes such as `en` or `en->de`.

## API Service Configuration

The Settings page exposes four OpenAI-compatible services: primary extraction/translation, NER pre-scan, Embedding, and Excel header detection. Auxiliary services inherit the primary key and Base URL by default, but each can use independent credentials, endpoint, and model.

Changing the primary key or Base URL expands the affected auxiliary settings for review. Auxiliary model choices remain independent; NER and header detection offer a “use current primary model” action, while Embedding requires a supported embedding model and matching provider credentials.

Before starting or resuming a task, the UI checks the primary service and, only when a non-empty paired reference glossary and AI translation require it, Embedding. Required-service failures block the worker and identify the service, endpoint, model, and HTTP status. Correct the settings and use the recheck action to retry. Successful checks are reused in memory only while the effective key, endpoint, and model match. NER retains its degradable behavior, and failed header detection still permits manual column selection.

Manual column choices survive a visit to Settings. The UI warns about date columns and mismatched language headers, and blocks identical reference source/target columns.

API keys stay in process memory only. They are never written to `.ui_config.json`, checkpoints, logs, or exports. Configure them in the UI after startup or provide environment variables:

| Service | Key | Base URL | Model |
|---|---|---|---|
| Primary | `OPENAI_API_KEY` | `OPENAI_API_BASE` / `OPENAI_BASE_URL` | `OPENAI_MODEL` |
| NER | `NER_API_KEY` | `NER_API_BASE` / `NER_BASE_URL` | `NER_MODEL` |
| Embedding | `EMBEDDING_API_KEY` | `EMBEDDING_API_BASE` / `EMBEDDING_BASE_URL` | `EMBEDDING_MODEL` |
| Header detection | `DETECT_API_KEY` | `DETECT_API_BASE` / `DETECT_BASE_URL` | `DETECT_MODEL` |

The CLI also accepts matching `--ner-*` and `--embedding-*` options. Header detection is used only by the web upload flow.

## Pipeline and files

```
source.xlsx + optional existing glossary.xlsx
  ├─ column auto-detection (source / Key / aligned target / language-pair glossary columns)
  ├─ NER pre-scan (names/places)
  ├─ LLM term extraction (3-round voting; keep unanimous items)
  ├─ Gujian profile: recover mapped item, character, and skill names with one or more same-row full-name votes
  └─ unified translation resolution (exact glossary → optional aligned target row → AI for unresolved terms by default)
        ├─ results.xlsx (raw results with debug fields)
        └─ 候选术语_模板.xlsx (8-column annotation template with source-row Key; review_status=unreviewed)
```

```
├── core/
│   ├── main.py             # pipeline orchestration
│   ├── languages.py        # language-code registry and normalization
│   ├── llm_extractor.py    # term extraction (3-round voting)
│   ├── llm_translator.py   # term translation
│   ├── embed_store.py      # vector store (SQLite + text-embedding-3-large)
│   ├── checkpoint.py       # checkpoint and resume support
│   ├── header_detect.py    # header auto-detection
│   └── prompt_base.py      # prompt construction
├── ui/
│   ├── app.py              # Streamlit frontend
│   └── ui_backend.py       # UI adapter layer
├── annotation/             # term annotation assistant (human review workbench, single HTML)
├── scripts/                # validation and evaluation scripts
├── profiles/               # game profile files (YAML)
├── database/               # vector-store cache (generated)
├── output/                 # run outputs (generated)
├── config.py               # engine parameters (never stores API keys)
├── config_template.py      # non-secret defaults
├── run.bat                 # one-click Windows launcher
├── setup.bat               # automatic Python environment setup
└── requirements.txt
```

## Retry and evaluation

Failed extraction requests and missing translations no longer count as completed work. Checkpoints and successful responses are retained for retry. Resume validates source data, column mappings, language pair, profile content, model, and extraction rules; unverifiable legacy checkpoints are preserved but require a new run directory. Duplicate entries and overlapping chunks count at most once per voting round for the same source row. The native 8-column annotation export is unchanged.

Offline checks: `python scripts/run_offline_tests.py`. Score existing results without credentials using `python scripts/eval.py --results output/run/results.xlsx --manual reviewed_gold.xlsx`. Use `--replay output/run/raw_data/extraction --source source.xlsx` with the original column mappings to replay complete responses from this version; this does not rerun NER or translation. Only `--live --source source.xlsx` invokes the native API pipeline. A complete reviewed gold set is required for meaningful precision and recall. See the [repair and validation notes](docs/reliability_fix_20260907.md).

## Compare two runs

Save the JSON below as `input/run.json` and replace `demo` with an existing profile name from `profiles/`. Paths are relative to the JSON file. Omit `glossary` if you have no reference workbook. Set credentials and service URLs through the CLI environment. Removing `--dry-run` starts an extraction with a fresh checkpoint and may incur API charges.

The offline HTML includes terms, translated text, notes and source excerpts. Keep it private when working with restricted data. Workbooks are attached only with `--embed-files`, which embeds both result files and any explicitly supplied source, glossary and templates.

```json
{"source":"sample.xlsx","glossary":"terms.xlsx","profile":"demo","src_col":1,"key_col":0,"source_language":"zh-Hans","target_language":"en"}
```

```bash
python scripts/rerun_real_project.py --config input/run.json --dry-run
python scripts/build_run_diff_dashboard.py --old-results output/before/results.xlsx --new-results output/after/results.xlsx --out output/comparison.html
```

# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

A FastAPI web application for analyzing Brazilian public service exam essay scores (provas discursivas). Used by the law firm Oliva & Souza to identify scoring irregularities and generate legal reports for contesting exam results. The AI engine uses the Anthropic Claude API to re-evaluate essays against official criteria.

## Commands

```bash
# Install (creates venv, installs deps, inits DB)
python -m venv venv && source venv/bin/activate && pip install -r requirements.txt

# Run the server (port 8002)
python main.py
# or: uvicorn main:app --host 0.0.0.0 --port 8002 --reload

# Windows: use instalar.bat / iniciar.bat
```

There are no tests or linting configured.

## Architecture

Three main Python modules:

- **main.py** — FastAPI routes, file upload handling, PDF generation (Chrome headless). Routes: `/` (dashboard), `/nova` (new analysis), `/analise/{id}` (view/execute), `/concursos` (exam templates), `/config` (API key).
- **database.py** — SQLite schema via `aiosqlite`. Tables: `analises`, `documentos`, `criterios`, `irregularidades`, `concursos`, `concurso_provas`. All DB access is async. Helper `fetchone()` wraps row fetching.
- **analise_engine.py** — Core AI analysis pipeline. Orchestrated by `executar_analise_completa()` which: extracts text/OCR from documents → cross-references scores from edital/boletim/padrao → evaluates each criterion via Claude API → applies business rules → returns structured JSON.

## AI Analysis Pipeline (analise_engine.py)

The analysis follows a strict pipeline:
1. **Document extraction**: `fazer_ocr()`, `extrair_boletim()`, `extrair_padroes()`, `extrair_info_edital()`
2. **Cross-validation**: `cruzar_maximos()` reconciles score caps from 3 sources; `validar_documentos()` verifies exam/banca/candidate across documents
3. **Per-criterion evaluation**: `analisar_topico()` sends each criterion to Claude with the essay text, official rubric, and instructions
4. **Business rules**: Never score below banca; minimum 20% of contestable margin; 90% soft cap unless banca was already ≥85%; no intermediate rounding

Key helpers: `call_json()` for JSON-returning Claude calls with auto-retry, `clean_json()` for repairing truncated responses, `doc_to_part()` for formatting multimodal inputs.

## Key Conventions

- All text is in Portuguese (Brazilian). Variable names, prompts, and UI are in Portuguese.
- API key stored in `config.json` at project root, with fallback to `ANTHROPIC_API_KEY` env var.
- Uploaded files go to `uploads/{analise_id}/` with type prefix naming (e.g., `prova_abc123.pdf`).
- Document types: `edital`, `prova`, `boletim`, `padrao`, `recurso`, `resposta_ra`.
- Analysis status lifecycle: `pendente` → `processando` → `concluida` | `erro`.
- PDF reports generated via Chrome headless (`relatorio_pdf.html` template).
- Templates use Jinja2 in `templates/`, static assets in `static/css/`.

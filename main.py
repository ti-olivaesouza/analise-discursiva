import os
import json
import base64
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import anthropic
import fitz  # PyMuPDF

from database import get_db, init_db, fetchone

app = FastAPI(title="Análise de Discursiva - Oliva & Souza")
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

DATA_DIR = os.environ.get("DATA_DIR", os.path.dirname(__file__))
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

CONFIG_PATH = os.path.join(DATA_DIR, "config.json")

def load_api_key():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r") as f:
            data = json.load(f)
            return data.get("api_key", "")
    return os.environ.get("ANTHROPIC_API_KEY", "")

def save_api_key(key: str):
    with open(CONFIG_PATH, "w") as f:
        json.dump({"api_key": key}, f)

TIPOS_DOCUMENTO = {
    "edital": "Edital do Concurso",
    "prova": "Prova / Espelho do Candidato",
    "boletim": "Boletim de Desempenho",
    "padrao": "Padrão de Respostas",
    "recurso": "Recurso Administrativo (RA)",
    "resposta_ra": "Resposta ao Recurso pela Banca"
}


@app.on_event("startup")
async def startup():
    await init_db()


def extrair_texto_pdf(caminho: str) -> str:
    try:
        doc = fitz.open(caminho)
        texto = ""
        for page in doc:
            texto += page.get_text()
        doc.close()
        return texto
    except Exception:
        return ""


def arquivo_para_base64(caminho: str) -> tuple[str, str]:
    ext = os.path.splitext(caminho)[1].lower()
    media_types = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp"
    }
    media_type = media_types.get(ext, "application/octet-stream")
    with open(caminho, "rb") as f:
        data = base64.standard_b64encode(f.read()).decode("utf-8")
    return data, media_type


# ==================== ROTAS ====================

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    db = await get_db()
    rows = await db.execute_fetchall(
        "SELECT * FROM analises ORDER BY created_at DESC"
    )
    await db.close()
    analises = [dict(r) for r in rows]
    return templates.TemplateResponse(request, "index.html", {
        "analises": analises
    })


@app.get("/nova", response_class=HTMLResponse)
async def nova_analise(request: Request, concurso_id: int = None):
    db = await get_db()
    concursos = [dict(r) for r in await db.execute_fetchall("SELECT * FROM concursos ORDER BY nome")]
    concurso_pre = None
    if concurso_id:
        row = await fetchone(db, "SELECT * FROM concursos WHERE id = ?", (concurso_id,))
        if row:
            concurso_pre = dict(row)
    await db.close()
    return templates.TemplateResponse(request, "nova.html", {
        "tipos": TIPOS_DOCUMENTO,
        "concursos_disponiveis": concursos,
        "concurso_pre": concurso_pre
    })


@app.post("/nova")
async def criar_analise(
    request: Request,
    nome_candidato: str = Form(...),
    email: str = Form(""),
    telefone: str = Form(""),
    concurso: str = Form(""),
    banca: str = Form(""),
    cargo: str = Form(""),
    concurso_id: int = Form(None),
    data_prova: str = Form(""),
    nota_banca: float = Form(None),
    situacao_recurso: str = Form("nao_fez"),
    edital: List[UploadFile] = File(None),
    prova: List[UploadFile] = File(...),
    boletim: List[UploadFile] = File(None),
    padrao: List[UploadFile] = File(None),
    recurso: List[UploadFile] = File(None),
    resposta_ra: List[UploadFile] = File(None),
):
    db = await get_db()

    # Se selecionou concurso cadastrado, preencher dados automaticamente
    if concurso_id:
        row_conc = await fetchone(db, "SELECT * FROM concursos WHERE id = ?", (concurso_id,))
        if row_conc:
            conc = dict(row_conc)
            if not concurso:
                concurso = conc["nome"]
            if not banca:
                banca = conc["banca"]
            # Se tem edital do concurso e nao subiu edital, usar o do concurso
            if conc.get("edital_path") and (not edital or not edital[0].filename):
                edital = None  # Vai ser pego do concurso depois

    if not concurso:
        concurso = "Nao informado"
    if not banca:
        banca = "Nao informada"
    if not cargo:
        cargo = "Nao informado"

    cursor = await db.execute(
        """INSERT INTO analises (concurso_id, nome_candidato, email, telefone, concurso, banca, cargo,
           data_prova, nota_banca, situacao_recurso, status)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pendente')""",
        (concurso_id, nome_candidato, email, telefone, concurso, banca, cargo,
         data_prova, nota_banca, situacao_recurso)
    )
    analise_id = cursor.lastrowid
    await db.commit()

    # Juntar todos os arquivos por tipo
    todos_arquivos = {"prova": prova}
    if edital:
        todos_arquivos["edital"] = edital
    for nome_tipo, lista in [("boletim", boletim), ("padrao", padrao), ("recurso", recurso), ("resposta_ra", resposta_ra)]:
        if lista:
            todos_arquivos[nome_tipo] = lista

    analise_dir = os.path.join(UPLOAD_DIR, str(analise_id))
    os.makedirs(analise_dir, exist_ok=True)

    # Se nao subiu edital mas tem concurso cadastrado com edital, copiar
    if "edital" not in todos_arquivos and concurso_id:
        row_conc = await fetchone(db, "SELECT edital_path FROM concursos WHERE id = ?", (concurso_id,))
        if row_conc and row_conc["edital_path"] and os.path.exists(row_conc["edital_path"]):
            import shutil
            edital_dest = os.path.join(analise_dir, "edital_concurso.pdf")
            shutil.copy2(row_conc["edital_path"], edital_dest)
            texto = ""
            try:
                doc_fitz = fitz.open(edital_dest)
                for page in doc_fitz:
                    texto += page.get_text()
                doc_fitz.close()
            except Exception:
                pass
            await db.execute(
                "INSERT INTO documentos (analise_id, tipo, nome_arquivo, caminho, texto_extraido) VALUES (?,?,?,?,?)",
                (analise_id, "edital", "Edital do concurso (pre-cadastrado)", edital_dest, texto))
            await db.commit()

    for tipo, lista_arqs in todos_arquivos.items():
        if not lista_arqs:
            continue
        for arquivo in lista_arqs:
            if not arquivo or not arquivo.filename:
                continue
            ext = os.path.splitext(arquivo.filename)[1]
            nome = f"{tipo}_{uuid.uuid4().hex[:8]}{ext}"
            caminho = os.path.join(analise_dir, nome)
            conteudo = await arquivo.read()
            with open(caminho, "wb") as f:
                f.write(conteudo)

            texto = extrair_texto_pdf(caminho) if ext.lower() == ".pdf" else ""

            await db.execute(
                """INSERT INTO documentos (analise_id, tipo, nome_arquivo, caminho, texto_extraido)
                   VALUES (?, ?, ?, ?, ?)""",
                (analise_id, tipo, arquivo.filename, caminho, texto)
            )

    await db.commit()
    await db.close()
    return RedirectResponse(url=f"/analise/{analise_id}", status_code=303)


@app.get("/analise/{analise_id}", response_class=HTMLResponse)
async def ver_analise(request: Request, analise_id: int):
    db = await get_db()
    row = await fetchone(db,
        "SELECT * FROM analises WHERE id = ?", (analise_id,)
    )
    if not row:
        await db.close()
        raise HTTPException(status_code=404, detail="Análise não encontrada")

    analise = dict(row)
    documentos = [dict(r) for r in await db.execute_fetchall(
        "SELECT * FROM documentos WHERE analise_id = ?", (analise_id,)
    )]
    criterios = [dict(r) for r in await db.execute_fetchall(
        "SELECT * FROM criterios WHERE analise_id = ? ORDER BY id", (analise_id,)
    )]
    irregularidades = [dict(r) for r in await db.execute_fetchall(
        "SELECT * FROM irregularidades WHERE analise_id = ? ORDER BY id", (analise_id,)
    )]
    await db.close()

    return templates.TemplateResponse(request, "analise.html", {
        "analise": analise,
        "documentos": documentos,
        "criterios": criterios,
        "irregularidades": irregularidades,
        "tipos": TIPOS_DOCUMENTO
    })



@app.post("/analise/{analise_id}/executar")
async def executar_analise(analise_id: int):
    from analise_engine import executar_analise_completa

    api_key = load_api_key()
    if not api_key:
        raise HTTPException(status_code=400, detail="Chave da API não configurada. Vá em Configurações para adicionar sua chave.")

    db = await get_db()
    row = await fetchone(db, "SELECT * FROM analises WHERE id = ?", (analise_id,))
    if not row:
        await db.close()
        raise HTTPException(status_code=404, detail="Análise não encontrada")

    analise = dict(row)
    documentos = [dict(r) for r in await db.execute_fetchall(
        "SELECT * FROM documentos WHERE analise_id = ?", (analise_id,)
    )]

    await db.execute("UPDATE analises SET status = 'processando', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (analise_id,))
    await db.commit()

    try:
        resultado = await executar_analise_completa(analise, documentos, api_key)

        resultado_json = json.dumps(resultado, ensure_ascii=False)

        await db.execute(
            """UPDATE analises SET
                status = 'concluida',
                nota_estimada = ?,
                potencial_ganho = ?,
                irregularidades_count = ?,
                viabilidade = ?,
                resultado_analise = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?""",
            (
                resultado.get("nota_estimada", 0),
                resultado.get("potencial_ganho", 0),
                len(resultado.get("irregularidades", [])),
                resultado.get("viabilidade", ""),
                json.dumps(resultado, ensure_ascii=False),
                analise_id
            )
        )

        # Atualizar concurso/banca/cargo com dados validados dos documentos
        if resultado.get("concurso_validado"):
            await db.execute("UPDATE analises SET concurso = ? WHERE id = ?",
                (resultado["concurso_validado"], analise_id))
        if resultado.get("banca_validada"):
            await db.execute("UPDATE analises SET banca = ? WHERE id = ?",
                (resultado["banca_validada"], analise_id))
        if resultado.get("cargo_validado"):
            await db.execute("UPDATE analises SET cargo = ? WHERE id = ?",
                (resultado["cargo_validado"], analise_id))

        # Salvar critérios
        await db.execute("DELETE FROM criterios WHERE analise_id = ?", (analise_id,))
        for c in resultado.get("criterios", []):
            await db.execute(
                """INSERT INTO criterios (analise_id, criterio, peso, nota_banca, nota_estimada, diferenca, observacao)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (analise_id, c["criterio"], c.get("peso"), c.get("nota_banca"),
                 c.get("nota_estimada"), c.get("diferenca"), c.get("observacao"))
            )

        # Salvar irregularidades
        await db.execute("DELETE FROM irregularidades WHERE analise_id = ?", (analise_id,))
        for irr in resultado.get("irregularidades", []):
            await db.execute(
                """INSERT INTO irregularidades (analise_id, descricao, fundamentacao, gravidade)
                   VALUES (?, ?, ?, ?)""",
                (analise_id, irr["descricao"], irr.get("fundamentacao"), irr.get("gravidade", "media"))
            )

        await db.commit()
        await db.close()
        return {"status": "ok", "redirect": f"/analise/{analise_id}"}

    except json.JSONDecodeError as e:
        await db.execute(
            "UPDATE analises SET status = 'erro', resultado_analise = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (f"Erro ao processar resposta da IA: {str(e)}", analise_id)
        )
        await db.commit()
        await db.close()
        raise HTTPException(status_code=500, detail=f"Erro ao processar resposta: {e}")
    except Exception as e:
        await db.execute(
            "UPDATE analises SET status = 'erro', resultado_analise = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (str(e), analise_id)
        )
        await db.commit()
        await db.close()
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/analise/{analise_id}/pdf")
async def gerar_pdf(analise_id: int):
    db = await get_db()
    row = await fetchone(db,"SELECT * FROM analises WHERE id = ?", (analise_id,))
    if not row or row["status"] != "concluida":
        await db.close()
        raise HTTPException(status_code=400, detail="Análise não concluída")

    analise = dict(row)
    criterios = [dict(r) for r in await db.execute_fetchall(
        "SELECT * FROM criterios WHERE analise_id = ? ORDER BY id", (analise_id,)
    )]
    irregularidades = [dict(r) for r in await db.execute_fetchall(
        "SELECT * FROM irregularidades WHERE analise_id = ? ORDER BY id", (analise_id,)
    )]
    await db.close()

    resultado = {}
    if analise["resultado_analise"]:
        try:
            resultado = json.loads(analise["resultado_analise"])
        except Exception:
            pass

    html_pdf = templates.get_template("relatorio_pdf.html").render(
        analise=analise,
        criterios=criterios,
        irregularidades=irregularidades,
        resultado=resultado
    )

    # Salvar HTML temporário e converter com Chrome headless
    html_path = os.path.join(UPLOAD_DIR, f"relatorio_{analise_id}.html")
    pdf_path = os.path.join(UPLOAD_DIR, f"relatorio_{analise_id}.pdf")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_pdf)

    import subprocess
    chrome = os.environ.get("CHROME_PATH", "google-chrome")
    subprocess.run([
        chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
        f"--print-to-pdf={pdf_path}", "--no-pdf-header-footer",
        html_path
    ], capture_output=True, timeout=30)

    if os.path.exists(html_path):
        os.remove(html_path)

    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=500, detail="Erro ao gerar PDF")

    return FileResponse(
        pdf_path,
        media_type="application/pdf",
        filename=f"Analise_Discursiva_{analise['nome_candidato'].replace(' ', '_')}.pdf"
    )


@app.delete("/analise/{analise_id}")
async def excluir_analise(analise_id: int):
    db = await get_db()
    import shutil
    analise_dir = os.path.join(UPLOAD_DIR, str(analise_id))
    if os.path.exists(analise_dir):
        shutil.rmtree(analise_dir)
    await db.execute("DELETE FROM analises WHERE id = ?", (analise_id,))
    await db.commit()
    await db.close()
    return {"status": "ok"}


# ==================== CONCURSOS ====================

@app.get("/concursos", response_class=HTMLResponse)
async def listar_concursos(request: Request):
    db = await get_db()
    concursos = [dict(r) for r in await db.execute_fetchall("SELECT * FROM concursos ORDER BY created_at DESC")]
    await db.close()
    return templates.TemplateResponse(request, "concursos.html", {"concursos": concursos})


@app.get("/concursos/novo", response_class=HTMLResponse)
async def novo_concurso_form(request: Request):
    return templates.TemplateResponse(request, "concurso_novo.html", {})


@app.post("/concursos/novo")
async def criar_concurso(
    request: Request,
    nome: str = Form(""),
    banca: str = Form(""),
    orgao: str = Form(""),
    ano: str = Form(""),
    edital: UploadFile = File(...),
):
    db = await get_db()

    # Salvar edital
    os.makedirs("uploads/concursos", exist_ok=True)
    import uuid
    edital_nome = f"edital_{uuid.uuid4().hex[:8]}.pdf"
    edital_path = os.path.join("uploads/concursos", edital_nome)
    conteudo = await edital.read()
    with open(edital_path, "wb") as f:
        f.write(conteudo)

    # Extrair texto e informacoes do edital via IA
    api_key = load_api_key()
    regras = {}
    if api_key:
        try:
            from analise_engine import extrair_info_edital, validar_documentos, doc_to_part, call_json
            import anthropic
            client = anthropic.Anthropic(api_key=api_key)

            # Extrair texto
            texto_edital = ""
            doc_fitz = fitz.open(edital_path)
            for page in doc_fitz:
                texto_edital += page.get_text()
            doc_fitz.close()

            # Montar doc fake pra usar funcoes existentes
            docs_fake = [{"tipo": "edital", "caminho": edital_path, "texto_extraido": texto_edital}]
            formula, nota_min, info_q, _, _ = extrair_info_edital(client, docs_fake)
            conc, bnc, _ = validar_documentos(client, docs_fake)

            if not nome and conc:
                nome = conc
            if not banca and bnc:
                banca = bnc

            regras = {"formula": formula, "nota_min": nota_min, "provas": info_q}
        except Exception:
            pass

    if not nome:
        nome = edital.filename or "Concurso sem nome"
    if not banca:
        banca = "Nao identificada"

    cursor = await db.execute(
        """INSERT INTO concursos (nome, banca, orgao, ano, nota_maxima_total, formula, nota_minima_aprovacao, regras, edital_path)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (nome, banca, orgao, ano,
         sum(v.get("nota_maxima", 0) for v in regras.get("provas", {}).values()) or None,
         regras.get("formula"),
         regras.get("nota_min"),
         json.dumps(regras, ensure_ascii=False),
         edital_path)
    )
    concurso_id = cursor.lastrowid

    # Salvar provas extraidas
    for nome_p, info_p in regras.get("provas", {}).items():
        await db.execute(
            "INSERT INTO concurso_provas (concurso_id, nome, area, nota_maxima, pct_conteudo, pct_portugues) VALUES (?,?,?,?,?,?)",
            (concurso_id, nome_p, info_p.get("area", ""),
             info_p.get("nota_maxima", 0),
             info_p.get("pct_conteudo", 50),
             info_p.get("pct_portugues", 50))
        )

    await db.commit()
    await db.close()
    return RedirectResponse(url=f"/concursos/{concurso_id}", status_code=303)


@app.get("/concursos/{concurso_id}", response_class=HTMLResponse)
async def ver_concurso(request: Request, concurso_id: int):
    db = await get_db()
    row = await fetchone(db, "SELECT * FROM concursos WHERE id = ?", (concurso_id,))
    if not row:
        await db.close()
        raise HTTPException(status_code=404)
    concurso = dict(row)
    provas = [dict(r) for r in await db.execute_fetchall(
        "SELECT * FROM concurso_provas WHERE concurso_id = ?", (concurso_id,))]
    analises = [dict(r) for r in await db.execute_fetchall(
        "SELECT * FROM analises WHERE concurso_id = ? ORDER BY created_at DESC", (concurso_id,))]
    await db.close()
    return templates.TemplateResponse(request, "concurso_detalhe.html", {
        "concurso": concurso, "provas": provas, "analises": analises})


@app.post("/concursos/{concurso_id}/salvar")
async def salvar_concurso(
    concurso_id: int,
    nome: str = Form(""), banca: str = Form(""), orgao: str = Form(""),
    ano: str = Form(""), nota_maxima_total: float = Form(None),
    nota_minima_aprovacao: float = Form(None), formula: str = Form("")
):
    db = await get_db()
    await db.execute(
        """UPDATE concursos SET nome=?, banca=?, orgao=?, ano=?, nota_maxima_total=?,
           nota_minima_aprovacao=?, formula=? WHERE id=?""",
        (nome, banca, orgao, ano, nota_maxima_total, nota_minima_aprovacao, formula, concurso_id))
    await db.commit()
    await db.close()
    return RedirectResponse(url=f"/concursos/{concurso_id}", status_code=303)


@app.delete("/concursos/{concurso_id}")
async def excluir_concurso(concurso_id: int):
    db = await get_db()
    await db.execute("DELETE FROM concursos WHERE id = ?", (concurso_id,))
    await db.commit()
    await db.close()
    return {"status": "ok"}


@app.get("/config", response_class=HTMLResponse)
async def config_page(request: Request):
    api_key = load_api_key()
    masked = ""
    if api_key:
        masked = api_key[:7] + "..." + api_key[-4:] if len(api_key) > 15 else "****"
    return templates.TemplateResponse(request, "config.html", {
        "api_key_masked": masked,
        "has_key": bool(api_key)
    })


@app.post("/config")
async def salvar_config(api_key: str = Form(...)):
    save_api_key(api_key.strip())
    return RedirectResponse(url="/config", status_code=303)


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8002))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=True)

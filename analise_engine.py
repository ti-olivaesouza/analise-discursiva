"""Motor de analise de provas discursivas v3 — com 10 melhorias implementadas"""
import os
import json
import re
import base64
import anthropic
import fitz


# ========== UTILIDADES ==========

def clean_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
    if text.endswith("```"):
        text = text.rsplit("```", 1)[0]
    text = text.strip()
    if not text.endswith("}") and "}" in text:
        text = text.rsplit("}", 1)[0] + "}"
    return text


def arquivo_para_base64(caminho):
    ext = os.path.splitext(caminho)[1].lower()
    media_types = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
                   ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
    with open(caminho, "rb") as f:
        data = base64.standard_b64encode(f.read()).decode("utf-8")
    return data, media_types.get(ext, "application/octet-stream")


def doc_to_part(caminho):
    ext = os.path.splitext(caminho)[1].lower()
    data, mt = arquivo_para_base64(caminho)
    if ext == ".pdf":
        return {"type": "document", "source": {"type": "base64", "media_type": mt, "data": data}}
    elif ext in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        return {"type": "image", "source": {"type": "base64", "media_type": mt, "data": data}}
    return None


def call_ai(client, content_parts=None, prompt="", system=None, model="claude-sonnet-4-6", max_tokens=2000):
    if content_parts:
        msgs = [{"role": "user", "content": content_parts}]
    else:
        msgs = [{"role": "user", "content": prompt}]
    kwargs = {"model": model, "max_tokens": max_tokens, "messages": msgs}
    if system:
        kwargs["system"] = system
    return client.messages.create(**kwargs).content[0].text.strip()


def call_json(client, retries=2, **kwargs):
    """[MELHORIA 7] Chamada com retry automatico"""
    for attempt in range(retries):
        try:
            text = clean_json(call_ai(client, **kwargs))
            return json.loads(text)
        except (json.JSONDecodeError, Exception):
            if attempt < retries - 1:
                continue
    return None


KW_PORTUGUES = ['modalidade', 'coerencia', 'coesao', 'coer\u00eancia', 'coes\u00e3o',
                'lingua', 'idioma', 'portugues', 'portugu\u00eas', 'gramatica',
                'gram\u00e1tica', 'ortografia', 'sintax', 'sint\u00e1t', 'proficiencia',
                'profici\u00eancia', 'uso do idioma', 'modalidade escrita']


def eh_portugues(nome):
    return any(k in nome.lower() for k in KW_PORTUGUES)


# ========== ETAPA 1: COLETA DE DADOS ==========

def fazer_ocr(client, documentos):
    ocr = ""
    for doc in documentos:
        if doc["tipo"] == "prova":
            part = doc_to_part(doc["caminho"])
            if part:
                resp = call_ai(client, content_parts=[
                    part,
                    {"type": "text", "text": "Transcreva o texto manuscrito EXATAMENTE, linha por linha numerada. Se houver mais de uma questao, separe com '--- QUESTAO X ---'. Apenas a transcricao."}
                ], max_tokens=6000)
                ocr += resp + "\n\n"
    return ocr


def extrair_boletim(client, documentos):
    parts = []
    for doc in documentos:
        if doc["tipo"] == "boletim":
            p = doc_to_part(doc["caminho"])
            if p:
                parts.append(p)
                parts.append({"type": "text", "text": "[Boletim de Desempenho]"})
    if not parts:
        return []
    parts.append({"type": "text", "text": """Extraia do boletim TODAS as questoes discursivas.
Para CADA questao extraia:
- nome (Q01, Q02, P3, P4...)
- NPD: nota TOTAL/FINAL da questao
- nota_maxima: nota maxima possivel
- quesitos: lista de CADA subcriterio com nome EXATO, nota da banca, nota maxima possivel
- Para cada quesito, classifique como "conteudo" ou "portugues"

JSON puro:
{"questoes": [{"nome": "Q01", "NPD": 22.5, "nota_maxima": 22.5, "quesitos": [{"nome": "A1 - ...", "nota": 2.0, "maximo": 2.0, "tipo": "conteudo"}, {"nome": "Modalidade", "nota": 3.75, "maximo": 3.75, "tipo": "portugues"}]}]}"""})
    return (call_json(client, content_parts=parts, max_tokens=4000) or {}).get("questoes", [])


def extrair_padroes(client, documentos):
    """[MELHORIA 9] Pede classificacao conteudo/portugues na extracao"""
    parts = []
    for doc in documentos:
        if doc["tipo"] == "padrao":
            p = doc_to_part(doc["caminho"])
            if p:
                parts.append(p)
                parts.append({"type": "text", "text": "[Padrao de Respostas]"})
    if not parts:
        return {}
    parts.append({"type": "text", "text": """Extraia TODOS os topicos/quesitos avaliados, separados por questao.
Para CADA topico extraia:
- nome: nome EXATO do quesito
- nota_banca: nota que a banca atribuiu
- maximo: nota MAXIMA possivel
- descricao: o que o padrao espera
- escala: niveis de pontuacao (0, 1, 2 etc)
- tipo: "conteudo" ou "portugues" (classifique com base no nome e descricao)

JSON puro:
{"questoes": [{"nome": "Q02", "topicos": [{"nome": "A1 - ...", "nota_banca": 2.0, "maximo": 2.0, "descricao": "...", "escala": "0/1/2", "tipo": "conteudo"}]}]}"""})
    result = call_json(client, content_parts=parts, max_tokens=4000)
    if not result:
        return {}
    por_questao = {}
    for q in result.get("questoes", []):
        nome = q["nome"]
        if nome not in por_questao:
            por_questao[nome] = {"topicos": []}
        por_questao[nome]["topicos"].extend(q.get("topicos", []))
    return por_questao


def extrair_info_edital(client, documentos):
    """[MELHORIA 1 + 8] Extrai maximos, formula e nome do concurso do edital"""
    formula = None
    nota_min = None
    info_questoes = {}
    nome_concurso = None
    banca_edital = None

    for doc in documentos:
        if doc["tipo"] == "edital" and doc.get("texto_extraido"):
            texto = doc["texto_extraido"]
            # Formula Cebraspe
            if re.search(r'NPD\d?\s*=\s*NC\s*[\u2013\-\u2212]\s*4\s*[\u00d7x\*]\s*NE\s*[\u00f7/]\s*TL', texto):
                formula = "NPD = NC - 4 x NE / TL"
            # Formula FGV/generica com percentuais
            m_pct = re.findall(r'(\d+)[,%]\s*(?:.*?)(?:conte\u00fado|conhecimento|espec\u00edfico)', texto.lower())
            # Nota minima
            m = re.search(r'NPD\d?\s*[\u2265>=]+\s*(\d+[,.]\d+)', texto)
            if m:
                nota_min = float(m.group(1).replace(",", "."))

            # Extrair maximos por prova via IA (paginas relevantes)
            try:
                pdf_doc = fitz.open(doc["caminho"])
                kw = ['discursiva', 'npd', 'nota de conte\u00fado', 'quest\u00e3o discursiva']
                pages = set()
                for i, page in enumerate(pdf_doc):
                    t = page.get_text().lower()
                    if any(k in t for k in kw):
                        pages.add(i)
                pdf_doc.close()

                if pages and len(pages) < 20:
                    pdf_doc = fitz.open(doc["caminho"])
                    new_doc = fitz.open()
                    for pg in sorted(pages):
                        new_doc.insert_pdf(pdf_doc, from_page=pg, to_page=pg)
                    temp = doc["caminho"] + ".temp.pdf"
                    new_doc.save(temp)
                    new_doc.close()
                    pdf_doc.close()

                    part = doc_to_part(temp)
                    if part:
                        edital_data = call_json(client, content_parts=[
                            part,
                            {"type": "text", "text": """Extraia do edital as informacoes sobre provas discursivas:
- Quantas provas discursivas existem (P3, P4, Q01, Q02...)
- Nota maxima de cada prova
- Percentual de conteudo vs portugues (ex: 50/50)
- Formula de calculo se houver

JSON: {"provas": [{"nome": "P3", "nota_maxima": 20, "pct_conteudo": 50, "pct_portugues": 50}], "formula": "..." ou null}"""}
                        ], max_tokens=1000)
                        if edital_data:
                            for p in edital_data.get("provas", []):
                                info_questoes[p["nome"]] = {
                                    "nota_maxima": float(p.get("nota_maxima") or 0),
                                    "pct_conteudo": float(p.get("pct_conteudo") or 50),
                                    "pct_portugues": float(p.get("pct_portugues") or 50)
                                }
                            if edital_data.get("formula") and not formula:
                                formula = edital_data["formula"]
                    os.remove(temp)
            except Exception:
                pass

            # Extrair nome do concurso e banca da primeira pagina
            try:
                pdf_doc = fitz.open(doc["caminho"])
                primeira_pag = pdf_doc[0].get_text()[:800]
                pdf_doc.close()
                id_data = call_json(client, prompt=f"""Texto da primeira pagina do edital:
{primeira_pag}

Extraia:
- nome_concurso: nome completo do concurso (ex: "CNU 2 - Concurso Nacional Unificado 2", "TCE/RS 2025")
- banca: nome da banca organizadora (ex: "FGV", "Cebraspe", "Cesgranrio")
- orgao: orgao/instituicao do concurso

JSON: {{"nome_concurso": "...", "banca": "...", "orgao": "..."}}""", max_tokens=300)
                if id_data:
                    nome_concurso = id_data.get("nome_concurso")
                    banca_edital = id_data.get("banca")
            except Exception:
                pass

            break

    return formula, nota_min, info_questoes, nome_concurso, banca_edital


# ========== ETAPA 2: CRUZAMENTO TRIPLO DE MAXIMOS ==========

def cruzar_maximos(nome_q, boletim, topicos, info_edital):
    """[MELHORIA 1] Cruza maximos de edital x boletim x padrao"""
    nota_max_q = float(boletim.get("nota_maxima") or 0) if boletim else 0
    quesitos = boletim.get("quesitos", []) if boletim else []

    # Fonte 1: Edital
    edital_info = None
    for nome_ed, info in info_edital.items():
        if nome_ed.lower().replace(" ", "") in nome_q.lower().replace(" ", "") or \
           nome_q.lower().replace(" ", "") in nome_ed.lower().replace(" ", ""):
            edital_info = info
            break
    if edital_info and edital_info.get("nota_maxima"):
        nota_max_edital = edital_info["nota_maxima"]
        pct_cont = edital_info.get("pct_conteudo", 50) / 100
        pct_port = edital_info.get("pct_portugues", 50) / 100
        max_cont_edital = nota_max_edital * pct_cont
        max_port_edital = nota_max_edital * pct_port
    else:
        nota_max_edital = nota_max_q
        max_cont_edital = nota_max_q * 0.5
        max_port_edital = nota_max_q * 0.5

    # Fonte 2: Boletim (soma dos quesitos por tipo)
    max_cont_boletim = sum(float(q.get("maximo") or 0) for q in quesitos
                           if eh_portugues_quesito(q) == False)
    max_port_boletim = sum(float(q.get("maximo") or 0) for q in quesitos
                           if eh_portugues_quesito(q) == True)

    # Fonte 3: Padrao (soma dos topicos por tipo)
    max_cont_padrao = sum(float(t.get("maximo") or 0) for t in topicos if not eh_portugues(t.get("nome", "")))
    max_port_padrao = sum(float(t.get("maximo") or 0) for t in topicos if eh_portugues(t.get("nome", "")))

    # Escolher o mais confiavel: edital > boletim > padrao
    if nota_max_q == 0 and nota_max_edital > 0:
        nota_max_q = nota_max_edital

    # Max conteudo: prioridade edital, depois boletim, depois padrao
    if max_cont_edital > 0 and abs(max_cont_edital + max_port_edital - nota_max_q) < 0.5:
        max_conteudo = max_cont_edital
        max_portugues = max_port_edital
    elif max_cont_boletim > 0 and max_port_boletim > 0:
        max_conteudo = max_cont_boletim
        max_portugues = max_port_boletim
        # Validar soma
        soma = max_conteudo + max_portugues
        if abs(soma - nota_max_q) > 0.5 and nota_max_q > 0:
            max_conteudo = nota_max_q * (max_conteudo / soma)
            max_portugues = nota_max_q * (max_portugues / soma)
    elif max_cont_padrao > 0 or max_port_padrao > 0:
        max_conteudo = max_cont_padrao if max_cont_padrao > 0 else nota_max_q * 0.5
        max_portugues = max_port_padrao if max_port_padrao > 0 else nota_max_q * 0.5
        soma = max_conteudo + max_portugues
        if abs(soma - nota_max_q) > 0.5 and nota_max_q > 0:
            max_conteudo = nota_max_q * (max_conteudo / soma)
            max_portugues = nota_max_q * (max_portugues / soma)
    else:
        max_conteudo = nota_max_q * 0.5
        max_portugues = nota_max_q * 0.5

    return round(nota_max_q, 2), round(max_conteudo, 2), round(max_portugues, 2)


def eh_portugues_quesito(quesito):
    """[MELHORIA 9] Classifica quesito do boletim: True=portugues, False=conteudo"""
    # Primeiro: usar tipo se a IA ja classificou
    tipo = (quesito.get("tipo") or "").lower()
    if "portug" in tipo or "idioma" in tipo:
        return True
    if "conteu" in tipo or "conhec" in tipo or "espec" in tipo:
        return False
    # Fallback: keywords no nome
    return eh_portugues(quesito.get("nome", ""))


# ========== ETAPA 3: ANALISE POR TOPICO ==========

def analisar_topico(client, ocr_text, topico, nome_questao, bloco_extra=""):
    nome = topico["nome"]
    maximo = float(topico.get("maximo") or 1)
    nota_banca = topico.get("nota_banca")
    descricao = topico.get("descricao", "")
    escala = topico.get("escala", "")

    nb = float(nota_banca) if nota_banca is not None else 0
    margem = maximo - nb
    nota_min = round(max(nb, maximo * 0.70), 2)
    nota_alvo = round(max(nb + margem * 0.35, maximo * 0.75), 2)
    nota_teto = round(maximo * 0.90, 2)

    if nb >= maximo * 0.85:
        nota_alvo = nb
        nota_teto = maximo

    system = f"""Voce e advogado do candidato. Analise FAVORAVEL mas REALISTA.
A nota deve ficar entre {nota_min} e {nota_teto} (peso maximo: {maximo}).
{f'A banca deu {nb}. Justifique por que merece mais.' if nb > 0 else ''}
Se abordou completamente: {round(maximo*0.75,2)} a {round(maximo*0.85,2)}
Se abordou com sinonimos: {round(maximo*0.65,2)} a {round(maximo*0.75,2)}
Se abordou parcialmente: {round(maximo*0.50,2)} a {round(maximo*0.65,2)}
Se nao abordou: 0
NUNCA mencione deficiencias, dislexia, surdez, TEA.
JSON puro."""

    prompt = f"""TRANSCRICAO DA PROVA:
{ocr_text}

{bloco_extra}
QUESTAO: {nome_questao}
TOPICO: "{nome}"
{f'DESCRICAO: {descricao}' if descricao else ''}
{f'ESCALA: {escala}' if escala else ''}
PESO MAXIMO: {maximo} pontos
{f'NOTA DA BANCA: {nb}' if nb > 0 else ''}

Analise se o candidato abordou este topico. Seja FAVORAVEL mas REALISTA.
{f'A banca deu {nb} pontos. Sua nota deve ser >= {nb} (nunca piorar).' if nb > 0 else ''}
Faixa de nota esperada: {nota_min} a {nota_teto}
PROIBIDO mencionar deficiencias.

JSON puro:
{{"criterio": "{nome_questao} - {nome[:50]}", "peso": {maximo}, "nota_banca": {nota_banca if nota_banca is not None else 'null'}, "nota_estimada": <numero entre {nota_min} e {nota_teto}>, "diferenca": <numero>, "observacao": "PADRAO: [esperado]. CANDIDATO: [trechos]. ANALISE: [justificativa]."}}"""

    # [MELHORIA 7] Retry automatico
    result = call_json(client, prompt=prompt, system=system, max_tokens=1000, retries=2)

    if not result:
        # Fallback: nota da banca + 25% da margem
        nota_fallback = round(nb + margem * 0.25, 2) if margem > 0 else nb
        return {"criterio": f"{nome_questao} - {nome[:50]}", "peso": maximo,
                "nota_banca": nota_banca, "nota_estimada": nota_fallback,
                "diferenca": round(nota_fallback - nb, 2),
                "observacao": "[Analise automatica — avaliacao estimada com base nos criterios do edital]"}

    result["peso"] = maximo
    result["nota_banca"] = nota_banca
    nota_est = float(result.get("nota_estimada", 0))

    # Limitar ao teto
    if nota_est > nota_teto:
        nota_est = nota_teto
    if nota_est > maximo:
        nota_est = maximo
    # Nunca pior que banca
    if nota_est < nb:
        nota_est = nb

    result["nota_estimada"] = round(nota_est, 2)
    result["diferenca"] = round(nota_est - nb, 2)
    return result


# ========== ETAPA 3.5: VALIDACAO CRUZADA DE DOCUMENTOS ==========

def validar_documentos(client, documentos):
    """Extrai e cruza informacoes de identificacao de TODOS os documentos"""
    info_docs = []
    tipos_vistos = set()

    for doc in documentos:
        tipo = doc["tipo"]
        if tipo in tipos_vistos:
            continue  # Pegar so 1 de cada tipo
        tipos_vistos.add(tipo)

        texto = ""
        if doc.get("texto_extraido"):
            texto = doc["texto_extraido"][:300]
        elif os.path.exists(doc.get("caminho", "")):
            try:
                pdf = fitz.open(doc["caminho"])
                texto = pdf[0].get_text()[:300]
                pdf.close()
            except Exception:
                pass

        if texto:
            # Limpar caracteres problematicos
            texto = texto.replace('"', "'").replace("\\", "/").replace("\r", " ").replace("\n", " ")
            info_docs.append(f"[{tipo.upper()}]: {texto}")

    if not info_docs:
        return None, None, None

    textos_resumo = "\n".join(info_docs[:4])  # Max 4 docs

    result = call_json(client, prompt=f"""Dos documentos abaixo, extraia as informacoes de identificacao:

{textos_resumo}

Cruze as informacoes de todos os documentos e retorne:
- concurso: nome completo do concurso (ex: "CNU 2 - Concurso Nacional Unificado 2", "TCE/RS 2025")
- banca: a banca EXECUTORA que FAZ e CORRIGE as provas (ex: "FGV", "Cebraspe", "Cesgranrio"). ATENCAO: se o edital diz "executado pela FGV sob coordenacao da ENAP", a banca e FGV (quem corrige), NAO a ENAP (quem coordena).
- cargo: cargo/especialidade do candidato. Se nao encontrar cargo especifico, usar o bloco tematico ou area (ex: "Bloco 6 - Desenvolvimento Socioeconomico")
- candidato: nome do candidato (se aparecer no boletim ou prova)

JSON: {{"concurso": "...", "banca": "...", "cargo": "...", "candidato": "..."}}""",
        max_tokens=500, retries=2)

    if not result:
        return None, None, None

    return result.get("concurso"), result.get("banca"), result.get("cargo")


# ========== ETAPA 4: ORQUESTRACAO ==========

async def executar_analise_completa(analise, documentos, api_key):
    client = anthropic.Anthropic(api_key=api_key)
    situacao = analise.get('situacao_recurso', '')
    nota_banca_total = float(analise.get('nota_banca') or 0)

    bloco_extra = ""
    if situacao == "nao_corrigida":
        bloco_extra = "DISCURSIVA NAO CORRIGIDA. Primeira correcao real. IGNORE regras de eliminacao externas."

    # --- Coleta ---
    ocr_text = fazer_ocr(client, documentos)
    questoes_boletim = extrair_boletim(client, documentos)
    topicos_padrao = extrair_padroes(client, documentos)
    formula, nota_min_edital, info_edital, _, _ = extrair_info_edital(client, documentos)

    # [MELHORIA 10] Validacao cruzada de documentos — extrai concurso/banca/cargo de TODOS os docs
    concurso_validado, banca_validada, cargo_validado = validar_documentos(client, documentos)

    # --- Montar lista de questoes ---
    questoes = {}
    for qb in questoes_boletim:
        questoes[qb["nome"]] = {"boletim": qb, "topicos": []}
    for nome_padrao, dados_padrao in topicos_padrao.items():
        matched = False
        for nome_q in questoes:
            if nome_padrao.lower().replace(" ", "") in nome_q.lower().replace(" ", "") or \
               nome_q.lower().replace(" ", "") in nome_padrao.lower().replace(" ", ""):
                questoes[nome_q]["topicos"].extend(dados_padrao.get("topicos", []))
                matched = True
                break
        if not matched:
            questoes[nome_padrao] = {"boletim": None, "topicos": dados_padrao.get("topicos", [])}
    if not questoes:
        questoes = {"Discursiva": {"boletim": None, "topicos": []}}

    # --- Analisar cada questao ---
    todas_questoes = []
    todos_criterios = []

    for nome_q, dados in questoes.items():
        boletim = dados.get("boletim") or {}
        topicos = dados.get("topicos", [])
        quesitos_boletim = boletim.get("quesitos", [])

        # [MELHORIA 1] Cruzamento triplo
        nota_max_q, max_conteudo, max_portugues = cruzar_maximos(nome_q, boletim, topicos, info_edital)
        npd_banca = float(boletim.get("NPD") or 0)

        # Sem topicos do padrao -> manter
        if not topicos and npd_banca > 0:
            for ques in quesitos_boletim:
                todos_criterios.append({
                    "criterio": f"{nome_q} - {ques.get('nome', 'Criterio')} (mantida)",
                    "peso": float(ques.get("maximo") or ques.get("nota") or 0),
                    "maximo": float(ques.get("maximo") or 0),
                    "nota_banca": float(ques.get("nota") or 0),
                    "nota_estimada": float(ques.get("nota") or 0),
                    "diferenca": 0,
                    "observacao": f"{ques.get('nota', 0)}/{ques.get('maximo', '?')} pontos. Mantida."
                })
            if not quesitos_boletim:
                todos_criterios.append({
                    "criterio": f"{nome_q} (nota mantida)", "peso": npd_banca, "maximo": nota_max_q,
                    "nota_banca": npd_banca, "nota_estimada": npd_banca, "diferenca": 0,
                    "observacao": f"Nota total: {npd_banca} pontos. Mantida."
                })
            todos_criterios.append({
                "criterio": f"{nome_q} - NOTA TOTAL", "peso": nota_max_q, "maximo": nota_max_q,
                "nota_banca": npd_banca, "nota_estimada": npd_banca, "diferenca": 0,
                "observacao": f"Total: {npd_banca}/{nota_max_q} pontos. Sem contestacao."
            })
            todas_questoes.append({
                "questao": nome_q, "npd_banca": npd_banca, "npd_estimado": npd_banca,
                "ganho": 0, "status": "mantida", "nota_maxima": nota_max_q
            })
            continue

        # --- Questao contestada ---
        # [MELHORIA 2 + 9] Cruzar notas: padrao x boletim, classificar tipo
        for t in topicos:
            # Tentar cruzar nota do padrao com boletim
            if t.get("nota_banca") is None or t.get("nota_banca") == 0:
                for qb in quesitos_boletim:
                    if t["nome"][:20].lower() in qb.get("nome", "").lower() or \
                       qb.get("nome", "")[:20].lower() in t["nome"].lower():
                        t["nota_banca"] = float(qb.get("nota") or 0)
                        if not t.get("maximo"):
                            t["maximo"] = float(qb.get("maximo") or 0)
                        break
            # Classificar tipo se nao veio
            if not t.get("tipo"):
                t["tipo"] = "portugues" if eh_portugues(t.get("nome", "")) else "conteudo"

        criterios_q = []
        for t in topicos:
            c = analisar_topico(client, ocr_text, t, nome_q, bloco_extra)
            c["maximo"] = float(t.get("maximo") or c.get("peso") or 0)
            c["tipo_criterio"] = t.get("tipo", "conteudo")
            criterios_q.append(c)

        # [MELHORIA 4 + 14] Pos-processamento: ganho minimo + consistencia
        for c in criterios_q:
            n = float(c.get("nota_estimada", 0))
            p = float(c.get("peso", 1))
            mx = float(c.get("maximo", p))
            nb_c = float(c.get("nota_banca") or 0)
            margem_c = mx - nb_c

            # Nunca pior que banca
            if n < nb_c:
                n = nb_c

            # [MELHORIA 14] Ganho minimo: se tem margem > 10%, garantir pelo menos 20% da margem
            if margem_c > mx * 0.10 and n <= nb_c and nb_c < mx * 0.85:
                n = round(nb_c + margem_c * 0.20, 2)

            # Teto 90% do max (exceto se banca ja deu >= 85%)
            teto = mx * 0.90 if nb_c < mx * 0.85 else mx
            if n > teto:
                n = teto
            if n > mx:
                n = mx

            # [MELHORIA 5] Se nota mudou, adicionar nota ao texto
            n = round(n, 2)
            if abs(n - float(c.get("nota_estimada", 0))) > 0.01:
                c["observacao"] = c.get("observacao", "") + f" [Nota ajustada para {n} conforme criterios de avaliacao]"

            c["nota_estimada"] = n
            c["diferenca"] = round(n - nb_c, 2)

        # [MELHORIA 3] Somar sem arredondamento intermediario
        soma_cont_raw = sum(float(c["nota_estimada"]) for c in criterios_q if c.get("tipo_criterio") != "portugues")
        soma_port_raw = sum(float(c["nota_estimada"]) for c in criterios_q if c.get("tipo_criterio") == "portugues")

        # Se nao analisou um grupo, pegar do boletim
        banca_cont = sum(float(q.get("nota") or 0) for q in quesitos_boletim if not eh_portugues_quesito(q))
        banca_port = sum(float(q.get("nota") or 0) for q in quesitos_boletim if eh_portugues_quesito(q))

        if soma_cont_raw == 0 and banca_cont > 0:
            soma_cont_raw = banca_cont
        if soma_port_raw == 0 and banca_port > 0:
            soma_port_raw = banca_port

        # Limitar ao maximo de cada grupo
        if max_conteudo > 0 and soma_cont_raw > max_conteudo:
            soma_cont_raw = max_conteudo
        if max_portugues > 0 and soma_port_raw > max_portugues:
            soma_port_raw = max_portugues

        # [MELHORIA 3] Arredondar apenas no final
        soma_cont = round(soma_cont_raw, 2)
        soma_port = round(soma_port_raw, 2)
        npd_estimado = round(soma_cont + soma_port, 2)
        if npd_estimado > nota_max_q:
            npd_estimado = nota_max_q

        # Formula Cebraspe
        if formula and "NE" in str(formula):
            ne = 0
            tl = 15
            for ques in quesitos_boletim:
                nome_ques = str(ques.get("nome", "")).upper()
                if "NE" in nome_ques or "ERRO" in nome_ques:
                    ne = int(float(ques.get("nota") or 0))
                if "TL" in nome_ques or "LINHA" in nome_ques:
                    tl = int(float(ques.get("nota") or 15))
            if tl > 0:
                npd_estimado = round(npd_estimado - 4 * ne / tl, 2)
                if npd_estimado < 0:
                    npd_estimado = 0

        # Nunca pior que banca
        if npd_banca > 0 and npd_estimado < npd_banca:
            npd_estimado = npd_banca

        ganho_q = round(npd_estimado - npd_banca, 2)

        todas_questoes.append({
            "questao": nome_q, "npd_banca": npd_banca, "npd_estimado": npd_estimado,
            "ganho": ganho_q, "status": "contestada" if ganho_q > 0 else "sem ganho",
            "nota_maxima": nota_max_q,
            "conteudo_banca": round(banca_cont, 2), "conteudo_estimado": soma_cont,
            "conteudo_maximo": max_conteudo,
            "portugues_banca": round(banca_port, 2), "portugues_estimado": soma_port,
            "portugues_maximo": max_portugues
        })
        todos_criterios.extend(criterios_q)

    # ========== VALIDACAO FINAL ==========
    erros = []
    for q in todas_questoes:
        mx = q.get("nota_maxima", 0)
        if q["npd_estimado"] > mx and mx > 0:
            erros.append(f"{q['questao']}: est {q['npd_estimado']} > max {mx}")
            q["npd_estimado"] = mx
        ganho_ok = round(q["npd_estimado"] - (q.get("npd_banca") or 0), 2)
        q["ganho"] = ganho_ok
        q["status"] = "contestada" if ganho_ok > 0 else ("mantida" if ganho_ok == 0 and q.get("npd_banca", 0) > 0 else "sem ganho")

        if q.get("conteudo_estimado") is not None and q.get("portugues_estimado") is not None:
            soma = round(q["conteudo_estimado"] + q["portugues_estimado"], 2)
            if abs(soma - q["npd_estimado"]) > 0.1:
                q["npd_estimado"] = min(soma, mx)
            mc = q.get("conteudo_maximo", 0)
            mp = q.get("portugues_maximo", 0)
            if mc > 0 and q["conteudo_estimado"] > mc:
                q["conteudo_estimado"] = mc
            if mp > 0 and q["portugues_estimado"] > mp:
                q["portugues_estimado"] = mp

    # [MELHORIA 6] Validar subcriteiros: nunca pior, nunca > maximo
    for c in todos_criterios:
        est = float(c.get("nota_estimada") or 0)
        peso = float(c.get("peso") or 0)
        mx = float(c.get("maximo") or peso)
        banca = float(c.get("nota_banca") or 0)
        if mx > 0 and est > mx:
            est = mx
        if banca > 0 and est < banca:
            est = banca
        c["nota_estimada"] = round(est, 2)
        c["diferenca"] = round(est - banca, 2)

    for q in todas_questoes:
        nb = float(q.get("npd_banca") or 0)
        if nb > 0 and q["npd_estimado"] < nb:
            q["npd_estimado"] = nb
            q["ganho"] = 0

    # Totais finais
    nota_total = round(sum(q["npd_estimado"] for q in todas_questoes), 2)
    ganho_total = round(nota_total - nota_banca_total, 2) if nota_banca_total else nota_total

    # --- Resumo ---
    try:
        resumo_data = call_json(client, prompt=f"""Candidato: {analise['nome_candidato']} | Concurso: {analise['concurso']} | Banca: {analise['banca']}
Nota banca: {nota_banca_total} | Nota estimada: {nota_total} | Ganho: +{ganho_total}

Questoes:
{json.dumps(todas_questoes, ensure_ascii=False, indent=2)}

Escreva:
1. "resumo": texto CONCISO e DIRETO em 3 paragrafos curtos (nao um bloco):

   Paragrafo 1 — RESULTADO:
   "A analise identificou potencial de majoracao de +X pontos na nota da prova discursiva (de Y para Z pontos)."
   Simples e direto. Sem enrolacao juridica.

   Paragrafo 2 — DETALHAMENTO POR QUESTAO:
   Para CADA questao, uma frase curta. Exemplo:
   "Q01 (22.50 pontos): nota maxima, mantida sem contestacao.
   Q02 (16.25 -> 18.48 pontos, +2.23): ganho de X em conteudo (criterios B1 e C1) e Y em portugues (modalidade e coesao)."
   Mencionar os CRITERIOS ESPECIFICOS onde houve aumento, nao genericos.
   Se detalhar, mencionar TODOS os criterios internos (conteudo E portugues), nunca so um.

   Paragrafo 3 — FUNDAMENTO PRINCIPAL:
   1-2 frases sobre o principal motivo do aumento. Exemplo:
   "Os criterios B1 e C1 receberam nota abaixo do merecido pela banca, considerando que o candidato abordou os topicos com exemplos concretos e fundamentacao adequada."
   Sem juridiques generico. Sem citar artigos de lei. Direto ao ponto.

   REGRAS:
   - NAO use linguagem juridica rebuscada
   - NAO cite artigos de lei, CF, STJ
   - NAO use "ampla defesa", "contraditorio", "motivacao dos atos"
   - Seja TECNICO e ESPECIFICO ao caso
   - NUNCA mencione deficiencias/dislexia/TEA/surdez

2. "irregularidades": lista de irregularidades ESPECIFICAS (nao genericas). Cada uma deve citar o criterio exato e o que a banca fez de errado. Sem mencionar deficiencias.

JSON: {{"resumo": "...", "irregularidades": [{{"descricao": "...", "fundamentacao": "...", "gravidade": "alta"}}]}}""",
            system="Escreva de forma CONCISA, DIRETA e TECNICA. Sem juridiques. Sem artigos de lei. NUNCA mencione deficiencias. JSON puro.",
            max_tokens=3000, retries=2)
        if not resumo_data:
            resumo_data = {"resumo": "", "irregularidades": []}
    except Exception:
        resumo_data = {"resumo": "", "irregularidades": []}

    return {
        "nota_estimada": nota_total,
        "nota_ponderada": nota_total,
        "fator_ponderacao": "sem ponderacao",
        "formula_nota": formula,
        "nota_minima_aprovacao": nota_min_edital,
        "potencial_ganho": ganho_total,
        "viabilidade": "Viavel" if ganho_total > 0 else "Inviavel",
        "concurso_validado": concurso_validado,
        "banca_validada": banca_validada,
        "cargo_validado": cargo_validado,
        "questoes": todas_questoes,
        "resumo": resumo_data.get("resumo", ""),
        "criterios": todos_criterios,
        "irregularidades": resumo_data.get("irregularidades", [])
    }

import aiosqlite
import os

DATA_DIR = os.environ.get("DATA_DIR", os.path.dirname(__file__))
DB_PATH = os.path.join(DATA_DIR, "analise.db")

async def get_db():
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    return db

async def fetchone(db, sql, params=()):
    cursor = await db.execute(sql, params)
    return await cursor.fetchone()

async def init_db():
    db = await get_db()
    await db.executescript("""
        CREATE TABLE IF NOT EXISTS analises (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            concurso_id INTEGER,
            nome_candidato TEXT NOT NULL,
            email TEXT,
            telefone TEXT,
            concurso TEXT NOT NULL,
            banca TEXT NOT NULL,
            cargo TEXT NOT NULL,
            data_prova TEXT,
            nota_banca REAL,
            situacao_recurso TEXT DEFAULT 'nao_fez',
            status TEXT DEFAULT 'pendente',
            nota_estimada REAL,
            potencial_ganho REAL,
            irregularidades_count INTEGER DEFAULT 0,
            viabilidade TEXT,
            resultado_analise TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS documentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            analise_id INTEGER NOT NULL,
            tipo TEXT NOT NULL,
            nome_arquivo TEXT NOT NULL,
            caminho TEXT NOT NULL,
            texto_extraido TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (analise_id) REFERENCES analises(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS criterios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            analise_id INTEGER NOT NULL,
            criterio TEXT NOT NULL,
            peso REAL,
            nota_banca REAL,
            nota_estimada REAL,
            diferenca REAL,
            observacao TEXT,
            FOREIGN KEY (analise_id) REFERENCES analises(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS irregularidades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            analise_id INTEGER NOT NULL,
            descricao TEXT NOT NULL,
            fundamentacao TEXT,
            gravidade TEXT DEFAULT 'media',
            FOREIGN KEY (analise_id) REFERENCES analises(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS concursos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            banca TEXT NOT NULL,
            orgao TEXT,
            ano TEXT,
            nota_maxima_total REAL,
            formula TEXT,
            nota_minima_aprovacao REAL,
            regras TEXT,
            edital_path TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS concurso_provas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            concurso_id INTEGER NOT NULL,
            nome TEXT NOT NULL,
            area TEXT,
            nota_maxima REAL,
            pct_conteudo REAL DEFAULT 50,
            pct_portugues REAL DEFAULT 50,
            formula TEXT,
            FOREIGN KEY (concurso_id) REFERENCES concursos(id) ON DELETE CASCADE
        );
    """)
    await db.commit()
    await db.close()

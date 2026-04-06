@echo off
echo ============================================
echo  INSTALACAO - Analise de Discursiva
echo  Oliva e Souza Advogados
echo ============================================
echo.

:: Verificar Python
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERRO] Python nao encontrado!
    echo Baixe e instale o Python em: https://www.python.org/downloads/
    echo Marque a opcao "Add Python to PATH" durante a instalacao.
    pause
    exit /b 1
)

echo [OK] Python encontrado
echo.

:: Criar ambiente virtual
echo Criando ambiente virtual...
python -m venv venv
if %errorlevel% neq 0 (
    echo [ERRO] Falha ao criar ambiente virtual
    pause
    exit /b 1
)
echo [OK] Ambiente virtual criado
echo.

:: Ativar e instalar dependencias
echo Instalando dependencias...
call venv\Scripts\activate.bat
pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [ERRO] Falha ao instalar dependencias
    pause
    exit /b 1
)
echo [OK] Dependencias instaladas
echo.

:: Criar banco de dados
echo Criando banco de dados...
python -c "import asyncio; from database import init_db; asyncio.run(init_db()); print('[OK] Banco criado')"
echo.

echo ============================================
echo  INSTALACAO CONCLUIDA!
echo.
echo  Para iniciar: execute "iniciar.bat"
echo  Acesse: http://localhost:8002
echo ============================================
pause

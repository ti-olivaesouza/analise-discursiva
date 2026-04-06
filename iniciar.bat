@echo off
echo ============================================
echo  Analise de Discursiva - Oliva e Souza
echo  Iniciando servidor...
echo ============================================
echo.

call venv\Scripts\activate.bat
echo Servidor rodando em: http://localhost:8002
echo Pressione Ctrl+C para parar
echo.
python main.py

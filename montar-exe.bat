@echo off
rem Gera dist\TradutorFoxhole.exe (um arquivo só, com ícone).
cd /d "%~dp0"
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name TradutorFoxhole --icon icone.ico --version-file versao.txt ^
  --add-data "glossario.txt;." --add-data "lugares.txt;." --add-data "respostas.txt;." --add-data "icone.ico;." ^
  --collect-submodules winrt ^
  tradutor.py

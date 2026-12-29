@echo off
setlocal
python "%~dp0..\madrigal_cli.py" --workdir "%CD%" %*

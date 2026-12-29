@echo off
setlocal
rem Append "\." so root drives like "D:\" never escape the closing quote and break argv parsing.
python "%~dp0..\madrigal_cli.py" --workdir "%CD%\." %*
exit /b %ERRORLEVEL%

@echo off
rem Runs the integration tests (real slixmpp + system DNS, about one minute).
pushd "%~dp0.."
set XMPP_BOT_INTEGRATION=1
uv run pytest tests/integration -v
set TESTRESULT=%ERRORLEVEL%
popd
exit /b %TESTRESULT%

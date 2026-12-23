@echo off
setlocal EnableExtensions

cd /d "d:\WTRTI_antigravity"
if not exist "logs" mkdir "logs"

powershell -NoProfile -Command "$p = Start-Process -FilePath 'pythonw' -ArgumentList 'd:\WTRTI_antigravity\proxy.py' -WorkingDirectory 'd:\WTRTI_antigravity' -WindowStyle Hidden -PassThru; Set-Content -Path 'd:\WTRTI_antigravity\logs\proxy.pid' -Value $p.Id -NoNewline"
if errorlevel 1 exit /b 1

powershell -NoProfile -Command "$ok = $false; for ($i = 0; $i -lt 20; $i++) { try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8112/_api/status' -TimeoutSec 1 -UseBasicParsing; if ($r.StatusCode -eq 200 -and $r.Content -match '\"service\":\s*\"wtrti_proxy\"') { $ok = $true; break } } catch {}; Start-Sleep -Milliseconds 250 }; if (-not $ok) { exit 1 }"
if errorlevel 1 (
    if exist "logs\proxy.pid" (
        set /p PROXY_PID=<"logs\proxy.pid"
        if defined PROXY_PID taskkill /PID %PROXY_PID% /T /F >nul 2>&1
        del /f /q "logs\proxy.pid" >nul 2>&1
    )
    exit /b 1
)

start "" /wait /d "d:\wtrti2" "d:\wtrti2\WTRTI.exe"

if exist "logs\proxy.pid" (
    set /p PROXY_PID=<"logs\proxy.pid"
    if defined PROXY_PID taskkill /PID %PROXY_PID% /T /F >nul 2>&1
    del /f /q "logs\proxy.pid" >nul 2>&1
)

endlocal

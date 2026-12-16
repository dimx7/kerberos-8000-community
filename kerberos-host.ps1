# Kérberos 8000 host supervisor for a Windows Task Scheduler startup task.
# Place this file next to app.py and run the task as the same Windows user
# that owns the Ollama model. Never publish port 11434 or 8000 directly.
param(
    [string]$PythonExe = "",
    [string]$OllamaExe = ""
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$appPath = Join-Path $projectRoot 'app.py'
$logRoot = Join-Path $projectRoot 'host-logs'
New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
$supervisorLog = Join-Path $logRoot 'supervisor.log'

function Write-HostLog([string]$message) {
    Add-Content -Path $supervisorLog -Value ("{0:u} {1}" -f (Get-Date), $message) -Encoding UTF8
}

function Resolve-Executable([string]$specified, [string]$commandName, [string]$fallback) {
    if ($specified) {
        if (-not (Test-Path -LiteralPath $specified -PathType Leaf)) {
            throw "Executable missing: $specified"
        }
        return (Resolve-Path -LiteralPath $specified).Path
    }
    $found = Get-Command $commandName -ErrorAction SilentlyContinue
    if ($found -and $found.Source -notlike '*\WindowsApps\*') {
        return $found.Source
    }
    if ($fallback -and (Test-Path -LiteralPath $fallback -PathType Leaf)) {
        return $fallback
    }
    throw "Cannot locate $commandName. Supply its full path as a parameter."
}

function Test-ModelReady {
    try {
        $response = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3
        return [bool](@($response.models | Where-Object {
            $_.name -eq 'qwen3.5:9b' -or $_.model -eq 'qwen3.5:9b'
        }).Count)
    } catch {
        return $false
    }
}

function Test-Port8000InUse {
    return [bool](Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue)
}

try {
    if (-not (Test-Path -LiteralPath $appPath -PathType Leaf)) {
        throw "app.py missing beside this script: $appPath"
    }
    $python = Resolve-Executable $PythonExe 'python.exe' ''
    $ollamaFallback = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
    $ollama = Resolve-Executable $OllamaExe 'ollama.exe' $ollamaFallback

    $env:KERBEROS_HOST = '127.0.0.1'
    $env:KERBEROS_PORT = '8000'
    $env:KERBEROS_MODEL = 'qwen3.5:9b'
    $env:KERBEROS_OLLAMA_URL = 'http://127.0.0.1:11434'
    $env:OLLAMA_HOST = '127.0.0.1:11434'

    Write-HostLog "Starting supervisor as $env:USERNAME; Python=$python; Ollama=$ollama"
    $appProcess = $null
    $lastOllamaStart = [DateTime]::MinValue
    $wasReady = $false

    while ($true) {
        $ready = Test-ModelReady
        if (-not $ready -and ((Get-Date) - $lastOllamaStart).TotalSeconds -ge 60) {
            Write-HostLog 'Ollama/model unavailable; starting ollama serve.'
            Start-Process -FilePath $ollama -ArgumentList 'serve' -WorkingDirectory $projectRoot -WindowStyle Hidden `
                -RedirectStandardOutput (Join-Path $logRoot 'ollama.out.log') `
                -RedirectStandardError (Join-Path $logRoot 'ollama.err.log') | Out-Null
            $lastOllamaStart = Get-Date
        }
        if ($ready -and -not $wasReady) { Write-HostLog 'Ollama model is ready.' }
        $wasReady = $ready

        if ($appProcess) { $appProcess.Refresh() }
        if ($appProcess -and $appProcess.HasExited) {
            Write-HostLog "app.py exited with code $($appProcess.ExitCode); scheduling restart."
            $appProcess = $null
        }
        if (-not $appProcess -and $ready -and -not (Test-Port8000InUse)) {
            Write-HostLog 'Starting app.py on 127.0.0.1:8000.'
            $appProcess = Start-Process -FilePath $python -ArgumentList @('-u', ('"{0}"' -f $appPath)) `
                -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
                -RedirectStandardOutput (Join-Path $logRoot 'app.out.log') `
                -RedirectStandardError (Join-Path $logRoot 'app.err.log')
        }
        Start-Sleep -Seconds 10
    }
} catch {
    Write-HostLog "Supervisor failed: $($_.Exception.Message)"
    throw
}

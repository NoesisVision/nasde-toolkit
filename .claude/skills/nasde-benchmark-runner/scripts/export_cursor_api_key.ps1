# Check that $env:CURSOR_API_KEY is set for nasde's Cursor agent.
#
# Windows-equivalent of scripts/export_cursor_api_key.sh. Harbor's Cursor agent
# (the Cursor Agent CLI, now part of Grok Build) authenticates only via
# CURSOR_API_KEY. A set GROK_BUILD_API_KEY is copied into it. There is no known
# local store to read the key from on Windows, so otherwise this script
# explains how to set it.
#
#     . .\scripts\export_cursor_api_key.ps1
#     nasde run --variant cursor-vanilla -C my-benchmark

if ([string]::IsNullOrEmpty($env:CURSOR_API_KEY) -and -not [string]::IsNullOrEmpty($env:GROK_BUILD_API_KEY)) {
    $env:CURSOR_API_KEY = $env:GROK_BUILD_API_KEY
}

if (-not [string]::IsNullOrEmpty($env:CURSOR_API_KEY)) {
    $preview = $env:CURSOR_API_KEY.Substring(0, [Math]::Min(8, $env:CURSOR_API_KEY.Length))
    Write-Host "OK CURSOR_API_KEY set ($preview...)" -ForegroundColor Green
    return
}

Write-Error "CURSOR_API_KEY and GROK_BUILD_API_KEY are not set. Create a key in the Grok Build dashboard (formerly the Cursor dashboard), then run: `$env:CURSOR_API_KEY = '<your-key>' -- or add CURSOR_API_KEY=<your-key> to .env in the benchmark project dir (or its parent); nasde run reads it itself."

# Sets Idiot up on a Windows PC: installs whatever is missing, fills in both
# .env files, then offers to start everything. Run it through onboarding.bat.
# Safe to run again: anything already done is skipped.

$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
$VoiceDir = Join-Path $Root "idiot-voice"
$BotEnv = Join-Path $Root ".env"
$VoiceEnv = Join-Path $VoiceDir ".env"

function Write-Step($text) {
    Write-Host ""
    Write-Host "== $text ==" -ForegroundColor Cyan
}

# Read-Host gives back nothing at all when the window's input is closed.
function Read-Answer($prompt) {
    $answer = Read-Host $prompt
    if ($null -eq $answer) { throw "No answer could be read, so setup stopped." }
    return $answer.Trim()
}

function Read-YesNo($question) {
    while ($true) {
        $answer = (Read-Answer "$question (y/n)").ToLower()
        if ($answer -in "y", "yes") { return $true }
        if ($answer -in "n", "no") { return $false }
    }
}

# winget installs don't reach this window's PATH until it's refreshed.
function Update-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}

# Runs a program and returns its output, or $null if it isn't installed or fails.
function Get-Output($program, [string[]]$arguments) {
    # Some programs write warnings to stderr, which would otherwise count as failing.
    $ErrorActionPreference = "Continue"
    try {
        $output = & $program @arguments 2>$null
    } catch {
        return $null
    }
    if ($LASTEXITCODE -ne 0) { return $null }
    return ($output | Out-String).Trim()
}

function Get-Version($text) {
    if ($text -match "(\d+)\.(\d+)(\.(\d+))?") { return [version]$matches[0] }
    return $null
}


# --- What's needed -----------------------------------------------------------

function Test-Python {
    # The "python" that ships with Windows only opens the Store, and prints nothing.
    $version = Get-Version (Get-Output "python" @("-c", "import sys; print(sys.version.split()[0])"))
    return $version -and $version -ge [version]"3.10"
}

function Test-Node {
    $version = Get-Version (Get-Output "node" @("--version"))
    return $version -and $version -ge [version]"22.12"
}

function Test-WslDistro {
    $list = Get-Output "wsl" @("-l", "-q")
    # wsl prints UTF-16, which arrives here with a null between letters.
    return $list -and ($list -replace "`0", "").Trim().Length -gt 0
}

function Test-Redis {
    return (Test-WslDistro) -and $null -ne (Get-Output "wsl" @("-u", "root", "-e", "sh", "-c", "command -v redis-server"))
}

$Tools = @(
    @{ Name = "Python 3.12"; For = "runs the bot"; Test = { Test-Python }; Winget = "Python.Python.3.12" },
    @{ Name = "Node.js LTS"; For = "runs the voice bridge"; Test = { Test-Node }; Winget = "OpenJS.NodeJS.LTS" },
    @{ Name = "Git"; For = "one Python package installs straight from GitHub"; Test = { $null -ne (Get-Output "git" @("--version")) }; Winget = "Git.Git" },
    @{ Name = "FFmpeg"; For = "plays audio in voice calls"; Test = { $null -ne (Get-Output "ffmpeg" @("-version")) }; Winget = "Gyan.FFmpeg" },
    @{ Name = "WSL with Ubuntu"; For = "Redis runs inside it"; Test = { Test-WslDistro }; Wsl = $true },
    @{ Name = "Redis (inside WSL)"; For = "stores spending, settings and moderation history"; Test = { Test-Redis }; Redis = $true }
)

$NeedsRestart = $false

function Install-Tool($tool) {
    if ($tool.Wsl) {
        Write-Host "Installing WSL needs administrator rights, so Windows will ask for permission."
        $process = Start-Process "wsl.exe" -ArgumentList "--install", "-d", "Ubuntu" -Verb RunAs -Wait -PassThru
        if ($process.ExitCode -ne 0) { throw "WSL didn't install (exit code $($process.ExitCode))." }
        $script:NeedsRestart = $true
        return
    }
    if ($tool.Redis) {
        if ($script:NeedsRestart -or -not (Test-WslDistro)) {
            Write-Host "Skipping Redis until WSL is set up. Run onboarding.bat again after restarting."
            return
        }
        & wsl -u root -e sh -c "apt-get update && apt-get install -y redis-server"
        if ($LASTEXITCODE -ne 0) { throw "Redis didn't install." }
        return
    }
    & winget install --id $tool.Winget -e --accept-source-agreements --accept-package-agreements
    if ($LASTEXITCODE -ne 0) { throw "$($tool.Name) didn't install." }
    Update-Path
}

Write-Step "Checking what's installed"
$missing = @()
foreach ($tool in $Tools) {
    if (& $tool.Test) {
        Write-Host "  [ok]      $($tool.Name)"
    } else {
        Write-Host "  [missing] $($tool.Name)" -ForegroundColor Yellow
        $missing += $tool
    }
}

if ($missing) {
    if (-not (Get-Output "winget" @("--version")) -and ($missing | Where-Object { $_.Winget })) {
        Write-Host ""
        Write-Host "winget isn't available, so these can't be installed for you. Get 'App Installer' from the"
        Write-Host "Microsoft Store, or install them by hand, then run onboarding.bat again."
    } else {
        Write-Host ""
        Write-Host "This will download and install:"
        foreach ($tool in $missing) { Write-Host "  - $($tool.Name): $($tool.For)" }
        if (Read-YesNo "Install them now?") {
            foreach ($tool in $missing) {
                Write-Step "Installing $($tool.Name)"
                try {
                    Install-Tool $tool
                } catch {
                    Write-Host $_.Exception.Message -ForegroundColor Red
                }
            }
        }
    }
}

$python = Test-Python
$node = Test-Node

if ($python) {
    $modules = "discord", "anthropic", "dotenv", "aiohttp", "PIL", "redis", "nacl", "edge_tts", "sherpa_onnx",
               "discord.ext.voice_recv", "google.genai", "sentence_transformers"
    $check = "import importlib.util as u`nfor m in '$($modules -join ' ')'.split():`n    try:`n        found = u.find_spec(m)`n    except ImportError:`n        found = None`n    if found is None: print(m)"
    $absent = @((Get-Output "python" @("-c", $check)) -split "\s+" | Where-Object { $_ })
    if ($absent) {
        Write-Step "Python packages"
        Write-Host "These Python packages aren't installed: $($absent -join ', ')"
        if ($absent -contains "sentence_transformers") {
            Write-Host "It's a big download, over 1 GB, mostly sentence_transformers (moderation uses it to spot raids)."
        }
        if (Read-YesNo "Install them now?") {
            & python -m pip install -r (Join-Path $Root "requirements.txt")
            if ($LASTEXITCODE -ne 0) { Write-Host "Some packages didn't install, see above." -ForegroundColor Red }
        }
    }
}

if ($node -and -not (Test-Path (Join-Path $VoiceDir "node_modules"))) {
    Write-Step "Voice bridge packages"
    if (Read-YesNo "Install the voice bridge's Node packages (npm install, about 100 MB)?") {
        Push-Location $VoiceDir
        try { & npm install } finally { Pop-Location }
    }
}


# --- .env files --------------------------------------------------------------

function Get-EnvValue($path, $key) {
    if (-not (Test-Path $path)) { return "" }
    foreach ($line in [IO.File]::ReadAllLines($path)) {
        if ($line -match "^\s*$key\s*=(.*)$") { return $matches[1].Trim() }
    }
    return ""
}

# Replaces the key's line (uncommenting it if needed), or adds one at the end.
function Set-EnvValue($path, $key, $value) {
    $lines = [System.Collections.Generic.List[string]]::new()
    if (Test-Path $path) { $lines.AddRange([IO.File]::ReadAllLines($path)) }
    $index = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^\s*$key\s*=") { $index = $i; break }
    }
    if ($index -lt 0) {
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match "^\s*#\s*$key\s*=") { $index = $i; break }
        }
    }
    if ($index -ge 0) { $lines[$index] = "$key=$value" } else { $lines.Add("$key=$value") }
    [IO.File]::WriteAllLines($path, $lines, (New-Object Text.UTF8Encoding $false))
}

function Hide-Secret($value) {
    if ($value.Length -le 8) { return "****" }
    return "****" + $value.Substring($value.Length - 4)
}

function Read-Secret($prompt) {
    $secure = Read-Host $prompt -AsSecureString
    if ($null -eq $secure) { throw "No answer could be read, so setup stopped." }
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer).Trim() }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
}

# Asks for one value. Enter keeps what's there, or skips an optional one.
function Read-Setting {
    param($Path, $Key, $Question, $Where, $Looks, $Pattern, [switch]$Optional, [switch]$Secret)
    $current = Get-EnvValue $Path $Key
    Write-Host ""
    Write-Host $Question
    if ($Where) { Write-Host "  $Where" -ForegroundColor DarkGray }
    if ($current) {
        $shown = if ($Secret) { Hide-Secret $current } else { $current }
        $prompt = "  Enter keeps $shown"
    } elseif ($Optional) {
        $prompt = "  Enter skips"
    } else {
        $prompt = "  "
    }
    while ($true) {
        $answer = if ($Secret) { Read-Secret $prompt } else { Read-Answer $prompt }
        if (-not $answer) {
            if ($current -or $Optional) { return $current }
            Write-Host "  This one is needed." -ForegroundColor Yellow
            continue
        }
        if ($Pattern -and $answer -notmatch $Pattern) {
            Write-Host "  That doesn't look like $Looks." -ForegroundColor Yellow
            if (-not (Read-YesNo "  Use it anyway?")) { continue }
        }
        Set-EnvValue $Path $Key $answer
        return $answer
    }
}

Write-Step "Settings"
foreach ($pair in @(@($BotEnv, ".env.example"), @($VoiceEnv, "idiot-voice\.env.example"))) {
    if (-not (Test-Path $pair[0])) { Copy-Item (Join-Path $Root $pair[1]) $pair[0] }
}
Write-Host "Answers go in .env and idiot-voice\.env. Keys are hidden while you type or paste them."

$token = Read-Setting -Path $BotEnv -Key "DISCORD_TOKEN" -Secret `
    -Question "What's your Discord bot token?" `
    -Where "discord.com/developers/applications > your app > Bot > Reset Token" `
    -Looks "a bot token" -Pattern "^[\w-]+\.[\w-]+\.[\w-]+$"
Set-EnvValue $VoiceEnv "DISCORD_TOKEN" $token

Read-Setting -Path $BotEnv -Key "ANTHROPIC_API_KEY" -Secret `
    -Question "What's your Anthropic API key? (Claude writes the replies)" `
    -Where "console.anthropic.com > API keys" `
    -Looks "an Anthropic key (they start with sk-ant-)" -Pattern "^sk-ant-" | Out-Null

Read-Setting -Path $BotEnv -Key "GEMINI_API_KEY" -Secret -Optional `
    -Question "What's your Gemini API key? Optional: it turns on moderation." `
    -Where "aistudio.google.com/apikey" `
    -Looks "a Gemini key (they start with AIza)" -Pattern "^AIza" | Out-Null

$port = Get-EnvValue $BotEnv "DASHBOARD_PORT"
if (-not $port) { $port = "8080" }
$hasDashboard = [bool](Get-EnvValue $BotEnv "DISCORD_CLIENT_SECRET")
Write-Host ""
if ($hasDashboard -or (Read-YesNo "Set up the dashboard? It's a control panel at http://localhost:$port")) {
    Write-Host "  In the Developer Portal, open your app > OAuth2 and add this under Redirects:"
    Write-Host "  http://localhost:$port/auth/callback" -ForegroundColor Green
    Read-Setting -Path $BotEnv -Key "DISCORD_CLIENT_SECRET" -Secret `
        -Question "What's your app's Client Secret?" `
        -Where "Same OAuth2 page > Client Secret > Reset Secret" | Out-Null
    Read-Setting -Path $BotEnv -Key "DASHBOARD_OWNER_ID" `
        -Question "What's your own Discord user ID? Only this account can log in." `
        -Where "Discord settings > Advanced > Developer Mode on, then right-click yourself > Copy User ID" `
        -Looks "a user ID (only numbers)" -Pattern "^\d{15,25}$" | Out-Null
}

Read-Setting -Path $VoiceEnv -Key "DEV_GUILD_ID" -Optional `
    -Question "Which server should get /joincall right away? Optional: without it, it can take an hour to show up." `
    -Where "Right-click the server's icon > Copy Server ID (needs Developer Mode)" `
    -Looks "a server ID (only numbers)" -Pattern "^\d{15,25}$" | Out-Null
if (-not (Get-EnvValue $VoiceEnv "REDIS_URL")) { Set-EnvValue $VoiceEnv "REDIS_URL" "redis://localhost:6379" }

Write-Host ""
Write-Host "Raid detection can watch who joins and ban waves of fake accounts."
Write-Host "It needs Server Members Intent turned on first (Developer Portal > your app > Bot)."
Write-Host "If it's on here but off there, the bot can't log in."
$members = Read-YesNo "Turn on raid detection from joins?"
Set-EnvValue $BotEnv "MEMBERS_INTENT" $(if ($members) { "true" } else { "false" })

Write-Host ""
Write-Host "One more thing in the Developer Portal: your app > Bot > turn on Message Content Intent." -ForegroundColor Green
Write-Host "Without it the bot can't read messages."


# --- Start -------------------------------------------------------------------

Write-Step "Done"
$stillMissing = @($Tools | Where-Object { -not (& $_.Test) } | ForEach-Object { $_.Name })
if ($NeedsRestart) {
    Write-Host "WSL was installed. Restart your computer, open Ubuntu from the Start menu once to"
    Write-Host "pick a username and password, then run onboarding.bat again to finish."
} elseif ($stillMissing) {
    Write-Host "Still missing: $($stillMissing -join ', ')." -ForegroundColor Yellow
    Write-Host "If something was just installed, close this window and run onboarding.bat again."
} elseif (Read-YesNo "Start Idiot now (Redis, the bot and the voice bridge)?") {
    & (Join-Path $Root "start.bat")
    if (Get-EnvValue $BotEnv "DISCORD_CLIENT_SECRET") {
        Write-Host "The dashboard will be at http://localhost:$port once the bot has logged in."
    }
} else {
    Write-Host "Run start.bat whenever you want to start Idiot."
}

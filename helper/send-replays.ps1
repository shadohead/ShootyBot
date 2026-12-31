<#
Sends the replays you download in Valorant to the computer that runs ShootyBot, which
then shows the match as it really was. "python3 replay_inbox.py" on that computer says
how to start this one.

It only ever reads the game's folder of replays, and only talks to the address in -To.
What it sent already is in sent.txt beside this script, and what it did in log.txt. Works
with the PowerShell that Windows comes with.

  -Install   let it run without a window from now on, also after the next sign-in
  -Remove    undo that, from the next sign-in on
  -Once      look once instead of watching
#>
param(
    [string]$To,
    [string]$Token,
    [string]$Folder = (Join-Path $env:LOCALAPPDATA 'VALORANT\Saved\Demos'),
    [int]$EverySeconds = 15,
    [switch]$Install,
    [switch]$Remove,
    [switch]$Once
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'        # drawing it makes an upload many times slower
$RetryUnread = [TimeSpan]::FromHours(20)        # ShootyBot may have learned a new version of the game
$TooOld = [TimeSpan]::FromDays(30)

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Sent = Join-Path $Here 'sent.txt'
$Log = Join-Path $Here 'log.txt'

function Say($text) {
    $line = '{0:yyyy-MM-dd HH:mm} {1}' -f (Get-Date), $text
    Write-Host $line
    try { Add-Content -LiteralPath $Log -Value $line -Encoding UTF8 } catch { }
}

function Shortcut { Join-Path ([Environment]::GetFolderPath('Startup')) 'ShootyBot replays.lnk' }

# What became of each file: "name|length" -> "done" or when it could not be read.
function Read-Sent {
    $known = @{}
    if (Test-Path -LiteralPath $Sent) {
        foreach ($line in Get-Content -LiteralPath $Sent -Encoding UTF8) {
            $name, $length, $what = $line -split '\|', 3
            if ($what) { $known["$name|$length"] = $what }
        }
    }
    $known
}

function Test-Finished($file) {
    # The game keeps a file open for as long as it writes to it.
    try {
        $open = [IO.File]::Open($file.FullName, 'Open', 'Read', 'None')
        $open.Close()
        $true
    } catch { $false }
}

# The number a failed request was answered with, or 0 without any answer.
function Get-Status($problem) {
    if ($problem.Exception.Response) { [int]$problem.Exception.Response.StatusCode } else { 0 }
}

function Test-Bot {
    try {
        $null = Invoke-WebRequest -UseBasicParsing -Uri "$To/hello" -Headers @{ Authorization = "Bearer $Token" } -TimeoutSec 20
        $true
    } catch {
        if ((Get-Status $_) -eq 401) { Say 'ShootyBot has another token by now. Run "python3 replay_inbox.py" there again.' }
        else { Say "ShootyBot does not answer at ${To}: $($_.Exception.Message)" }
        $false
    }
}

function Send-Replay($file) {
    try {
        $answer = Invoke-WebRequest -UseBasicParsing -Uri "$To/replay" -Method Put -InFile $file.FullName `
            -ContentType 'application/octet-stream' -Headers @{ Authorization = "Bearer $Token" } -TimeoutSec 900
        Say "Sent $($file.Name): match $($answer.Content)"
        return 'done'
    } catch {
        if ((Get-Status $_) -in 413, 422) {
            Say "ShootyBot can't read $($file.Name) yet, trying again tomorrow"
            return (Get-Date).ToUniversalTime().ToString('o')
        }
        throw "could not send $($file.Name): $($_.Exception.Message)"
    }
}

function Send-New {
    if (-not (Test-Path -LiteralPath $Folder)) { return }
    $known = Read-Sent
    $files = Get-ChildItem -LiteralPath $Folder -Filter '*.vrf' -File |
        Where-Object { $_.Length -gt 0 -and (Get-Date) - $_.LastWriteTime -lt $TooOld } | Sort-Object LastWriteTime
    foreach ($file in $files) {
        $key = "$($file.Name)|$($file.Length)"
        $before = $known[$key]
        if ($before -eq 'done') { continue }
        if ($before) {
            $tried = [DateTime]::Parse($before, $null, [Globalization.DateTimeStyles]::RoundtripKind)
            if ((Get-Date).ToUniversalTime() - $tried -lt $RetryUnread) { continue }
        }
        if (-not (Test-Finished $file)) { continue }
        $what = Send-Replay $file
        Add-Content -LiteralPath $Sent -Value "$key|$what" -Encoding UTF8
    }
}

if ($Remove) {
    if (Test-Path -LiteralPath (Shortcut)) { Remove-Item -LiteralPath (Shortcut) }
    Say 'It no longer starts by itself.'
    exit
}
if (-not $To -or -not $Token) { throw 'It needs -To and -Token. "python3 replay_inbox.py" on the other computer says both.' }
if ($Install) {
    if (-not (Test-Bot)) { exit 1 }
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Shortcut))
    $link.TargetPath = Join-Path $PSHOME 'powershell.exe'
    $link.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$($MyInvocation.MyCommand.Path)`" -To `"$To`" -Token `"$Token`""
    $link.WindowStyle = 7
    $link.Save()
    Start-Process -FilePath (Shortcut)
    Say 'Done. Download the replay of a match in Valorant, and it goes to ShootyBot. You can close this window.'
    exit
}

# Two at a time would send everything twice.
$only = New-Object Threading.Mutex($false, 'ShootyBotReplays')
if (-not $Once -and -not $only.WaitOne(0)) {
    Say 'It is running already.'
    exit
}
Say "Watching $Folder. Download a match's replay in Valorant, and it goes to ShootyBot."
while ($true) {
    $wait = $EverySeconds
    try { Send-New } catch {
        Say "Trying again in ten minutes: $($_.Exception.Message)"
        $wait = 600
    }
    if ($Once) { break }
    Start-Sleep -Seconds $wait
}

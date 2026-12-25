# ASCII-only. PowerShell 5.1 on Chinese Windows reads UTF-8 without BOM as GBK.
# Registers two weekday tasks (Mon-Fri): 08:25 morning, 20:25 night.
# The script itself retries every 10 minutes until 09:00 / 21:00, so the task limit must cover that.
#   powershell -ExecutionPolicy Bypass -File .\register_task.ps1

$ErrorActionPreference = 'Continue'

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$morningBat = Join-Path $scriptDir 'run_morning.bat'
$nightBat = Join-Path $scriptDir 'run_night.bat'

if (-not (Test-Path $morningBat)) {
    Write-Host "[FATAL] run_morning.bat not found: $morningBat"
    exit 1
}
if (-not (Test-Path $nightBat)) {
    Write-Host "[FATAL] run_night.bat not found: $nightBat"
    exit 1
}

Write-Host "[*] Workdir : $scriptDir"
Write-Host "[*] User    : $env:USERDOMAIN\$env:USERNAME"

function Test-TaskExists([string]$name) {
    $t = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($t) { return $true }
    cmd /c "schtasks /Query /TN `"$name`" >nul 2>nul"
    return ($LASTEXITCODE -eq 0)
}

function Remove-TaskIfExists([string]$name) {
    if (-not (Test-TaskExists $name)) {
        Write-Host "[--] No old task $name"
        return
    }
    $old = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($old) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    }
    cmd /c "schtasks /Delete /TN `"$name`" /F >nul 2>nul"
    if (Test-TaskExists $name) {
        Write-Host "[WARN] Could not remove $name"
    }
    else {
        Write-Host "[OK] Removed old task $name"
    }
}

function Register-One([string]$name, [string]$bat, [string]$at, [string]$desc) {
    Write-Host ""
    Write-Host "[*] Task $name at $at"
    if (Test-TaskExists $name) {
        Write-Host "[!] $name already exists, replacing"
        Remove-TaskIfExists $name
    }

    $ok = $false
    try {
        if (Get-Command New-ScheduledTaskAction -ErrorAction SilentlyContinue) {
            $action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $scriptDir
            $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $at
            try {
                $settings = New-ScheduledTaskSettingsSet `
                    -AllowStartIfOnBatteries `
                    -DontStopIfGoingOnBatteries `
                    -StartWhenAvailable `
                    -WakeToRun `
                    -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
                    -MultipleInstances IgnoreNew
            }
            catch {
                $settings = New-ScheduledTaskSettingsSet `
                    -StartWhenAvailable `
                    -ExecutionTimeLimit (New-TimeSpan -Hours 2)
            }
            $principal = New-ScheduledTaskPrincipal `
                -UserId "$env:USERDOMAIN\$env:USERNAME" `
                -LogonType Interactive `
                -RunLevel Limited
            Register-ScheduledTask `
                -TaskName $name `
                -Action $action `
                -Trigger $trigger `
                -Settings $settings `
                -Principal $principal `
                -Description $desc | Out-Null
            $ok = $true
            Write-Host "[OK] Created $name (ScheduledTask cmdlets)"
        }
        else {
            throw "ScheduledTask cmdlets not available"
        }
    }
    catch {
        Write-Host "[!] Register-ScheduledTask failed: $($_.Exception.Message)"
        Write-Host "[!] Falling back to schtasks"
        $tr = '"' + $bat + '"'
        cmd /c "schtasks /Create /F /TN `"$name`" /TR $tr /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST $at /IT /RL LIMITED"
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[FATAL] schtasks /Create failed for $name, exit $LASTEXITCODE"
            return $false
        }
        $ok = $true
        Write-Host "[OK] Created $name (schtasks)"
    }

    if (-not (Test-TaskExists $name)) {
        Write-Host "[FATAL] $name is still missing after register"
        return $false
    }
    return $ok
}

$a = Register-One 'JinceAIScrapeMorning' $morningBat '08:25' 'Jince AI youxuan morning scrape 08:25, retry until 09:00'
$b = Register-One 'JinceAIScrapeNight' $nightBat '20:25' 'Jince AI youxuan night scrape 20:25, retry until 21:00'

if (-not $a -or -not $b) {
    exit 1
}

Write-Host ""
Write-Host "[OK] Both tasks registered"
Write-Host "[OK] Open taskschd.msc -> Task Scheduler Library (root)"
Write-Host "[OK] Names: JinceAIScrapeMorning  JinceAIScrapeNight"
Write-Host "[TIP] Refresh with F5"
Write-Host "[TIP] Test: schtasks /Run /TN JinceAIScrapeMorning"
exit 0

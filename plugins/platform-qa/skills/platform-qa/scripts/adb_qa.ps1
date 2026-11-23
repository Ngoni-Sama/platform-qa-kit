# adb_qa.ps1 - drive an Android app on an emulator (BlueStacks, LDPlayer, Nox, Android Studio AVD)
# or a USB device for platform-qa. Windows PowerShell 5.1+. ASCII only on purpose (see pitfalls.md).
#
#   .\adb_qa.ps1 init -Out <qa-folder> [-Package com.example.app] [-Device emulator-5554]
#   .\adb_qa.ps1 devices | packages | info | launch | top
#   .\adb_qa.ps1 shot <name>          screenshot -> <qa>\shots\<name>.png
#   .\adb_qa.ps1 ui <name>            UI tree -> <qa>\ui\<name>.xml, prints a readable outline
#   .\adb_qa.ps1 find "<text>"        bounds + centre of nodes whose text/description contains <text>
#   .\adb_qa.ps1 tap <x,y> | text "<string>" | key <code> | swipe "<x1 y1 x2 y2 ms>"
#   .\adb_qa.ps1 logclear | logerr     app-relevant warnings/errors from logcat (noise filtered)
#   .\adb_qa.ps1 recstart <name> | recstop <name>   device screen recording -> <qa>\videos\<name>.mp4
#
# After every tap/key, the script prints the foreground app and warns if it is not the app under test.
param([Parameter(Position = 0)][string]$Cmd, [Parameter(Position = 1)][string]$Arg = "",
      [string]$Out = "", [string]$Package = "", [string]$Device = "")

$cfgDir = Join-Path $env:LOCALAPPDATA "platform-qa"
$cfgFile = Join-Path $cfgDir "adb_qa.json"

function Find-Adb {
  $c = Get-Command adb -ErrorAction SilentlyContinue
  if ($c) { return $c.Source }
  $cands = @(
    "$env:ProgramFiles\BlueStacks_nxt\HD-Adb.exe", "$env:ProgramFiles\BlueStacks\HD-Adb.exe",
    "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe", "$env:ANDROID_HOME\platform-tools\adb.exe",
    "C:\LDPlayer\LDPlayer9\adb.exe", "C:\LDPlayer\LDPlayer4.0\adb.exe",
    "${env:ProgramFiles(x86)}\Nox\bin\nox_adb.exe", "$env:ProgramFiles\Nox\bin\nox_adb.exe")
  foreach ($p in $cands) { if ($p -and (Test-Path $p)) { return $p } }
  throw "adb not found. Install Android platform-tools or point PATH at your emulator's adb."
}

function Get-Cfg {
  if (Test-Path $cfgFile) { return Get-Content $cfgFile -Raw | ConvertFrom-Json }
  throw "Run: adb_qa.ps1 init -Out <qa-folder> [-Package <id>] first."
}

function Invoke-Adb([string[]]$a) { & $script:adb -s $script:dev @a }

function Get-Top {
  $line = (Invoke-Adb @("shell", "dumpsys activity activities | grep -m1 mResumedActivity")) -join ""
  if ($line -match 'u0 ([^/ ]+)/') { return $Matches[1] }
  return "?"
}

function Assert-App {
  Start-Sleep -Milliseconds 600
  $top = Get-Top
  if ($cfg.package -and $top -ne $cfg.package) { "!! foreground is $top, not $($cfg.package) - stop and recover before the next step" }
}

if ($Cmd -eq "init") {
  if (-not $Out) { throw "init needs -Out <qa-folder>" }
  $adbPath = Find-Adb
  if (-not $Device) {
    & $adbPath start-server 2>$null | Out-Null
    $Device = (& $adbPath devices | Select-String "\tdevice$" | Select-Object -First 1).Line -replace "\s.*", ""
    if (-not $Device) { throw "No device. Start the emulator; for BlueStacks enable Settings > Advanced > Android Debug Bridge." }
  }
  New-Item -ItemType Directory -Force $cfgDir, "$Out\shots", "$Out\ui", "$Out\videos" | Out-Null
  $o = [ordered]@{ adb = $adbPath; device = $Device; out = (Resolve-Path $Out).Path; package = $Package }
  $o | ConvertTo-Json | Set-Content -Encoding ASCII $cfgFile
  "adb    = $adbPath"; "device = $Device"; "out    = $($o.out)"; "package= $Package"
  return
}

$cfg = Get-Cfg
$script:adb = $cfg.adb; $script:dev = $cfg.device; $qa = $cfg.out

switch ($Cmd) {
  "devices"  { & $script:adb devices -l }
  "packages" { Invoke-Adb @("shell", "pm list packages -3") }
  "info" {
    Invoke-Adb @("shell", "dumpsys package $($cfg.package) | grep -E 'versionName|versionCode|targetSdk|firstInstallTime|granted=true'")
    Invoke-Adb @("shell", "getprop ro.build.version.release; wm size; getprop persist.sys.timezone; date")
  }
  "launch"   { Invoke-Adb @("shell", "monkey -p $($cfg.package) -c android.intent.category.LAUNCHER 1") | Out-Null; Start-Sleep 4; "foreground: $(Get-Top)" }
  "top"      { Get-Top }
  "shot" {
    Invoke-Adb @("shell", "screencap -p /sdcard/qa_shot.png") | Out-Null
    Invoke-Adb @("pull", "/sdcard/qa_shot.png", "$qa\shots\$Arg.png") 2>$null | Out-Null
    "$qa\shots\$Arg.png"
  }
  "ui" {
    Invoke-Adb @("shell", "uiautomator dump /sdcard/qa_ui.xml") | Out-Null
    Invoke-Adb @("pull", "/sdcard/qa_ui.xml", "$qa\ui\$Arg.xml") 2>$null | Out-Null
    [xml]$x = [IO.File]::ReadAllText("$qa\ui\$Arg.xml", [Text.Encoding]::UTF8)
    foreach ($n in $x.SelectNodes("//node")) {
      $t = ($n.text -replace '[^\x20-\x7E]', '').Trim()
      $d = ($n.'content-desc' -replace '[^\x20-\x7E]', '').Trim(', ')
      if ($n.clickable -eq 'true' -or $n.class -match 'EditText|CheckBox|Switch') {
        $label = (($d, $t) | Where-Object { $_ }) -join ' '
        if (-not $label) { $label = "(NO LABEL)" }
        "[{0}] {1} {2}" -f $n.class.Split('.')[-1], $label, $n.bounds
      } elseif ($t -match '[A-Za-z0-9]') { "  $t" }
    }
  }
  "find" {
    $f = Get-ChildItem "$qa\ui\*.xml" | Sort-Object LastWriteTime | Select-Object -Last 1
    [xml]$x = [IO.File]::ReadAllText($f.FullName, [Text.Encoding]::UTF8)
    foreach ($n in $x.SelectNodes("//node")) {
      if ("$($n.text) $($n.'content-desc')" -like "*$Arg*" -and $n.bounds -match '\[(\d+),(\d+)\]\[(\d+),(\d+)\]') {
        $cx = [int](([int]$Matches[1] + [int]$Matches[3]) / 2); $cy = [int](([int]$Matches[2] + [int]$Matches[4]) / 2)
        "{0} | {1} | tap {2},{3} | clickable={4}" -f ($n.text + $n.'content-desc'), $n.bounds, $cx, $cy, $n.clickable
      }
    }
  }
  "tap"   { $p = $Arg.Split(','); Invoke-Adb @("shell", "input tap $($p[0]) $($p[1])"); Assert-App }
  "text"  { Invoke-Adb @("shell", "input text '$($Arg -replace "'", '' -replace ' ', '%s')'") }
  "key"   { Invoke-Adb @("shell", "input keyevent $Arg"); Assert-App }
  "swipe" { Invoke-Adb @("shell", "input swipe $Arg"); Assert-App }
  "logclear" { Invoke-Adb @("logcat", "-c") }
  "logerr" {
    $appPid = ((Invoke-Adb @("shell", "pidof $($cfg.package)")) -join "").Trim()
    "pid=$appPid"
    Invoke-Adb @("logcat", "-d", "-v", "brief", "*:W") |
      Where-Object { $_ -match "ReactNativeJS|AndroidRuntime|FATAL|okhttp|Expo|Flutter|chromium|\($appPid\)" } |
      Where-Object { $_ -notmatch "ViewManagerPropertyUpdater|Unknown chunk type|unimplemented OpenGL|EGL_BAD_MATCH|EGL_SWAP_BEHAVIOR|BridgelessReact|onHost" } |
      Select-Object -Last 60
  }
  "recstart" {
    # screenrecord stops by itself at 180 s; keep sections shorter (170 s cap here) or split them.
    Start-Process -WindowStyle Hidden $script:adb -ArgumentList "-s $($script:dev) shell screenrecord --time-limit 170 --bit-rate 4000000 /sdcard/qa_$Arg.mp4"
    "recording $Arg (max 170 s)"
  }
  "recstop" {
    Invoke-Adb @("shell", "pkill -INT screenrecord") | Out-Null
    Start-Sleep 2
    Invoke-Adb @("pull", "/sdcard/qa_$Arg.mp4", "$qa\videos\$Arg.mp4") 2>$null | Out-Null
    Invoke-Adb @("shell", "rm /sdcard/qa_$Arg.mp4") | Out-Null
    $f = Get-Item "$qa\videos\$Arg.mp4" -ErrorAction SilentlyContinue
    if ($f) { "{0} {1} KB" -f $f.FullName, [math]::Round($f.Length / 1KB) } else { "no video pulled" }
  }
  default { Get-Content $PSCommandPath -TotalCount 15 }
}

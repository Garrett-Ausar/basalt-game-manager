# detect-game.ps1 - fullscreen foreground check, prints one JSON line
#   full: foreground window covers >= 95% of the screen
#   proc: foreground process name (no .exe)
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class SC {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L,T,R,B; }
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);
}
"@

$h = [SC]::GetForegroundWindow()
$r = New-Object SC+RECT
[void][SC]::GetWindowRect($h, [ref]$r)
$procId = 0
[void][SC]::GetWindowThreadProcessId($h, [ref]$procId)
$p = Get-Process -Id $procId -ErrorAction SilentlyContinue
$w = $r.R - $r.L
$ht = $r.B - $r.T
$sw = [SC]::GetSystemMetrics(0)
$sh = [SC]::GetSystemMetrics(1)
$full = ($w -ge [math]::Round($sw * 0.95)) -and ($ht -ge [math]::Round($sh * 0.95))
$name = ""
if ($p) { $name = $p.ProcessName }
@{full=$full; proc=$name; w=$w; h=$ht; sw=$sw; sh=$sh} | ConvertTo-Json -Compress

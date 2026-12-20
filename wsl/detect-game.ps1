# detect-game.ps1 - foreground window probe (monitor-aware + window class)
#   full: window covers >= 95% of ITS monitor (MonitorFromWindow, not primary screen)
#   proc: foreground process name; cls: window class
Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class SC {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L,T,R,B; }
  [StructLayout(LayoutKind.Sequential)] public struct MONITORINFO { public uint cbSize; public RECT rcMonitor; public RECT rcWork; public uint dwFlags; }
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern IntPtr MonitorFromWindow(IntPtr h, uint flags);
  [DllImport("user32.dll")] public static extern bool GetMonitorInfoW(IntPtr m, ref MONITORINFO mi);
  [DllImport("user32.dll")] public static extern int GetClassNameW(IntPtr h, StringBuilder sb, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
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
$mon = [SC]::MonitorFromWindow($h, 2)
$mi = New-Object SC+MONITORINFO
$mi.cbSize = [uint32][System.Runtime.InteropServices.Marshal]::SizeOf($mi)
[void][SC]::GetMonitorInfoW($mon, [ref]$mi)
$mw = $mi.rcMonitor.R - $mi.rcMonitor.L
$mh = $mi.rcMonitor.B - $mi.rcMonitor.T
$full = ($mw -gt 0 -and $mh -gt 0 -and $w -ge [math]::Round($mw * 0.95) -and $ht -ge [math]::Round($mh * 0.95))
$sb = New-Object System.Text.StringBuilder 256
[void][SC]::GetClassNameW($h, $sb, 256)
$name = ""
if ($p) { $name = $p.ProcessName }
@{full=$full; proc=$name; cls=$sb.ToString(); w=$w; h=$ht; sw=$mw; sh=$mh; vis=[SC]::IsWindowVisible($h); icon=[SC]::IsIconic($h)} | ConvertTo-Json -Compress

param(
    [Parameter(Mandatory=$true)][string]$Action,
    [string]$Target = "",
    [string]$TextFile = ""
)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Win32Focus {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}
"@

$root = [System.Windows.Automation.AutomationElement]::RootElement
$top = $root.FindAll([System.Windows.Automation.TreeScope]::Children,
    [System.Windows.Automation.Condition]::TrueCondition)
$win = $null
foreach ($w in $top) {
    try { $n=$w.Current.Name; $cn=$w.Current.ClassName; if ($n -match ' - 豆包$' -and $cn -eq 'Chrome_WidgetWin_1') { $win = $w; break } } catch {}
}
if (-not $win) { Write-Output "ERROR no doubao window"; exit 3 }

function Get-Conversations($w) {
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)
    $list = @()
    foreach ($e in $all) {
        try {
            $aid = $e.Current.AutomationId
            if ($aid -like 'conversation_*') {
                $nm = $e.Current.Name -replace ' 归档对话 更多$','' -replace ' 更多$',''
                $ip = $null
                $canInvoke = $e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$ip)
                $list += [pscustomobject]@{ aid=$aid; name=$nm; el=$e; canInvoke=$canInvoke }
            }
        } catch {}
    }
    return $list
}
function Focus-Window($w) {
    try {
        $h = [IntPtr]$w.Current.NativeWindowHandle
        if ($h -ne [IntPtr]::Zero) {
            [Win32Focus]::ShowWindow($h, 9) | Out-Null   # SW_RESTORE
            [Win32Focus]::SetForegroundWindow($h) | Out-Null
            Start-Sleep -Milliseconds 300
        }
    } catch {}
}
function Get-InputBox($w) {
    # 切换会话后 UIA 树会重建，输入框可能短暂消失；重试若干次
    for ($try = 0; $try -lt 12; $try++) {
        $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants,
            [System.Windows.Automation.Condition]::TrueCondition)
        foreach ($e in $all) {
            try {
                $cn = $e.Current.ClassName
                $ct = $e.Current.ControlType.ProgrammaticName
                if ($cn -eq 'tiptap ProseMirror' -or $cn -like '*ProseMirror*' -or
                    ($cn -like '*tiptap*') -or ($ct -eq 'ControlType.Edit' -and $e.Current.IsEnabled)) {
                    return $e
                }
            } catch {}
        }
        Start-Sleep -Milliseconds 500
    }
    return $null
}
function Find-DoubaoWindow() {
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $top = $root.FindAll([System.Windows.Automation.TreeScope]::Children,
        [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($w in $top) {
        try {
            $n = $w.Current.Name; $cn = $w.Current.ClassName
            if ($n -match ' - ' + [char]0x8C46 + [char]0x5305 + '$' -and $cn -eq 'Chrome_WidgetWin_1') { return $w }
        } catch {}
    }
    return $null
}
function Switch-To($c) {
    # Electron 列表项：先滚动到可见，再聚焦 + 回车，最后才用 Invoke 兜底
    try {
        $sp = $null
        if ($c.el.TryGetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern, [ref]$sp)) {
            $sp.ScrollIntoView(); Start-Sleep -Milliseconds 200
        }
    } catch {}
    try {
        $c.el.SetFocus(); Start-Sleep -Milliseconds 250
        [System.Windows.Forms.SendKeys]::SendWait("{ENTER}"); Start-Sleep -Milliseconds 800
        # 验证标题是否切到目标会话
        $w2 = Find-DoubaoWindow
        if ($w2 -and $w2.Current.Name -like ('*' + $c.name + '*')) { return 'focus-enter' }
    } catch {}
    $ip = $null
    if ($c.el.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$ip)) {
        $ip.Invoke(); Start-Sleep -Milliseconds 800
        return 'invoke'
    }
    return 'failed'
}

switch ($Action) {
    'list' {
        $list = Get-Conversations $win
        Write-Output ("COUNT {0}" -f $list.Count)
        foreach ($c in $list) {
            Write-Output ("{0}`t{1}`tinvoke={2}" -f $c.aid, $c.name, $c.canInvoke)
        }
    }
    'switch' {
        $list = Get-Conversations $win
        $found = $null
        foreach ($c in $list) { if ($c.aid -eq $Target -or $c.name -eq $Target) { $found=$c; break } }
        if (-not $found) { Write-Output "ERROR conversation not found: $Target"; exit 4 }
        $how = Switch-To $found
        Write-Output ("SWITCHED [{0}] {1}" -f $how, $found.name)
    }
    'send' {
        # 切换会话 -> 清空输入框 -> 粘贴文本 -> 回车真正发送。文本从 UTF-8 文件读，避免参数编码问题
        if (-not $TextFile -or -not (Test-Path $TextFile)) { Write-Output "ERROR missing TextFile"; exit 6 }
        $text = [IO.File]::ReadAllText($TextFile, [System.Text.Encoding]::UTF8)
        if (-not $text) { Write-Output "ERROR empty text"; exit 7 }
        $list = Get-Conversations $win
        $found = $null
        foreach ($c in $list) { if ($c.aid -eq $Target -or $c.name -eq $Target) { $found=$c; break } }
        if (-not $found) { Write-Output "ERROR conversation not found: $Target"; exit 4 }
        $how = Switch-To $found
        # 切换后重新抓窗口引用（InvokePattern 可能重建 UIA 树）
        $win = Find-DoubaoWindow
        if (-not $win) { Write-Output "ERROR window lost after switch"; exit 5 }
        $box = Get-InputBox $win
        if (-not $box) { Write-Output "ERROR no inputbox after switch (retried 6s)"; exit 5 }
        Focus-Window $win
        $box.SetFocus()
        Start-Sleep -Milliseconds 250
        # 清空输入框里残留的旧文字（多次测试会叠加），再粘贴新指令
        [System.Windows.Forms.SendKeys]::SendWait("^a")
        Start-Sleep -Milliseconds 150
        [System.Windows.Forms.SendKeys]::SendWait("{DEL}")
        Start-Sleep -Milliseconds 200
        Set-Clipboard -Value $text
        Start-Sleep -Milliseconds 200
        [System.Windows.Forms.SendKeys]::SendWait("^v")
        Start-Sleep -Milliseconds 400
        # 用 TextPattern 回读校验粘贴是否成功（tiptap 编辑器不支持 ValuePattern）
        $tp = $null
        $got = ''
        if ($box.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp)) {
            $got = $tp.DocumentRange.GetText(-1)
        }
        if (-not $got.Contains($text)) {
            Write-Output ("ERROR paste verify failed, got=[{0}]" -f $got.Substring(0, [Math]::Min(80, $got.Length)))
            exit 8
        }
        # 回车真正发送指令给豆包
        [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
        Start-Sleep -Milliseconds 1500
        # 发送成功后输入框会被清空；回读确认（重新抓 box，发送后 DOM 可能重建）
        $box2 = Get-InputBox $win
        $got2 = ''
        $tp2 = $null
        if ($box2 -and $box2.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp2)) {
            $got2 = $tp2.DocumentRange.GetText(-1)
        }
        if ($got2.Contains($text)) {
            Write-Output "ERROR enter sent but input still contains text, please check manually"
            exit 9
        }
        Write-Output ("SENT_OK [{0}] conv={1} chars={2} (submitted to doubao)" -f $how, $found.name, $text.Length)
    }
    default { Write-Output "ERROR unknown action $Action"; exit 2 }
}

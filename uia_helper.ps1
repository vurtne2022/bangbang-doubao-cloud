param(
    [Parameter(Mandatory=$true)][string]$Action,
    [string]$Text = ""
)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms

function Get-DoubaoWindow {
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $top = $root.FindAll([System.Windows.Automation.TreeScope]::Children,
        [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($w in $top) {
        try { $n=$w.Current.Name; $cn=$w.Current.ClassName; if ($n -match ' - 豆包$' -and $cn -eq 'Chrome_WidgetWin_1') { return $w } } catch {}
    }
    return $null
}

function Get-InputBox($w) {
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
        try {
            if ($e.Current.ClassName -eq 'tiptap ProseMirror') { return $e }
        } catch {}
    }
    return $null
}

function Get-Document($w) {
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
        try {
            if ($e.Current.ControlType.ProgrammaticName -eq 'ControlType.Document' -and $e.Current.AutomationId -eq 'RootWebArea') { return $e }
        } catch {}
    }
    return $null
}

$w = Get-DoubaoWindow
if (-not $w) { Write-Output "ERROR no doubao window"; exit 3 }

switch ($Action) {
    'probe' {
        $box = Get-InputBox $w
        $doc = Get-Document $w
        Write-Output ("WINDOW name='{0}' pid={1}" -f $w.Current.Name, $w.Current.ProcessId)
        if ($box) {
            $r = $box.Current.BoundingRectangle
            Write-Output ("INPUTBOX found cls='{0}' rect=({1},{2},{3},{4})" -f $box.Current.ClassName,[int]$r.X,[int]$r.Y,[int]$r.Width,[int]$r.Height)
        } else { Write-Output "INPUTBOX not found" }
        if ($doc) {
            $tp = $null
            $ok = $doc.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp)
            Write-Output ("DOCUMENT found textpattern={0}" -f $ok)
        } else { Write-Output "DOCUMENT not found" }
    }
    'read' {
        $doc = Get-Document $w
        if (-not $doc) { Write-Output "ERROR no document"; exit 4 }
        $tp = $null
        if (-not $doc.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp)) {
            Write-Output "ERROR no textpattern"; exit 5
        }
        $txt = $tp.DocumentRange.GetText(-1)
        Write-Output $txt
    }
    'type' {
        $box = Get-InputBox $w
        if (-not $box) { Write-Output "ERROR no inputbox"; exit 4 }
        try {
            $box.SetFocus()
            Start-Sleep -Milliseconds 300
            Set-Clipboard -Value $Text
            Start-Sleep -Milliseconds 200
            [System.Windows.Forms.SendKeys]::SendWait("^v")
            Start-Sleep -Milliseconds 300
            Write-Output "TYPED_OK via UIA SetFocus + clipboard"
        } catch {
            Write-Output ("ERROR type failed: {0}" -f $_.Exception.Message)
            exit 6
        }
    }
    default { Write-Output "ERROR unknown action $Action"; exit 2 }
}

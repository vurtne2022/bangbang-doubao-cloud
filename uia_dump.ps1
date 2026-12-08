param([string]$Match = [string]::Empty, [string]$Out = [string]::Empty)
$sb = New-Object System.Text.StringBuilder
function Emit($line){ [void]$sb.AppendLine($line) }
$OutputEncoding = [Console]::OutputEncoding
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::RootElement
$top = $root.FindAll([System.Windows.Automation.TreeScope]::Children,
    [System.Windows.Automation.Condition]::TrueCondition)
$win = $null
foreach ($w in $top) {
    try {
        $n = $w.Current.Name
        # 只认中文"豆包"，避免 doubao-bridge 这类拼音路径被大小写不敏感匹配
        $cn=$w.Current.ClassName; if ($n -match ' - 豆包$' -and $cn -eq 'Chrome_WidgetWin_1') { $win = $w; break }
    } catch {}
}
if (-not $win) { Emit 'NO WINDOW'; [IO.File]::WriteAllText($Out, $sb.ToString(), (New-Object System.Text.UTF8Encoding($false))); exit 3 }
Emit ("WINDOW name='{0}' pid={1}" -f $win.Current.Name, $win.Current.ProcessId)
$all = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants,
    [System.Windows.Automation.Condition]::TrueCondition)
Emit ("TOTAL {0}" -f $all.Count)
$i = 0
foreach ($e in $all) {
    try {
        $ct = $e.Current.ControlType.ProgrammaticName
        $nm = $e.Current.Name
        $cn = $e.Current.ClassName
        $aid = $e.Current.AutomationId
        $r = $e.Current.BoundingRectangle
        $line = ("{0,4}|{1}|{2}|cls={3}|aid={4}|rect={5},{6},{7},{8}" -f $i, $ct, $nm, $cn, $aid, [int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height)
        if (-not $Match -or $line -match $Match) { Emit $line }
    } catch {}
    $i++
}

[IO.File]::WriteAllText($Out, $sb.ToString(), (New-Object System.Text.UTF8Encoding($false)))

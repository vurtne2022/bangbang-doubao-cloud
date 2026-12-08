param([string]$Out = [string]::Empty)
$ErrorActionPreference = 'Stop'

$OutputEncoding = [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$root = [System.Windows.Automation.AutomationElement]::RootElement
$top = $root.FindAll([System.Windows.Automation.TreeScope]::Children,
    [System.Windows.Automation.Condition]::TrueCondition)
$win = $null
foreach ($w in $top) {
    try {
        if ($w.Current.Name -match ' - 豆包$' -and $w.Current.ClassName -eq 'Chrome_WidgetWin_1') { $win = $w; break }
    } catch {}
}
if (-not $win) { Write-Output 'ERROR no doubao window'; exit 3 }

$doc = $null
$winAll = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants,
    [System.Windows.Automation.Condition]::TrueCondition)
foreach ($e in $winAll) {
    try {
        if ($e.Current.ControlType.ProgrammaticName -eq 'ControlType.Document' -and
            $e.Current.AutomationId -eq 'RootWebArea') { $doc = $e; break }
    } catch {}
}
if (-not $doc) { Write-Output 'ERROR no document'; exit 4 }

$winName = $win.Current.Name
$sessionTitle = ($winName -replace ' - 豆包$', '').Trim()

# ---- 定位聊天滚动容器（Name=doc_editor 且不是底部输入框那个）----
$chat = $null
foreach ($e in $doc.FindAll([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)) {
    try {
        if ($e.Current.ControlType.ProgrammaticName -eq 'ControlType.Group' -and
            $e.Current.Name -eq 'doc_editor' -and
            $e.Current.AutomationId -ne 'input-engine-container') {
            $b = $e.Current.BoundingRectangle
            if ($b.Y -lt 250 -and $b.Height -gt 150) { $chat = $e; break }
        }
    } catch {}
}
if ($chat) {
    $cb = $chat.Current.BoundingRectangle
    $chatX = [double]$cb.X; $chatRight = [double]$cb.Right; $chatBottom = [double]$cb.Bottom
    $scope = $chat
} else {
    $scope = $doc
    $dr = $doc.Current.BoundingRectangle
    $chatX = [double]$dr.X; $chatRight = [double]$dr.Right - 140
    $chatBottom = [double]$dr.Bottom
}

# ---- 采集文本 ----
# 只收 Text / ListItem：Button 里是「朗读 / 免费 / 已处理 N 分 N 秒 / 附件名」等操作条，
# 都不是消息内容，直接跳掉。
$metaWords = @('朗读', '免费', '复制', '编辑', '点赞', '点踩', '重新生成', '分享', '更多',
    '引用', '运行', '侧边运行', '重试', '停止', '全屏', '复制代码', '收起', '展开', '删除')
# 豆包把执行过程（读文件、搜关键词、切云主机）也渲染成一行行小字，这些不是对话内容
$stepPatterns = @(
    '^已(读取|查找文件内容|写入文件|编辑文件|创建|删除|切换|搜索|运行|执行|开始|完成|生成|上传|下载|打开|关闭)',
    '^(查看|定位|检查|列出|阅读|抽取|查找|继续处理|正在写入|正在读取|正在搜索|正在生成)',
    '^(共用时|已处理|已完成|耗时)\s*[\d]',
    '^继续处理任务中$',
    '^占位$'
)
# 执行过程里的「小节标题」：短、没有句读标点、以动词开头（如「核对线上页面版本」「抽取应收脚本块」）
$stepTitleVerb = '^(核对|比对|排查|验证|汇总|整理|清理|编写|实现|接入|分析|确认|更新|修正|重构|导出|导入|统计|生成|读取|写入|编辑|搜索|切换)'
$items = New-Object System.Collections.ArrayList
foreach ($e in $scope.FindAll([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)) {
    try {
        $ct = $e.Current.ControlType.ProgrammaticName
        if ($ct -eq 'ControlType.Button') { continue }
        if ($ct -ne 'ControlType.Text' -and $ct -ne 'ControlType.ListItem' -and
            $ct -ne 'ControlType.Hyperlink') { continue }
        $nm = $e.Current.Name
        if ([string]::IsNullOrWhiteSpace($nm)) { continue }
        $nm = ($nm -replace '\s+', ' ').Trim()
        if ($nm -eq $sessionTitle -or $nm -eq '豆包') { continue }
        if ($nm -like 'AI 生成可能有误*' -or $nm -like 'Ctrl *') { continue }

        $isMeta = $false
        if ($metaWords -contains $nm) { $isMeta = $true }
        if ($nm -match '^(今天|昨天|前天|刚刚)\s*\d{0,2}:?\d{0,2}$') { $isMeta = $true }
        if ($nm -match '^\d{1,2}:\d{2}$') { $isMeta = $true }
        if ($nm -match '^\d{4}年\d{1,2}月\d{1,2}日') { $isMeta = $true }
        foreach ($sp in $stepPatterns) { if ($nm -match $sp) { $isMeta = $true; break } }

        $b = $e.Current.BoundingRectangle
        if ($b.Width -le 0 -or $b.Height -le 0) { continue }
        $x = [double]$b.X; $y = [double]$b.Y; $r = [double]$b.Right; $bt = [double]$b.Bottom
        if ([double]::IsInfinity($x) -or [double]::IsInfinity($y)) { continue }
        if ($x -lt ($chatX - 4) -or $r -gt ($chatRight + 4)) { continue }
        if ($y -gt $chatBottom) { continue }

        # 执行过程的小节标题：短、无句读、动词开头，且不是右侧的用户气泡
        if (-not $isMeta) {
            $isUserBubble = (($r -ge ($chatRight - 52)) -and (($r - $x) -le 340))
            if (-not $isUserBubble -and $nm.Length -le 30 -and
                $nm -notmatch '[。！？，；：]' -and $nm -match $stepTitleVerb) { $isMeta = $true }
        }
        [void]$items.Add([pscustomobject]@{
            x = $x; y = $y; r = $r; b = $bt; w = ($r - $x); h = ($bt - $y)
            t = $nm; meta = $isMeta })
    } catch {}
}

# ---- 去掉被上层容器完全覆盖的碎片 ----
# 豆包会把同一段话拆成「整段容器 + 若干内联片段」，这些片段 y 与容器相同、顺序还乱
# （粗体/代码/链接各一批），不先剔除就会读出一堆颠倒的断句。
$keep = New-Object System.Collections.ArrayList
foreach ($a in $items) {
    $covered = $false
    foreach ($b2 in $items) {
        if ([object]::ReferenceEquals($a, $b2)) { continue }
        if ($b2.x -le ($a.x + 2) -and $b2.y -le ($a.y + 2) -and
            $b2.r -ge ($a.r - 2) -and $b2.b -ge ($a.b - 2) -and
            (($b2.w * $b2.h) -gt (($a.w * $a.h) + 10))) { $covered = $true; break }
    }
    if (-not $covered) { [void]$keep.Add($a) }
}

# ---- 同一视觉行合并（y 相差 8px 内算一行）----
$sorted = @($keep | Sort-Object y, x)
$lines = New-Object System.Collections.ArrayList
$curY = $null; $curX = 0; $curR = 0; $curAllMeta = $true
$curTxt = New-Object System.Text.StringBuilder
foreach ($it in $sorted) {
    if ($null -eq $curY -or [Math]::Abs($it.y - $curY) -gt 8) {
        if ($curTxt.Length -gt 0 -or -not $curAllMeta) {
            [void]$lines.Add([pscustomobject]@{ y = $curY; x = $curX; r = $curR; meta = $curAllMeta; t = $curTxt.ToString() })
        }
        $curY = $it.y; $curX = $it.x; $curR = $it.r; $curAllMeta = $true
        $curTxt = New-Object System.Text.StringBuilder
    }
    # 元信息（时间戳/朗读/执行过程）只用来分块，不贡献正文
    if ($it.meta) { continue }
    $curAllMeta = $false
    if ($it.x -lt $curX) { $curX = $it.x }
    if ($it.r -gt $curR) { $curR = $it.r }
    $cand = $it.t
    if ($curTxt.Length -gt 0 -and $curTxt.ToString().Contains($cand)) { continue }
    if ($curTxt.Length -gt 0) {
        $lastCh = $curTxt.ToString($curTxt.Length - 1, 1)
        $firstCh = $cand.Substring(0, 1)
        if (-not ($lastCh -match '[\u4e00-\u9fff]') -and $firstCh -match '[\u4e00-\u9fff]') {
            [void]$curTxt.Append(' ')
        }
    }
    [void]$curTxt.Append($cand)
}
if ($curTxt.Length -gt 0 -or -not $curAllMeta) {
    [void]$lines.Add([pscustomobject]@{ y = $curY; x = $curX; r = $curR; meta = $curAllMeta; t = $curTxt.ToString() })
}

# ---- 按「操作条（朗读/时间）」与气泡对齐切分消息块 ----
$blocks = New-Object System.Collections.ArrayList
$bufLines = New-Object System.Collections.ArrayList
function Flush-Buf {
    if ($bufLines.Count -eq 0) { return }
    $minx = ($bufLines | ForEach-Object { $_.x } | Measure-Object -Minimum).Minimum
    $maxr = ($bufLines | ForEach-Object { $_.r } | Measure-Object -Maximum).Maximum
    $txt = (($bufLines | ForEach-Object { $_.t }) -join "`n")
    [void]$blocks.Add([pscustomobject]@{ x = $minx; r = $maxr; t = $txt })
    $script:bufLines = New-Object System.Collections.ArrayList
}
# 用户气泡：右边缘基本贴齐气泡右边界，且宽度窄（不是整段正文）
function Test-User($ln) {
    return (($ln.r -ge ($chatRight - 52)) -and (($ln.r - $ln.x) -le 340))
}
foreach ($ln in $lines) {
    if ($ln.meta) { Flush-Buf; continue }
    if ($bufLines.Count -gt 0) {
        $last = $bufLines[$bufLines.Count - 1]
        $gap = [Math]::Abs($ln.y - $last.y)
        $isRight = Test-User $ln
        $lastRight = Test-User $last
        if (($isRight -and -not $lastRight) -or ($lastRight -and -not $isRight) -or $gap -gt 90) { Flush-Buf }
    }
    [void]$bufLines.Add($ln)
}
Flush-Buf

# ---- 丢掉「猜你想问」胶囊：末尾连续多条、每行都是短问句的块 ----
$chipFrom = $blocks.Count
for ($i = $blocks.Count - 1; $i -ge 0; $i--) {
    $ls = @($blocks[$i].t -split "`n" | Where-Object { $_.Trim().Length -gt 0 })
    if ($ls.Count -lt 2) { break }
    $allQ = $true
    foreach ($s in $ls) {
        $s2 = $s.Trim()
        if (-not ($s2.Length -le 40 -and ($s2 -match '[?？]$'))) { $allQ = $false; break }
    }
    if ($allQ -and $blocks[$i].x -lt ($chatRight - 220)) { $chipFrom = $i } else { break }
}
if ($blocks.Count -gt $chipFrom) {
    while ($blocks.Count -gt $chipFrom) { $blocks.RemoveAt($blocks.Count - 1) }
}

# ---- 角色判定 ----
$messages = New-Object System.Collections.ArrayList
foreach ($b in $blocks) {
    $t = ($b.t -replace '\s+$', '').Trim()
    if ($t.Length -eq 0) { continue }
    $role = 'assistant'
    if (Test-User $b) { $role = 'user' }
    if ($messages.Count -gt 0 -and $messages[$messages.Count - 1].role -eq $role) {
        $messages[$messages.Count - 1].text = $messages[$messages.Count - 1].text + "`n" + $t
    } else {
        [void]$messages.Add([pscustomobject]@{ role = $role; text = $t })
    }
}

$result = [pscustomobject]@{
    ok = $true
    session = $sessionTitle
    count = $messages.Count
    messages = @($messages)
}
$json = $result | ConvertTo-Json -Depth 6 -Compress
if ($Out) {
    [IO.File]::WriteAllText($Out, $json, (New-Object System.Text.UTF8Encoding($false)))
    Write-Output ("OK count=" + $messages.Count)
} else {
    Write-Output $json
}

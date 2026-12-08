' 停止本机云代理：只结束命令行里包含 agent.js 的 node 进程
Set objWMIService = GetObject("winmgmts:\\.\root\cimv2")
Set colItems = objWMIService.ExecQuery("Select * From Win32_Process Where Name = 'node.exe'")
n = 0
For Each objItem In colItems
    If InStr(1, objItem.CommandLine, "agent.js", vbTextCompare) > 0 Then
        objItem.Terminate()
        n = n + 1
    End If
Next
MsgBox "已停止 " & n & " 个云代理进程", 64, "帮帮豆包"

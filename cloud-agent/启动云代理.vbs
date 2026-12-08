' 帮帮豆包 · 本机云代理启动器（隐藏黑窗，崩溃自动重启）
' 双击即可运行；关闭请到任务管理器结束 node.exe（或运行 停止云代理.vbs）
Set ws = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
nodeExe = "node.exe"
cmd = """" & nodeExe & """ """ & here & "\agent.js"""
Do
    ws.Run cmd, 0, True
    WScript.Sleep 3000
Loop

@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 帮帮豆包（云主机版）：一键启动。托盘会自动守护本机桥接服务(8787)与云代理。
start "" "D:\python\pythonw.exe" "tray_app.py"
exit

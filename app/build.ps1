# 豆包远程工作台 Android 版 —— 离线构建脚本（不依赖 Gradle，不需要联网）
# 用法：PowerShell 7 执行  pwsh -File .\build.ps1  或 Windows PowerShell 5.1 执行 .\build.ps1
# 外部命令的 stderr（如 javac 过时 API 警告）不应中断构建；后续用 $LASTEXITCODE 判定成败
$ErrorActionPreference = "Continue"

$root = $PSScriptRoot
$sdk  = "D:\Android\Sdk"
$bt   = Join-Path $sdk "build-tools\34.0.0"
$jarA = Join-Path $sdk "platforms\android-34\android.jar"
$jdk  = "C:\Program Files\Java\jdk-11.0.2"
$jbr  = "C:\Program Files\Android\Android Studio\jbr\bin\java.exe"
$javac = Join-Path $jdk "bin\javac.exe"
$jarc  = Join-Path $jdk "bin\jar.exe"
$keytool = Join-Path $jdk "bin\keytool.exe"
$sevenZ = "C:\Program Files\7-Zip\7z.exe"

foreach ($p in @($bt, $jarA, $javac, $jbr, $sevenZ)) {
    if (-not (Test-Path $p)) { throw "缺少构建依赖：$p" }
}

$mfText  = [IO.File]::ReadAllText((Join-Path $root "AndroidManifest.xml"))
$pkgName = [regex]::Match($mfText, 'package="([^"]+)"').Groups[1].Value
$verName = [regex]::Match($mfText, 'android:versionName="([^"]+)"').Groups[1].Value
$verCode = [regex]::Match($mfText, 'android:versionCode="([^"]+)"').Groups[1].Value
Write-Host "包名 $pkgName · 版本 v$verName（versionCode $verCode）"

$out = Join-Path $root "build"
Remove-Item $out -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory $out | Out-Null

# 1) 编译资源
Write-Host "[1/7] 编译资源"
& (Join-Path $bt "aapt2.exe") compile --dir (Join-Path $root "res") -o (Join-Path $out "res.zip")
if ($LASTEXITCODE -ne 0) { throw "aapt2 compile 失败" }

# 2) 链接资源 + 打入 assets
Write-Host "[2/7] 链接资源"
$gen = Join-Path $out "gen"
New-Item -ItemType Directory $gen | Out-Null
& (Join-Path $bt "aapt2.exe") link -o (Join-Path $out "base.apk") `
    -I $jarA `
    --manifest (Join-Path $root "AndroidManifest.xml") `
    -A (Join-Path $root "assets") `
    -R (Join-Path $out "res.zip") `
    --java $gen `
    --auto-add-overlay
if ($LASTEXITCODE -ne 0) { throw "aapt2 link 失败" }

# 3) 编译 Java
Write-Host "[3/7] 编译 Java"
$classes = Join-Path $out "classes"
New-Item -ItemType Directory $classes | Out-Null
$srcs = @(Get-ChildItem (Join-Path $root "java") -Recurse -Filter *.java | ForEach-Object { $_.FullName })
$srcs += @(Get-ChildItem $gen -Recurse -Filter *.java | ForEach-Object { $_.FullName })
& $javac -encoding UTF-8 -source 8 -target 8 -Xlint:-options `
    -bootclasspath $jarA -classpath $jarA -d $classes @srcs
if ($LASTEXITCODE -ne 0) { throw "javac 失败" }

# 4) dex
Write-Host "[4/7] 生成 dex"
& $jarc cf (Join-Path $out "classes.jar") -C $classes .
$dex = Join-Path $out "dex"
New-Item -ItemType Directory $dex | Out-Null
$env:Path = (Split-Path $jbr) + ";" + $env:Path
& (Join-Path $bt "d8.bat") --release --min-api 21 --lib $jarA --output $dex (Join-Path $out "classes.jar")
if ($LASTEXITCODE -ne 0 -or -not (Test-Path (Join-Path $dex "classes.dex"))) { throw "d8 失败" }

# 5) 合成 APK
Write-Host "[5/7] 合成 APK"
Copy-Item (Join-Path $out "base.apk") (Join-Path $out "unsigned.apk") -Force
Copy-Item (Join-Path $dex "classes.dex") (Join-Path $out "classes.dex") -Force
Push-Location $out
& $sevenZ a -tzip "unsigned.apk" "classes.dex" | Out-Null
Pop-Location
if ($LASTEXITCODE -ne 0) { throw "打包 dex 失败" }

& (Join-Path $bt "zipalign.exe") -f -p 4 (Join-Path $out "unsigned.apk") (Join-Path $out "aligned.apk")
if ($LASTEXITCODE -ne 0) { throw "zipalign 失败" }

# 6) 签名
Write-Host "[6/7] 签名"
$ks = Join-Path $root "debug.keystore"
if (-not (Test-Path $ks)) {
    & $keytool -genkeypair -keystore $ks -storepass android -alias androiddebugkey `
        -keypass android -keyalg RSA -keysize 2048 -validity 10000 `
        -dname "CN=Android Debug,O=Android,C=US" | Out-Null
}
$apk = Join-Path $root ("帮帮豆包（一起帮版）_v$verName.apk")
& $jbr -jar (Join-Path $bt "lib\apksigner.jar") sign `
    --ks $ks --ks-pass pass:android --key-pass pass:android `
    --min-sdk-version 21 --out $apk (Join-Path $out "aligned.apk")
if ($LASTEXITCODE -ne 0) { throw "apksigner 失败" }

# 7) 校验
Write-Host "[7/7] 校验签名"
& $jbr -jar (Join-Path $bt "lib\apksigner.jar") verify --print-certs $apk | Select-Object -First 3

$size = [math]::Round((Get-Item $apk).Length / 1MB, 2)
Write-Host "构建完成：$apk（$size MB，v$verName / code $verCode）"

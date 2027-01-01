param(
  [int]$Port = 9334,
  [string]$Profile = "$PSScriptRoot\gemini-profile"
)

$ErrorActionPreference = 'Stop'
$edge = 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
$url = 'https://gemini.google.com/app'

function Port-Open([int]$p) {
  try { return [bool](Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) }
  catch { return $false }
}

if (-not (Test-Path $edge)) { Write-Host "找不到浏览器：$edge"; exit 2 }
if (-not (Test-Path $Profile)) { New-Item -ItemType Directory -Path $Profile | Out-Null }

if (Port-Open $Port) {
  Write-Host "通路已在：127.0.0.1:$Port 已监听，不再起第二个实例"
  exit 0
}

Start-Process -FilePath $edge -ArgumentList `
  "--remote-debugging-port=$Port", `
  "--user-data-dir=`"$Profile`"", `
  '--new-window', $url, `
  '--no-first-run', '--no-default-browser-check', `
  '--disable-background-timer-throttling', `
  '--disable-backgrounding-occluded-windows', `
  '--disable-renderer-backgrounding', `
  '--disable-features=CalculateNativeWinOcclusion' | Out-Null

for ($i = 0; $i -lt 20; $i++) {
  Start-Sleep -Milliseconds 500
  if (Port-Open $Port) { Write-Host "通路已开：127.0.0.1:$Port"; exit 0 }
}
Write-Host "通路未开：浏览器起了但调试口没响应，检查是否有同名实例占用"
exit 1

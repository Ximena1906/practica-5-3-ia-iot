<#
.SYNOPSIS
  Instala el servicio auxiliar de voz con IA (práctica 5.3) en Server2 (Windows Server, EC2).

.DESCRIPTION
  1. Descarga la carpeta backend del repositorio de la práctica 5.3 a C:\carrito_voz_ia.
  2. Crea un entorno virtual PROPIO (independiente de la API principal) e instala dependencias.
  3. Crea .env desde .env.example (si no existe) y lo abre en el Bloc de notas para que pegues
     tu clave gratuita de Gemini o de Groq. El script nunca muestra las claves.
  4. Prueba el proveedor desde el servidor (probar_proveedores.py).
  5. Registra el servicio de Windows «CarritoVozIA» en 127.0.0.1:8001 (no se abre ningún puerto).
  6. Agrega al Caddyfile la ruta https://<dominio>/ia/* -> 127.0.0.1:8001 (con respaldo y validación)
     y reinicia Caddy. Todo lo demás sigue yendo a la API principal sin cambios.
  7. Verifica http://127.0.0.1:8001/voice/health y https://<dominio>/ia/voice/health.

  No modifica la API principal, sus 21 APIs, su .env ni la base de datos RDS.

.EXAMPLE
  Set-ExecutionPolicy -Scope Process Bypass -Force
  .\instalar_servicio_voz.ps1 -Dominio carrito-ximena.duckdns.org
#>
param(
    [Parameter(Mandatory = $true)] [string]$Dominio,
    [string]$Repo = "Ximena1906/practica-5-3-ia-iot",
    [string]$Rama = "main",
    [string]$Destino = "C:\carrito_voz_ia",
    [string]$CarpetaCaddy = "C:\caddy",
    [int]$Puerto = 8001,
    [switch]$SinEditarEnv
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Servicio = "CarritoVozIA"
$ServicioCaddy = "CarritoIoTCaddy"
$WinSWUrl = "https://github.com/winsw/winsw/releases/download/v2.12.0/WinSW-x64.exe"

function Paso([string]$t) { Write-Host "`n==> $t" -ForegroundColor Magenta }
function Ok([string]$t) { Write-Host "    [ OK ] $t" -ForegroundColor Green }
function Aviso([string]$t) { Write-Host "    [AVISO] $t" -ForegroundColor Yellow }

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Ejecuta PowerShell como Administrador."
}

$tmp = Join-Path $env:TEMP "voz_ia_instalador"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null

# ---------------------------------------------------------------- 1. Código
Paso "1/7 Descargar backend de $Repo ($Rama)"
$zip = Join-Path $tmp "repo.zip"
Invoke-WebRequest -Uri "https://github.com/$Repo/archive/refs/heads/$Rama.zip" -OutFile $zip -UseBasicParsing
$extraido = Join-Path $tmp "repo"
if (Test-Path $extraido) { Remove-Item -Recurse -Force $extraido }
Expand-Archive -Path $zip -DestinationPath $extraido -Force
$origen = Get-ChildItem $extraido -Directory | Select-Object -First 1 | ForEach-Object { Join-Path $_.FullName "backend" }
if (-not (Test-Path (Join-Path $origen "main.py"))) { throw "No se encontró backend\main.py en el repositorio." }
. (Join-Path $origen "deploy\funciones_voz.ps1")

if (Get-Service -Name $Servicio -ErrorAction SilentlyContinue) {
    Stop-Service -Name $Servicio -Force -ErrorAction SilentlyContinue
}
New-Item -ItemType Directory -Force -Path $Destino | Out-Null
# Se copia el código; .env y .venv existentes se conservan.
Get-ChildItem $origen -Force | Where-Object { $_.Name -notin @(".env", ".venv", "tests") } | ForEach-Object {
    Copy-Item $_.FullName -Destination $Destino -Recurse -Force
}
Ok "Código en $Destino (sin tocar .env ni .venv)"

# ---------------------------------------------------------------- 2. Python y entorno virtual
Paso "2/7 Entorno virtual independiente"
$py = Get-ChildItem "C:\Program Files\Python3*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
if (-not $py) { throw "No se encontró Python en C:\Program Files. Instálalo con el instalador de la API principal." }
$venvPy = Join-Path $Destino ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) { & $py.FullName -m venv (Join-Path $Destino ".venv") }
& $venvPy -m pip install --upgrade pip --quiet --disable-pip-version-check
& $venvPy -m pip install -r (Join-Path $Destino "requirements.txt") --quiet --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { throw "Falló la instalación de dependencias." }
Ok ((& $venvPy --version) | Out-String).Trim()

# ---------------------------------------------------------------- 3. .env con las claves (solo en el servidor)
Paso "3/7 Claves de IA en $Destino\.env"
$rutaEnv = Join-Path $Destino ".env"
if (-not (Test-Path $rutaEnv)) {
    Copy-Item (Join-Path $Destino ".env.example") $rutaEnv
    Ok ".env creado desde .env.example"
}
Fijar-Variable $rutaEnv "IA_PROVEEDOR_SIMULADO" "0"           # el simulado nunca se activa en EC2
Fijar-Variable $rutaEnv "ROOT_PATH" "/ia"
Fijar-Variable $rutaEnv "LIMITE_POR_MINUTO" "20"                # escucha manos libres: más frases por minuto
Fijar-Variable $rutaEnv "LIMITE_POR_DIA" "600"
if (-not $SinEditarEnv) {
    Write-Host "    Se abrirá el Bloc de notas. Pega tu clave en GEMINI_API_KEY= o GROQ_API_KEY=," -ForegroundColor Cyan
    Write-Host "    revisa el modelo, GUARDA (Ctrl+S) y CIERRA el Bloc de notas para continuar." -ForegroundColor Cyan
    Start-Process notepad.exe -ArgumentList "`"$rutaEnv`"" -Wait
}
$envs = Leer-Env $rutaEnv
$configurados = Proveedores-Configurados $envs
if ($configurados.Count -eq 0) { throw "No hay ningún proveedor configurado en .env (GEMINI_API_KEY+GEMINI_MODEL o GROQ_API_KEY+GROQ_CHAT_MODEL)." }
# Solo Administradores y SYSTEM (cuenta del servicio) pueden leer el .env
& icacls $rutaEnv /inheritance:r /grant:r "*S-1-5-32-544:F" "*S-1-5-18:F" | Out-Null
Ok "Proveedores configurados: $($configurados -join ', ') (las claves no se muestran)"

# ---------------------------------------------------------------- 4. Prueba desde el servidor
Paso "4/7 Probar proveedores desde el servidor"
Push-Location $Destino
& $venvPy probar_proveedores.py
$prueba = $LASTEXITCODE
Pop-Location
if ($prueba -ne 0) { Aviso "La prueba de algún proveedor falló (revisa el modelo o la cuota). El servicio se instala de todos modos." }
else { Ok "Proveedores respondieron con JSON válido" }

# ---------------------------------------------------------------- 5. Servicio de Windows
Paso "5/7 Servicio de Windows $Servicio (127.0.0.1:$Puerto)"
$winsw = Join-Path $tmp "WinSW-x64.exe"
if (-not (Test-Path $winsw)) { Invoke-WebRequest -Uri $WinSWUrl -OutFile $winsw -UseBasicParsing }
$exe = Join-Path $Destino "$Servicio.exe"
$xml = @"
<service>
  <id>$Servicio</id>
  <name>Carrito IoT Voz IA (práctica 5.3)</name>
  <description>Servicio auxiliar de voz con IA en 127.0.0.1:$Puerto. No forma parte de las 21 APIs.</description>
  <executable>$venvPy</executable>
  <arguments>-m uvicorn main:app --host 127.0.0.1 --port $Puerto --proxy-headers --forwarded-allow-ips 127.0.0.1</arguments>
  <workingdirectory>$Destino</workingdirectory>
  <startmode>Automatic</startmode>
  <onfailure action="restart" delay="5 sec"/>
  <onfailure action="restart" delay="15 sec"/>
  <resetfailure>1 hour</resetfailure>
  <env name="PYTHONUNBUFFERED" value="1"/>
  <logpath>$Destino\logs</logpath>
  <log mode="roll-by-size">
    <sizeThreshold>5120</sizeThreshold>
    <keepFiles>5</keepFiles>
  </log>
</service>
"@
if (Get-Service -Name $Servicio -ErrorAction SilentlyContinue) {
    Stop-Service -Name $Servicio -Force -ErrorAction SilentlyContinue
    & $exe uninstall | Out-Null
    Start-Sleep -Seconds 2
}
Copy-Item $winsw $exe -Force
[IO.File]::WriteAllText((Join-Path $Destino "$Servicio.xml"), $xml, (New-Object System.Text.UTF8Encoding($false)))
& $exe install | Out-Null
if ($LASTEXITCODE -ne 0) { throw "No se pudo registrar el servicio $Servicio" }
Start-Service -Name $Servicio
(Get-Service -Name $Servicio).WaitForStatus("Running", [TimeSpan]::FromSeconds(30))
Ok "Servicio $Servicio en ejecución (inicio automático)"

# ---------------------------------------------------------------- 6. Caddy: ruta /ia
Paso "6/7 Caddy: https://$Dominio/ia/* -> 127.0.0.1:$Puerto"
$caddy = Join-Path $CarpetaCaddy "caddy.exe"
$rutaCaddyfile = Join-Path $CarpetaCaddy "Caddyfile"
if (-not (Test-Path $rutaCaddyfile)) { throw "No existe $rutaCaddyfile (¿se instaló la API principal con su instalador?)." }
$actual = [IO.File]::ReadAllText($rutaCaddyfile)
$nuevo = Agregar-RutaIA $actual $Puerto
if ($null -eq $nuevo) { throw "El Caddyfile no tiene la línea «reverse_proxy 127.0.0.1:8000»; agrega la ruta /ia a mano (ver README)." }
if ($nuevo -eq $actual) {
    Ok "La ruta /ia ya estaba configurada"
} else {
    $respaldo = "$rutaCaddyfile.respaldo-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    Copy-Item $rutaCaddyfile $respaldo
    [IO.File]::WriteAllText($rutaCaddyfile, $nuevo, (New-Object System.Text.UTF8Encoding($false)))
    # Caddy escribe sus mensajes en stderr; en Windows PowerShell 5.1 eso no debe detener el script.
    $prefAnterior = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $caddy validate --config $rutaCaddyfile --adapter caddyfile *> $null
    $codigoValidacion = $LASTEXITCODE
    $ErrorActionPreference = $prefAnterior
    if ($codigoValidacion -ne 0) {
        Copy-Item $respaldo $rutaCaddyfile -Force
        throw "Caddyfile inválido: se restauró el respaldo $respaldo"
    }
    Restart-Service -Name $ServicioCaddy
    (Get-Service -Name $ServicioCaddy).WaitForStatus("Running", [TimeSpan]::FromSeconds(30))
    Ok "Ruta /ia agregada (respaldo: $respaldo) y Caddy reiniciado"
}

# ---------------------------------------------------------------- 7. Verificación
Paso "7/7 Verificación"
Start-Sleep -Seconds 3
try {
    $local = Invoke-RestMethod "http://127.0.0.1:$Puerto/voice/health" -TimeoutSec 10
    Ok ("Local: " + (($local.proveedores | ForEach-Object { "$($_.id)=$(if ($_.configurado) {'sí'} else {'no'})" }) -join ", "))
} catch { Aviso "El servicio local no respondió: revisa $Destino\logs" }
try {
    $publico = Invoke-RestMethod "https://$Dominio/ia/voice/health" -TimeoutSec 15
    Ok "Público: https://$Dominio/ia/voice/health -> $($publico.estado)"
    Ok "Swagger del servicio de voz: https://$Dominio/ia/docs"
} catch { Aviso "https://$Dominio/ia/voice/health no respondió todavía. Espera unos segundos y ábrelo en el navegador." }
try {
    $api = Invoke-RestMethod "https://$Dominio/health" -TimeoutSec 10
    Ok "La API principal sigue respondiendo: $($api.estado)"
} catch { Aviso "La API principal no respondió por HTTPS: revisa el servicio CarritoIoTAPI y Caddy." }
Write-Host "`nListo. El servicio de voz NO abre puertos: solo Caddy (443) lo publica bajo /ia." -ForegroundColor Green

# Funciones del instalador del servicio de voz (se cargan con «. .\funciones_voz.ps1»).
# Separadas para poder probarlas sin tocar el servidor.

function Agregar-RutaIA([string]$texto, [int]$Puerto = 8001) {
    <#
      Inserta en el Caddyfile existente una ruta /ia/* hacia el servicio de voz (127.0.0.1:$Puerto)
      y deja todo lo demás hacia la API principal (127.0.0.1:8000). Si ya existe, no cambia nada.
      Devuelve el texto nuevo, o $null si no encontró la línea esperada.
    #>
    if ($texto -match "handle_path\s+/ia/\*") { return $texto }
    $patron = '(?m)^(?<sangria>[ \t]*)reverse_proxy[ \t]+127\.0\.0\.1:8000[ \t]*\r?$'
    $m = [regex]::Match($texto, $patron)
    if (-not $m.Success) { return $null }
    $s = $m.Groups['sangria'].Value
    $t = if ($s -match "`t") { "`t" } else { "    " }
    $nl = if ($texto -match "`r`n") { "`r`n" } else { "`n" }
    $bloque = @(
        "${s}# Servicio auxiliar de voz con IA (práctica 5.3): /ia/* -> 127.0.0.1:$Puerto",
        "${s}handle_path /ia/* {",
        "${s}${t}request_body {",
        "${s}${t}${t}max_size 3MB",
        "${s}${t}}",
        "${s}${t}reverse_proxy 127.0.0.1:$Puerto",
        "${s}}",
        "${s}# API principal (21 APIs) y WebSocket, sin cambios",
        "${s}handle {",
        "${s}${t}reverse_proxy 127.0.0.1:8000",
        "${s}}"
    ) -join $nl
    return $texto.Substring(0, $m.Index) + $bloque + $texto.Substring($m.Index + $m.Length)
}

function Leer-Env([string]$ruta) {
    # Devuelve un diccionario clave -> valor SIN imprimir nada (las claves nunca se muestran).
    $d = @{}
    if (-not (Test-Path $ruta)) { return $d }
    foreach ($linea in Get-Content -LiteralPath $ruta -Encoding UTF8) {
        $l = $linea.Trim()
        if (-not $l -or $l.StartsWith("#") -or -not $l.Contains("=")) { continue }
        $i = $l.IndexOf("=")
        $d[$l.Substring(0, $i).Trim()] = $l.Substring($i + 1).Trim().Trim('"').Trim("'")
    }
    return $d
}

function Proveedores-Configurados([hashtable]$envs) {
    $lista = @()
    if ($envs["GEMINI_API_KEY"] -and $envs["GEMINI_MODEL"]) { $lista += "gemini" }
    if ($envs["GROQ_API_KEY"] -and $envs["GROQ_CHAT_MODEL"]) { $lista += "groq" }
    return ,$lista
}

function Fijar-Variable([string]$ruta, [string]$clave, [string]$valor) {
    # Cambia (o agrega) una variable del .env sin tocar las demás líneas.
    $lineas = @()
    if (Test-Path $ruta) { $lineas = @(Get-Content -LiteralPath $ruta -Encoding UTF8) }
    $hecho = $false
    for ($i = 0; $i -lt $lineas.Count; $i++) {
        if ($lineas[$i] -match "^\s*$([regex]::Escape($clave))\s*=") { $lineas[$i] = "$clave=$valor"; $hecho = $true }
    }
    if (-not $hecho) { $lineas += "$clave=$valor" }
    [IO.File]::WriteAllText($ruta, (($lineas -join "`r`n") + "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
}

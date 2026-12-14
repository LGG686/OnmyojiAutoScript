param(
    [Parameter(Mandatory)][string]$PyCharmPath,
    [string]$JdkPath
)

$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$ide = (Resolve-Path -LiteralPath $PyCharmPath).Path
$jdk = if ($JdkPath) { (Resolve-Path -LiteralPath $JdkPath).Path } else { Join-Path $ide 'jbr' }
$ideBuild = (Get-Content -LiteralPath (Join-Path $ide 'build.txt') -Raw).Trim()
if ($ideBuild -notmatch '^PY-262\.') {
    throw "Expected PyCharm 2026.2 (build 262); found $ideBuild."
}
$javac = Join-Path $jdk 'bin/javac.exe'
$java = Join-Path $jdk 'bin/java.exe'
foreach ($tool in @($javac, $java)) {
    if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) {
        throw "Missing Java tool: $tool. Pass -JdkPath with a JDK 25 installation."
    }
}

$build = Join-Path $PSScriptRoot 'build'
$stage = Join-Path $build ('staging-' + [Guid]::NewGuid().ToString('N'))
$classes = Join-Path $stage 'classes'
$lib = Join-Path $stage 'onmyoji-assets/lib'
New-Item -ItemType Directory -Path $classes, $lib -Force | Out-Null

try {
    $classPath = @(
        "$ide/lib/*"
        "$ide/plugins/python-ce/lib/*"
        "$ide/plugins/python-ce/lib/modules/*"
        "$ide/plugins/python/lib/*"
        "$ide/plugins/python/lib/modules/*"
    ) -join [IO.Path]::PathSeparator
    $sources = @(Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'src/main/java') -Recurse -Filter '*.java' |
        ForEach-Object FullName)
    & $javac --release 25 -encoding UTF-8 -classpath $classPath -d $classes @sources
    if ($LASTEXITCODE -ne 0) { throw 'javac failed.' }

    $resources = Join-Path $PSScriptRoot 'src/main/resources'
    Copy-Item -LiteralPath (Join-Path $resources 'META-INF') -Destination $classes -Recurse
    $jarPath = Join-Path $lib 'onmyoji-assets.jar'
    $jar = [IO.Compression.ZipFile]::Open($jarPath, [IO.Compression.ZipArchiveMode]::Create)
    try {
        # PyCharm's installer expects a standard plugin JAR with a leading manifest.
        $jar.CreateEntry('META-INF/') | Out-Null
        $manifest = $jar.CreateEntry('META-INF/MANIFEST.MF').Open()
        try {
            $bytes = [Text.Encoding]::ASCII.GetBytes("Manifest-Version: 1.0`r`n`r`n")
            $manifest.Write($bytes, 0, $bytes.Length)
        } finally {
            $manifest.Dispose()
        }
        foreach ($file in Get-ChildItem -LiteralPath $classes -Recurse -File) {
            $entryName = $file.FullName.Substring($classes.Length + 1).Replace('\', '/')
            [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($jar, $file.FullName, $entryName) | Out-Null
        }
    } finally {
        $jar.Dispose()
    }

    $archive = Join-Path $build 'onmyoji-assets-0.1.0.zip'
    $temporaryArchive = Join-Path $stage 'onmyoji-assets.zip'
    $zip = [IO.Compression.ZipFile]::Open($temporaryArchive, [IO.Compression.ZipArchiveMode]::Create)
    try {
        $zip.CreateEntry('onmyoji-assets/') | Out-Null
        $zip.CreateEntry('onmyoji-assets/lib/') | Out-Null
        [IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $zip, $jarPath, 'onmyoji-assets/lib/onmyoji-assets.jar') | Out-Null
    } finally {
        $zip.Dispose()
    }

    $verifyArgs = @(
        '--add-opens=java.base/sun.nio.fs=ALL-UNNAMED'
        "-Didea.home.path=$ide"
        '-classpath'
        "$ide/lib/*"
        (Join-Path $PSScriptRoot 'build-support/VerifyPluginArchive.java')
        $temporaryArchive
        $ideBuild
        $archive
    )
    & $java @verifyArgs
    if ($LASTEXITCODE -ne 0) { throw 'The newly built plugin archive could not be verified or installed in build/.' }
    Write-Output $archive
} finally {
    $resolvedStage = (Resolve-Path -LiteralPath $stage).Path
    $resolvedBuild = (Resolve-Path -LiteralPath $build).Path
    if ((Split-Path -Parent $resolvedStage) -eq $resolvedBuild) {
        Remove-Item -LiteralPath $resolvedStage -Recurse -Force
    }
}

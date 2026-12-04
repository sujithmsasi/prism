# One-time set-up of the Spark engine on Windows, without admin rights (D64, D67, D68).
#
#   cd <your prism clone>
#   .venv\Scripts\Activate.ps1
#   Set-ExecutionPolicy -Scope Process Bypass      # only if scripts are blocked; affects this window only
#   .\scripts\setup-spark.ps1                      # add -Proxy http://proxy:8080 if downloads time out
#
# It downloads into %USERPROFILE%\tools (user folders only, nothing system-wide, nothing in the registry):
#   - a Java 17 JDK .zip from the vendor's own site, SHA-256 checked: Azul Zulu by default (api.azul.com,
#     cdn.azul.com), or Eclipse Temurin with -Vendor temurin (api.adoptium.net, github.com/adoptium)
#   - winutils.exe and hadoop.dll for Hadoop 3.3.6 (what Spark needs to write files on Windows), copied from the
#     repo's tools\hadoop\bin (see tools\hadoop\README.md), SHA-256 checked; -DownloadHadoop fetches them instead
# then runs pip install -e ".[spark]" in the active venv (PySpark at the exact version PRISM pins), downloads
#   - the Iceberg Spark runtime jar built for that Spark (from Maven Central or your mirror, SHA-1 checked)
# and writes JAVA_HOME, HADOOP_HOME and PRISM_SPARK_JARS
# to .env, so `python -m prism serve` finds Spark in any new window. A system Java 11 can stay installed.
# Running it again skips whatever is already in place.
#
# Downloads blocked? Fetch the files in a browser and point at them:
#   .\scripts\setup-spark.ps1 -JdkZip C:\Downloads\zulu17.54.21-ca-jdk17.0.13-win_x64.zip `
#       -JarPath C:\Downloads\iceberg-spark-runtime-4.1_2.13-1.11.0.jar
[CmdletBinding()]
param(
    [string]$Tools = (Join-Path $env:USERPROFILE "tools"),
    [string]$Proxy = "",                      # for example http://proxy.example:8080; default: the system proxy
    [System.Management.Automation.PSCredential]$ProxyCredential = $null,  # default: your Windows sign-in
    [ValidateSet("zulu", "temurin")]
    [string]$Vendor = "zulu",                 # zulu (Azul Zulu, like a Zulu 11 already on the laptop) or temurin
    [string]$JdkZip = "",                     # a JDK 17 .zip (Zulu or Temurin) downloaded by hand
    [string]$JarPath = "",                    # the Iceberg runtime jar downloaded by hand
    [string]$WinutilsDir = "",                # a folder with your own winutils.exe and hadoop.dll
    [switch]$DownloadHadoop,                  # download them (pinned commit) instead of copying the repo's copies
    [string]$WinutilsUrl = "https://raw.githubusercontent.com/cdarlint/winutils/7386986d5d8a079b5cd4464f4599766dd27e7d13/hadoop-3.3.6/bin",
    [string]$MavenRepo = "https://repo1.maven.org/maven2",   # or your Artifactory / Nexus mirror of Maven Central
    [string]$IcebergVersion = "1.11.0",
    [string]$SparkScala = "",                 # Spark line and Scala of the jar, e.g. 4.1_2.13; default: from the installed PySpark
    [int]$JavaVersion = 17,
    [switch]$SkipPip
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # the progress bar makes Invoke-WebRequest many times slower in PS 5.1
$Repo = Split-Path $PSScriptRoot -Parent
$Downloads = Join-Path $Tools "downloads"
New-Item -ItemType Directory -Force -Path $Tools, $Downloads | Out-Null

function Say([string]$Text, [string]$Color = "Gray") { Write-Host $Text -ForegroundColor $Color }
function Step([string]$Text) { Write-Host ""; Write-Host "== $Text" -ForegroundColor Cyan }

# Network: TLS 1.2 for Windows PowerShell 5.1, and the system proxy with your Windows credentials by default
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}
if (-not $Proxy) {
    try { [System.Net.WebRequest]::DefaultWebProxy.Credentials = [System.Net.CredentialCache]::DefaultNetworkCredentials } catch {}
    try { [System.Net.Http.HttpClient]::DefaultProxy.Credentials = [System.Net.CredentialCache]::DefaultNetworkCredentials } catch {}
}

function Web-Args([string]$Url) {
    $a = @{ Uri = $Url; UseBasicParsing = $true; TimeoutSec = 600 }
    if ($Proxy) {
        $a.Proxy = $Proxy
        if ($ProxyCredential) { $a.ProxyCredential = $ProxyCredential } else { $a.ProxyUseDefaultCredentials = $true }
    }
    return $a
}

function Download([string]$Url, [string]$OutFile) {
    $part = "$OutFile.part"
    Say "   downloading $Url"
    try {
        $a = Web-Args $Url
        Invoke-WebRequest @a -OutFile $part
    } catch {
        Remove-Item $part -ErrorAction SilentlyContinue
        throw "Download failed: $Url`n   $($_.Exception.Message)`n   Behind a proxy? Re-run with -Proxy http://<proxy>:<port>, or download the file in a browser and pass it (see the top of this script)."
    }
    Move-Item -Force $part $OutFile
}

function Get-Json([string]$Url) {
    $a = Web-Args $Url
    return Invoke-RestMethod @a
}

function Assert-Hash([string]$File, [string]$Expected, [string]$Algorithm) {
    if (-not $Expected) { return }
    $actual = (Get-FileHash -Algorithm $Algorithm $File).Hash
    if ($actual -ne $Expected.Trim().ToUpper()) {
        Remove-Item $File -ErrorAction SilentlyContinue
        throw "$Algorithm checksum mismatch for $File (expected $Expected, got $actual). The file was deleted; run again."
    }
    Say "   $Algorithm checksum ok"
}

function Get-JavaMajor([string]$JavaExe) {
    $ErrorActionPreference = "Continue"   # java -version writes to stderr; with "Stop" PS 5.1 would treat that as an error
    $text = (& $JavaExe -version 2>&1 | Out-String)
    if ($text -match 'version "(\d+)(?:\.(\d+))?') {
        if ([int]$Matches[1] -eq 1) { return [int]$Matches[2] }
        return [int]$Matches[1]
    }
    return $null
}

function Expand-Zip([string]$Zip, [string]$Dest) {
    $tar = Get-Command tar.exe -ErrorAction SilentlyContinue   # built into Windows 10 and 11, much faster
    if ($tar) { & $tar.Source -xf $Zip -C $Dest; if ($LASTEXITCODE -eq 0) { return } }
    Expand-Archive -Path $Zip -DestinationPath $Dest -Force
}

function Find-Jdk {
    # Temurin unzips to jdk-17.0.x+y, Zulu to zulu17.x.y-ca-jdk17.0.x-win_x64
    Get-ChildItem -Path $Tools -Directory -ErrorAction SilentlyContinue |
        Where-Object { ($_.Name -like "jdk-$JavaVersion*" -or $_.Name -like "zulu$JavaVersion*") -and
                       (Test-Path (Join-Path $_.FullName "bin\java.exe")) } |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
}

function Get-JdkPackage {
    # Returns @{ Name; Url; Sha256 } from the vendor's official metadata API
    if ($Vendor -eq "zulu") {
        $api = "https://api.azul.com/metadata/v1/zulu/packages/?java_version=$JavaVersion&os=windows&arch=x64" +
               "&archive_type=zip&java_package_type=jdk&javafx_bundled=false&crac_supported=false&latest=true" +
               "&release_status=ga&availability_types=CA&page=1&page_size=1"
        Say "   asking Azul for the latest Zulu $JavaVersion (api.azul.com)"
        $pkg = @(Get-Json $api) | Select-Object -First 1
        if (-not $pkg) { return $null }
        $sha = ""
        try { $sha = (Get-Json "https://api.azul.com/metadata/v1/zulu/packages/$($pkg.package_uuid)").sha256_hash } catch {}
        return @{ Name = $pkg.name; Url = $pkg.download_url; Sha256 = $sha }
    }
    $api = "https://api.adoptium.net/v3/assets/latest/$JavaVersion/hotspot?architecture=x64&image_type=jdk&os=windows&vendor=eclipse"
    Say "   asking Adoptium for the latest Temurin $JavaVersion (api.adoptium.net)"
    $p = (@(Get-Json $api) | Where-Object { $_.binary.package.name -like "*.zip" } | Select-Object -First 1).binary.package
    if (-not $p) { return $null }
    return @{ Name = $p.name; Url = $p.link; Sha256 = $p.checksum }
}

# 1. Java 17 -------------------------------------------------------------------------------------------
Step "Java $JavaVersion JDK"
$sys = Get-Command java -ErrorAction SilentlyContinue
if ($sys) { Say "   system java: Java $(Get-JavaMajor $sys.Source) ($($sys.Source)); it stays as it is" }
$jdk = Find-Jdk
if ($jdk) {
    Say "   already there: $($jdk.FullName)" "Green"
} else {
    if ($JdkZip) {
        if (-not (Test-Path $JdkZip)) { throw "-JdkZip not found: $JdkZip" }
        $zip = (Resolve-Path $JdkZip).Path
        Say "   using $zip"
    } else {
        $site = if ($Vendor -eq "zulu") { "azul.com/downloads (Java $JavaVersion, Windows, x86 64-bit, JDK, .zip)" } else { "adoptium.net (Temurin $JavaVersion, Windows x64, JDK, .zip)" }
        try { $pkg = Get-JdkPackage } catch {
            throw "Could not reach the $Vendor download API: $($_.Exception.Message)`n   Re-run with -Proxy, or download the JDK from $site and pass -JdkZip <file>."
        }
        if (-not $pkg -or -not $pkg.Url) { throw "The $Vendor API returned no Windows x64 .zip; download it from $site and pass -JdkZip." }
        $zip = Join-Path $Downloads $pkg.Name
        if (Test-Path $zip) { Say "   already downloaded: $zip" } else { Download $pkg.Url $zip }
        if ($pkg.Sha256) { Assert-Hash $zip $pkg.Sha256 "SHA256" }
        else { Say "   the API gave no checksum; SHA256 $((Get-FileHash -Algorithm SHA256 $zip).Hash)" "Yellow" }
    }
    Say "   unzipping into $Tools"
    Expand-Zip $zip $Tools
    $jdk = Find-Jdk
    if (-not $jdk) { throw "No jdk-$JavaVersion* or zulu$JavaVersion* folder with bin\java.exe appeared in $Tools after unzipping $zip." }
    Say "   installed: $($jdk.FullName)" "Green"
}
$JavaHome = $jdk.FullName
$major = Get-JavaMajor (Join-Path $JavaHome "bin\java.exe")
if ($major -lt 17) { throw "$JavaHome is Java $major; Spark 4.1 needs Java 17 or later." }

# 2. winutils.exe and hadoop.dll -------------------------------------------------------------------------
Step "Hadoop winutils"
$HadoopHome = Join-Path $Tools "hadoop"
$hbin = Join-Path $HadoopHome "bin"
New-Item -ItemType Directory -Force -Path $hbin | Out-Null
# The SHA-256 of the files in tools\hadoop\bin (tools\hadoop\README.md): checked for the repo copy and a download
$HadoopSha256 = @{
    "winutils.exe" = "496A591EB1E67DF2A620F710D529BA6DDFE1C19149E6647CC4E320BB0EFD8553"
    "hadoop.dll"   = "D7AB36A68518748CEF142BE2DA5069B4C763C2CD764C1D2E6AC48C7200405BE3"
}
$repoBin = Join-Path $Repo "tools\hadoop\bin"
foreach ($f in "winutils.exe", "hadoop.dll") {
    $target = Join-Path $hbin $f
    if (Test-Path $target) { Say "   already there: $target" "Green"; continue }
    if ($WinutilsDir) {
        $src = Join-Path $WinutilsDir $f
        if (-not (Test-Path $src)) { throw "$f not found in -WinutilsDir $WinutilsDir" }
        Copy-Item $src $target
        Say "   copied your $f; SHA256 $((Get-FileHash -Algorithm SHA256 $target).Hash)"
        continue
    }
    if ($DownloadHadoop) {
        Download "$WinutilsUrl/$f" $target
    } else {
        $src = Join-Path $repoBin $f
        if (-not (Test-Path $src)) { throw "$src is missing: pull the repo again, or use -DownloadHadoop or -WinutilsDir." }
        Copy-Item $src $target
        Say "   copied from $repoBin"
    }
    Assert-Hash $target $HadoopSha256[$f] "SHA256"
}

# 3. PySpark in the venv, at the exact version PRISM pins (D88) ---------------------------------------------
Step "PySpark"
$py = $null
if ($env:VIRTUAL_ENV -and (Test-Path (Join-Path $env:VIRTUAL_ENV "Scripts\python.exe"))) {
    $py = Join-Path $env:VIRTUAL_ENV "Scripts\python.exe"
} elseif (Test-Path (Join-Path $Repo ".venv\Scripts\python.exe")) {
    $py = Join-Path $Repo ".venv\Scripts\python.exe"
}
if ($env:SPARK_HOME) {
    Say "   SPARK_HOME is set ($env:SPARK_HOME): PySpark starts that Spark instead of its own." "Yellow"
    Say "   Remove it (Remove-Item Env:SPARK_HOME, and from your user environment variables) unless it is the same Spark." "Yellow"
}
if ($SkipPip) {
    Say "   skipped (-SkipPip)"
} elseif (-not $py) {
    Say "   no virtual environment found: activate the prism venv and run this script again, or run pip install -e "".[spark]"" yourself" "Yellow"
} else {
    $ErrorActionPreference = "Continue"
    $pyMinor = (& $py -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null)
    if ($pyMinor -and -not ($pyMinor -match '^3\.(1[0-4])$')) {
        Say "   The venv runs Python $pyMinor; PySpark $(if ($pin) { $pin } else { '4.1' }) supports Python 3.10 to 3.14. Make the venv with one of those (py --list)." "Yellow"
    }
    $have = (& $py -c "import importlib.util as u, importlib.metadata as m; print(m.version('pyspark') if u.find_spec('pyspark') else '')" 2>$null)
    $pin = (& $py -c "from prism.engine.spark_iceberg import pinned_pyspark; print(pinned_pyspark())" 2>$null)
    if ($pin -and $have -eq $pin) {
        Say "   PySpark $have already installed in $py (the pinned version)" "Green"
    } else {
        if ($have) { Say "   PySpark $have is installed; PRISM pins $(if ($pin) { $pin } else { 'another version' })" "Yellow" }
        $pipArgs = @("-m", "pip", "install", "-e", ".[spark]")
        if ($Proxy) { $pipArgs += @("--proxy", $Proxy) }
        Say "   pip install -e "".[spark]"" with $py (about 450 MB the first time)"
        Push-Location $Repo
        try { & $py @pipArgs } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { throw "pip install failed (exit $LASTEXITCODE). Behind a proxy? Re-run with -Proxy, or set PIP_INDEX_URL to your PyPI mirror." }
    }
}

$ErrorActionPreference = "Stop"

# 4. Iceberg Spark runtime jar, built for the Spark installed above (D88) ------------------------------
Step "Iceberg Spark runtime"
$jarsDir = Join-Path $Tools "jars"
New-Item -ItemType Directory -Force -Path $jarsDir | Out-Null
if (-not $SparkScala -and $py) {
    $ErrorActionPreference = "Continue"
    $derived = (& $py -c "from prism.engine.spark_iceberg import iceberg_runtime_artifact, spark_runtime; print(iceberg_runtime_artifact(spark_runtime()))" 2>$null)
    $ErrorActionPreference = "Stop"
    if ($derived -match '^iceberg-spark-runtime-(\d+\.\d+_\d+\.\d+)$') { $SparkScala = $Matches[1] }
}
if (-not $SparkScala) { $SparkScala = "4.1_2.13" }   # the Spark line PRISM pins
Say "   for Spark/Scala $SparkScala"
$artifact = "iceberg-spark-runtime-$SparkScala"
$jarName = "$artifact-$IcebergVersion.jar"
$Jar = Join-Path $jarsDir $jarName
if (Test-Path $Jar) {
    Say "   already there: $Jar" "Green"
} elseif ($JarPath) {
    if (-not (Test-Path $JarPath)) { throw "-JarPath not found: $JarPath" }
    $Jar = Join-Path $jarsDir (Split-Path $JarPath -Leaf)
    Copy-Item $JarPath $Jar
    Say "   copied to $Jar" "Green"
} else {
    $url = "$($MavenRepo.TrimEnd('/'))/org/apache/iceberg/$artifact/$IcebergVersion/$jarName"
    Download $url $Jar
    $sha1 = ""
    try {
        $tmp = "$Jar.sha1"
        Download "$url.sha1" $tmp
        $sha1 = ((Get-Content $tmp -Raw).Trim() -split "\s+")[0]
        Remove-Item $tmp
    } catch { Say "   no .sha1 published next to the jar; skipping the checksum" "Yellow" }
    Assert-Hash $Jar $sha1 "SHA1"
}

# 5. .env and this window ---------------------------------------------------------------------------------
Step "Settings"
$envFile = Join-Path $Repo ".env"
$values = [ordered]@{ JAVA_HOME = $JavaHome; HADOOP_HOME = $HadoopHome; PRISM_SPARK_JARS = $Jar }
$lines = @()
if (Test-Path $envFile) { $lines = @(Get-Content $envFile) }
foreach ($k in $values.Keys) {
    $line = "$k=$($values[$k])"
    $i = -1
    for ($n = 0; $n -lt $lines.Count; $n++) { if ($lines[$n] -match "^\s*$k\s*=") { $i = $n; break } }
    if ($i -ge 0) { $lines[$i] = $line } else { $lines += $line }
}
[System.IO.File]::WriteAllLines($envFile, [string[]]$lines)   # UTF-8 without BOM, in PS 5.1 and 7
Say "   wrote JAVA_HOME, HADOOP_HOME and PRISM_SPARK_JARS to $envFile (gitignored)"

# Also for this window, with the JDK first on PATH ahead of any system Java
$env:JAVA_HOME = $JavaHome
$env:HADOOP_HOME = $HadoopHome
$env:PRISM_SPARK_JARS = $Jar
$keep = $env:Path -split ";" | Where-Object { $_ -and $_ -ne (Join-Path $JavaHome "bin") -and $_ -ne $hbin }
$env:Path = (@((Join-Path $JavaHome "bin"), $hbin) + $keep) -join ";"
if ($py) { $env:PYSPARK_PYTHON = $py; $env:PYSPARK_DRIVER_PYTHON = $py }

# 6. Check ------------------------------------------------------------------------------------------------
Step "Check"
$ErrorActionPreference = "Continue"
if ($py) {
    Push-Location $Repo
    try { & $py -m prism engines } finally { Pop-Location }
}

Write-Host ""
Write-Host "Done. Next steps:" -ForegroundColor Green
Write-Host "  1. Start the app (any new window works; prism reads the Spark settings from .env):"
Write-Host "       .venv\Scripts\Activate.ps1"
Write-Host "       python -m prism engines            # 'ok  spark' means ready"
Write-Host "       python -m prism engines --start    # optional: starts Spark once (10 to 30 seconds)"
Write-Host "       python -m prism serve"
Write-Host "  2. In the UI pick 'Engine: Spark' next to Run now, or in a model's Verify and Review steps."
Write-Host "  3. CLI: python -m prism demo --engine spark"

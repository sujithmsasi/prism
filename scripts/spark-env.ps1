# Optional since setup-spark.ps1 writes .env (D67). Sets up the Spark engine for THIS PowerShell window only (no admin rights, nothing system-wide). D64.
#
#   Set-ExecutionPolicy -Scope Process Bypass     # only if scripts are blocked; affects this window only
#   . .\scripts\spark-env.ps1                     # note the leading dot: it keeps the variables in this window
#   python -m prism engines                       # checks Java, winutils and PySpark
#
# Defaults expect the downloads under %USERPROFILE%\tools (see docs/spark-local-setup.md). Override with
# parameters, for example: . .\scripts\spark-env.ps1 -Jdk "D:\tools\jdk-17.0.13+11"
param(
    [string]$Tools = (Join-Path $env:USERPROFILE "tools"),
    [string]$Jdk = "",
    [string]$Hadoop = "",
    [string]$Jar = ""
)

if (-not $Jdk) {
    # setup-spark.ps1 unzips Zulu (zulu17...) or Temurin (jdk-17...); a newer JDK (jdk-21...) works too
    $found = Get-ChildItem -Path $Tools -Directory -ErrorAction SilentlyContinue |
        Where-Object { ($_.Name -like "jdk-17*" -or $_.Name -like "zulu17*" -or $_.Name -like "jdk-2*" -or $_.Name -like "zulu2*") -and
                       (Test-Path (Join-Path $_.FullName "bin\java.exe")) } |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($found) { $Jdk = $found.FullName }
}
if (-not $Hadoop) { $Hadoop = Join-Path $Tools "hadoop" }
if (-not $Jar) {
    $j = Get-ChildItem -Path (Join-Path $Tools "jars") -Filter "iceberg-spark-runtime-*.jar" -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if ($j) { $Jar = $j.FullName }
}

function Get-JavaMajor([string]$JavaExe) {
    # "java -version" writes to stderr: openjdk version "17.0.13" / java version "1.8.0_402"
    $text = (& $JavaExe -version 2>&1 | Out-String)
    if ($text -match 'version "(\d+)(?:\.(\d+))?') {
        if ([int]$Matches[1] -eq 1) { return [int]$Matches[2] }
        return [int]$Matches[1]
    }
    return $null
}

# A JAVA_HOME already set to Java 17+ also works when nothing is under $Tools
if (-not $Jdk -and $env:JAVA_HOME -and (Test-Path (Join-Path $env:JAVA_HOME "bin\java.exe"))) {
    $m = Get-JavaMajor (Join-Path $env:JAVA_HOME "bin\java.exe")
    if ($m -ge 17) { $Jdk = $env:JAVA_HOME }
}

$ok = $true
if ($Jdk -and (Test-Path (Join-Path $Jdk "bin\java.exe"))) {
    $major = Get-JavaMajor (Join-Path $Jdk "bin\java.exe")
    if ($major -and $major -lt 17) {
        Write-Host "$Jdk is Java $major; Spark 4.1 needs Java 17 or later" -ForegroundColor Yellow
        $ok = $false
    } else {
        $env:JAVA_HOME = $Jdk
        # JAVA_HOME\bin goes first, ahead of any system Java (for example a Java 11 install), for this window only
        $jbin = Join-Path $Jdk "bin"
        $env:Path = (@($jbin) + ($env:Path -split ";" | Where-Object { $_ -and ($_.TrimEnd("\") -ne $jbin.TrimEnd("\")) })) -join ";"
        Write-Host "JAVA_HOME   = $Jdk (Java $major, first on PATH for this window)"
    }
} else {
    $sys = Get-Command java -ErrorAction SilentlyContinue
    if ($sys) {
        $m = Get-JavaMajor $sys.Source
        Write-Host "Only Java $m found ($($sys.Source)). Spark 4.1 needs Java 17 or later." -ForegroundColor Yellow
    } else {
        Write-Host "No Java found." -ForegroundColor Yellow
    }
    Write-Host "Unzip a Java 17 JDK (Temurin 17, Windows x64, .zip) into $Tools so there is a folder like jdk-17.0.x+y\bin\java.exe, then run this script again. The system Java can stay installed." -ForegroundColor Yellow
    $ok = $false
}
if (Test-Path (Join-Path $Hadoop "bin\winutils.exe")) {
    $env:HADOOP_HOME = $Hadoop
    $env:Path = (Join-Path $Hadoop "bin") + ";" + $env:Path
    Write-Host "HADOOP_HOME = $Hadoop"
    if (-not (Test-Path (Join-Path $Hadoop "bin\hadoop.dll"))) {
        Write-Host "hadoop.dll is missing from $Hadoop\bin; put it next to winutils.exe" -ForegroundColor Yellow
    }
} else {
    Write-Host "winutils.exe not found in $Hadoop\bin" -ForegroundColor Yellow
    $ok = $false
}
if ($Jar -and (Test-Path $Jar)) {
    $env:PRISM_SPARK_JARS = $Jar
    Write-Host "PRISM_SPARK_JARS = $Jar"
} else {
    Write-Host "No Iceberg runtime jar under $Tools\jars: Spark downloads it from Maven Central on first use"
}
# Spark starts Python workers with this interpreter (the active venv)
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if ($py) { $env:PYSPARK_PYTHON = $py; $env:PYSPARK_DRIVER_PYTHON = $py }

if ($ok) { Write-Host "Ready. Check with: python -m prism engines" -ForegroundColor Green }

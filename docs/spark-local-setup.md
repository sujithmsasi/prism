# Running the Spark engine on a laptop (no admin rights)

The Spark engine (D64) runs the same published specs as the default local engine, with PySpark and Iceberg
`MERGE INTO`. It is optional: the local engine (PyIceberg, no Java) stays the default, and Run now only offers
Spark when this set-up is complete. Nothing below needs administrator rights or changes system settings.

## Quick set-up: one script (D67)

```powershell
cd <your prism clone>
.venv\Scripts\Activate.ps1
Set-ExecutionPolicy -Scope Process Bypass   # only if scripts are blocked; affects this window only
.\scripts\setup-spark.ps1                   # add -Proxy http://<proxy>:<port> if downloads time out
python -m prism serve                       # any new window works from now on
```

`setup-spark.ps1` does everything in the table below, under `%USERPROFILE%\tools`, and skips what is already there:

- **Java 17 JDK**: Azul Zulu 17 by default (the same vendor as a Zulu 11 already installed), or `-Vendor temurin`. It asks the vendor's own API for the latest .zip (api.azul.com or api.adoptium.net), downloads it from the vendor's site (cdn.azul.com, or Adoptium's GitHub releases) and checks its SHA-256 against the checksum the vendor publishes. Both are free, TCK-certified OpenJDK builds. Oracle's own JDK 17 is not used: its licence changed in 2024 and it has no zip API; any JDK 17 zip works with `-JdkZip`.
- **winutils.exe and hadoop.dll**: copied from the repo's `tools/hadoop/bin` (Hadoop 3.3.6, committed unchanged from the community winutils repository at a pinned commit; source, licence and SHA-256 in `tools/hadoop/README.md`) and checked against those SHA-256 values. `-DownloadHadoop` downloads the same files from that commit instead; `-WinutilsDir` takes your own copies. They are community builds, not Apache releases: if a policy blocks them, keep the local engine for the demo.
- **PySpark** at the exact version PRISM pins (`pyspark==4.1.4`, the `spark` extra in `pyproject.toml`): `pip install -e ".[spark]"` in the active venv, which also puts a downgraded or upgraded PySpark back (`-SkipPip` to leave it out; pip uses `-Proxy` too).
- **Iceberg Spark runtime jar** built for that Spark (D88): the script asks the installed PySpark for its Spark line and Scala version (`iceberg-spark-runtime-4.1_2.13` for PySpark 4.1) and fetches that artifact from Maven Central (or your mirror with `-MavenRepo`), checked against Maven's published SHA-1. Keep the jar's Maven file name: prism reads the Spark version from it.
- **.env**: writes `JAVA_HOME`, `HADOOP_HOME` and `PRISM_SPARK_JARS`, which prism reads at start, so neither `spark-env.ps1` nor a system-wide variable is needed. A `JAVA_HOME` set in the terminal wins, unless it points to Java older than 17 (for example a system-wide Java 11).

Proxy: the script uses the Windows proxy with your Windows sign-in by default; `-Proxy` and `-ProxyCredential (Get-Credential)` override it. When downloads are blocked, fetch the files in a browser and pass them: `-JdkZip <zip>`, `-JarPath <jar>` (winutils comes from the repo, so it needs no download).

## What to download (by hand, if you do not use the script)

| What | Where to get it | Put it in | Size |
| --- | --- | --- | --- |
| Java 17 JDK, **.zip** (not .msi) | Eclipse Temurin 17, Windows x64, package "JDK", file type ".zip" (adoptium.net). Java 21 works too. | `%USERPROFILE%\tools\jdk-17.0.x+y` (unzip; the folder has `bin\java.exe`) | ~190 MB |
| `winutils.exe` and `hadoop.dll` | In this repo: `tools/hadoop/bin` (Hadoop 3.3.6; see `tools/hadoop/README.md`). Only these two files are needed. | `%USERPROFILE%\tools\hadoop\bin` | ~1 MB |
| PySpark 4.1 | `pip install -e ".[spark]"` in the prism virtual environment | the venv | ~450 MB |
| Iceberg Spark runtime | Downloaded by Spark from Maven Central on the first run. Behind a proxy that blocks this, download `org/apache/iceberg/iceberg-spark-runtime-4.1_2.13/1.11.0/iceberg-spark-runtime-4.1_2.13-1.11.0.jar` from Maven Central by hand. | `%USERPROFILE%\tools\jars` | 48 MB |

Notes:

- Use folders without spaces (`%USERPROFILE%\tools` is fine when the user name has no spaces; otherwise use something like `D:\tools`).
- `winutils.exe` and `hadoop.dll` are what Hadoop's local file system needs on Windows to write files; without them Spark fails with "HADOOP_HOME and hadoop.home.dir are unset" or an `UnsatisfiedLinkError`. If a security policy blocks community binaries, keep the local engine for the demo and run Spark in Glue or EMR (the production path, D47).
- Python 3.11 to 3.14 (PySpark 4.1 supports 3.10 to 3.14); Spark's Python workers always run the same Python as prism (D88). Java 17 or later. A system Java 11 (`java -version` says 11) can stay installed: the portable JDK 17 is used through `JAVA_HOME`, put first on `PATH` for the window, and `prism engines` shows both.

## Every new terminal (only without setup-spark.ps1)

`spark-env.ps1` sets the variables for one PowerShell window only:

```powershell
cd <your prism clone>
.venv\Scripts\Activate.ps1
Set-ExecutionPolicy -Scope Process Bypass   # only if scripts are blocked; affects this window only
. .\scripts\spark-env.ps1                   # the leading dot keeps JAVA_HOME and HADOOP_HOME in this window
python -m prism engines                     # "ok  spark" when everything is found
python -m prism engines --start             # optional: starts Spark once and fetches the Iceberg jar
```

`spark-env.ps1` looks in `%USERPROFILE%\tools` for `jdk-17*` or `zulu17*`, `hadoop\bin\winutils.exe` and `jars\iceberg-spark-runtime-*.jar`, and sets `JAVA_HOME`, `HADOOP_HOME`, `PATH`, `PRISM_SPARK_JARS` and `PYSPARK_PYTHON`. Pass `-Jdk`, `-Hadoop` or `-Jar` for other places. The same by hand:

```powershell
$env:JAVA_HOME = "$env:USERPROFILE\tools\jdk-17.0.13+11"
$env:HADOOP_HOME = "$env:USERPROFILE\tools\hadoop"
$env:Path = "$env:JAVA_HOME\bin;$env:HADOOP_HOME\bin;$env:Path"
$env:PRISM_SPARK_JARS = "$env:USERPROFILE\tools\jars\iceberg-spark-runtime-4.1_2.13-1.11.0.jar"   # optional
```

Then start the app from the same window (`python -m prism serve`), so the server sees the variables. macOS and Linux need only Java 17 (`JAVA_HOME`) and `pip install -e ".[spark]"`.

## Using it

- **UI**: on an object page, pick "Engine: Spark" next to Run now. The first Spark run starts the session (10 to 30 seconds, longer while the jar downloads); later runs reuse it. A run log opens while Spark runs: pipeline steps, snapshot ids, MERGE counts, controls and Spark's warnings. Spark's own lines (stages and Iceberg commits) are folded away; tick "Show N Spark lines" to see them. They are also in `warehouse/_prism/logs/spark.log`. Each run's log stays available from the Log button on the Runs tab. The Runs tab shows which engine loaded each run, and the Data tab has "Local tables" and "Spark tables".
- **Models** (base and master): the Verify and Review steps of a model have the same Engine choice. On Spark the model SQL runs in Spark SQL over the Spark datalake tables (load the inputs on Spark first) and Run writes `base.<model>` or `master.<model>` in the Spark catalog; the SQL window shows the Spark SQL as run, and each run keeps its log (D66).
- **CLI**: `python -m prism demo --engine spark` (the four Adyen samples), `python -m prism run --spec <spec> --engine spark [--business-date 2026-11-30]`, `python -m prism show --engine spark --layer datalake`, and `python -m prism runs` for the run control (runs, layer counts, failed controls).
- **Time**: most of a small load is Spark planning its queries, not the data. On a Linux machine with 4 cores the customer sample (300 records, four tables) takes about 20 seconds as the first load after a start, and its second file about 15. The local engine loads the same files in about a second, so it is the better choice for daily work with small files (D182).
- Each engine keeps its own tables (`warehouse/` for local, `warehouse/spark/` for Spark) and its own record of loaded files, so a file loaded by one engine still runs on the other. Run every file of an object on the same engine (for example both Qlik files on Spark). "Reset local data" clears both.

## Troubleshooting

| Message | Fix |
| --- | --- |
| `Java not found` in `prism engines` or on the Engine menu | `JAVA_HOME` is not set in this window: dot-source `spark-env.ps1` again |
| `winutils.exe not found` | put `winutils.exe` and `hadoop.dll` in `%HADOOP_HOME%\bin` |
| `Only Java 11 found ...; Spark 4.1 needs Java 17` | only a system Java 11 (for example Zulu 11) is installed: run `setup-spark.ps1` (or unzip a JDK 17 into `%USERPROFILE%\tools` and dot-source `spark-env.ps1`). The system Java can stay; nothing is uninstalled |
| `JAVA_HOME points to Java 11` | `JAVA_HOME` is set (often by the Java 11 installer) to the old Java: run `setup-spark.ps1` (.env's JDK 17 then wins over a Java 11 `JAVA_HOME`), or dot-source `spark-env.ps1` |
| `Note: java on PATH is Java 11` (Spark still ok) | harmless: Spark uses `JAVA_HOME`, and `spark-env.ps1` and the server put `JAVA_HOME\bin` first on `PATH` |
| The first run hangs, then fails on `iceberg-spark-runtime` | Maven Central is blocked: download the jar and set `PRISM_SPARK_JARS` |
| `Failed to delete ... spark-...` warnings when the server stops | harmless on Windows (temp files still open); delete `%TEMP%\spark-*` later |
| `The Iceberg runtime in PRISM_SPARK_JARS (iceberg-spark-runtime-4.1_2.13-...) is built for Spark 4.1 ..., but this environment starts PySpark 4.0.1` (before D88: `NoSuchMethodError ... ParserInterface.$init$` at `IcebergSparkSqlExtensionsParser`) | another `pip install` changed PySpark in the venv. Run `pip show pyspark` (Required-by names what pulled it in), then `pip install "pyspark==4.1.4"` (or `pip install -e ".[spark]"`), `python -m prism engines`, and restart `python -m prism serve`. The jar can stay. Keep other Spark tools in their own venv |
| `SPARK_HOME points to Spark ...` | a Spark installed elsewhere set `SPARK_HOME`, and PySpark starts that Spark instead of its own: `Remove-Item Env:SPARK_HOME` for this window, remove it from your user environment variables, and restart prism |
| `Note: PRISM is tested on Spark 4.1 and this is Spark ...` (Spark still ok) | no jar is configured, so prism fetches the runtime for that Spark; `pip install "pyspark==4.1.4"` to get back to the tested version |
| `[PYTHON_VERSION_MISMATCH] Python in worker has different version: 3.12 than that in driver: 3.14` | a `PYSPARK_PYTHON` in your environment names another Python. Since D88 prism starts Spark's workers with the Python that runs prism (`prism engines` and the Engine menu note the variable it overrode); restart `python -m prism serve`. To clear it for good, remove `PYSPARK_PYTHON` from your user environment variables |
| `Python worker failed to connect back` | `PYSPARK_PYTHON` points elsewhere: restart prism (D88), or run `spark-env.ps1` with the venv active |
| `PySpark ... supports Python 3.10 to 3.14, and PRISM runs on Python 3.15` | make the venv again with a supported Python: `deactivate`, `Rename-Item .venv .venv-old`, `py -3.14 -m venv .venv`, `.venv\Scripts\Activate.ps1`, `python -m pip install -e ".[dev,spark]"` (add `ai-bedrock` or `ai` as before), then `.\scripts\setup-spark.ps1` (its downloads are skipped) |

## How this maps to Glue or EMR

The engine builds its Spark session from `config.yaml`'s `spark:` block. Locally it uses an Iceberg Hadoop catalog in `warehouse/spark`; in AWS the same code runs with `spark.catalog` set to the Glue catalog (`type: glue`, `warehouse: s3://<bucket>/<prefix>`) and the run control in the metadata database. Glue 5 is on Spark 3.5: use `iceberg-spark-runtime-3.5_2.12` there; the engine uses only DataFrames and `MERGE INTO`, which both versions support.

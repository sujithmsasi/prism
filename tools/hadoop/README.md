# Hadoop helpers for Spark on Windows

`bin/winutils.exe` and `bin/hadoop.dll` are what Hadoop's local file system needs to write files on Windows.
Spark runs without them on macOS and Linux. `scripts/setup-spark.ps1` copies them to `%USERPROFILE%\tools\hadoop\bin`
and sets `HADOOP_HOME` in `.env` (D67, D68).

| File | SHA-256 | Size |
| --- | --- | --- |
| `bin/winutils.exe` | `496a591eb1e67df2a620f710d529ba6ddfe1c19149e6647cc4e320bb0efd8553` | 119,296 bytes |
| `bin/hadoop.dll` | `d7ab36a68518748cef142be2da5069b4c763c2cd764c1d2e6ac48c7200405be3` | 78,848 bytes |

- Source: the community repository https://github.com/cdarlint/winutils, folder `hadoop-3.3.6/bin`, commit
  `7386986d5d8a079b5cd4464f4599766dd27e7d13`. They are committed unchanged (not renamed, not repacked).
- Hadoop version: 3.3.6, 64-bit. Spark 4.1 ships Hadoop 3.4 client jars; the 3.3.x native helpers work with them
  for local files.
- These are prebuilt by a community maintainer from the Apache Hadoop sources, not released by Apache. They carry the
  builder's own debug-symbol paths. Check that your organisation allows them on the laptop; if not, keep the local
  engine and run Spark in Glue or EMR (D47).
- Licence: Apache Hadoop is under the Apache License 2.0 (https://www.apache.org/licenses/LICENSE-2.0).

Check a copy in PowerShell:

```powershell
Get-FileHash tools\hadoop\bin\winutils.exe, tools\hadoop\bin\hadoop.dll -Algorithm SHA256
```

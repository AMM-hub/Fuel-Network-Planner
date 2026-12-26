param(
    [switch]$VerifyRestore
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$ComposeFile = Join-Path $RepoRoot "infra\compose\docker-compose.yml"
$EnvFile = Join-Path $RepoRoot ".env"
$BackupDir = Join-Path $RepoRoot "infra\backups"
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$DumpFile = Join-Path $BackupDir "fuelnet_$Timestamp.dump"
$ContainerDump = "/tmp/fuelnet_backup_$Timestamp.dump"
$VerifyDb = "fuelnet_restore_check"

function Invoke-Compose {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Args)
    & docker compose --env-file $EnvFile -f $ComposeFile @Args
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose failed: $($Args -join ' ')"
    }
}

Write-Host "Creating custom-format pg_dump inside db container..."
Invoke-Compose exec -T db pg_dump -U fuelnet -Fc -f $ContainerDump fuelnet
Invoke-Compose cp "db:$ContainerDump" $DumpFile
Invoke-Compose exec -T db rm -f $ContainerDump

$SizeBytes = (Get-Item $DumpFile).Length
Write-Host "Backup saved: $DumpFile ($SizeBytes bytes)"

if ($VerifyRestore) {
    $VerifyDump = "/tmp/fuelnet_verify_$Timestamp.dump"
    try {
        Write-Host "Verifying restore into disposable database '$VerifyDb'..."
        Invoke-Compose cp $DumpFile "db:$VerifyDump"
        Invoke-Compose exec -T db psql -U fuelnet -d postgres -c "DROP DATABASE IF EXISTS $VerifyDb;"
        Invoke-Compose exec -T db psql -U fuelnet -d postgres -c "CREATE DATABASE $VerifyDb;"
        Invoke-Compose exec -T db psql -U fuelnet -d $VerifyDb -c "CREATE EXTENSION IF NOT EXISTS postgis; CREATE EXTENSION IF NOT EXISTS pgcrypto;"
        & docker compose --env-file $EnvFile -f $ComposeFile exec -T db pg_restore -U fuelnet -d $VerifyDb --no-owner --no-privileges $VerifyDump
        if ($LASTEXITCODE -ne 0) {
            throw "pg_restore exited with code $LASTEXITCODE"
        }

        $Stations = (& docker compose --env-file $EnvFile -f $ComposeFile exec -T db psql -U fuelnet -d $VerifyDb -tAc "SELECT COUNT(*) FROM fnp.stations;").Trim()
        $Hourly   = (& docker compose --env-file $EnvFile -f $ComposeFile exec -T db psql -U fuelnet -d $VerifyDb -tAc "SELECT COUNT(*) FROM fnp.station_hourly_grade;").Trim()
        $Cells    = (& docker compose --env-file $EnvFile -f $ComposeFile exec -T db psql -U fuelnet -d $VerifyDb -tAc "SELECT COUNT(*) FROM fnp.demand_cells;").Trim()
        $Roads    = (& docker compose --env-file $EnvFile -f $ComposeFile exec -T db psql -U fuelnet -d $VerifyDb -tAc "SELECT COUNT(*) FROM fnp.road_segments;").Trim()

        Write-Host "Restore row counts -> stations=$Stations, station_hourly_grade=$Hourly, demand_cells=$Cells, road_segments=$Roads"
        if ($Stations -ne "24" -or $Hourly -ne "155520" -or $Cells -ne "539" -or $Roads -ne "12266") {
            throw "Row count mismatch in restored DB!"
        }
        Write-Host "BACKUP & RESTORE VERIFICATION PASSED."
    } finally {
        & docker compose --env-file $EnvFile -f $ComposeFile exec -T db psql -U fuelnet -d postgres -c "DROP DATABASE IF EXISTS $VerifyDb;" | Out-Null
        & docker compose --env-file $EnvFile -f $ComposeFile exec -T db rm -f $VerifyDump | Out-Null
    }
}

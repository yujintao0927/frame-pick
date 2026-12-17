param([Parameter(Mandatory)][string]$Runtime)
$ErrorActionPreference = "Stop"
$id = (Get-Content -LiteralPath (Join-Path $Runtime "container-id") -Raw).Trim()
if ($id -cnotmatch '^[0-9a-f]{64}$') { throw "Invalid experiment container ID" }
$sql = "BEGIN READ ONLY; SELECT revision,id AS job_id,epoch,state,count(result) AS registered,count(digest) AS hashes,count(evidence) AS receipts FROM exports GROUP BY revision,id,epoch,state ORDER BY revision,id; COMMIT;"
& docker exec $id psql -X -q -v ON_ERROR_STOP=1 -U postgres --csv -c $sql
exit $LASTEXITCODE

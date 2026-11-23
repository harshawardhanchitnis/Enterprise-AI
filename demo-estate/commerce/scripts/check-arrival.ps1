<#
.SYNOPSIS
Check the presence and age of an expected commerce input file.
.DESCRIPTION
Example only. This script is indexed as evidence and is never run.
Missing or stale files must be investigated before rerunning the warehouse job.
#>
param(
    [Parameter(Mandatory=$true)][string]$DropPath,
    [int]$MaxAgeHours = 24
)
$item = Get-Item -LiteralPath $DropPath -ErrorAction Stop
if ($item.PSIsContainer) { throw "Expected a file, received a directory." }
if (([DateTime]::UtcNow - $item.LastWriteTimeUtc).TotalHours -gt $MaxAgeHours) {
    throw "The expected commerce input file is stale."
}
Write-Output "Commerce input file is present and within the configured age."

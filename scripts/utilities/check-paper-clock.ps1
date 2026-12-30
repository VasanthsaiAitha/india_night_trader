# Probe only. Redirect stdout to clock-health.json in the active session directory if desired.
$service = Get-Service -Name W32Time -ErrorAction SilentlyContinue
$lines = & w32tm /stripchart /computer:time.windows.com /samples:3 /period:1 /dataonly 2>&1
$offsets = @(foreach ($line in $lines) {
    if ([string]$line -match '([+-][0-9]+[.,][0-9]+)s\s*$') {
        [double]::Parse($Matches[1].Replace(',', '.'), [Globalization.CultureInfo]::InvariantCulture)
    }
})
[ordered]@{
    measured_at = [DateTimeOffset]::UtcNow.ToString('o')
    service = [string]$service.Status
    samples_seconds = $offsets
    source = 'time.windows.com'
} | ConvertTo-Json -Compress

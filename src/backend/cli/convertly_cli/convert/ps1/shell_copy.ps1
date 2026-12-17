$ErrorActionPreference = 'Stop'
$staging = $env:CONVERTLY_STAGING
$folder = $env:CONVERTLY_FOLDER
$shell = New-Object -ComObject Shell.Application
$from = $shell.Namespace($staging)
$to = $shell.Namespace($folder)
if ($null -eq $from -or $null -eq $to) { exit 2 }
$files = @(Get-ChildItem -LiteralPath $staging -File -Force)
foreach ($file in $files) {
    # A name taken meanwhile: never let the shell replace it, nor ask about it.
    if (Test-Path -LiteralPath ([IO.Path]::Combine($folder, $file.Name))) { exit 3 }
}
$to.CopyHere($from.Items(), [int]$env:CONVERTLY_FLAGS)
$deadline = [DateTime]::UtcNow.AddSeconds([int]$env:CONVERTLY_WAIT)
$busy = @{}
function Test-Arrived($file) {
    $path = [IO.Path]::Combine($folder, $file.Name)
    if (-not [IO.File]::Exists($path)) { return $false }
    try {
        # Shared, so a sync client, virus scanner or the indexer reading it does not hold us up.
        $stream = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite')
        # The copy dates the file only once it is done; a full length alone may be preallocated.
        try {
            return $stream.Length -eq $file.Length -and [IO.File]::GetLastWriteTimeUtc($path) -eq $file.LastWriteTimeUtc
        } finally { $stream.Dispose() }
    } catch [IO.IOException] {
        # The copy still writes it, or another program locked it: whole and dated, it is busy only briefly.
        $info = [IO.FileInfo]::new($path)
        if ($info.Length -ne $file.Length -or $info.LastWriteTimeUtc -ne $file.LastWriteTimeUtc) { return $false }
        if (-not $busy.ContainsKey($file.Name)) { $busy[$file.Name] = [DateTime]::UtcNow }
        return ([DateTime]::UtcNow - $busy[$file.Name]).TotalSeconds -gt 2
    } catch { return $false }
}
while (@($files | Where-Object { -not (Test-Arrived $_) }).Count -gt 0) {
    if ([DateTime]::UtcNow -gt $deadline) { exit 1 }
    Start-Sleep -Milliseconds 100
}
exit 0

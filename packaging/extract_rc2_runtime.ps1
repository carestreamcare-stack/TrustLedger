# SPDX-License-Identifier: MPL-2.0
param(
    [Parameter(Mandatory)][string]$Msi,
    [Parameter(Mandatory)][string]$Destination,
    [string]$SevenZip = "$env:ProgramFiles\7-Zip\7z.exe"
)
$ErrorActionPreference = 'Stop'
$Msi = (Resolve-Path -LiteralPath $Msi).Path
$Destination = (New-Item -ItemType Directory -Path $Destination).FullName
$flat = New-Item -ItemType Directory -Path (Join-Path $Destination '_cabinet')
& $SevenZip e -y "-o$($flat.FullName)" $Msi | Out-Host
if ($LASTEXITCODE) { throw 'Cabinet extraction failed' }

# Reconstruct the payload using the MSI tables in read-only mode.
$installer = New-Object -ComObject WindowsInstaller.Installer
$database = $installer.OpenDatabase($Msi, 0)
function Read-Table([string]$Sql, [int]$Count) {
    $view = $database.OpenView($Sql)
    [void]$view.Execute()
    try {
        while ($record = $view.Fetch()) {
            ,@(for ($i = 1; $i -le $Count; $i++) { $record.StringData($i) })
        }
    } finally { [void]$view.Close() }
}
$directories = @{}
foreach ($row in (Read-Table 'SELECT `Directory`,`Directory_Parent`,`DefaultDir` FROM `Directory`' 3)) {
    $directories[$row[0]] = @($row[1], ($row[2].Split('|')[-1]))
}
$components = @{}
foreach ($row in (Read-Table 'SELECT `Component`,`Directory_` FROM `Component`' 2)) {
    $components[$row[0]] = $row[1]
}
$runtime = New-Item -ItemType Directory -Path (Join-Path $Destination 'runtime')
$count = 0
foreach ($row in (Read-Table 'SELECT `File`,`Component_`,`FileName`,`FileSize` FROM `File`' 4)) {
    $directory = $components[$row[1]]
    $relative = $row[2].Split('|')[-1]
    while ($directory -ne 'INSTALLDIR') {
        if (!$directories.ContainsKey($directory)) { throw "Unknown directory $directory" }
        $parent, $segment = $directories[$directory]
        $relative = Join-Path $segment $relative
        $directory = $parent
    }
    $target = [IO.Path]::GetFullPath((Join-Path $runtime.FullName $relative))
    if (!$target.StartsWith($runtime.FullName + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'MSI path escaped the extraction directory'
    }
    $blob = Get-Item -LiteralPath (Join-Path $flat.FullName $row[0])
    if ($blob.Length -ne [long]$row[3]) { throw "Unexpected payload size for $relative" }
    New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
    Copy-Item -LiteralPath $blob.FullName -Destination $target
    $count++
}
if ($count -ne 171) { throw "Expected 171 Windows RC2 payload files, got $count" }
$runtime.FullName

# SPDX-License-Identifier: MPL-2.0
# Native Windows Installer + cabinet + thin .NET bootstrap; no third-party download.
param([string]$Python='python')
$ErrorActionPreference='Stop'
$releaseRoot=Split-Path $PSScriptRoot -Parent
$sourceRoot=Join-Path $releaseRoot 'dist/TrustLedger'
$work=Join-Path $releaseRoot ('build/installer-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -Force | Out-Null
$msiPath=Join-Path $work 'TrustLedger.msi'
$installer=New-Object -ComObject WindowsInstaller.Installer
$database=$installer.OpenDatabase($msiPath,3)
$columns=@{}
function Sql([string]$statement){
    if($statement -match '^CREATE TABLE `([^`]+)`'){$table=$Matches[1];$columns[$table]=@([regex]::Matches($statement,'`([^`]+)` (?:CHAR|SHORT|LONG)') | ForEach-Object {$_.Groups[1].Value})}
    if($statement -match '^INSERT INTO `([^`]+)` VALUES'){$table=$Matches[1];$names=($columns[$table] | ForEach-Object {'`'+$_+'`'}) -join ',';$statement=$statement.Replace(' VALUES',' ('+$names+') VALUES')}
    try{$view=$database.OpenView($statement);$view.Execute();$view.Close()}catch{throw ('Installer SQL failed: '+$statement+'; '+$_)}
}
function Quote([string]$value){return "'"+$value.Replace("'","''")+"'"}
function StableGuid([string]$value){$sha=[Security.Cryptography.SHA256]::Create();try{$bytes=$sha.ComputeHash([Text.Encoding]::UTF8.GetBytes('TrustLedger:'+ $value.ToLowerInvariant()));return '{'+([guid]::new([byte[]]$bytes[0..15])).ToString().ToUpper()+'}'}finally{$sha.Dispose()}}
Sql 'CREATE TABLE `Property` (`Property` CHAR(72) NOT NULL, `Value` CHAR(0) NOT NULL PRIMARY KEY `Property`)'
Sql 'CREATE TABLE `Directory` (`Directory` CHAR(72) NOT NULL, `Directory_Parent` CHAR(72), `DefaultDir` CHAR(255) NOT NULL LOCALIZABLE PRIMARY KEY `Directory`)'
Sql 'CREATE TABLE `Component` (`Component` CHAR(72) NOT NULL, `ComponentId` CHAR(38), `Directory_` CHAR(72) NOT NULL, `Attributes` SHORT NOT NULL, `Condition` CHAR(255), `KeyPath` CHAR(72) PRIMARY KEY `Component`)'
Sql 'CREATE TABLE `Feature` (`Feature` CHAR(38) NOT NULL, `Feature_Parent` CHAR(38), `Title` CHAR(64) LOCALIZABLE, `Description` CHAR(255) LOCALIZABLE, `Display` SHORT, `Level` SHORT NOT NULL, `Directory_` CHAR(72), `Attributes` SHORT NOT NULL PRIMARY KEY `Feature`)'
Sql 'CREATE TABLE `FeatureComponents` (`Feature_` CHAR(38) NOT NULL, `Component_` CHAR(72) NOT NULL PRIMARY KEY `Feature_`, `Component_`)'
Sql 'CREATE TABLE `File` (`File` CHAR(72) NOT NULL, `Component_` CHAR(72) NOT NULL, `FileName` CHAR(255) NOT NULL LOCALIZABLE, `FileSize` LONG NOT NULL, `Version` CHAR(72), `Language` CHAR(20), `Attributes` SHORT, `Sequence` SHORT NOT NULL PRIMARY KEY `File`)'
Sql 'CREATE TABLE `Media` (`DiskId` SHORT NOT NULL, `LastSequence` LONG NOT NULL, `DiskPrompt` CHAR(64) LOCALIZABLE, `Cabinet` CHAR(255), `VolumeLabel` CHAR(32), `Source` CHAR(72) PRIMARY KEY `DiskId`)'
Sql 'CREATE TABLE `Shortcut` (`Shortcut` CHAR(72) NOT NULL, `Directory_` CHAR(72) NOT NULL, `Name` CHAR(128) NOT NULL LOCALIZABLE, `Component_` CHAR(72) NOT NULL, `Target` CHAR(72), `Arguments` CHAR(255), `Description` CHAR(255) LOCALIZABLE, `Hotkey` SHORT, `Icon_` CHAR(72), `IconIndex` SHORT, `ShowCmd` SHORT, `WkDir` CHAR(72), `DisplayResourceDLL` CHAR(255), `DisplayResourceId` LONG, `DescriptionResourceDLL` CHAR(255), `DescriptionResourceId` LONG PRIMARY KEY `Shortcut`)'
Sql 'CREATE TABLE `Registry` (`Registry` CHAR(72) NOT NULL, `Root` SHORT NOT NULL, `Key` CHAR(255) NOT NULL LOCALIZABLE, `Name` CHAR(255) LOCALIZABLE, `Value` CHAR(0) LOCALIZABLE, `Component_` CHAR(72) NOT NULL PRIMARY KEY `Registry`)'
Sql 'CREATE TABLE `RemoveFile` (`FileKey` CHAR(72) NOT NULL, `Component_` CHAR(72) NOT NULL, `FileName` CHAR(255) LOCALIZABLE, `DirProperty` CHAR(72) NOT NULL, `InstallMode` SHORT NOT NULL PRIMARY KEY `FileKey`)'
Sql 'CREATE TABLE `Upgrade` (`UpgradeCode` CHAR(38) NOT NULL, `VersionMin` CHAR(20), `VersionMax` CHAR(20), `Language` CHAR(255), `Attributes` LONG NOT NULL, `Remove` CHAR(255), `ActionProperty` CHAR(72) NOT NULL PRIMARY KEY `UpgradeCode`, `VersionMin`, `VersionMax`, `Language`, `Attributes`)'
foreach($table in @('InstallExecuteSequence','InstallUISequence')){Sql ('CREATE TABLE `'+$table+'` (`Action` CHAR(72) NOT NULL, `Condition` CHAR(255), `Sequence` SHORT PRIMARY KEY `Action`)')}
$version='0.5.6';$product='{5E551103-2026-4505-9550-000000000004}'
$configPath=Join-Path $PSScriptRoot 'private_beta_config.json'
if(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'active-release-config.json')){$configPath=Join-Path $PSScriptRoot 'active-release-config.json'}
if(Test-Path -LiteralPath $configPath){$beta=Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json;$version=$beta.msi_version;$product=$beta.product_code}
$policy=Join-Path (Split-Path $releaseRoot -Parent) 'release_management/versioning.py'
if(-not (Test-Path $policy)){$policy=Join-Path $PSScriptRoot 'versioning.py'}
$mapped=& $Python -B $policy --config $configPath
if($LASTEXITCODE){throw 'Application/MSI version mapping failed'}
$metadata=$mapped | ConvertFrom-Json
$version=$metadata.msi_version

    $payload=(Get-ChildItem -LiteralPath $sourceRoot -File -Recurse | Sort-Object FullName | ForEach-Object {[IO.Path]::GetRelativePath($sourceRoot,$_.FullName)+':'+(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash}) -join "`n"
    # Authoring changes also require a distinct upgrade identity; payload-only
    # identity incorrectly treated corrected File/Component tables as maintenance.
    $authoring=(Get-FileHash -LiteralPath $PSCommandPath -Algorithm SHA256).Hash+':'+(Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'Setup.cs') -Algorithm SHA256).Hash
if($beta -and $beta.release_scope -like 'owner personal*'){$product=StableGuid ('OwnerPayload:'+$version+':'+$payload+':'+$authoring)}
if($metadata.version.Split('.').Count -eq 4){$product=StableGuid ('ApplicationVersion:'+$metadata.version)}
$properties=@{ProductCode=$product;UpgradeCode='{5E551103-2026-4505-9550-000000000002}';ProductName='TrustLedger';ProductVersion=$version;ProductLanguage='1033';Manufacturer='TrustLedger';INSTALLLEVEL='1';ARPCOMMENTS='Local trust administration. User records are stored separately and retained on removal.';ARPNOMODIFY='1';SecureCustomProperties='OLDPRODUCTS;NEWERPRODUCTS'}
foreach($key in $properties.Keys){Sql ('INSERT INTO `Property` VALUES ('+(Quote $key)+','+(Quote $properties[$key])+')')}
foreach($row in @(@('TARGETDIR',$null,'SourceDir'),@('LocalAppDataFolder','TARGETDIR','.'),@('UserPrograms','LocalAppDataFolder','Programs'),@('INSTALLDIR','UserPrograms','TRUSTL~1|TrustLedger'),@('ProgramMenuFolder','TARGETDIR','.'),@('AppMenu','ProgramMenuFolder','TRUSTL~1|TrustLedger'),@('DesktopFolder','TARGETDIR','.'))){$parent=if($row[1]){Quote $row[1]}else{'NULL'};Sql ('INSERT INTO `Directory` VALUES ('+(Quote $row[0])+','+$parent+','+(Quote $row[2])+')')}
Sql "INSERT INTO ``Feature`` VALUES ('Main',NULL,'TrustLedger','Desktop application',1,1,'INSTALLDIR',0)"
Sql "INSERT INTO ``Feature`` VALUES ('DesktopShortcut',NULL,'Desktop shortcut','Desktop shortcut',2,1,NULL,0)"
$directories=@{''='INSTALLDIR'};$sequence=0;$ddf=[Collections.Generic.List[string]]::new()
$ddf.Add('.OPTION EXPLICIT');$ddf.Add('.Set CabinetNameTemplate=trustledger.cab');$ddf.Add('.Set DiskDirectoryTemplate="'+$work+'"');$ddf.Add('.Set CompressionType=MSZIP');$ddf.Add('.Set Cabinet=on');$ddf.Add('.Set Compress=on');$ddf.Add('.Set MaxDiskSize=0')
$exeComponent=$null
$cabInput=Join-Path $work 'cab-input';New-Item -ItemType Directory -Path $cabInput | Out-Null
foreach($file in (Get-ChildItem -LiteralPath $sourceRoot -Recurse -File | Sort-Object FullName)){
    $relative=[IO.Path]::GetRelativePath($sourceRoot,$file.FullName);$directory=[IO.Path]::GetDirectoryName($relative)
    if(-not $directories.ContainsKey($directory)){
        $parts=$directory.Split([IO.Path]::DirectorySeparatorChar);$current='';$parent='INSTALLDIR'
        foreach($part in $parts){$current=if($current){Join-Path $current $part}else{$part};if(-not $directories.ContainsKey($current)){$id='D'+$directories.Count;$directories[$current]=$id;Sql ('INSERT INTO `Directory` VALUES ('+(Quote $id)+','+(Quote $parent)+','+(Quote ($id+'|'+$part))+')')};$parent=$directories[$current]}
    }
    # File/component table identifiers must not refer to different files when
    # additional bundled resources shift enumeration order in a later build.
    $sequence++;$stable=(StableGuid ('File:'+ $relative)).Trim('{}').Replace('-','');$id='F'+$stable;$component='C'+$stable;$directoryId=$directories[$directory]
    Sql ('INSERT INTO `Component` VALUES ('+(Quote $component)+','+(Quote (StableGuid $relative))+','+(Quote $directoryId)+',256,NULL,'+(Quote $id)+')')
    Sql ('INSERT INTO `FeatureComponents` VALUES (''Main'','+(Quote $component)+')')
    $fileVersion='NULL'
    if($file.Extension -in @('.exe','.dll','.pyd')){
        $info=[Diagnostics.FileVersionInfo]::GetVersionInfo($file.FullName)
        if($info.FileVersion){$fileVersion=Quote ($info.FileMajorPart.ToString()+'.'+$info.FileMinorPart+'.'+$info.FileBuildPart+'.'+$info.FilePrivatePart)}
    }
    Sql ('INSERT INTO `File` VALUES ('+(Quote $id)+','+(Quote $component)+','+(Quote ('F'+$sequence.ToString('D7')+'.DAT|'+$file.Name))+','+$file.Length+','+$fileVersion+',NULL,16384,'+$sequence+')')
    # MakeCAB still has legacy path limits. Flat staging keeps every payload byte
    # while MSI Directory/File tables retain the full installation hierarchy.
    $cabSource=Join-Path $cabInput $id
    Copy-Item -LiteralPath $file.FullName -Destination $cabSource
    $ddf.Add('"'+$cabSource+'" '+$id)
    if($relative -eq 'TrustLedger.exe'){$exeComponent=$component;$exeFile=$id}
}
foreach($item in @(@('StartMenu','AppMenu','Main'),@('Desktop','DesktopFolder','DesktopShortcut'))){
    $component='Shortcut'+$item[0];$key='Installed'+$item[0]
    Sql ('INSERT INTO `Component` VALUES ('+(Quote $component)+','+(Quote (StableGuid $component))+','+(Quote $item[1])+',260,NULL,'+(Quote $key)+')')
    Sql ('INSERT INTO `Registry` VALUES ('+(Quote $key)+',1,''Software\TrustLedger\Desktop'','+(Quote $item[0])+',''#1'','+(Quote $component)+')')
    Sql ('INSERT INTO `FeatureComponents` VALUES ('+(Quote $item[2])+','+(Quote $component)+')')
    Sql ('INSERT INTO `Shortcut` VALUES ('+(Quote $item[0])+','+(Quote $item[1])+',''TRUSTL~1|TrustLedger'','+(Quote $component)+','+(Quote ('[#'+$exeFile+']'))+',NULL,''TrustLedger local records'',NULL,NULL,NULL,1,''INSTALLDIR'',NULL,NULL,NULL,NULL)')
    if($item[0] -eq 'StartMenu'){Sql ('INSERT INTO `RemoveFile` VALUES (''EmptyStartMenu'','+(Quote $component)+',NULL,''AppMenu'',2)')}
}
Sql ('INSERT INTO `Media` VALUES (1,'+$sequence+',NULL,''#trustledger.cab'',NULL,NULL)')
Sql "INSERT INTO ``Upgrade`` VALUES ('{5E551103-2026-4505-9550-000000000002}',NULL,'$version',NULL,1,'ALL','OLDPRODUCTS')"
Sql "INSERT INTO ``Upgrade`` VALUES ('{5E551103-2026-4505-9550-000000000002}','$version',NULL,NULL,258,NULL,'NEWERPRODUCTS')"
Sql 'CREATE TABLE `LaunchCondition` (`Condition` CHAR(255) NOT NULL, `Description` CHAR(255) NOT NULL LOCALIZABLE PRIMARY KEY `Condition`)'
Sql "INSERT INTO ``LaunchCondition`` VALUES ('Installed OR NOT NEWERPRODUCTS','A newer or conflicting TrustLedger release is already installed. Follow the documented application rollback procedure; personal data has not been changed.')"
# Transactional removal follows InstallInitialize and precedes ProcessComponents.
# Stable file IDs and PE version metadata preserve complete payload replacement.
$actions=@{FindRelatedProducts=25;LaunchConditions=100;MigrateFeatureStates=1200;CostInitialize=800;FileCost=900;CostFinalize=1000;InstallValidate=1400;RemoveExistingProducts=1510;InstallInitialize=1500;ProcessComponents=1600;UnpublishFeatures=1800;RemoveShortcuts=3200;RemoveFiles=3500;InstallFiles=4000;CreateShortcuts=4500;WriteRegistryValues=5000;RemoveRegistryValues=2600;RegisterUser=6000;RegisterProduct=6100;PublishFeatures=6300;PublishProduct=6400;InstallFinalize=6600}
foreach($action in $actions.Keys){Sql ('INSERT INTO `InstallExecuteSequence` VALUES ('+(Quote $action)+',NULL,'+$actions[$action]+')')}
# Use the installed runtime before RemoveFiles; never invoke this on upgrade removal.
Sql 'CREATE TABLE `CustomAction` (`Action` CHAR(72) NOT NULL, `Type` SHORT NOT NULL, `Source` CHAR(72), `Target` CHAR(255) PRIMARY KEY `Action`)'
Sql ('INSERT INTO `CustomAction` VALUES (''ForgetDataLocation'',18,'+(Quote $exeFile)+',''--reset-configuration'')')
Sql 'INSERT INTO `InstallExecuteSequence` VALUES (''ForgetDataLocation'',''REMOVE="ALL" AND NOT UPGRADINGPRODUCTCODE'',3190)'
foreach($action in @('FindRelatedProducts','LaunchConditions','CostInitialize','FileCost','CostFinalize')){Sql ('INSERT INTO `InstallUISequence` VALUES ('+(Quote $action)+',NULL,'+$actions[$action]+')')}
Sql "INSERT INTO ``InstallUISequence`` VALUES ('ExecuteAction',NULL,1300)"
$ddfPath=Join-Path $work 'files.ddf';$ddf | Set-Content -LiteralPath $ddfPath -Encoding ascii
& makecab.exe /F $ddfPath *> (Join-Path $work 'makecab.log');if($LASTEXITCODE){throw 'Cabinet compilation failed'}
$record=$installer.CreateRecord(2);$record.StringData(1)='trustledger.cab';$record.SetStream(2,(Join-Path $work 'trustledger.cab'))
$view=$database.OpenView('INSERT INTO `_Streams` (`Name`,`Data`) VALUES (?,?)');$view.Execute($record);$view.Close()
$summary=$database.SummaryInformation(20);$summary.Property(2)='TrustLedger Installer';$summary.Property(3)='TrustLedger '+$metadata.version;$summary.Property(4)='TrustLedger';$summary.Property(7)='x64;1033';$summary.Property(9)='{'+[guid]::NewGuid().ToString().ToUpper()+'}';$summary.Property(14)=200;$summary.Property(15)=2;$summary.Persist();$database.Commit()
foreach($object in @($view,$record,$summary,$database,$installer)){if($object){[Runtime.InteropServices.Marshal]::FinalReleaseComObject($object) | Out-Null}}
$database=$null;$installer=$null;[GC]::Collect();[GC]::WaitForPendingFinalizers()
$destination=Join-Path $releaseRoot 'dist/TrustLedger.msi';Copy-Item -LiteralPath $msiPath -Destination $destination
$csc=Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
if(-not (Test-Path -LiteralPath $csc)){throw 'Windows .NET Framework compiler unavailable; the completed MSI remains usable.'}
$bootstrap=Join-Path $work 'Setup.cs'
$bootstrapText=(Get-Content -LiteralPath (Join-Path $PSScriptRoot 'Setup.cs') -Raw).Replace('@PRODUCT_CODE@',$product).Replace('0.5.6.0',$metadata.file_version)
[IO.File]::WriteAllText($bootstrap,$bootstrapText)
& $csc /nologo /target:winexe /optimize+ /reference:System.Windows.Forms.dll ('/resource:'+$destination+',TrustLedger.msi') ('/out:'+(Join-Path $releaseRoot 'dist/TrustLedger-Setup.exe')) $bootstrap
if($LASTEXITCODE){throw 'Setup bootstrap compilation failed'}
Write-Output ('Windows Installer built: '+$sequence+' application files; no user-data installation/removal actions.')
Get-FileHash -Algorithm SHA256 -LiteralPath $destination,(Join-Path $releaseRoot 'dist/TrustLedger-Setup.exe')

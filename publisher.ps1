# PowerShell 7 on the publisher's Windows machine. No upload or network access.
param(
 [Parameter(Mandatory)][string]$KeyFile,
 [switch]$Initialize,
 [string]$Plan,
 [string]$Destination
)
$ErrorActionPreference='Stop'
$public=Join-Path $PSScriptRoot 'private/release.pub'
$rsa=[Security.Cryptography.RSA]::Create(3072)
try {
 if($Initialize){
  if((Test-Path -LiteralPath $KeyFile) -or (Test-Path -LiteralPath $public)){throw 'Key already exists'}
  $blob=[Security.Cryptography.ProtectedData]::Protect($rsa.ExportPkcs8PrivateKey(),$null,'CurrentUser')
  [IO.File]::WriteAllBytes($KeyFile,$blob)
  [IO.File]::WriteAllText($public,$rsa.ExportSubjectPublicKeyInfoPem()+"`n")
  return
 }
 $raw=[Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($KeyFile),$null,'CurrentUser')
 $used=0
 $rsa.ImportPkcs8PrivateKey($raw,[ref]$used)
 if($rsa.ExportSubjectPublicKeyInfoPem() -cne [IO.File]::ReadAllText($public).Trim()){throw 'Wrong signing key'}
 if(!$Destination -or !$Plan){throw 'Plan and Destination required'}
 $catalog=Get-Content -Raw -LiteralPath $Plan | ConvertFrom-Json -AsHashtable
 if($catalog.target -ne 'pi-zero-2-w/arm64/trixie/29' -or !$catalog.sequence){throw 'Check target and sequence'}
 New-Item -Type Directory -Path $Destination -ErrorAction Stop | Out-Null
 function Get-ReleaseSignature([byte[]]$Bytes){
  [Convert]::ToBase64String($rsa.SignData($Bytes,[Security.Cryptography.HashAlgorithmName]::SHA256,[Security.Cryptography.RSASignaturePadding]::Pkcs1))
 }
 foreach($row in $catalog.updates){
  $file=Join-Path (Split-Path -Parent (Resolve-Path -LiteralPath $Plan)) $row.file
  $payload=[IO.File]::ReadAllBytes($file)
  $row.Remove('file')
  $row.size=$payload.Length
  $row.sha256=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($payload)).ToLowerInvariant()
  $row.signature=Get-ReleaseSignature $payload
  [IO.File]::WriteAllBytes((Join-Path $Destination ($row.sha256+'.zip')),$payload)
 }
 $json=[Text.Encoding]::UTF8.GetBytes(($catalog | ConvertTo-Json -Depth 10 -Compress))
 $envelope=@{data=[Convert]::ToBase64String($json);signature=(Get-ReleaseSignature $json)}
 [IO.File]::WriteAllText((Join-Path $Destination 'catalog.json'),($envelope|ConvertTo-Json -Compress))
}finally{
 if($raw){[Array]::Clear($raw,0,$raw.Length)}
 $rsa.Dispose()
}

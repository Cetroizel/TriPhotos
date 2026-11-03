# Efface l'essai réel (UNIQUEMENT ses dossiers). Refuse si des fichiers de l'essai sont encore à l'écart.
param([string]$Disque = 'D')
$ErrorActionPreference = 'Stop'
$DisqueDonne = $PSBoundParameters.ContainsKey('Disque')
. "$PSScriptRoot\commun.ps1"
if ($Essai -ne (Join-Path $env:USERPROFILE 'TP_essai') -or $Racine -notmatch '^[A-Za-z]:\\TP_essai$') { throw "Chemins inattendus : rien n'est effacé." }
$baseId = BaseEssai
if (Test-Path -LiteralPath $Db) {
    $encours = Sql "SELECT COUNT(*) FROM menage_lots WHERE etat IN ('ECARTEMENT','ECARTE','REMISE','PURGE_PARTIEL')"
    if ($encours -eq 'ERREUR' -or -not $baseId -or $baseId -eq 'ERREUR') { throw "Base d'essai illisible : rien n'est effacé (ferme les autres fenêtres et relance)." }
    if (-not $encours -and [int](Sql "SELECT COUNT(*) FROM sqlite_master WHERE name='menage_lots'") -ne 0) { throw "Lecture incomplète de la base d'essai : rien n'est effacé." }
    if ($encours -and [int]$encours -gt 0) { throw "Un lot de l'essai est encore à l'écart : lance d'abord essai_2.ps1 (il le remet en place). Rien n'est effacé." }
} elseif (Test-Path -LiteralPath $Essai) {
    throw "La base d'essai a disparu mais $Essai existe : regarde à la main, rien n'est effacé."
}
if ($baseId) {
    $qe = Join-Path $Q $baseId
    if (Test-Path -LiteralPath $qe) {
        $reste = @(Get-ChildItem -LiteralPath $qe -Recurse -File | Where-Object { $_.Name -ne 'index.csv' })
        if ($reste.Count) { throw "$($reste.Count) fichier(s) de l'essai sont encore dans la quarantaine : rien n'est effacé." }
        Remove-Item -LiteralPath $qe -Recurse -Force
        Write-Host "supprimé : $qe"
    }
    if ((Test-Path -LiteralPath $Q) -and -not @(Get-ChildItem -LiteralPath $Q -Directory).Count) {
        Remove-Item -LiteralPath $Q -Recurse -Force
        Write-Host "supprimé : $Q"
    }
}
if ((Test-Path -LiteralPath $Racine) -and -not (Test-Path -LiteralPath "$Racine\ESSAI_TRIPHOTOS.txt")) {
    throw "$Racine n'a pas le repère d'un essai TriPhotos : je n'y touche pas. Rien n'est effacé."
}
foreach ($d in $Racine, $Essai) { if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force; Write-Host "supprimé : $d" } }
Write-Host "Essai effacé (tes vrais fichiers n'ont jamais été touchés)." -ForegroundColor Green

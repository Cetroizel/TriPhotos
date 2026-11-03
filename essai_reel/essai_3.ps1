# ESSAI RÉEL, partie 3 (après essai_2 réussi) : SUPPRESSION DÉFINITIVE, sur les COPIES de l'essai.
# Le délai de 7 jours est ramené à 0 UNIQUEMENT pour cette base d'essai (jamais pour ta vraie base).
param([string]$Disque = 'D')
$ErrorActionPreference = 'Stop'
$DisqueDonne = $PSBoundParameters.ContainsKey('Disque')
. "$PSScriptRoot\commun.ps1"
if (-not (Test-Path $Db)) { throw "Pas d'essai en cours : lance d'abord essai_1.ps1, redémarre, puis essai_2.ps1." }
$encours = Sql "SELECT COUNT(*) FROM menage_lots WHERE etat IN ('ECARTEMENT','ECARTE','REMISE','PURGE_PARTIEL')"
if ($encours -eq 'ERREUR') { throw "Base d'essai illisible (verrouillée ?) : ferme les autres fenêtres et relance." }
if ($encours -and [int]$encours -gt 0) { throw "Un lot de l'essai est déjà à l'écart : lance essai_2.ps1 (il le remet en place)." }
$baseId = BaseEssai
$Qb = Join-Path $Q $baseId

Etape "16. Ménage : préparer";         Py menage preparer --source $Src --db $Db
$lot = Sql "SELECT id FROM menage_lots WHERE etat='PREPARE' ORDER BY id DESC LIMIT 1"
if (-not $lot -or $lot -eq 'ERREUR') { throw "Aucun lot préparé : colle-moi la sortie ci-dessus." }
Etape "17. Écarter le lot $lot (tape ECARTER $lot)"; Py menage ecarter --lot $lot --db $Db
Etape "18. SUPPRIMER DÉFINITIVEMENT le lot $lot (tape PURGER $lot)"
MarquerEssai
$env:TRIPHOTOS_ESSAI_DELAI_JOURS = '0'
try { Py menage purger --lot $lot --db $Db } finally { Remove-Item Env:TRIPHOTOS_ESSAI_DELAI_JOURS -ErrorAction SilentlyContinue }
Write-Host "  attendu : 31 supprimés ; le .xmp GARDÉ à l'écart (son archive n'est pas encore dans une sauvegarde prouvée)." -ForegroundColor Yellow
Etape "19. État";                       Py menage etat --db $Db

Etape "20. Vérification : chaque contenu d'origine existe-t-il encore quelque part ?"
$p  = @{}; Empreintes "$Essai\Phototheque" | ForEach-Object { $p[$_.Sha] = 1 }
$b  = @{}; Empreintes $Sauv | ForEach-Object { $b[$_.Sha] = 1 }
$s  = @{}; Empreintes $Src  | ForEach-Object { $s[$_.Sha] = 1 }
$qq = @{}; if (Test-Path -LiteralPath $Qb) { Empreintes $Qb | ForEach-Object { $qq[$_.Sha] = 1 } }
$deux = 0; $ici = 0; $perdu = 0
Import-Csv -LiteralPath "$Essai\empreintes_avant.csv" | ForEach-Object {
    if ($p.ContainsKey($_.Sha) -and $b.ContainsKey($_.Sha)) { $deux++ }
    elseif ($s.ContainsKey($_.Sha) -or $qq.ContainsKey($_.Sha)) { $ici++ }
    else { $perdu++ }
}
Write-Host ("  dans la photothèque ET la sauvegarde : {0} ; encore dans les sources ou à l'écart : {1} ; PERDUS : {2}" -f $deux, $ici, $perdu)
Write-Host ("  fichiers restant dans les sources : {0} (attendu 2 : la photo gardée et son .txt)" -f (Compte $Src))

Etape "21. Remettre ce qui reste à l'écart (le .xmp)"; Py menage remettre --lot $lot --db $Db
if ($perdu -eq 0) { Write-Host "`nESSAI DE SUPPRESSION RÉUSSI : rien de perdu." -ForegroundColor Green }
else { Write-Host "`nCONTENU PERDU : colle-moi toute la sortie, ne touche à rien." -ForegroundColor Red }
Write-Host "Colle-moi toute la sortie. Ensuite : essai_nettoyer.ps1"

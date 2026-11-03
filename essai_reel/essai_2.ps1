# ESSAI RÉEL, partie 2 (APRÈS un redémarrage) : preuve de la sauvegarde, ménage écarter / remettre, vérification.
# Peut être relancée : si un lot est déjà à l'écart (fenêtre fermée en route), elle reprend au retour.
param([string]$Disque = 'D')
$ErrorActionPreference = 'Stop'
$DisqueDonne = $PSBoundParameters.ContainsKey('Disque')
. "$PSScriptRoot\commun.ps1"
if (-not (Test-Path $Db)) { throw "Pas d'essai en cours : lance d'abord essai_1.ps1." }
$baseId = BaseEssai
$Qb = if ($baseId) { Join-Path $Q $baseId } else { $null }      # quarantaine de CET essai seulement

$lot = Sql "SELECT id FROM menage_lots WHERE etat IN ('ECARTEMENT','ECARTE','REMISE') ORDER BY id DESC LIMIT 1"
if ($baseId -eq 'ERREUR' -or $lot -eq 'ERREUR') { throw "Base d'essai illisible (verrouillée ?) : ferme les autres fenêtres et relance." }
if (-not $lot) {
    # a-t-on bien redémarré depuis la copie de la sauvegarde ?
    $boot = & python -c "import sys; sys.path.insert(0, sys.argv[1]); from tri_photos import socle; print(socle.boot_id() or '')" $Outil
    $copie = Sql "SELECT DISTINCT boot_copie FROM sauvegarde_fichiers"
    if ($boot -and ($boot -notlike 'b:*' -or @($copie) -contains $boot)) {
        throw "Windows n'a pas été redémarré depuis la partie 1 (démarrage $boot) : Démarrer > Redémarrer (PAS Arrêter), puis relance."
    }
    Etape "8. Disques et démarrage";       Py disques --db $Db
    Etape "9. Preuve de la sauvegarde";    Py sauvegarde --verifier $Sauv --db $Db
    Etape "10. Ménage : préparer";         Py menage preparer --source $Src --db $Db
    $lot = Sql "SELECT id FROM menage_lots WHERE etat='PREPARE' ORDER BY id DESC LIMIT 1"
    if (-not $lot) { throw "Aucun lot préparé : colle-moi la sortie ci-dessus." }
    Etape "11. Ménage : écarter le lot $lot (tape ECARTER $lot quand c'est demandé)"
    Py menage ecarter --lot $lot --db $Db
    Write-Host ("  fichiers encore dans les sources : {0} ; dans la quarantaine de l'essai : {1}" -f (Compte $Src), (Compte $Qb))
    Etape "12. État";                      Py menage etat --db $Db
    Write-Host "`nRegarde si tu veux $Q, $Src et $Essai\Phototheque." -ForegroundColor Yellow
    Read-Host "Puis appuie sur Entrée pour tout remettre en place"
} else {
    Write-Host "Reprise : le lot $lot est à l'écart, on le remet en place." -ForegroundColor Yellow
}
Etape "13. Ménage : remettre le lot $lot"; Py menage remettre --lot $lot --db $Db
Etape "14. État";                      Py menage etat --db $Db

Etape "15. Vérification finale : les sources sont-elles exactement comme avant ?"
$avant = @{}; Import-Csv -LiteralPath "$Essai\empreintes_avant.csv" | ForEach-Object { $avant[$_.Rel] = $_.Sha }
$apres = @{}; Empreintes $Src | ForEach-Object { $apres[$_.Rel] = $_.Sha }
$ident = @($avant.Keys | Where-Object { $apres[$_] -eq $avant[$_] }).Count
$diff  = @($avant.Keys | Where-Object { $apres.ContainsKey($_) -and $apres[$_] -ne $avant[$_] }).Count
$manq  = @($avant.Keys | Where-Object { -not $apres.ContainsKey($_) }).Count
$plus  = @($apres.Keys | Where-Object { -not $avant.ContainsKey($_) }).Count
Write-Host ("  identiques {0} / différents {1} / manquants {2} / en trop {3}   (attendu : {4} / 0 / 0 / 0)" -f $ident, $diff, $manq, $plus, $avant.Count)
Write-Host ("  restant dans la quarantaine de l'essai : {0} fichier(s) (attendu : 1, le journal index.csv)" -f (Compte $Qb))
if ($ident -eq $avant.Count -and $diff + $manq + $plus -eq 0) { Write-Host "`nESSAI RÉUSSI." -ForegroundColor Green }
else { Write-Host "`nÉCART CONSTATÉ : colle-moi toute la sortie. Ne supprime rien." -ForegroundColor Red }
Write-Host "Colle-moi toute la sortie des deux parties. Ensuite, pour effacer l'essai : essai_nettoyer.ps1"

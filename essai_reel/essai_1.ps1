# ESSAI RÉEL, partie 1 : échantillon (COPIES), scan, plan, photothèque d'essai, contrôle, sauvegarde.
# Tes vrais fichiers, ta vraie base et ton regles.toml ne sont jamais modifiés : tout se passe dans
# %USERPROFILE%\TP_essai et <Disque>:\TP_essai (base d'essai séparée : --db à chaque commande).
# Options : -Disque E (lettre du disque externe, D par défaut) ; -Photos <dossier> (échantillon pris ailleurs).
param([string]$Disque = 'D', [string]$Photos = '')
$ErrorActionPreference = 'Stop'
$DisqueDonne = $PSBoundParameters.ContainsKey('Disque')
. "$PSScriptRoot\commun.ps1"

if ((Test-Path $Essai) -or (Test-Path $Racine)) { throw "Un essai existe déjà ($Essai ou $Racine) : lance d'abord essai_nettoyer.ps1." }
if (-not (Test-Path "${Disque}:\")) { throw "Le disque ${Disque}: n'est pas branché (autre lettre ? -Disque E)." }

Etape "1. Échantillon : copies de quelques photos et vidéos des téléphones"
$phones = @(if (Test-Path -LiteralPath "$Outil\copies_telephones") { Get-ChildItem -LiteralPath "$Outil\copies_telephones" -Directory })
function Liste($sub) {
    foreach ($p in $phones) {
        $d = Join-Path $p.FullName $sub
        if (Test-Path -LiteralPath $d) {
            Get-ChildItem -LiteralPath $d -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike '.*' }
        }
    }
}
$cam    = @(Liste 'sdcard\DCIM\Camera')
if ($Photos) {                                   # -Photos <dossier> : prendre l'échantillon ailleurs (copies)
    $cam = @(Get-ChildItem -LiteralPath $Photos -File -Recurse -Depth 3 -ErrorAction SilentlyContinue |
             Where-Object { $_.Name -notlike '.*' })
}
# $jpg, pas $photos : PowerShell ignore la casse, $photos serait le paramètre [string]$Photos
$jpg = @($cam | Where-Object { $_.Extension -eq '.jpg' } | Select-Object -First 25)
$videos = @($cam | Where-Object { $_.Extension -eq '.mp4' } | Sort-Object Length | Select-Object -First 3)
$capt   = @(Liste 'sdcard\Pictures\Screenshots' | Select-Object -First 3)
if ($jpg.Count -lt 5) { throw "Pas assez de photos .jpg trouvées (copies_telephones, ou -Photos <dossier>)." }
New-Item -ItemType Directory -Force "$Src\Camera", "$Src\Captures", "$Src\Doublons", $Essai | Out-Null
Set-Content -LiteralPath $memo -Value $Disque -Encoding UTF8                     # lettre retenue pour la suite
Set-Content -LiteralPath "$Racine\ESSAI_TRIPHOTOS.txt" -Value "Dossier d'essai TriPhotos (effaçable par essai_nettoyer.ps1)."
foreach ($f in $jpg + $videos) { Copy-Item -LiteralPath $f.FullName -Destination "$Src\Camera" }
foreach ($f in $capt) { Copy-Item -LiteralPath $f.FullName -Destination "$Src\Captures" }
Copy-Item -LiteralPath $jpg[2].FullName -Destination "$Src\Doublons\copie_identique.jpg"          # un doublon
Set-Content -LiteralPath "$Src\Camera\$($jpg[0].BaseName).xmp" -Value '<x:xmpmeta>essai</x:xmpmeta>'  # un compagnon
Set-Content -LiteralPath "$Src\Camera\$($jpg[1].BaseName).txt" -Value 'note'                      # un fichier lié inconnu
Write-Host ("  {0} photos, {1} vidéos, {2} captures, 1 doublon, 1 .xmp, 1 .txt" -f $jpg.Count, $videos.Count, $capt.Count)
Empreintes $Src | Export-Csv -LiteralPath "$Essai\empreintes_avant.csv" -NoTypeInformation -Encoding UTF8
Write-Host ("  empreintes notées : {0} fichiers" -f (Compte $Src))
Write-Host "  attendu plus loin : le ménage écarte tout sauf la photo qui a un .txt du même nom (« fichier lié inconnu »),"
Write-Host "  et le .xmp part avec sa photo (après avoir été copié dans la photothèque d'essai)."

$modele = if (Test-Path -LiteralPath "$Outil\regles.toml") { "$Outil\regles.toml" } else { "$Outil\regles.exemple.toml" }
$lines = Get-Content -LiteralPath $modele -Encoding UTF8 | ForEach-Object {
    if ($_ -match '^racine\s*=') { "racine = '$Essai\Phototheque'" } else { $_ } }
[IO.File]::WriteAllLines($Regles, $lines, (New-Object Text.UTF8Encoding $false))

Etape "2. Scan";                 Py scan $Src --db $Db; MarquerEssai
Etape "3. Plan";                 Py plan --db $Db --regles $Regles --csv "$Essai\plan.csv"
Etape "4. Appliquer (réel, dans la photothèque d'essai)"; Py appliquer --db $Db
Etape "5. Contrôle complet";     Py controle --complet --db $Db
Etape "6. Sauvegarde sur ${Disque}:";    Py sauvegarde $Sauv --db $Db
Etape "7. Disques";              Py disques --db $Db

Write-Host "`nPARTIE 1 TERMINÉE. Maintenant : Démarrer > Redémarrer (PAS Arrêter), puis :" -ForegroundColor Green
Write-Host "  cd $Outil" -ForegroundColor Green
Write-Host "  powershell -ExecutionPolicy Bypass -File .\essai_reel\essai_2.ps1 -Disque $Disque" -ForegroundColor Green

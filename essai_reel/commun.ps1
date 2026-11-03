# Réglages communs aux scripts d'essai réel (ne pas lancer seul).
$ErrorActionPreference = 'Stop'
$Outil  = Split-Path -Parent $PSScriptRoot                    # dossier TriPhotos
# $Disque : lettre d'un disque EXTERNE (autre disque physique que C:), passée par -Disque (D par défaut).
# La lettre choisie par essai_1 est retenue ($Essai\disque.txt) : les autres scripts la reprennent.
$Essai  = Join-Path $env:USERPROFILE 'TP_essai'                 # base + photothèque d'essai (sur C:)
$memo   = Join-Path $Essai 'disque.txt'
if (Test-Path -LiteralPath $memo) {
    $retenu = (Get-Content -LiteralPath $memo -Encoding UTF8 | Select-Object -First 1).Trim()
    if ($DisqueDonne -and $Disque.TrimEnd(':', '\') -ne $retenu) {
        throw "L'essai en cours utilise le disque ${retenu}: (pas $Disque) : relance avec -Disque $retenu."
    }
    $Disque = $retenu
}
if (-not $Disque) { $Disque = 'D' }
$Disque = $Disque.TrimEnd(':', '\')
if ($Disque -notmatch '^[A-Za-z]$') { throw "Lettre de disque invalide : $Disque" }
$Racine = "${Disque}:\TP_essai"
$Src    = "$Racine\sources"                                     # COPIES de quelques photos
$Sauv   = "$Racine\Sauvegarde"
$Db     = "$Essai\essai.db"
$Regles = "$Essai\regles_essai.toml"
$Q      = "${Disque}:\_TriPhotos_NE_PAS_SUPPRIMER"

function Etape($t) { Write-Host "`n===== $t =====" -ForegroundColor Cyan }

function Py {
    & python "$Outil\trier.py" @args
    if ($LASTEXITCODE -ne 0) { throw "ARRÊT : la commande a échoué (code $LASTEXITCODE) : trier.py $($args[0]) $($args[1])" }
}

function Sql($requete) {
    # Lecture seule de la base d'ESSAI ; une valeur par ligne
    # table absente : n'affiche rien ; toute autre erreur (base verrouillée, abîmée…) : affiche ERREUR
    $code = "import sqlite3,sys,pathlib`ntry:`n    c=sqlite3.connect(pathlib.Path(sys.argv[1]).as_uri()+'?mode=ro',uri=True)`n    [print('' if v is None else v) for r in c.execute(sys.argv[2]) for v in r]`nexcept sqlite3.OperationalError as e:`n    print('' if 'no such table' in str(e) else 'ERREUR')`nexcept Exception:`n    print('ERREUR')"
    & python -c $code $Db $requete
}

function MarquerEssai {
    # Marque la base d'ESSAI (et elle seule) : le délai de réflexion d'essai n'agit que sur une base marquée
    $code = "import sqlite3,sys`nc=sqlite3.connect(sys.argv[1])`nc.execute('INSERT OR REPLACE INTO meta (cle, valeur) VALUES (?,?)',('essai','1'))`nc.commit()`nc.close()"
    & python -c $code $Db
    if ($LASTEXITCODE -ne 0) { throw "ARRÊT : impossible de marquer la base d'essai." }
}

function BaseEssai {
    if (Test-Path -LiteralPath $Db) { return (Sql "SELECT valeur FROM meta WHERE cle='base_id'") }
    return $null
}

function Empreintes($dir) {
    Get-ChildItem -LiteralPath $dir -Recurse -File | ForEach-Object {
        [pscustomobject]@{ Rel = $_.FullName.Substring($dir.Length); Sha = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash }
    }
}

function Compte($dir) {
    if ($dir -and (Test-Path -LiteralPath $dir)) { @(Get-ChildItem -LiteralPath $dir -Recurse -File).Count } else { 0 }
}

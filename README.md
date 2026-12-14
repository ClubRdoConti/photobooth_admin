# Photobooth Admin

Interface terminal (TUI) de **configuration et de maintenance à distance** pour un
photobooth Raspberry Pi sous [pibooth](https://pibooth.org/), avec gestion de la
galerie distante.

La TUI se lance sur le Pi après un simple `ssh` :

```bash
ssh pi@192.168.x.x
photobooth-admin
```

ou directement, en allouant un terminal :

```bash
ssh -t pi@192.168.x.x photobooth-admin
```

Pour que le nettoyage télécharge l'archive sur le PC avant de supprimer les
photos, lance plutôt la connexion depuis le dossier du projet sur le PC :

```bash
./connect.sh pi
```

## Fonctions

| Onglet | Actions |
|---|---|
| **Tableau de bord** | Modèle, OS, uptime, charge, température, RAM, disques, photos, services, imprimante, galerie ; arrêt/redémarrage de pibooth et extinction/redémarrage du Pi |
| **Photos** | Inventaire photos + RAW, archive `tar.gz` téléchargée sur le PC avant nettoyage, option « garder les N dernières » |
| **Cadres** | Import d'un ZIP dans `Templates/`, liste et dimensions, activation vers `Cadres/`, suppression archivée |
| **Impression** | État de la file CUPS, travaux en attente, purge du buffer, activation/désactivation |
| **Galerie** | État SSH de la galerie, synchronisation rsync immédiate, vidage photos/miniatures/vues |
| **Mises à jour** | `apt update/upgrade`, pibooth, `pibooth-twoflash`, plugin OLED, redémarrage |
| **Réglages** | Chemins, service pibooth, file CUPS, SSH galerie, Python/pip, auto-détection |
| **Journal** | Historique des actions et erreurs |

Les actions destructives demandent une confirmation dans une boîte de dialogue
(`Confirmer` / `Annuler`). Les photos sont **archivées et vérifiées** avant
suppression ; les cadres supprimés et le cadre actif remplacé sont sauvegardés.

## Installation sur le Pi

Prérequis : Raspberry Pi OS Bookworm (ou plus récent), Python 3.10+, `python3-venv`,
CUPS, pibooth déjà installé. Le Pi doit pouvoir joindre PyPI lors de l'installation
(pour Textual et ses dépendances) ; sinon installe les wheels hors ligne au préalable.

Copie le projet sur le Pi (depuis ton PC) :

```bash
scp -r photobooth-admin pi@192.168.x.x:~/
ssh pi@192.168.x.x
cd ~/photobooth-admin
sudo ./install.sh
```

Ou en une commande, depuis le dossier du projet (utilise un alias SSH pour
bénéficier de la bonne clé et du bon utilisateur) :

```bash
./deploy.sh pi
```

Si `~/.ssh/config` ne contient pas d'alias, indique la cible complète
(`./deploy.sh utilisateur@adresse`) et assure-toi que ta clé SSH est chargée.
La commande demande le mot de passe `sudo` une seule fois.

Le script installe l'application dans `/opt/photobooth-admin`, crée la commande
`/usr/local/bin/photobooth-admin`, installe le helper privilégié et la règle sudoers.
Il ne modifie ni pibooth ni CUPS.

> Lance le TUI avec l'utilisateur qui possède le dossier photos et la clé
> `id_galerie` (le plus souvent `pi`). Sinon, le nettoyage ou la synchronisation
> peuvent échouer sur des permissions.

Puis :

```bash
photobooth-admin
```

La connexion SSH directe convient à la maintenance courante. Pour **nettoyer
les photos**, lance `./connect.sh pi` depuis le PC : ce script ouvre un tunnel
SSH temporaire et reçoit l'archive dans le dossier Téléchargements du PC. Sans
ce tunnel, l'application refuse le nettoyage afin de ne pas laisser l'archive
sur le photobooth.

Au premier lancement, les chemins sont détectés depuis `~/.config/pibooth/pibooth.cfg`
(`directory`, `overlays`), `/etc/photo-sync.conf` et CUPS. La configuration est écrite
dans `~/.config/photobooth-admin/config.toml` (droits `0600`). Vérifie-la dans
l'onglet **Réglages** si un chemin est vide ou incorrect.

Diagnostic sans interface :

```bash
photobooth-admin --check
photobooth-admin --detect   # remplit les champs vides et écrit la config
```

## Sécurité

- L'accès est protégé par **SSH** (clé recommandée, pas de mot de passe exposé).
- Le TUI tourne avec l'utilisateur normal, **jamais en root**.
- Les seules actions privilégiées passent par
  `/usr/local/sbin/photobooth-admin-helper`, autorisé par
  `/etc/sudoers.d/photobooth-admin`. Le helper valide l'action et ses arguments :
  arrêt/redémarrage de services connus, `apt update/upgrade`, redémarrage ou extinction du Pi,
  activation/désactivation/purge d'une file CUPS.
- La galerie est jointe par SSH avec la clé `id_galerie` créée par
  `install-photomaton.sh`.
- Aucun port supplémentaire n'est ouvert : tout passe par SSH.

## Configuration

Exemple de `~/.config/photobooth-admin/config.toml` :

```toml
[paths]
photo_dir = "/home/pi/Pictures/pibooth"
frames_dir = "/home/pi/Cadres"
templates_dir = "/home/pi/Templates"
archive_dir = "/home/pi/archives-photobooth" # sauvegardes des cadres, pas des photos
pibooth_cfg = "/home/pi/.config/pibooth/pibooth.cfg"

[services]
pibooth = "pibooth.service"
photo_sync = "photo-sync"

[printer]
queue = "DP_DS620"

[gallery]
conf = "/etc/photo-sync.conf"
host = "192.168.50.1"
user = "pi"
key = "/home/pi/.ssh/id_galerie"
photos_dir = "/srv/galerie/photos"
thumbs_dir = "/srv/galerie/thumbs"
views_dir = "/srv/galerie/views"

[updates]
python = "/home/pi/venv/bin/python"
pip_args = ""
pibooth_package = "pibooth"
pibooth_repo_dir = "/home/pi/pibooth"
twoflash_git = "git+https://github.com/Nico31Fr/pibooth-twoflash.git"
oled_repo_dir = "/home/pi/pibooth-oled-display-DNP"
oled_package = "pibooth-oled-display"
template_package = "pibooth-picture-template"
```

### Mises à jour pip

Le TUI n'invente pas l'environnement Python de pibooth. Deux cas :

- pibooth est dans un venv : mets `python = "/home/pi/venv/bin/python"` ;
- pibooth est installé system-wide sur Bookworm : ajoute
  `pip_args = "--break-system-packages"` (ou installe dans un venv, recommandé).

Le plugin OLED installé en éditable est mis à jour par `git pull` dans son dossier.
Si `pibooth_repo_dir` pointe vers un dépôt git (pibooth installé en éditable), la
mise à jour fait `git pull --ff-only` puis `pip install -e` : les correctifs locaux
du Pi ne sont pas écrasés par la version PyPI.

### Cadres

Un « jeu de cadres » est un dossier de `Templates/` contenant `<nom>_1.png`,
`<nom>_4.png` et `<nom>.xml`, ou une paire à plat
`<nom>_1.png` / `<nom>_4.png`. L'activation copie les fichiers vers
`Cadres/cadre_1.png`, `Cadres/cadre_4.png` et `Cadres/template.xml`, comme
CadreSelecteur. Un redémarrage de pibooth peut être nécessaire pour recharger le
cadre ; le TUI ne le fait pas automatiquement pour ne pas interrompre un événement.

> Le TUI ne remplace pas l'éditeur CadreSelecteur : il gère l'activation, la
> sauvegarde, l'import ZIP et la suppression des jeux présents sur le Pi.

Pour importer un nouveau modèle, crée un ZIP contenant une paire
`<nom>_1.png` / `<nom>_4.png` et le fichier XML obligatoire (de préférence
`<nom>.xml`), transfère-le
sur le Pi avec `scp`, puis utilise **Cadres → Importer un cadre ZIP** et indique
le chemin du fichier. Le modèle est créé sous `Templates/<nom>/` ; un nom déjà
utilisé est refusé et aucun modèle existant n'est écrasé.

### Photos et galerie

Le nettoyage inclut les images à la racine de `Photos/` et tous les fichiers
récursifs de `Photos/raw/`. Ils sont conservés ensemble dans une archive
`photos-AAAAMMJJ-HHMMSS.tar.gz`, téléchargée dans
`Téléchargements/photobooth-admin` sur le PC. L'archive est vérifiée sur le PC
avant que les originaux et captures RAW soient supprimés du photobooth. En
conservant les N dernières photos, leurs captures RAW associées restent aussi
sur le Pi.

> Évite de lancer le nettoyage pendant une prise de vue : arrête pibooth (ou attends
> la fin de l'événement) pour ne pas archiver une photo en cours d'écriture. Les
> archives restent ensuite sur le PC, pas sur la clé ni sur le photobooth.

La galerie distante conserve ses propres copies. Utilise **Galerie → Vider la galerie**
pour supprimer `/srv/galerie/photos`, `thumbs` et `views` (par SSH, sans PIN).

## Développement

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/photobooth-admin --check
```

Test rapide de l'interface sans matériel :

```bash
PHOTOBOOTH_ADMIN_CONFIG=/tmp/pba.toml .venv/bin/photobooth-admin
```

## Dépannage

| Symptôme | Piste |
|---|---|
| `sudo demande un mot de passe` | Relance `sudo ./install.sh` ; vérifie `/etc/sudoers.d/photobooth-admin` |
| Galerie injoignable | Câble Ethernet, `ping 192.168.50.1`, clé `~/.ssh/id_galerie` |
| Imprimante introuvable | `lpstat -v`, nom de file dans Réglages |
| Mise à jour pip refusée | Renseigne le python du venv ou `--break-system-packages` |
| Cadres absents | Vérifie `Templates/` et `Cadres/` dans Réglages |
| Caractères illisibles | Terminal en UTF-8, police avec support des blocs |

## Limites connues

- Pas d'aperçu graphique des cadres dans le terminal (dimensions et métadonnées
  seulement) ; l'aperçu image reste dans CadreSelecteur.
- Pas de mise à jour de `photobooth-admin` lui-même depuis le TUI : relance
  `sudo ./install.sh` après avoir copié la nouvelle version.
- La galerie est vidée par SSH ; le PIN de l'interface web n'est pas utilisé.

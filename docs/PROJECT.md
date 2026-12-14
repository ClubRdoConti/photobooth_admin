# Photobooth Admin — notes projet

## Architecture

- `src/photobooth_admin/`: package Python, configuration, commandes système et actions.
- `src/photobooth_admin/ui/`: panneaux Textual français.
- `helpers/photobooth-admin-helper`: commandes privilégiées strictement whitelistées.
- `connect.py` / `connect.sh`: lanceur PC avec tunnel SSH et récepteur local pour les archives photos.
- `tests/`: tests unitaires des actions et smoke tests Textual.

## Nettoyage photo

Les images finales à la racine du dossier photos et l'arborescence `raw/` sont archivées en préservant leurs chemins relatifs. En mode PC, l'archive est reçue et vérifiée avec SHA-256 avant suppression. Sans tunnel PC, le nettoyage est refusé. L'option de rétention conserve les RAW rattachés aux photos gardées.

## Déploiement

`deploy.sh <alias-ssh>` synchronise les fichiers et installe l'application sur le Pi. Le déploiement nécessite sudo sur le Pi.

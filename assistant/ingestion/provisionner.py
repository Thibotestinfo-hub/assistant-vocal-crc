"""
Construit et tient à jour la base GTFS : télécharge le GTFS, le
décompresse, charge la base, enrichit les communes. Exécuté par le
serveur au démarrage si la base manque (data/gtfs.db n'est jamais
commité, voir .gitignore), puis chaque nuit (voir _suivi_gtfs dans
assistant/api/main.py) — utile aussi bien en local qu'en production.

Le réseau publie des GTFS qui ne couvrent parfois que deux semaines, et
les publie avant leur premier jour de validité (constaté le 21/12/2026 :
fichier du 16/12 valable à partir du 21/12). D'où deux bases possibles :
- data/gtfs.db : celle que les outils interrogent ;
- data/gtfs_suivant.db : la prochaine, en attente de son premier jour.

Nécessite MECATRAN_API_KEY dans l'environnement (.env en local,
variable d'environnement Clever Cloud en production).

Usage : python3 -m assistant.ingestion.provisionner
"""

import os
import shutil
import zipfile
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen

import yaml
from dotenv import load_dotenv

from assistant.ingestion import charger_gtfs, enrichir_commune
from assistant.outils.db import DB_GTFS_PATH, DB_GTFS_SUIVANT_PATH, _FUSEAU, periode_gtfs

load_dotenv()

RACINE = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = RACINE / "data" / "config.yaml"
GTFS_DIR = RACINE / "data" / "gtfs"
# Base en cours de construction : jamais lue par les outils.
DB_EN_CONSTRUCTION = RACINE / "data" / "gtfs_nouveau.db"


def telecharger_et_decompresser_gtfs():
    config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    api_key = os.environ.get("MECATRAN_API_KEY")
    if not api_key:
        raise RuntimeError(
            "MECATRAN_API_KEY absent de l'environnement. Vérifie .env en "
            "local, ou les variables d'environnement Clever Cloud en "
            "production (voir docs/audit-dsi.md, partie 5.3)."
        )
    gtfs_url = f"{config['gtfs_url_base']}?apiKey={api_key}"
    print(f"Téléchargement du GTFS depuis {config['gtfs_url_base']}", flush=True)
    with urlopen(gtfs_url, timeout=60) as reponse:
        contenu = reponse.read()

    # Le zip est ouvert AVANT de vider le dossier : si le serveur a renvoyé
    # autre chose qu'un zip, on s'arrête ici sans rien avoir supprimé.
    with zipfile.ZipFile(BytesIO(contenu)) as archive:
        shutil.rmtree(GTFS_DIR, ignore_errors=True)
        GTFS_DIR.mkdir(parents=True)
        archive.extractall(GTFS_DIR)
    print(f"GTFS décompressé dans {GTFS_DIR}", flush=True)


def _aujourdhui():
    return datetime.now(_FUSEAU).date()


def activer_gtfs_suivant():
    """Met en service la base en attente si son premier jour est arrivé.
    os.replace est instantané et ne laisse jamais de base à moitié
    écrite : un appel en cours lit soit l'ancienne, soit la nouvelle."""
    periode = periode_gtfs(DB_GTFS_SUIVANT_PATH)
    if periode and periode[0] <= _aujourdhui():
        os.replace(DB_GTFS_SUIVANT_PATH, DB_GTFS_PATH)
        print(f"GTFS suivant mis en service ({periode[0]} → {periode[1]}).", flush=True)


def provisionner():
    """Télécharge le GTFS publié et le met en service, ou en attente s'il
    n'est pas encore valable. Toute erreur (réseau, fichier illisible)
    remonte à l'appelant AVANT de toucher à la base en service."""
    telecharger_et_decompresser_gtfs()
    charger_gtfs.charger(DB_EN_CONSTRUCTION)
    enrichir_commune.enrichir(DB_EN_CONSTRUCTION)

    nouvelle = periode_gtfs(DB_EN_CONSTRUCTION)
    if nouvelle is None:
        raise RuntimeError("GTFS téléchargé sans aucune course : base en service conservée.")

    jour = _aujourdhui()
    actuelle = periode_gtfs(DB_GTFS_PATH)
    actuelle_valable = actuelle is not None and actuelle[0] <= jour <= actuelle[1]

    if actuelle_valable and jour < nouvelle[0]:
        os.replace(DB_EN_CONSTRUCTION, DB_GTFS_SUIVANT_PATH)
        print(f"Nouveau GTFS en attente jusqu'au {nouvelle[0]}.", flush=True)
    elif actuelle_valable and nouvelle[1] < jour:
        DB_EN_CONSTRUCTION.unlink()
        print("GTFS téléchargé déjà expiré : base en service conservée.", flush=True)
    else:
        os.replace(DB_EN_CONSTRUCTION, DB_GTFS_PATH)
        print(f"GTFS mis en service ({nouvelle[0]} → {nouvelle[1]}).", flush=True)


if __name__ == "__main__":
    provisionner()

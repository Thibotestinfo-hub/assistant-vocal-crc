"""
Script de vérification du rechargement du GTFS et des réponses hors
période de validité. Rejoue la panne du 21/12/2026 avec de petits GTFS
fabriqués dans un dossier temporaire : aucun réseau, aucune clé, et la
vraie base data/gtfs.db n'est jamais touchée.

Usage : uv run python tests/verifier_gtfs.py
"""

import io
import os
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from assistant.backoffice.page import _alerte_horaires
from assistant.ingestion import provisionner as p
from assistant.outils import db
from assistant.outils.horaires_theoriques import horaires_theoriques
from assistant.outils.itineraire import calculer_itineraire

AVANT = (date(2026, 11, 2), date(2026, 12, 20))
VACANCES = (date(2026, 12, 21), date(2027, 1, 3))


def zip_gtfs(periode):
    """Un GTFS minimal : une ligne, deux arrêts, un départ à 10h chaque jour."""
    debut, fin = (d.strftime("%Y%m%d") for d in periode)
    fichiers = {
        "agency.txt": "agency_id,agency_name,agency_url,agency_phone\nX,Test,,\n",
        "stops.txt": "stop_id,stop_code,stop_name,stop_lat,stop_lon,location_type,parent_station,wheelchair_boarding,city_name\n"
                     "A,,Alpha,43.45,5.25,0,,0,Vitrolles\nB,,Beta,43.46,5.25,0,,0,Vitrolles\n",
        "routes.txt": "route_id,agency_id,route_short_name,route_long_name,route_type,direction0_name,direction1_name\nR,X,ZEN A,,3,,\n",
        "trips.txt": "trip_id,route_id,service_id,trip_headsign,direction_id\nT,R,S,Beta,0\n",
        "stop_times.txt": "trip_id,stop_id,stop_sequence,arrival_time,departure_time,pickup_type,drop_off_type\n"
                          "T,A,1,10:00:00,10:00:00,0,0\nT,B,2,10:10:00,10:10:00,0,0\n",
        "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date,service_name\n"
                        f"S,1,1,1,1,1,1,1,{debut},{fin},test\n",
        "calendar_dates.txt": "service_id,date,exception_type\n",
        "feed_info.txt": f"feed_start_date,feed_end_date\n{debut},{fin}\n",
    }
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as z:
        for nom, contenu in fichiers.items():
            z.writestr(nom, contenu)
    return tampon.getvalue()


def main():
    resultats = []

    def verifier(nom, ok):
        print(f"[{'OK  ' if ok else 'FAIL'}] {nom}")
        resultats.append(ok)

    with tempfile.TemporaryDirectory() as dossier:
        d = Path(dossier)
        base, suivante = d / "gtfs.db", d / "gtfs_suivant.db"

        def recharger(jour, contenu):
            with patch.object(p, "_aujourdhui", return_value=jour), \
                 patch.object(p, "urlopen", return_value=io.BytesIO(contenu)):
                p.provisionner()

        with patch.multiple(p, GTFS_DIR=d / "gtfs", DB_EN_CONSTRUCTION=d / "nouveau.db",
                            DB_GTFS_PATH=base, DB_GTFS_SUIVANT_PATH=suivante), \
             patch.object(p.enrichir_commune, "enrichir"), \
             patch.object(p.charger_gtfs, "GTFS_DIR", d / "gtfs"), \
             patch.object(db, "DB_GTFS_PATH", base), \
             patch.object(db, "DB_APP_PATH", d / "etat" / "assistant.db"), \
             patch.dict(os.environ, {"MECATRAN_API_KEY": "test"}):

            recharger(date(2026, 12, 7), zip_gtfs(AVANT))
            verifier("premier chargement mis en service", db.periode_gtfs(base) == AVANT)

            r = horaires_theoriques("A", date="2026-12-18")
            verifier("date couverte : départ de 10:00 annoncé", r["premier"] == "10:00" and not r["erreur"])

            r = horaires_theoriques("A", date="2026-12-21")
            verifier("date non couverte : « je ne sais pas », pas « ne circule pas »",
                     bool(r["erreur"]) and r.get("circule_aujourdhui") is None)
            r = calculer_itineraire("A", "B", date="2026-12-21", heure="08:00")
            verifier("itinéraire, date non couverte : même réponse", not r["trouve"] and "couverte" in r["erreur"])

            recharger(date(2026, 12, 16), zip_gtfs(VACANCES))
            verifier("fichier publié en avance : l'ancien reste en service",
                     db.periode_gtfs(base) == AVANT and db.periode_gtfs(suivante) == VACANCES)

            with patch.object(p, "_aujourdhui", return_value=date(2026, 12, 20)):
                p.activer_gtfs_suivant()
            verifier("veille du changement : toujours l'ancien", db.periode_gtfs(base) == AVANT)
            with patch.object(p, "_aujourdhui", return_value=date(2026, 12, 21)):
                p.activer_gtfs_suivant()
            verifier("jour du changement : le nouveau prend le relais",
                     db.periode_gtfs(base) == VACANCES and not suivante.exists())
            verifier("horaires du 21/12 retrouvés",
                     horaires_theoriques("A", date="2026-12-21")["premier"] == "10:00")

            try:
                recharger(date(2026, 12, 22), b"<html>erreur</html>")
                echec = False
            except zipfile.BadZipFile:
                echec = True
            verifier("téléchargement illisible : base conservée", echec and db.periode_gtfs(base) == VACANCES)

            recharger(date(2026, 12, 22), zip_gtfs(AVANT))
            verifier("fichier déjà expiré : base conservée", db.periode_gtfs(base) == VACANCES)

    verifier("back-office : pas d'alerte en période normale", _alerte_horaires(VACANCES, None, date(2026, 12, 22)) is None)
    verifier("back-office : alerte à moins de 7 jours", bool(_alerte_horaires(VACANCES, None, date(2026, 12, 29))))
    verifier("back-office : pas d'alerte si la suite est prête",
             _alerte_horaires(AVANT, VACANCES, date(2026, 12, 18)) is None)
    verifier("back-office : alerte si périmé", bool(_alerte_horaires(AVANT, None, date(2026, 12, 21))))

    print(f"\n{sum(resultats)}/{len(resultats)} vérifications réussies")
    sys.exit(0 if all(resultats) else 1)


if __name__ == "__main__":
    main()

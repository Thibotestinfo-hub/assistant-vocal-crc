"""
Connexions aux deux bases du projet.

- data/gtfs.db : régénérée à chaque rechargement du GTFS (Étape 2). Lecture
  seule depuis les outils.
- data/etat/assistant.db : l'état propre à l'application (déclarations
  d'objets perdus, demandes de rappel...). Ne doit JAMAIS être recréée
  depuis zéro comme gtfs.db — ce sont de vraies données saisies par de
  vrais appelants. Les tables sont créées avec IF NOT EXISTS, jamais DROP.

  Sur Clever Cloud, data/etat/ est monté comme un espace de stockage
  persistant ("FS Bucket") qui survit aux redéploiements — contrairement
  au reste de data/, remis à neuf à chaque déploiement. Sous-dossier
  dédié (pas directement data/) pour ne pas entrer en conflit avec les
  fichiers déjà versionnés (config.yaml, corpus_index.json) : Clever
  Cloud ignore le montage si le dossier cible n'est pas vide.

  Piège vérifié en conditions réelles : le log de déploiement Clever
  Cloud affiche "Mounting bucket ... on /data/etat" (chemin absolu),
  ce qui a d'abord fait croire que le montage se faisait à la racine du
  système de fichiers plutôt que dans le dossier de l'application. Faux :
  ce chemin absolu n'est pas accessible depuis l'application elle-même
  (PermissionError constatée à l'usage). Cette ligne de log décrit le
  montage vu par l'orchestrateur Clever Cloud, pas ce que voit
  l'application une fois démarrée — la documentation avait raison, le
  montage se fait bien relativement au dossier de l'application.
"""

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

RACINE = Path(__file__).resolve().parent.parent.parent
DB_GTFS_PATH = RACINE / "data" / "gtfs.db"
# Prochain GTFS, en attente de son premier jour (voir ingestion/provisionner.py).
DB_GTFS_SUIVANT_PATH = RACINE / "data" / "gtfs_suivant.db"
DB_APP_PATH = RACINE / "data" / "etat" / "assistant.db"

# Le serveur (Clever Cloud) tourne en UTC, pas en heure française (même
# piège que dans assistant/outils/horaires_theoriques.py). Sans ce
# recentrage, tout cree_le stocké avec datetime.now().isoformat() était
# affiché 1 à 2h en retard dans le back-office selon la saison.
_FUSEAU = ZoneInfo("Europe/Paris")


def horodatage():
    """Horodatage ISO (YYYY-MM-DDTHH:MM:SS) en heure française, sans
    suffixe de fuseau — pour rester compatible avec le code existant qui
    tranche cree_le par position de caractère (ex. cree_le[11:16])."""
    return datetime.now(_FUSEAU).replace(tzinfo=None).isoformat(timespec="seconds")


_RE_TELEPHONE_LOCAL = re.compile(r"0[1-9]\d{8}$")


def normaliser_telephone(valeur):
    """Convertit un numéro reçu sous n'importe quelle forme courante
    (local "06 12 34 56 78", E.164 "+33612345678" ou "0033612345678")
    vers le même format local sans séparateur utilisé partout ailleurs
    dans le projet (objets_perdus, demandes_rappel, sms_envoyes — voir
    assistant/api/schemas.py, _RE_TELEPHONE). Renvoie None si le
    résultat n'est pas un numéro français valide, plutôt que de laisser
    une recherche RGPD comparer silencieusement deux formats différents
    et ne rien trouver."""
    if not valeur:
        return None
    nettoye = re.sub(r"[ .\-]", "", valeur)
    if nettoye.startswith("+33"):
        nettoye = "0" + nettoye[3:]
    elif nettoye.startswith("0033"):
        nettoye = "0" + nettoye[4:]
    return nettoye if _RE_TELEPHONE_LOCAL.fullmatch(nettoye) else None


_SCHEMA_APP = """
CREATE TABLE IF NOT EXISTS objets_perdus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cree_le TEXT NOT NULL,
    nature TEXT NOT NULL,
    description TEXT NOT NULL,
    ligne TEXT,
    sens TEXT,
    date_perte TEXT NOT NULL,
    creneau_horaire TEXT NOT NULL,
    lieu TEXT NOT NULL,
    arret_id TEXT,
    nom TEXT NOT NULL,
    telephone TEXT NOT NULL,
    email TEXT,
    opt_in_marketing INTEGER NOT NULL
);

-- conversation_id et traite ajoutés après coup via _migrer_colonnes_manquantes
-- (voir _COLONNES_RAPPEL) : demander_rappel s'exécute PENDANT l'appel, avant
-- que le webhook de fin d'appel ne crée la ligne dans "appels" — même
-- problème d'ordre d'arrivée que satisfaction_appels, même solution
-- (conversation_id en clé de jointure, pas une clé étrangère appel_id qui
-- n'existerait pas encore au moment de l'insertion).
CREATE TABLE IF NOT EXISTS demandes_rappel (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cree_le TEXT NOT NULL,
    telephone TEXT NOT NULL,
    nom TEXT,
    email TEXT,
    motif TEXT NOT NULL,
    resume TEXT NOT NULL,
    opt_in_marketing INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS transferts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cree_le TEXT NOT NULL,
    motif TEXT NOT NULL,
    resume TEXT NOT NULL
);

-- Étape 6 : historique des appels, alimenté par le webhook de fin
-- d'appel envoyé par ElevenLabs. donnees_brutes conserve la charge
-- complète telle que reçue (voir assistant/backoffice/appels.py).
-- Le format a depuis été vérifié sur un vrai payload : les colonnes de
-- traçabilité (durée, coût, minutes ASR/TTS, modèles, outils) sont
-- ajoutées après coup via _migrer_colonnes_manquantes, pas ici — SQLite
-- ne permet pas d'ajouter une colonne dans CREATE TABLE IF NOT EXISTS
-- sur une table qui existe déjà en production.
CREATE TABLE IF NOT EXISTS appels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cree_le TEXT NOT NULL,
    conversation_id TEXT UNIQUE,
    agent_id TEXT,
    statut TEXT,
    donnees_brutes TEXT NOT NULL
);

-- Étape 6, point 4 : activation progressive des outils. La clé "tous"
-- est l'interrupteur général (voir assistant/backoffice/activation.py) :
-- s'il est coupé, plus aucun outil ne répond, quel que soit son propre
-- réglage.
CREATE TABLE IF NOT EXISTS activation_outils (
    outil TEXT PRIMARY KEY,
    actif INTEGER NOT NULL DEFAULT 1
);

-- Étape 6, point 2 : évaluation humaine d'un appel a posteriori (bonne
-- ou mauvaise réponse, avec une note libre). Plusieurs évaluations
-- possibles par appel — jamais de mise à jour qui écraserait un avis
-- précédent, seulement des ajouts, pour garder l'historique complet.
CREATE TABLE IF NOT EXISTS evaluations_appels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    appel_id INTEGER NOT NULL,
    cree_le TEXT NOT NULL,
    qualite TEXT NOT NULL CHECK (qualite IN ('bonne', 'mauvaise')),
    note TEXT
);

-- Règles de prononciation ajoutées depuis le back-office, en plus de
-- data/prononciation.pls (versionné, mais réécrit à neuf à chaque
-- déploiement comme tout data/ hors data/etat/ — voir l'en-tête de ce
-- fichier). Une règle ajoutée ici prévaut sur celle du fichier pour le
-- même nom (voir assistant/ingestion/prononciation.py), et survit aux
-- déploiements puisqu'elle vit dans data/etat/, comme les autres
-- tables de cette base.
CREATE TABLE IF NOT EXISTS regles_prononciation (
    grapheme TEXT PRIMARY KEY,
    alias TEXT NOT NULL,
    cree_le TEXT NOT NULL
);

-- Satisfaction déclarée par l'appelant lui-même (à distinguer de
-- evaluations_appels, qui est l'avis de l'équipe sur la qualité d'un
-- appel a posteriori). Enregistrée par l'outil enregistrer_satisfaction,
-- appelé PENDANT l'appel (avant le webhook de fin d'appel qui crée la
-- ligne dans "appels") : table à part, jointe par conversation_id à
-- l'affichage plutôt qu'une colonne dans "appels", pour ne pas dépendre
-- de l'ordre d'arrivée entre les deux (voir assistant/backoffice/appels.py).
CREATE TABLE IF NOT EXISTS satisfaction_appels (
    conversation_id TEXT PRIMARY KEY,
    satisfait INTEGER NOT NULL,
    cree_le TEXT NOT NULL
);

-- SMS envoyés avec le détail d'un itinéraire complexe (voir
-- assistant/outils/sms.py, envoyer_sms_itineraire). texte : conservé
-- tel qu'envoyé, pour pouvoir vérifier après coup ce que l'appelant a
-- effectivement reçu — reconstruit côté serveur à partir d'un nouveau
-- calcul d'itinéraire, jamais composé par le LLM (CLAUDE.md, exactitude).
CREATE TABLE IF NOT EXISTS sms_envoyes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cree_le TEXT NOT NULL,
    telephone TEXT NOT NULL,
    texte TEXT,
    succes INTEGER NOT NULL,
    erreur TEXT,
    conversation_id TEXT
);

-- Petits réglages modifiables depuis le back-office (ex. format du SMS
-- d'itinéraire — voir assistant/backoffice/page.py, "Paramétrage"),
-- clé/valeur plutôt qu'une colonne dédiée par réglage : on en attend
-- plusieurs du même genre à termes (ex. source du décompte SMS,
-- évoquée le 13/10/2026), pas la peine d'une table par réglage.
CREATE TABLE IF NOT EXISTS parametres (
    cle TEXT PRIMARY KEY,
    valeur TEXT NOT NULL
);
"""

NOMS_OUTILS = [
    # rechercher_arret n'a plus d'interrupteur propre depuis le 03/09/2026 :
    # fusionné avec horaires_theoriques (gaté par la même clé côté route,
    # voir assistant/api/main.py), pour éviter la combinaison cassée
    # "horaires actif mais recherche d'arrêt coupée".
    "horaires_theoriques",
    # rechercher_information n'a plus d'interrupteur unique depuis le
    # 03/09/2026 : activation par regroupement de catégories, alignée sur
    # la grille de classification du CRC (voir assistant/backoffice/
    # activation.py, GROUPES_CATEGORIES_INFO) plutôt que sur l'outil
    # entier — un réseau peut vouloir couper le VLS sans couper les tarifs.
    "rechercher_information:commercial", "rechercher_information:vls",
    "rechercher_information:tad", "rechercher_information:amendes",
    "enregistrer_objet_perdu",
    # demander_rappel et transferer_agent n'ont plus d'interrupteur depuis
    # le 03/09/2026 : ce sont les deux seules portes de sortie vers un
    # humain, les rendre désactivables risquait de laisser un appelant
    # sans aucun moyen de joindre quelqu'un (voir assistant/api/main.py).
    # calculer_itineraire couvre aussi rechercher_repere (une seule
    # fonctionnalité, un seul interrupteur, voir assistant/api/main.py) —
    # expérimental, désactivé PAR DÉFAUT contrairement à tous les autres
    # (voir la seed spéciale plus bas, connexion_app) : ne doit jamais
    # fragiliser une démo sans qu'on l'ait explicitement activé.
    "calculer_itineraire",
    # calculer_itineraire_complexe : interrupteur séparé, volontairement
    # indépendant de calculer_itineraire (voir docs/prochaines-etapes.md,
    # 08/10/2026 et assistant/outils/itineraire_google.py) — repose sur
    # l'API Google Routes (appel réseau externe, coût, latence plus
    # élevée), pas le même niveau de confiance que le reste pour l'instant.
    "calculer_itineraire_complexe",
    # envoyer_sms_itineraire : interrupteur séparé de calculer_itineraire_
    # complexe (voir docs/prochaines-etapes.md, 12/10/2026 et
    # assistant/outils/sms.py) — dépend de Twilio (coût, envoi réel à un
    # vrai numéro), pas le même niveau de confiance requis que le calcul
    # lui-même.
    "envoyer_sms_itineraire",
]

# Outils qui démarrent désactivés (contrairement à la règle générale
# "tout actif par défaut" ci-dessous) : fonctionnalités expérimentales
# qu'on ne veut pas voir apparaître sans avoir choisi de les allumer.
_OUTILS_INACTIFS_PAR_DEFAUT = {
    "calculer_itineraire", "calculer_itineraire_complexe", "envoyer_sms_itineraire",
}

# Traçabilité par appel (CLAUDE.md, contrainte non négociable) : ajoutées
# après coup à une table déjà en production, via ALTER TABLE — un CREATE
# TABLE IF NOT EXISTS ne les aurait pas ajoutées aux bases existantes.
# Toutes nullables : les appels enregistrés avant ce changement n'ont pas
# cette donnée, et un futur format de webhook inconnu ne doit jamais faire
# échouer l'enregistrement (voir enregistrer_appel).
_COLONNES_TRACABILITE = {
    "duree_secs": "INTEGER",
    "cout_usd": "REAL",
    "minutes_asr": "REAL",
    "minutes_tts": "REAL",
    "modeles_llm": "TEXT",   # JSON : détail tokens par modèle (parfois plusieurs par appel)
    "tokens_llm": "INTEGER",  # somme, toutes catégories et modèles confondus
    "outils_utilises": "TEXT",  # JSON : liste des outils réellement appelés
    "voix_utilisees": "TEXT",  # JSON : liste des voice_id ElevenLabs utilisés
}

# Ajoutées le 08/09/2026 : conversation_id pour relier une demande de
# rappel à son appel d'origine (voir commentaire sur demandes_rappel
# ci-dessus), traite pour piloter le badge "à rappeler" et la
# notification de prise de poste côté back-office.
_COLONNES_RAPPEL = {
    "conversation_id": "TEXT",
    "traite": "INTEGER NOT NULL DEFAULT 0",
}

# nom ajouté après coup (12/10/2026) : personnalisation du SMS
# ("Bonjour Jean,"), table sms_envoyes déjà en production avant cet ajout.
_COLONNES_SMS = {
    "nom": "TEXT",
}

# telephone ajouté le 29/10/2026 pour le dossier RGPD (recherche d'un
# appelant par numéro, voir assistant/backoffice/rgpd.py) : à la
# différence de _COLONNES_TRACABILITE ci-dessus, c'est une donnée
# personnelle — elle doit être vidée par purger_transcripts_expires()
# en même temps que donnees_brutes, jamais conservée au-delà.
_COLONNES_PERSONNELLES_APPEL = {
    "telephone": "TEXT",
}


def _migrer_colonnes_manquantes(conn):
    def ajouter_colonnes(table, colonnes):
        colonnes_existantes = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for nom, type_sql in colonnes.items():
            if nom not in colonnes_existantes:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {nom} {type_sql}")

    ajouter_colonnes("appels", _COLONNES_TRACABILITE)
    ajouter_colonnes("appels", _COLONNES_PERSONNELLES_APPEL)
    ajouter_colonnes("demandes_rappel", _COLONNES_RAPPEL)
    ajouter_colonnes("sms_envoyes", _COLONNES_SMS)


def connexion_gtfs():
    conn = sqlite3.connect(DB_GTFS_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def periode_couverte(conn):
    """(premier jour, dernier jour) couverts par le GTFS chargé, ou None
    s'il ne contient aucune course. Calculé sur les calendriers eux-mêmes
    plutôt que sur feed_info.txt, qui est facultatif dans la norme GTFS."""
    debut, fin = conn.execute(
        """
        SELECT MIN(debut), MAX(fin) FROM (
            SELECT start_date AS debut, end_date AS fin FROM calendar
            WHERE service_id IN (SELECT service_id FROM trips)
            UNION ALL
            SELECT date, date FROM calendar_dates
            WHERE exception_type = 1 AND service_id IN (SELECT service_id FROM trips)
        )
        """
    ).fetchone()
    if debut is None:
        return None
    return datetime.strptime(debut, "%Y%m%d").date(), datetime.strptime(fin, "%Y%m%d").date()


def periode_gtfs(chemin=DB_GTFS_PATH):
    """Comme periode_couverte, à partir d'un fichier. None s'il n'existe
    pas (sans ce test, sqlite3.connect créerait un fichier vide)."""
    if not chemin.exists():
        return None
    conn = sqlite3.connect(chemin)
    try:
        return periode_couverte(conn)
    finally:
        conn.close()


def erreur_hors_periode(conn, date):
    """Message d'erreur si le GTFS chargé ne couvre pas cette date, sinon
    None. Indispensable pour ne pas confondre "aucun bus ce jour-là" et
    "nous n'avons pas les horaires de ce jour-là" : le 21/12/2026,
    l'agent a affirmé que la Zen A ne circulait pas alors que le GTFS
    était seulement périmé. Le message est lu par l'agent vocal."""
    periode = periode_couverte(conn)
    if periode and periode[0] <= date <= periode[1]:
        return None
    return (
        f"horaires indisponibles pour le {date.isoformat()} : cette date n'est pas "
        "couverte par nos données. Ne dis PAS que la ligne ne circule pas : dis que "
        "tu n'as pas l'information et propose de joindre un conseiller."
    )


def connexion_app():
    # En local, data/etat/ n'existe pas forcément encore (sur Clever
    # Cloud, c'est le point de montage du FS Bucket, déjà présent).
    DB_APP_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_APP_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA_APP)
    _migrer_colonnes_manquantes(conn)
    # Une ligne par outil, plus "tous" (l'interrupteur général), actives
    # par défaut sauf _OUTILS_INACTIFS_PAR_DEFAUT. INSERT OR IGNORE : ne
    # touche jamais un réglage déjà choisi par l'équipe CRC.
    for cle in [*NOMS_OUTILS, "tous"]:
        valeur_defaut = 0 if cle in _OUTILS_INACTIFS_PAR_DEFAUT else 1
        conn.execute(
            "INSERT OR IGNORE INTO activation_outils (outil, actif) VALUES (?, ?)",
            (cle, valeur_defaut),
        )
    conn.commit()
    return conn


def obtenir_parametre(cle, defaut=None):
    """Lit un réglage dans la table parametres (voir _SCHEMA_APP). Retourne
    `defaut` si la clé n'a jamais été définie."""
    conn = connexion_app()
    try:
        ligne = conn.execute("SELECT valeur FROM parametres WHERE cle = ?", (cle,)).fetchone()
        return ligne["valeur"] if ligne else defaut
    finally:
        conn.close()


def definir_parametre(cle, valeur):
    conn = connexion_app()
    try:
        conn.execute(
            "INSERT INTO parametres (cle, valeur) VALUES (?, ?) "
            "ON CONFLICT(cle) DO UPDATE SET valeur = excluded.valeur",
            (cle, valeur),
        )
        conn.commit()
    finally:
        conn.close()

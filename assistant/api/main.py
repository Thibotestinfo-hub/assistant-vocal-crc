"""
API des outils de l'assistant vocal. Chaque endpoint /outils/* correspond
exactement à un outil décrit dans docs/spec-assistant-vocal-v0-revisee.md, §4.

Lancer en local : uv run uvicorn assistant.api.main:app --reload
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from typing import List, Literal
from urllib.parse import quote

from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from assistant.api.auth import verifier_acces_backoffice, verifier_jeton, verifier_jeton_requete
from assistant.api.schemas import (
    HorairesRequete, HorairesReponse,
    InformationRequete, InformationReponse,
    ItineraireRequete, ItineraireReponse,
    ItineraireComplexeRequete, ItineraireComplexeReponse,
    EnvoiSmsItineraireRequete, EnvoiSmsItineraireReponse,
    ObjetPerduRequete, ObjetPerduReponse,
    RappelRequete, RappelReponse,
    RechercherArretRequete, RechercherArretReponse,
    RepereRequete, RepereReponse,
    SatisfactionRequete, SatisfactionReponse,
    TransfertRequete, TransfertReponse,
)
from assistant.backoffice.activation import (
    basculer, categorie_active, categories_actives, lister_activations,
    phrase_outils_actifs, verifier_outil_actif,
)
from assistant.backoffice.appels import (
    compter_appels, compter_rappels_en_attente, enregistrer_appel, enregistrer_evaluation,
    lister_appels_avec_details, marquer_rappel_traite, purger_transcripts_expires,
    repartition_appels_par_quart_heure,
    resumer_evaluations, resumer_satisfaction_client, resumer_tracabilite, retraiter_tracabilite,
)
from assistant.backoffice.exports import (
    exporter_demandes_rappel, exporter_objets_perdus, exporter_sms_envoyes, lister_demandes_rappel, supprimer_objet_perdu,
)
from assistant.backoffice.page import page_backoffice, page_imprimable_rgpd
from assistant.backoffice.rgpd import exporter_details_csv, obtenir_details, rechercher_dossier, supprimer_elements
from assistant.page_publique import page_informations
from assistant.backoffice.prononciation import ajouter_regle, lister_toutes_regles, supprimer_regle
from assistant.elevenlabs_api import apercu_voix, appels_en_cours, changer_reglages_voix, synthetiser_texte
from assistant.ingestion.extraire_corpus import site_web
from assistant.ingestion.prononciation import nom_prononcable
from assistant.ingestion.provisionner import activer_gtfs_suivant, provisionner
from assistant.outils.db import DB_GTFS_SUIVANT_PATH, _FUSEAU, definir_parametre, obtenir_parametre, periode_gtfs
from assistant.outils.horaires_crc import crc_ouvert_maintenant
from assistant.outils.horaires_theoriques import horaires_theoriques
from assistant.outils.itineraire import calculer_itineraire
from assistant.outils.itineraire_google import calculer_itineraire_complexe
from assistant.outils.sms import envoyer_sms_itineraire, resumer_sms
from assistant.outils.objets_perdus import enregistrer_objet_perdu
from assistant.outils.rappels import demander_rappel
from assistant.outils.rechercher_arret import rechercher_arret
from assistant.outils.rechercher_information import prechauffer, rechercher_information
from assistant.outils.reperes import rechercher_repere
from assistant.outils.satisfaction import enregistrer_satisfaction
from assistant.outils.transfert import transferer_agent

# Heure (de Paris) à partir de laquelle le GTFS est rechargé chaque nuit :
# aucun bus ni presque aucun appel à ce moment-là.
HEURE_RECHARGEMENT_GTFS = 3


async def _suivi_gtfs():
    """Toutes les 15 minutes : met en service le GTFS en attente si son
    premier jour est arrivé, et recharge le GTFS publié une fois par nuit.
    Sans ça, le fichier chargé au démarrage finit par expirer et plus
    aucun horaire ne répond (panne du 21/12/2026). En cas d'échec, la base
    en service est conservée et on réessaie au passage suivant."""
    dernier_rechargement = None
    while True:
        try:
            await asyncio.to_thread(activer_gtfs_suivant)
            maintenant = datetime.now(_FUSEAU)
            if maintenant.hour >= HEURE_RECHARGEMENT_GTFS and dernier_rechargement != maintenant.date():
                # Dans un thread : ne bloque pas les appels en cours.
                await asyncio.to_thread(provisionner)
                dernier_rechargement = maintenant.date()
        except Exception as e:
            # Le type seulement : le message pourrait contenir l'URL avec la clé.
            print(f"⚠️  Rechargement du GTFS échoué ({type(e).__name__}), base conservée.", flush=True)
        await asyncio.sleep(15 * 60)


@asynccontextmanager
async def _cycle_de_vie(app: FastAPI):
    # Purge du contenu des appels de plus de 90 jours (RGPD, voir
    # docs/audit-dsi.md partie 6.4 et purger_transcripts_expires) : une
    # fois au démarrage, puis une fois par jour tant que le processus
    # tourne. Pas de nouvelle dépendance (planificateur externe,
    # tâche cron) : une boucle asyncio suffit à cette échelle.
    purger_transcripts_expires()

    async def _purge_quotidienne():
        while True:
            await asyncio.sleep(24 * 3600)
            purger_transcripts_expires()

    tache = asyncio.create_task(_purge_quotidienne())
    tache_gtfs = asyncio.create_task(_suivi_gtfs())
    # Préchauffe le modèle d'embeddings (rechercher_information) en tâche
    # de fond, dans un thread séparé pour ne jamais bloquer la boucle
    # d'événements — en particulier /sante, qui doit répondre vite pour
    # ne jamais risquer de dépasser le délai du health-check Clever
    # Cloud (voir CLAUDE.md, piège connu). Sans ça, c'est le premier
    # appelant en pleine conversation qui paie ce coût (~10s constatés
    # en conditions réelles le 13/10/2026), pas l'application au démarrage.
    asyncio.create_task(asyncio.to_thread(prechauffer))
    yield
    tache.cancel()
    tache_gtfs.cancel()


app = FastAPI(title="Assistant vocal — API des outils", lifespan=_cycle_de_vie)

# Sert le logo du réseau pour l'en-tête du back-office. Public, sans
# authentification : c'est une image de marque, pas une donnée sensible.
app.mount(
    "/backoffice/static",
    StaticFiles(directory=Path(__file__).resolve().parent.parent / "backoffice" / "static"),
    name="backoffice-static",
)


@app.get("/sante")
def sante():
    """Pas d'authentification requise : sert juste à vérifier que l'API
    est en ligne et joignable (voir méthode, Étape 3)."""
    return {"statut": "bonjour"}


@app.get("/informations", response_class=HTMLResponse)
def route_page_informations():
    """Page publique, sans authentification (destinée à un appelant ou un
    passant, pas à l'équipe) — information claire RGPD : objectif du POC,
    données collectées, durées de conservation, contact DPO. Voir
    assistant/page_publique.py."""
    return page_informations()


@app.post("/outils/rechercher_arret", response_model=RechercherArretReponse,
          dependencies=[Depends(verifier_jeton), Depends(verifier_outil_actif("horaires_theoriques"))])
def route_rechercher_arret(requete: RechercherArretRequete):
    """Gaté par l'activation de horaires_theoriques, pas la sienne propre
    (fusionnés le 03/09/2026) : rechercher_arret n'est presque jamais
    utile seul, c'est l'étape technique qui précède un appel horaires —
    un interrupteur séparé ne faisait que permettre une combinaison
    cassée (horaires actif mais recherche d'arrêt coupée)."""
    return rechercher_arret(requete.texte, requete.commune, requete.ligne)


@app.post("/outils/horaires_theoriques", response_model=HorairesReponse,
          dependencies=[Depends(verifier_jeton), Depends(verifier_outil_actif("horaires_theoriques"))])
def route_horaires_theoriques(requete: HorairesRequete):
    return horaires_theoriques(
        requete.arret_id, requete.ligne, requete.direction,
        requete.type, requete.date, requete.nb,
        requete.heure_debut, requete.heure_fin,
    )


@app.post("/outils/enregistrer_objet_perdu", response_model=ObjetPerduReponse,
          dependencies=[Depends(verifier_jeton), Depends(verifier_outil_actif("enregistrer_objet_perdu"))])
def route_enregistrer_objet_perdu(requete: ObjetPerduRequete):
    return enregistrer_objet_perdu(**requete.model_dump())


@app.post("/outils/demander_rappel", response_model=RappelReponse,
          dependencies=[Depends(verifier_jeton)])
def route_demander_rappel(requete: RappelRequete):
    """Pas de verifier_outil_actif (retiré le 03/09/2026) : c'est une des
    deux seules portes de sortie vers un humain (avec transferer_agent).
    La rendre désactivable depuis le back-office créait un risque réel
    qu'un appelant se retrouve sans aucun moyen de joindre quelqu'un —
    contraire au principe fondateur du projet (le bot reste un outil
    entre les mains d'un agent humain, jamais une impasse)."""
    return demander_rappel(**requete.model_dump())


@app.post("/outils/transferer_agent", response_model=TransfertReponse,
          dependencies=[Depends(verifier_jeton)])
def route_transferer_agent(requete: TransfertRequete):
    """Pas de verifier_outil_actif, même raison que demander_rappel
    ci-dessus."""
    return transferer_agent(requete.motif, requete.resume)


@app.post("/outils/rechercher_information", response_model=InformationReponse,
          dependencies=[Depends(verifier_jeton)])
def route_rechercher_information(requete: InformationRequete):
    """Pas d'interrupteur unique pour cet outil (voir NOMS_OUTILS,
    assistant/outils/db.py) : l'activation se fait par regroupement de
    catégories depuis le 03/09/2026 (assistant/backoffice/activation.py,
    GROUPES_CATEGORIES_INFO), alignée sur la classification du CRC plutôt
    que sur l'outil entier."""
    if requete.categorie and not categorie_active(requete.categorie):
        raise HTTPException(
            status_code=503,
            detail=f"rechercher_information (catégorie {requete.categorie}) temporairement désactivé depuis le back-office",
        )
    return rechercher_information(requete.question, requete.categorie, categories_actives=categories_actives())


@app.post("/outils/enregistrer_satisfaction", response_model=SatisfactionReponse,
          dependencies=[Depends(verifier_jeton)])
def route_enregistrer_satisfaction(requete: SatisfactionRequete):
    """Pas de verifier_outil_actif : ce n'est pas une fonctionnalité que
    l'équipe CRC activerait/désactiverait comme les autres outils, juste
    de l'instrumentation."""
    return enregistrer_satisfaction(requete.conversation_id, requete.satisfait)


@app.post("/outils/rechercher_repere", response_model=RepereReponse,
          dependencies=[Depends(verifier_jeton), Depends(verifier_outil_actif("calculer_itineraire"))])
def route_rechercher_repere(requete: RepereRequete):
    """Expérimental, désactivé par défaut (voir docs/prochaines-etapes.md).
    Gaté par la même clé que calculer_itineraire : les deux outils ne
    forment qu'une seule fonctionnalité côté back-office ("Recherche
    d'itinéraire")."""
    return rechercher_repere(requete.texte, requete.commune)


@app.post("/outils/calculer_itineraire", response_model=ItineraireReponse,
          dependencies=[Depends(verifier_jeton), Depends(verifier_outil_actif("calculer_itineraire"))])
def route_calculer_itineraire(requete: ItineraireRequete):
    """Expérimental, désactivé par défaut (voir docs/prochaines-etapes.md) :
    trajet direct ou une correspondance maximum, jamais plus (voir
    assistant/outils/itineraire.py)."""
    return calculer_itineraire(
        requete.arret_depart_id, requete.arret_arrivee_id, requete.date, requete.heure,
    )


@app.post("/outils/calculer_itineraire_complexe", response_model=ItineraireComplexeReponse,
          dependencies=[Depends(verifier_jeton), Depends(verifier_outil_actif("calculer_itineraire_complexe"))])
def route_calculer_itineraire_complexe(requete: ItineraireComplexeRequete):
    """Expérimental, désactivé par défaut, interrupteur indépendant de
    calculer_itineraire (voir docs/prochaines-etapes.md, 08/10/2026).
    À n'appeler qu'en repli quand calculer_itineraire renvoie trouve=False
    pour le même trajet — jamais les deux pour un même trajet, voir
    assistant/outils/itineraire_google.py."""
    return calculer_itineraire_complexe(
        requete.arret_depart_id, requete.arret_arrivee_id, requete.date, requete.heure,
        requete.preference,
    )


@app.post("/outils/envoyer_sms_itineraire", response_model=EnvoiSmsItineraireReponse,
          dependencies=[Depends(verifier_jeton), Depends(verifier_outil_actif("envoyer_sms_itineraire"))])
def route_envoyer_sms_itineraire(requete: EnvoiSmsItineraireRequete, taches_fond: BackgroundTasks):
    """Expérimental, désactivé par défaut, interrupteur indépendant de
    calculer_itineraire_complexe (voir docs/prochaines-etapes.md,
    12/10/2026). Répond tout de suite ; le recalcul de l'itinéraire et
    l'envoi réel vers Twilio se font en tâche de fond, pour ne jamais
    ajouter cette latence au tour de parole en direct (voir
    assistant/outils/sms.py)."""
    taches_fond.add_task(
        envoyer_sms_itineraire,
        telephone=requete.telephone, arret_depart_id=requete.arret_depart_id,
        arret_arrivee_id=requete.arret_arrivee_id, date=requete.date, heure=requete.heure,
        nom=requete.nom, preference=requete.preference, conversation_id=requete.conversation_id,
    )
    return {"accepte": True, "erreur": None}


# --- Back-office (Étape 6) ---

@app.post("/webhooks/elevenlabs/fin_appel", dependencies=[Depends(verifier_jeton_requete)])
async def route_webhook_fin_appel(request: Request):
    """Reçoit le webhook de fin d'appel d'ElevenLabs. URL à déclarer côté
    ElevenLabs avec le paramètre ?jeton=<API_TOKEN> à la fin.

    Format non vérifié contre la documentation officielle (bloquée
    depuis l'environnement où ce code a été écrit) : voir
    assistant/backoffice/appels.py pour le détail de cette réserve."""
    charge_brute = await request.json()
    enregistrer_appel(charge_brute)
    return JSONResponse({"recu": True})


# Passé cette heure (heure de Paris), la clôture d'appel dit "bonne
# soirée" plutôt que "bonne journée" (demandé le 08/09/2026).
HEURE_BASCULE_SOIR = 17 * 60 + 30  # 17h30, en minutes depuis minuit


def _formule_cloture():
    maintenant = datetime.now(_FUSEAU)
    minutes_depuis_minuit = maintenant.hour * 60 + maintenant.minute
    return "bonne soirée" if minutes_depuis_minuit >= HEURE_BASCULE_SOIR else "bonne journée"


@app.post("/webhooks/elevenlabs/personnalisation", dependencies=[Depends(verifier_jeton)])
def route_webhook_personnalisation():
    """Appelé par ElevenLabs juste avant qu'une conversation démarre
    (Twilio/SIP/WhatsApp), en parallèle de la connexion téléphonique —
    donc sans latence perçue supplémentaire (documenté par ElevenLabs :
    "Twilio personalization"). Fournit deux variables dynamiques :
    - {{outils_actifs}}, pour que le message d'accueil ne promette jamais
      une capacité coupée depuis le back-office (voir
      assistant/backoffice/activation.py, phrase_outils_actifs) ;
    - {{formule_cloture}}, "bonne journée" ou "bonne soirée" selon l'heure
      d'appel, pour que le prompt (côté ElevenLabs) n'ait plus à choisir
      une formule fixe qui sonne faux en fin de journée.

    Authentification par en-tête Authorization : le formulaire "Ajouter
    un webhook" côté ElevenLabs (28/08) propose bien un champ en-tête
    personnalisé (nom + valeur, avec un mode "Secret" pour ne pas
    l'afficher en clair une fois enregistré) — préféré à un jeton dans
    l'URL (comme /webhooks/elevenlabs/fin_appel), moins exposé.

    - {{crc_ouvert}}, "ouvert" ou "fermé" — calculé (horaires + jours
      fériés français, assistant/outils/horaires_crc.py), jamais deviné
      par le modèle à partir de l'heure système seule (voir
      docs/prochaines-etapes.md, 30/10/2026).

    On ignore volontairement le corps de la requête (caller_id,
    called_number, call_sid...) : on ne personnalise pas par appelant,
    seulement selon l'heure et l'état d'activation global des outils."""
    return {"dynamic_variables": {
        "outils_actifs": phrase_outils_actifs(),
        "formule_cloture": _formule_cloture(),
        "crc_ouvert": "ouvert" if crc_ouvert_maintenant() else "fermé",
    }}


@app.get("/backoffice/appels", response_class=HTMLResponse,
         dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_liste_appels(erreur_voix: bool = False, detail_voix: str = "", erreur_prononciation: bool = False,
                                   erreur_site_web: bool = False, telephone_rgpd: str = ""):
    try:
        en_cours = appels_en_cours()
    except Exception:
        # None : on ne sait pas (ElevenLabs indisponible/lent), à distinguer
        # d'une liste vide (on sait qu'il n'y a personne en ligne).
        en_cours = None

    dossier_rgpd = rechercher_dossier(telephone_rgpd) if telephone_rgpd else None
    erreur_rgpd = bool(telephone_rgpd) and dossier_rgpd is None

    return page_backoffice(
        lister_appels_avec_details(), lister_activations(), compter_appels(),
        resumer_evaluations(), resumer_satisfaction_client(), resumer_tracabilite(),
        lister_demandes_rappel(), en_cours, lister_toutes_regles(),
        compter_rappels_en_attente(),
        repartition_horaire=repartition_appels_par_quart_heure(),
        erreur_voix=erreur_voix, detail_voix=detail_voix, erreur_prononciation=erreur_prononciation,
        format_sms=obtenir_parametre("format_sms", "emoji"),
        resume_sms=resumer_sms(),
        site_web_actuel=site_web(), erreur_site_web=erreur_site_web,
        telephone_rgpd=telephone_rgpd, dossier_rgpd=dossier_rgpd, erreur_rgpd=erreur_rgpd,
        periode_horaires=periode_gtfs(), periode_suivante=periode_gtfs(DB_GTFS_SUIVANT_PATH),
    )


@app.post("/backoffice/rgpd/exporter.csv", dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_rgpd_exporter_csv(elements: List[str] = Form(default=[])):
    return _reponse_csv(exporter_details_csv(obtenir_details(elements)), "dossier_rgpd.csv")


@app.post("/backoffice/rgpd/imprimer", response_class=HTMLResponse,
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_rgpd_imprimer(telephone_rgpd: str = Form(...), elements: List[str] = Form(default=[])):
    return page_imprimable_rgpd(telephone_rgpd, obtenir_details(elements))


@app.post("/backoffice/rgpd/supprimer", dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_rgpd_supprimer(telephone_rgpd: str = Form(...), elements: List[str] = Form(default=[])):
    supprimer_elements(elements)
    return RedirectResponse(f"/backoffice/appels?telephone_rgpd={quote(telephone_rgpd)}#rgpd", status_code=303)


@app.post("/backoffice/appels/retraiter-tracabilite",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_retraiter_tracabilite():
    retraiter_tracabilite()
    return RedirectResponse("/backoffice/appels#suivi", status_code=303)


@app.post("/backoffice/voix/changer",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_changer_voix(voice_id: str = Form(""), ton: str = Form(""), autre: str = Form("")):
    """Change la voix et/ou les réglages de ton (stability) et de style
    (autre) de l'agent ElevenLabs depuis le back-office, sans que
    l'équipe CRC ait besoin d'un compte ElevenLabs (voir
    assistant/elevenlabs_api.py). Champs vides : pas envoyés, donc pas
    modifiés (voir changer_reglages_voix). N'importe quelle panne côté
    ElevenLabs ne doit jamais faire planter le back-office : on redirige
    avec un indicateur d'erreur plutôt que de laisser l'exception
    remonter."""
    try:
        changer_reglages_voix(
            voice_id=voice_id or None,
            stability=float(ton) if ton else None,
            style=float(autre) if autre else None,
        )
    except Exception as erreur:
        # Message affiché directement dans le back-office plutôt que
        # seulement loggé côté serveur (onglet Logs de Clever Cloud) :
        # constaté en usage réel que cet onglet peut rester vide sans
        # explication, donc ne pas en dépendre pour diagnostiquer.
        print(f"changer_reglages_voix a échoué : {erreur!r}", flush=True)
        detail = quote(str(erreur)[:300])
        return RedirectResponse(f"/backoffice/appels?erreur_voix=1&detail_voix={detail}", status_code=303)


@app.post("/backoffice/parametres/format_sms",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_changer_format_sms(valeur: Literal["emoji", "texte"] = Form(...)):
    """Choix du format du SMS de récap d'itinéraire (voir
    assistant/outils/sms.py) : "emoji" plus lisible mais 2-3x plus de
    segments (donc plus cher, voir docs/prochaines-etapes.md,
    13/10/2026), "texte" sans emoji ni accent pour rester en GSM-7."""
    definir_parametre("format_sms", valeur)
    return RedirectResponse("/backoffice/appels#live", status_code=303)


@app.post("/backoffice/parametres/site_web",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_changer_site_web(valeur: str = Form(...)):
    """URL du site public scrapé pour le corpus documentaire (voir
    assistant/ingestion/extraire_corpus.py) — ne prend effet qu'au
    prochain `assistant.corpus --refresh`, pas rétroactivement sur le
    corpus déjà indexé."""
    if not valeur.strip().startswith(("http://", "https://")):
        return RedirectResponse("/backoffice/appels?erreur_site_web=1#live", status_code=303)
    definir_parametre("site_web", valeur.strip())
    return RedirectResponse("/backoffice/appels#live", status_code=303)


@app.get("/backoffice/voix/{voice_id}/apercu",
         dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_apercu_voix(voice_id: str):
    """Redirige vers un échantillon audio de la voix, demandé à
    ElevenLabs à chaque clic (jamais stocké — voir apercu_voix, certaines
    URLs sont probablement à durée de vie limitée). Statut 502 si
    ElevenLabs est indisponible : le <audio> du navigateur échoue
    silencieusement plutôt que de faire planter le back-office. L'erreur
    est quand même loggée côté serveur (onglet Logs de Clever Cloud) —
    un <audio> qui échoue en silence ne doit pas nous laisser sans piste
    pour diagnostiquer."""
    try:
        url = apercu_voix(voice_id)
    except Exception as erreur:
        print(f"apercu_voix({voice_id!r}) a échoué : {erreur!r}", flush=True)
        return Response(content=str(erreur)[:300], status_code=502, media_type="text/plain")
    if not url:
        print(f"apercu_voix({voice_id!r}) : pas de preview_url renvoyé par ElevenLabs", flush=True)
        return Response(
            content="ElevenLabs n'a renvoyé aucun aperçu pour cette voix",
            status_code=404, media_type="text/plain",
        )
    return RedirectResponse(url, status_code=302)


@app.post("/backoffice/appels/{appel_id}/evaluer",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_evaluer_appel(
    appel_id: int, qualite: Literal["bonne", "mauvaise"] = Form(...), note: str = Form("")
):
    enregistrer_evaluation(appel_id, qualite, note.strip() or None)
    return RedirectResponse(f"/backoffice/appels#appel-{appel_id}", status_code=303)


@app.post("/backoffice/demandes_rappel/{demande_id}/traiter",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_traiter_rappel(demande_id: int):
    marquer_rappel_traite(demande_id)
    return RedirectResponse("/backoffice/appels#suivi", status_code=303)


def _reponse_csv(contenu, nom_fichier):
    return Response(
        content=contenu,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{nom_fichier}"'},
    )


@app.get("/backoffice/exports/objets_perdus.csv", dependencies=[Depends(verifier_acces_backoffice)])
def route_export_objets_perdus():
    return _reponse_csv(exporter_objets_perdus(), "objets_perdus.csv")


@app.post("/backoffice/objets_perdus/{declaration_id}/supprimer",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_supprimer_objet_perdu(declaration_id: int):
    """Pas de bouton dans l'interface (usage rare, voir
    assistant/backoffice/exports.py) : à appeler directement, par exemple
    pour nettoyer une fausse déclaration créée par un raté du modèle."""
    supprimer_objet_perdu(declaration_id)
    return RedirectResponse("/backoffice/appels", status_code=303)


@app.get("/backoffice/exports/demandes_rappel.csv", dependencies=[Depends(verifier_acces_backoffice)])
def route_export_demandes_rappel():
    return _reponse_csv(exporter_demandes_rappel(), "demandes_rappel.csv")


@app.get("/backoffice/exports/sms_envoyes.csv", dependencies=[Depends(verifier_acces_backoffice)])
def route_export_sms_envoyes():
    """Diagnostic de envoyer_sms_itineraire (voir assistant/outils/sms.py)
    — pas encore d'écran back-office dédié, voir docs/prochaines-etapes.md
    12/10/2026."""
    return _reponse_csv(exporter_sms_envoyes(), "sms_envoyes.csv")


@app.post("/backoffice/activation/{outil}/basculer",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_basculer(outil: str):
    basculer(outil)
    return RedirectResponse("/backoffice/appels", status_code=303)


@app.post("/backoffice/prononciation/ajouter",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_ajouter_prononciation(grapheme: str = Form(...), alias: str = Form(...)):
    resultat = ajouter_regle(grapheme, alias)
    if not resultat["succes"]:
        return RedirectResponse("/backoffice/appels?erreur_prononciation=1#prononciation", status_code=303)
    return RedirectResponse("/backoffice/appels#prononciation", status_code=303)


@app.post("/backoffice/prononciation/{grapheme}/supprimer",
          dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_supprimer_prononciation(grapheme: str):
    supprimer_regle(grapheme)
    return RedirectResponse("/backoffice/appels#prononciation", status_code=303)


@app.get("/backoffice/prononciation/{grapheme}/ecouter",
         dependencies=[Depends(verifier_acces_backoffice)])
def route_backoffice_ecouter_prononciation(grapheme: str):
    """Audio de ce que la voix dira réellement pour ce nom, telle que
    rechercher_arret la prononcerait (voir nom_prononcable — même
    logique fichier/surcouche back-office). Généré à la demande, jamais
    stocké. Même logique d'erreur que route_backoffice_apercu_voix :
    502 loggé côté serveur plutôt qu'un <audio> qui échoue en silence."""
    try:
        audio = synthetiser_texte(nom_prononcable(grapheme))
    except Exception as erreur:
        print(f"synthetiser_texte({grapheme!r}) a échoué : {erreur!r}", flush=True)
        return Response(content=str(erreur)[:300], status_code=502, media_type="text/plain")
    return Response(content=audio, media_type="audio/mpeg")

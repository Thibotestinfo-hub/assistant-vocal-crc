"""Rendu HTML du back-office — page consolidée en 2 onglets ("Live" /
"Suivi"), sans framework front : un peu de JS pour basculer d'onglet et
pour afficher le détail d'un appel dans le panneau latéral, formulaires
HTML classiques pour les actions.

Structure et disposition reprises fidèlement de la maquette PDF fournie
par l'équipe (25/08/2026, revue le 25/08 après un premier essai trop
éloigné) :
- Live : bouton d'arrêt général en anneau, réglages voix, appels en
  cours (interrogé en direct chez ElevenLabs à chaque affichage, voir
  assistant/elevenlabs_api.py:appels_en_cours), activation des outils
  avec interrupteurs.
- Suivi : indicateurs en tuiles, tableau des appels + panneau de détail
  latéral qui s'ouvre au clic (comme dans la maquette).

Palette de couleurs fournie par l'équipe CRC (Étape 6, retour visuel) :
bleu clair, sauge, rouge, rose. --bleu-fonce est une teinte plus soutenue
de ce même bleu (pas une nouvelle couleur), utilisée pour l'onglet actif
et l'anneau du bouton, comme dans la maquette."""

import html
import json
import time
from datetime import datetime
from urllib.parse import quote

from assistant.elevenlabs_api import nom_voix, voix_disponibles
from assistant.outils.db import _FUSEAU, horodatage

# Conversion affichage seulement (le montant reste stocké en USD, tel que
# rapporté par ElevenLabs — cost_fiat) : un chiffre interne à l'équipe pour
# suivre le budget, pas une donnée annoncée à l'appelant, donc un taux fixe
# périodiquement à remettre à jour suffit plutôt qu'un appel à une API de
# change en temps réel. Taux constaté le 08/09/2026 : 1 USD = 0,86 EUR.
TAUX_USD_VERS_EUR = 0.86

BLEU = "#A6D7E4"
BLEU_FONCE = "#2f7288"
SAUGE = "#C7DFD4"
ROUGE = "#FF6666"
ROSE = "#FFB6C8"

# Étiquettes des outils réellement appelés (transcription, répartition
# des motifs) — clés = noms d'outils tels qu'envoyés par ElevenLabs dans
# les tool_calls, PAS les clés d'activation ci-dessous (voir
# _NOMS_LISIBLES_ACTIVATION) qui sont plus fines pour rechercher_information.
_NOMS_LISIBLES = {
    "rechercher_arret": "Identifier un arrêt",
    "horaires_theoriques": "Horaires théoriques",
    "rechercher_information": "Questions tarifs / pratique (FAQ)",
    "enregistrer_objet_perdu": "Déclarer un objet perdu",
    "demander_rappel": "Demander à être rappelé",
    "transferer_agent": "Transférer vers un conseiller",
    "rechercher_repere": "Recherche d'itinéraire",
    "calculer_itineraire": "Recherche d'itinéraire",
    "calculer_itineraire_complexe": "Recherche d'itinéraire (complexe, Google)",
    "envoyer_sms_itineraire": "Envoi SMS (itinéraire)",
}

# Étiquettes des interrupteurs "Outils actifs" du Live. rechercher_information
# n'a plus une seule case mais 4, alignées sur la grille de classification
# du CRC plutôt que sur l'outil technique (voir assistant/backoffice/
# activation.py, GROUPES_CATEGORIES_INFO). rechercher_arret est fusionné
# avec horaires_theoriques (une case commune). demander_rappel et
# transferer_agent ne sont plus désactivables du tout depuis le
# 03/09/2026 — ce sont les deux seules portes de sortie vers un humain,
# les rendre coupables ici aurait pu laisser un appelant sans recours.
_NOMS_LISIBLES_ACTIVATION = {
    "horaires_theoriques": "Horaires",
    "rechercher_information:commercial": "Commercial",
    "rechercher_information:vls": "Vélo en libre service",
    "rechercher_information:tad": "Transport à la demande",
    "rechercher_information:amendes": "Amendes",
    "enregistrer_objet_perdu": "Déclarer un objet perdu",
    "calculer_itineraire": "Recherche d'itinéraire",
    "calculer_itineraire_complexe": "Itinéraire complexe (Google)",
    "envoyer_sms_itineraire": "Envoi SMS (itinéraire)",
}

_DESCRIPTIONS_OUTILS = {
    "horaires_theoriques": "Identifie l'arrêt mentionné et donne les horaires théoriques des prochains passages.",
    "rechercher_information:commercial": "Répond aux questions tarifs, agences, conditions et accessibilité depuis la base de connaissance.",
    "rechercher_information:vls": "Répond aux questions sur le vélo en libre service.",
    "rechercher_information:tad": "Répond aux questions sur le transport à la demande.",
    "rechercher_information:amendes": "Répond aux questions sur les amendes et procès-verbaux.",
    "enregistrer_objet_perdu": "Enregistre une déclaration d'objet perdu.",
    "calculer_itineraire": "Expérimental : trajet direct ou une correspondance maximum entre deux arrêts, "
                            "y compris vers quelques repères (mairies). Désactivé par défaut — à activer "
                            "volontairement, pas encore aussi fiable que le reste.",
    "calculer_itineraire_complexe": "Expérimental : trajet nécessitant de la marche ou plus d'une "
                                     "correspondance, via l'API Google Routes (appel réseau externe, "
                                     "coût et latence propres). Utilisé uniquement en repli quand la "
                                     "recherche d'itinéraire simple ne trouve rien. Désactivé par défaut.",
    "envoyer_sms_itineraire": "Expérimental : envoie par SMS (Twilio) le détail d'un itinéraire calculé "
                              "par le calculateur complexe. Coût réel par SMS envoyé. Désactivé par défaut.",
}

_NOMS_MOTIFS = {
    "amende": "Amende",
    "reclamation": "Réclamation",
    "tad": "Transport à la demande",
    "scolaire": "Transport scolaire",
    "hors_perimetre": "Hors périmètre du réseau",
    "demande_agent": "Demande d'agent",
    "abonnement": "Abonnement",
    "velo": "Vélo en libre-service",
}

_NOMS_SOURCES_APPEL = {
    "twilio": "Appel téléphonique",
    "widget": "Test (widget)",
    "react_sdk": "Test (react_sdk)",
}

_ICONES_COMPTEURS = {
    "appels": "📞",
    "satisfaction": "👍",
    "duree": "⏱",
    "sms": "✉️",
    "cout": "💶",
}

_STYLE = f"""
:root {{
  --bleu: {BLEU};
  --bleu-fonce: {BLEU_FONCE};
  --sauge: {SAUGE};
  --rouge: {ROUGE};
  --rose: {ROSE};
  --texte: #22303c;
  --texte-doux: #6b7a86;
  --fond: #f8f6f2;
  --carte: #ffffff;
  --bordure: #e9e6df;
}}
* {{ box-sizing: border-box; }}
body {{
  font-family: "Inter", -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  background: var(--fond);
  color: var(--texte);
  margin: 0;
  padding: 0 0 4rem;
  font-size: 16px;
}}
a {{ color: var(--bleu-fonce); }}
header.entete {{
  padding: 1.1rem 3rem 0.9rem;
  border-bottom: 1px solid var(--bordure);
  display: flex;
  align-items: center;
  gap: 0.7rem;
}}
header.entete .logo-mark {{
  height: 2.7rem;
  width: auto;
  border-radius: 6px;
}}
header.entete .entete-titres {{ display: flex; flex-direction: column; gap: 0.25rem; }}
header.entete .marque {{
  font-size: 0.62rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--texte-doux);
  text-transform: uppercase;
  line-height: 1.15;
}}
header.entete .sous-titre-entete {{
  font-size: 0.85rem;
  font-weight: 700;
  letter-spacing: 0.03em;
  color: var(--texte-doux);
  text-transform: uppercase;
  line-height: 1.15;
}}
.pied-de-page {{
  text-align: center;
  padding: 1.5rem 3rem 2rem;
  color: var(--texte-doux);
  font-size: 0.8rem;
  border-top: 1px solid var(--bordure);
  margin-top: 1rem;
}}
.pied-de-page a {{ color: var(--texte-doux); }}
.mise-en-page {{
  max-width: 100rem;
  margin: 0 auto;
  padding: 1.8rem 3rem 1.8rem 1.4rem;
  display: flex;
  align-items: flex-start;
  gap: 1.5rem;
}}
.barre-laterale {{
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  width: 13rem;
  flex-shrink: 0;
  position: sticky;
  top: 1.8rem;
}}
.contenu-principal {{
  flex: 1;
  min-width: 0;
}}
@media (max-width: 900px) {{
  .mise-en-page {{ flex-direction: column; }}
  .barre-laterale {{ width: 100%; flex-direction: row; position: static; }}
}}
.onglet-btn {{
  font-family: inherit;
  font-size: 0.95rem;
  font-weight: 600;
  padding: 0.75rem 1rem;
  border: none;
  border-radius: 8px;
  cursor: pointer;
  background: transparent;
  color: var(--texte-doux);
  text-align: left;
  display: flex;
  align-items: center;
  gap: 0.6rem;
}}
.onglet-btn:hover {{ background: var(--bleu)33; }}
.onglet-icone {{ font-size: 1rem; }}
.onglet-btn.actif {{
  background: var(--bleu-fonce);
  color: #fff;
}}
.contenu-onglet {{ }}

/* --- Live : power / voix / outils à gauche, appels en cours à droite
   sur toute la hauteur (maquette du 26/08 : l'encart "Appels en cours"
   doit descendre jusqu'au bas de "Outils actifs", qui lui doit s'arrêter
   à la bordure droite de "Paramétrages voix", pas s'étendre en dessous
   de "Appels en cours") --- */
.grille-live-haut {{
  display: grid;
  grid-template-columns: 15rem 1.6fr 1fr;
  grid-template-rows: auto auto;
  gap: 1.6rem;
  margin-bottom: 1.8rem;
}}
.carte-power {{ grid-column: 1; grid-row: 1; }}
.carte-voix {{ grid-column: 2; grid-row: 1; }}
.carte-appels-cours {{ grid-column: 3; grid-row: 1 / span 2; }}
.carte-outils {{ grid-column: 1 / span 2; grid-row: 2; }}
@media (max-width: 900px) {{
  .grille-live-haut {{ grid-template-columns: 1fr; }}
  .carte-power, .carte-voix, .carte-appels-cours, .carte-outils {{
    grid-column: 1; grid-row: auto;
  }}
}}
.carte {{
  background: var(--carte);
  border: 1px solid var(--bordure);
  border-radius: 12px;
  padding: 1.4rem 1.6rem;
  box-shadow: 0 1px 3px rgba(34,48,60,0.05);
}}
.carte h2 {{
  font-size: 1rem;
  margin: 0 0 1rem;
}}
.carte h2 em {{ font-style: italic; font-weight: 400; color: var(--texte-doux); }}
.carte-power {{
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 1.1rem;
}}
.carte-power form {{ margin: 0; }}
.anneau-power {{
  width: 7.5rem;
  height: 7.5rem;
  border-radius: 50%;
  border: 6px solid var(--bleu);
  background: #eef7fa;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}}
.anneau-power .icone-power {{ font-size: 2.4rem; color: var(--bleu-fonce); }}
.anneau-power.coupe {{ border-color: var(--rouge); background: {ROUGE}11; }}
.anneau-power.coupe .icone-power {{ color: var(--rouge); }}
.legende-power {{ font-size: 0.9rem; margin: 0; }}
.voix-form {{
  display: flex;
  gap: 0.6rem;
  align-items: center;
  flex-wrap: wrap;
  margin-bottom: 1rem;
}}
.voix-form select {{
  font-family: inherit;
  font-size: 0.9rem;
  padding: 0.55rem 0.8rem;
  border-radius: 7px;
  border: 1px solid var(--bordure);
  background: #eef1f3;
  flex: 1;
  min-width: 10rem;
}}
.bouton-icone {{
  padding: 0.55rem 0.7rem;
  font-size: 1rem;
  line-height: 1;
  flex-shrink: 0;
}}
.champ-label {{
  display: block;
  font-style: italic;
  color: var(--texte-doux);
  font-size: 0.85rem;
  margin: 0.9rem 0 0.3rem;
}}
.curseur {{
  width: 100%;
  accent-color: var(--sauge);
}}
.voix-form-complete {{ margin: 0; }}
.note-a-venir {{
  color: var(--texte-doux);
  font-size: 0.78rem;
  font-style: italic;
  margin: 0.9rem 0 0;
}}
.erreur-voix {{ color: var(--rouge); font-size: 0.82rem; margin-top: 0.6rem; }}
.carte-appels-cours {{ display: flex; flex-direction: column; }}
.a-venir-message {{
  color: var(--texte-doux);
  font-size: 0.85rem;
  font-style: italic;
  margin: 0;
}}
.ligne-appel-en-cours {{
  display: flex;
  justify-content: space-between;
  padding: 0.5rem 0;
  border-bottom: 1px solid var(--bordure);
  font-size: 0.88rem;
}}
.ligne-appel-en-cours:last-child {{ border-bottom: none; }}

/* --- Live : grille des outils --- */
.outils-grille {{
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 1rem;
}}
.etiquette-outil {{ white-space: nowrap; }}
@media (max-width: 900px) {{
  .outils-grille {{ grid-template-columns: 1fr; }}
}}
.outil {{
  display: flex;
  align-items: center;
  gap: 0.8rem;
  padding: 0.5rem 0;
  font-size: 0.95rem;
}}
.etiquette-outil {{ display: flex; align-items: center; }}
.info-icone {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.05rem;
  height: 1.05rem;
  border-radius: 50%;
  background: #d7dbdf;
  color: #5b6570;
  font-size: 0.68rem;
  font-style: italic;
  margin-left: 0.4rem;
  cursor: help;
  flex-shrink: 0;
}}
.outil form {{ margin: 0; }}
.interrupteur-outil {{
  width: 3.5rem;
  height: 1.7rem;
  border-radius: 999px;
  border: none;
  cursor: pointer;
  position: relative;
  padding: 0;
  flex-shrink: 0;
}}
.interrupteur-outil.on {{ background: #4a9d76; }}
.interrupteur-outil.off {{ background: #c7ccd1; }}
.bille-interrupteur {{
  position: absolute;
  top: 0.16rem;
  width: 1.38rem;
  height: 1.38rem;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 2px rgba(0,0,0,.25);
  transition: left .15s;
}}
.interrupteur-outil.on .bille-interrupteur {{ left: calc(100% - 1.54rem); }}
.interrupteur-outil.off .bille-interrupteur {{ left: 0.16rem; }}

/* --- Suivi : tuiles d'indicateurs (picto à gauche, chiffre à droite en
   plus gros, 3 par ligne) + répartition en anneau à côté --- */
.section-indicateurs {{
  display: flex;
  gap: 1.5rem;
  margin-bottom: 1.8rem;
  align-items: stretch;
}}
@media (max-width: 1100px) {{
  .section-indicateurs {{ flex-direction: column; }}
}}
.grille-compteurs {{
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  grid-auto-rows: 1fr;
  gap: 1rem;
  flex: 3;
}}
@media (max-width: 700px) {{
  .grille-compteurs {{ grid-template-columns: repeat(2, 1fr); }}
}}
.compteur {{
  background: var(--carte);
  border: 1px solid var(--bordure);
  border-top: 4px solid var(--accent, var(--bleu));
  border-radius: 12px;
  padding: 1.2rem 1.3rem;
  display: flex;
  align-items: center;
  gap: 1rem;
  box-shadow: 0 1px 3px rgba(34,48,60,0.05);
}}
.compteur .icone-compteur {{
  font-size: 1.5rem;
  flex-shrink: 0;
  width: 3rem;
  height: 3rem;
  border-radius: 50%;
  background: color-mix(in srgb, var(--accent, var(--bleu)) 22%, white);
  display: flex;
  align-items: center;
  justify-content: center;
}}
.compteur .compteur-corps {{ display: flex; flex-direction: column; }}
.compteur .valeur {{ font-size: 2.1rem; font-weight: 700; line-height: 1.1; }}
.compteur .valeur .unite-duree {{ font-size: 0.5em; font-weight: 600; }}
.compteur .libelle {{
  color: var(--texte);
  font-size: 0.8rem;
  font-weight: 600;
  margin-top: 0.2rem;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.compteur .sous-libelle {{ color: var(--texte-doux); font-size: 0.72rem; margin-top: 0.15rem; }}
.compteur.a-venir {{ opacity: 0.55; }}
.compteur.a-venir .valeur {{ font-size: 1.05rem; font-weight: 500; }}
.carte-repartition {{
  flex: 1.8;
  display: flex;
  flex-direction: column;
}}
.donut-bloc {{ display: flex; align-items: center; gap: 1.5rem; flex: 1; }}
.donut-bloc svg {{ flex-shrink: 0; }}
.donut-legende {{ font-size: 0.88rem; }}
.legende-item {{ display: flex; align-items: center; gap: 0.5rem; margin-bottom: 0.4rem; }}
.pastille-legende {{
  width: 0.7rem;
  height: 0.7rem;
  border-radius: 50%;
  display: inline-block;
  flex-shrink: 0;
}}

.carte-exports {{ margin-bottom: 1.5rem; }}
.exports-boutons {{ display: flex; gap: 1rem; flex-wrap: wrap; }}
.exports-boutons .bouton {{ flex: 1; min-width: 14rem; text-align: center; }}
.exports-boutons .bouton em {{ font-style: italic; font-size: 0.85em; font-weight: 500; }}
.bandeau-actions {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.6rem;
  margin-bottom: 1.5rem;
}}
.bouton, button {{
  font-family: inherit;
  font-size: 0.88rem;
  padding: 0.55rem 1.1rem;
  border-radius: 7px;
  border: 1px solid var(--bordure);
  background: var(--carte);
  color: var(--texte);
  cursor: pointer;
  text-decoration: none;
  display: inline-block;
}}
.bouton:hover, button:hover {{ filter: brightness(0.96); }}
.bouton.accent {{ background: var(--bleu); border-color: var(--bleu); font-weight: 600; }}
.bouton.danger {{ background: var(--rouge); border-color: var(--rouge); color: white; font-weight: 600; }}
.bouton-grand {{ font-size: 1rem; padding: 0.75rem 1.5rem; font-weight: 700; }}
.bandeau-actions button, .bandeau-actions .bouton {{ background: {BLEU}33; border-color: {BLEU}88; font-weight: 500; }}
button[name="qualite"][value="bonne"] {{ background: {SAUGE}77; border-color: {SAUGE}; }}
button[name="qualite"][value="mauvaise"] {{ background: {ROUGE}22; border-color: {ROUGE}77; }}

/* --- Suivi : tableau pleine largeur + panneau de détail en dessous,
   qui s'ouvre au clic sur l'œil (les deux tables — appels et demandes
   de rappel — ont ainsi la même largeur, voir maquette du 26/08) --- */
.carte-tableau {{ padding: 0; overflow-x: auto; margin-bottom: 1.5rem; box-shadow: 0 1px 3px rgba(34,48,60,0.05); }}
.filtre-appels {{
  display: flex;
  align-items: center;
  gap: 0.6rem;
  padding: 1rem 1rem 0;
  font-size: 0.85rem;
}}
.filtre-appels label {{ color: var(--texte-doux); }}
.filtre-appels select {{
  font-family: inherit;
  font-size: 0.85rem;
  padding: 0.4rem 0.6rem;
  border-radius: 6px;
  border: 1px solid var(--bordure);
  background: var(--fond);
}}
.carte-tableau table {{ width: 100%; border-collapse: collapse; font-size: 0.88rem; }}
.tableau-scroll {{ max-height: 28rem; overflow-y: auto; }}
.tableau-scroll th {{ position: sticky; top: 0; }}
.carte-tableau th {{
  text-align: left;
  font-size: 0.72rem;
  font-weight: 700;
  text-transform: uppercase;
  color: var(--texte-doux);
  padding: 1rem 1rem 0.7rem;
  border-bottom: 1px solid var(--bordure);
  white-space: nowrap;
  background: #eef3f5;
}}
.carte-tableau td {{
  padding: 0.7rem 1rem;
  border-bottom: 1px solid var(--bordure);
  vertical-align: middle;
  white-space: nowrap;
}}
.carte-tableau tr:last-child td {{ border-bottom: none; }}
.carte-tableau td.col-motif-table {{ white-space: normal; }}
.carte-tableau tbody tr:nth-child(even) {{ background: #f7f9fa; }}
.carte-tableau tbody tr:hover {{ background: #e4eef1; }}
.bouton-voir {{
  background: none;
  border: none;
  cursor: pointer;
  font-size: 1.05rem;
  padding: 0.2rem 0.4rem;
}}
.bouton-voir.actif {{ background: {BLEU}44; border-radius: 6px; }}
.pied-tableau-appels {{ display: flex; justify-content: flex-end; margin-top: 0.6rem; }}
.bouton-chevron {{
  font-size: 0.8rem;
  padding: 0.4rem 0.9rem;
  border-radius: 7px;
  border: 1px solid var(--bordure);
  background: #eef1f3;
  cursor: pointer;
}}
.bouton-chevron:hover {{ background: {BLEU}22; }}
.carte-detail-appel {{ margin-bottom: 1.5rem; position: relative; }}
.bouton-fermer-detail {{
  position: absolute;
  top: 1rem;
  right: 1rem;
  background: none;
  border: none;
  font-size: 1.1rem;
  line-height: 1;
  cursor: pointer;
  color: var(--texte-doux);
  padding: 0.3rem;
}}
.transcription {{
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  margin-bottom: 1rem;
}}
.tour-transcription {{
  padding: 0.6rem 0.9rem;
  border-radius: 10px;
  max-width: 80%;
  font-size: 0.98rem;
}}
.tour-transcription.role-user {{ background: {BLEU}22; align-self: flex-start; }}
.tour-transcription.role-agent {{ background: {SAUGE}44; align-self: flex-end; }}
.role-transcription {{
  display: block;
  font-size: 0.68rem;
  font-weight: 700;
  text-transform: uppercase;
  color: var(--texte-doux);
  margin-bottom: 0.2rem;
}}
.tour-transcription p {{ margin: 0; }}
.outils-tour {{ font-size: 0.78rem; color: var(--texte-doux); font-style: italic; margin-top: 0.3rem !important; }}
.detail-appel-contenu pre {{
  background: var(--fond);
  padding: 0.9rem;
  border-radius: 6px;
  overflow-x: auto;
  white-space: pre-wrap;
  font-size: 0.76rem;
  max-height: 18rem;
  overflow-y: auto;
  margin-top: 0.5rem;
}}
.detail-brut {{ margin-top: 1rem; }}
.detail-brut summary {{
  font-size: 0.85rem;
  font-weight: 600;
  cursor: pointer;
  color: var(--texte-doux);
  padding: 0.3rem 0;
}}
.detail-brut summary:hover {{ color: var(--texte); }}
.bouton-copier {{
  font-size: 0.75rem;
  padding: 0.25rem 0.6rem;
  border-radius: 6px;
  border: 1px solid var(--bordure);
  background: #eef1f3;
  cursor: pointer;
  margin: 0.3rem 0 0.5rem;
}}
.bouton-copier:hover {{ background: {BLEU}22; }}
.detail-appel-contenu textarea {{
  width: 100%;
  height: 3.2rem;
  font-family: inherit;
  border: 1px solid var(--bordure);
  border-radius: 6px;
  padding: 0.5rem;
}}
.evaluations-passees {{ font-size: 0.8rem; color: var(--texte-doux); margin: 0.6rem 0; }}
.badge-eval {{ padding: 0.1rem 0.5rem; border-radius: 5px; font-size: 0.75rem; }}
.badge-eval.bonne {{ background: {SAUGE}88; }}
.badge-eval.mauvaise {{ background: {ROUGE}33; }}

/* --- Prononciation : dictionnaire fusionné, édition en ligne --- */
.badge-origine {{ padding: 0.15rem 0.55rem; border-radius: 5px; font-size: 0.72rem; }}
.badge-origine.reference {{ background: var(--fond); color: var(--texte-doux); border: 1px solid var(--bordure); }}
.badge-origine.equipe {{ background: {SAUGE}88; }}

.badge-satisfaction-client {{ font-size: 0.95rem; }}
.badge-satisfaction-client.aucune {{ color: var(--texte-doux); font-size: 0.8rem; }}
.badge-rappel-attente {{
  font-size: 1.1rem;
  background: none;
  border: none;
  padding: 0.1rem;
  cursor: pointer;
  line-height: 1;
}}
.badge-rappel-attente:hover {{ transform: scale(1.15); filter: none; }}
.ligne-rappel-attente {{ background: {ROUGE}11; }}
.carte-tableau tbody tr.ligne-rappel-attente:nth-child(even) {{ background: {ROUGE}18; }}
.badge-traite {{ color: var(--texte-doux); font-size: 0.8rem; }}
.bandeau-rappels {{
  display: block;
  background: {ROUGE}22;
  border: 1px solid {ROUGE}88;
  color: var(--texte);
  border-radius: 10px;
  padding: 0.9rem 1.2rem;
  margin-bottom: 1.5rem;
  font-weight: 600;
  text-decoration: none;
}}
.bandeau-rappels:hover {{ background: {ROUGE}33; }}
.form-edition-regle {{ display: flex; gap: 0.4rem; align-items: center; }}
.champ-edition-regle {{
  font-family: inherit;
  font-size: 0.85rem;
  padding: 0.3rem 0.5rem;
  border-radius: 6px;
  border: 1px solid var(--bordure);
  min-width: 14rem;
}}
"""


def _motif_appel(outils_utilises):
    if not outils_utilises:
        return "—"
    outils = json.loads(outils_utilises)
    if not outils:
        return "—"
    # rechercher_arret est un prérequis technique d'horaires_theoriques
    # depuis le 03/09/2026, pas un motif à part entière (voir
    # assistant/backoffice/appels.py, même exclusion pour la répartition en
    # camembert) : sans ce filtre, presque tous les appels horaires
    # affichaient "Identifier un arrêt, Horaires théoriques". dict.fromkeys
    # déduplique tout en gardant l'ordre, au cas où le même outil apparaît
    # plusieurs fois dans l'appel.
    pertinents = [o for o in outils if o != "rechercher_arret"]
    if not pertinents:
        return "—"
    libelles = dict.fromkeys(_NOMS_LISIBLES.get(o, o) for o in pertinents)
    return ", ".join(libelles)


def _voix_appel(voix_utilisees):
    if not voix_utilisees:
        return "—"
    voix = json.loads(voix_utilisees)
    if not voix:
        return "—"
    return ", ".join(nom_voix(v) for v in voix)


def _badge_satisfaction_client(satisfaction_client):
    """satisfaction_client vient d'un LEFT JOIN (voir lister_appels_avec_details) :
    1 = satisfait, 0 = pas satisfait, None = l'appelant n'a pas répondu."""
    if satisfaction_client is None:
        return '<span class="badge-satisfaction-client aucune" title="L\'appelant n\'a pas répondu">—</span>'
    if satisfaction_client:
        return '<span class="badge-satisfaction-client positive" title="Appelant satisfait">👍</span>'
    return '<span class="badge-satisfaction-client negative" title="Appelant non satisfait">👎</span>'


def _badge_rappel_attente(rappel_id):
    if not rappel_id:
        return '<span class="badge-satisfaction-client aucune">—</span>'
    return f"""<form method="post" action="/backoffice/demandes_rappel/{rappel_id}/traiter" style="margin:0" title="Cet appelant a demandé à être rappelé — cliquer une fois le rappel passé">
      <button type="submit" class="badge-rappel-attente" aria-label="Marquer le rappel comme passé">📞</button>
    </form>"""


def _ligne_tableau_appel(a, numero, cachee=False):
    date, _, heure = (a["cree_le"] or "").partition("T")
    # Lignes au-delà des 10 plus récentes : masquées par défaut (voir
    # _carte_tableau_appels/basculerListeAppels) — repliées directement
    # dans le HTML plutôt que par un JS tardif, pour ne jamais faire
    # clignoter la liste complète à l'ouverture de la page.
    attrs = ' class="ligne-appel-cachee" style="display:none"' if cachee else ""
    return f"""<tr data-date="{html.escape(date)}"{attrs}>
  <td>{numero}</td>
  <td>{html.escape(_voix_appel(a.get('voix_utilisees')))}</td>
  <td>{html.escape(date)}</td>
  <td>{html.escape(heure)}</td>
  <td>{_formater_duree(a.get('duree_secs'))}</td>
  <td class="col-motif-table">{html.escape(_motif_appel(a.get('outils_utilises')))}</td>
  <td>{_badge_satisfaction_client(a.get('satisfaction_client'))}</td>
  <td>{_badge_rappel_attente(a.get('rappel_id'))}</td>
  <td><button type="button" class="bouton-voir" id="bouton-voir-{a['id']}" onclick="afficherDetail({a['id']})" title="Voir le détail">👁</button></td>
</tr>"""


_NOMS_ROLES = {"user": "Appelant", "agent": "Assistant"}


def _transcription_appel(donnees):
    """Rendu lisible du transcript (qui a dit quoi), pas seulement la
    charge brute. Champs role/message : documentés par ElevenLabs pour
    le webhook post_call_transcription — pas encore reconfirmés sur un
    payload réel complet depuis cet environnement (celui utilisé pour
    les tests locaux est un extrait fabriqué à la main, sans champ
    message). À vérifier sur un vrai appel avant de considérer ce rendu
    fiable à 100 %."""
    tours = donnees.get("transcript") or []
    blocs = []
    for tour in tours:
        if not isinstance(tour, dict):
            # Forme inattendue (voir docstring) : on ignore ce tour plutôt
            # que de faire planter toute la page d'appels pour une seule
            # ligne malformée (trouvé le 12/10/2026 en testant un payload
            # cassé — voir assistant/backoffice/appels.py).
            continue
        role_brut = tour.get("role")
        role = _NOMS_ROLES.get(role_brut, role_brut or "—")
        message = (tour.get("message") or "").strip()
        outils = [tc.get("tool_name") for tc in (tour.get("tool_calls") or []) if tc.get("tool_name")]
        if not message and not outils:
            continue
        bloc_message = f"<p>{html.escape(message)}</p>" if message else ""
        bloc_outils = (
            f'<p class="outils-tour">🛠 {html.escape(", ".join(_NOMS_LISIBLES.get(o, o) for o in outils))}</p>'
            if outils else ""
        )
        classe = "role-agent" if role_brut == "agent" else "role-user"
        blocs.append(f"""<div class="tour-transcription {classe}">
  <span class="role-transcription">{html.escape(role)}</span>
  {bloc_message}
  {bloc_outils}
</div>""")
    if not blocs:
        return '<p class="a-venir-message">Pas de transcription disponible pour cet appel.</p>'
    return f'<div class="transcription">{"".join(blocs)}</div>'


def _detail_appel(a):
    charge_brute = json.loads(a["donnees_brutes"])
    donnees = charge_brute.get("data", charge_brute) if isinstance(charge_brute, dict) else {}
    donnees_brutes = json.dumps(charge_brute, ensure_ascii=False, indent=2)
    evaluations = a.get("evaluations", [])
    if evaluations:
        lignes_eval = "".join(
            f'<div><span class="badge-eval {"bonne" if e["qualite"] == "bonne" else "mauvaise"}">'
            f'{"👍 bonne" if e["qualite"] == "bonne" else "👎 mauvaise"}</span> '
            f'{html.escape(e["cree_le"])}'
            + (f' — {html.escape(e["note"])}' if e["note"] else "")
            + "</div>"
            for e in evaluations
        )
        bloc_evaluations = f'<div class="evaluations-passees">{lignes_eval}</div>'
    else:
        bloc_evaluations = '<p class="evaluations-passees">Aucune évaluation pour l\'instant.</p>'

    return f"""<div class="detail-appel-contenu" id="detail-{a['id']}" style="display:none">
  <h3 style="font-size:0.95rem;margin:0 0 0.3rem">Appel {html.escape(a['conversation_id'] or '—')}</h3>
  <p style="font-size:0.8rem;color:var(--texte-doux);margin:0 0 1rem">{html.escape(a['cree_le'])} — {html.escape(a['statut'] or '—')}</p>
  <h4 style="font-size:0.85rem;margin:1rem 0 0.5rem">Transcription de la conversation</h4>
  {_transcription_appel(donnees)}
  <h4 style="font-size:0.85rem;margin:1.2rem 0 0.5rem">Évaluer cet appel</h4>
  <form method="post" action="/backoffice/appels/{a['id']}/evaluer">
    <textarea name="note" placeholder="Note libre, optionnelle : ce qui n'allait pas, la question posée, la réponse attendue..."></textarea>
    <div style="margin-top:0.5rem">
      <button type="submit" name="qualite" value="bonne">👍 Bonne réponse</button>
      <button type="submit" name="qualite" value="mauvaise">👎 Mauvaise réponse</button>
    </div>
  </form>
  {bloc_evaluations}
  <details class="detail-brut">
    <summary>Charge brute reçue du webhook</summary>
    <button type="button" class="bouton-copier" onclick="copierChargeBrute(this, {a['id']})" title="Copier tout le contenu">📋 Copier</button>
    <pre id="brut-{a['id']}">{html.escape(donnees_brutes)}</pre>
  </details>
</div>"""


def _carte_power(activations):
    tous_actif = activations["tous"]
    return f"""<div class="carte carte-power">
  <form method="post" action="/backoffice/activation/tous/basculer">
    <button type="submit" class="anneau-power {'coupe' if not tous_actif else ''}" title="{'Tout arrêter' if tous_actif else 'Tout relancer'}">
      <span class="icone-power">⏻</span>
    </button>
  </form>
  <p class="legende-power">Assistant conversationnel <strong>{"actif" if tous_actif else "à l'arrêt"}</strong></p>
</div>"""


def _carte_voix(erreur_voix, detail_voix=""):
    options = "".join(
        f'<option value="{html.escape(v["id"])}">{html.escape(v["nom"])}</option>'
        for v in voix_disponibles()
    )
    if erreur_voix:
        detail = f" — détail : {html.escape(detail_voix)}" if detail_voix else ""
        erreur_html = f'<p class="erreur-voix">Le changement a échoué (ElevenLabs indisponible ou clé API manquante){detail}.</p>'
    else:
        erreur_html = ""
    return f"""<div class="carte carte-voix">
  <h2>Paramétrages <em>voix</em></h2>
  <form class="voix-form-complete" method="post" action="/backoffice/voix/changer">
    <div class="voix-form">
      <select name="voice_id" id="select-voix">
        <option value="" selected>Ne pas changer la voix</option>
        {options}
      </select>
      <button type="button" class="bouton-icone" onclick="ecouterVoix()" title="Écouter cette voix">🔊</button>
    </div>
    <button type="submit" class="bouton accent" style="margin-top:1rem">Appliquer</button>
  </form>
  <audio id="lecteur-voix" style="display:none"></audio>
  {erreur_html}
</div>"""


def _carte_format_sms(format_sms):
    """Choix du format du SMS de récap d'itinéraire (voir
    assistant/outils/sms.py) — emoji pour l'effet démo, texte sans emoji
    ni accent pour rester en encodage GSM-7 (2-3x moins de segments,
    donc moins cher à l'usage, voir docs/prochaines-etapes.md,
    13/10/2026)."""
    return f"""<div class="carte carte-format-sms">
  <h2>Format du <em>SMS</em> d'itinéraire</h2>
  <form method="post" action="/backoffice/parametres/format_sms">
    <label style="display:block;margin-bottom:0.4rem">
      <input type="radio" name="valeur" value="emoji" {"checked" if format_sms == "emoji" else ""}>
      Emoji — plus lisible, mais 2-3x plus de SMS facturés
    </label>
    <label style="display:block;margin-bottom:0.8rem">
      <input type="radio" name="valeur" value="texte" {"checked" if format_sms == "texte" else ""}>
      Texte — sans emoji, le moins coûteux à l'usage
    </label>
    <button type="submit" class="bouton accent">Appliquer</button>
  </form>
</div>"""


def _carte_site_web(site_web_actuel, erreur_site_web=False):
    """URL du site public scrapé pour le corpus documentaire (voir
    assistant/ingestion/extraire_corpus.py) — réglable ici pour qu'un
    changement de domaine (ou la duplication de l'agent sur un autre
    réseau) ne nécessite pas de toucher au code, voir docs/
    prochaines-etapes.md, 13/10/2026. Prend effet au prochain
    `assistant.corpus --refresh`, pas rétroactivement sur le corpus déjà
    indexé."""
    erreur_html = (
        '<p class="erreur-voix">L\'adresse doit commencer par http:// ou https://.</p>'
        if erreur_site_web else ""
    )
    return f"""<div class="carte carte-site-web">
  <h2>Site public du réseau</h2>
  <p class="sous-libelle" style="margin-bottom:0.6rem">Source du corpus documentaire — ne prend effet qu'au prochain rafraîchissement du corpus, pas immédiatement.</p>
  <form method="post" action="/backoffice/parametres/site_web">
    <input type="text" name="valeur" value="{html.escape(site_web_actuel)}"
           style="width:100%;padding:0.55rem 0.8rem;border-radius:7px;border:1px solid var(--bordure);margin-bottom:0.8rem">
    <button type="submit" class="bouton accent">Appliquer</button>
  </form>
  {erreur_html}
</div>"""


def _bandeau_rappels_attente(n):
    """Notification en haut de l'onglet Suivi : le but est qu'un agent qui
    prend son poste (par ex. à 9h, alors que la plateforme tourne depuis
    7h) voie tout de suite s'il y a des rappels à passer, sans avoir à
    dérouler toute la page. Rien à afficher si n vaut 0 (pas de bandeau
    "tout va bien" qui prendrait de la place inutilement)."""
    if not n:
        return ""
    return f"""<a href="#demandes-rappel" class="bandeau-rappels">
  📞 {n} demande{'s' if n > 1 else ''} de rappel en attente — cliquez pour voir la liste
</a>"""


# Seuil d'alerte fixé par la spec (docs/spec-assistant-vocal-v0-revisee.md, §3).
SEUIL_ALERTE_GTFS_JOURS = 7


def _alerte_horaires(periode, suivante, jour):
    """Texte d'alerte sur la validité des horaires, ou None si tout va
    bien. Pas d'alerte de fin proche si le fichier suivant est déjà là."""
    if periode is None:
        return "Aucun horaire chargé : l'assistant ne peut pas répondre sur les horaires."
    debut, fin = periode
    if not debut <= jour <= fin:
        return (f"Horaires non valables aujourd'hui (fichier du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}) : "
                "l'assistant répond qu'il n'a pas l'information.")
    if (fin - jour).days < SEUIL_ALERTE_GTFS_JOURS and suivante is None:
        return (f"Les horaires chargés expirent le {fin:%d/%m/%Y} et le réseau n'a pas "
                "encore publié la suite.")
    return None


def _bandeau_horaires(periode, suivante):
    alerte = _alerte_horaires(periode, suivante, datetime.now(_FUSEAU).date())
    return f'<div class="bandeau-rappels">🕒 {alerte}</div>' if alerte else ""


def _carte_horaires(periode, suivante):
    if periode:
        texte = f"Valables du {periode[0]:%d/%m/%Y} au <strong>{periode[1]:%d/%m/%Y}</strong>."
    else:
        texte = "Aucun horaire chargé."
    if suivante:
        texte += f" Fichier suivant prêt : du {suivante[0]:%d/%m/%Y} au {suivante[1]:%d/%m/%Y}."
    return f"""<div class="carte">
  <h2>Horaires chargés</h2>
  <p>{texte}</p>
  <p class="sous-libelle">Rechargés automatiquement chaque nuit depuis la source officielle.</p>
</div>"""


def _ligne_tableau_demande(d):
    date, _, heure = (d["cree_le"] or "").partition("T")
    opt_in = "Oui" if d["opt_in_marketing"] else "Non"
    if d["traite"]:
        action = '<span class="badge-traite">✓ Traité</span>'
    else:
        action = f"""<form method="post" action="/backoffice/demandes_rappel/{d['id']}/traiter" style="margin:0">
      <button type="submit" class="bouton" style="font-size:0.78rem;padding:0.35rem 0.7rem">Marquer traité</button>
    </form>"""
    return f"""<tr{' class="ligne-rappel-attente"' if not d['traite'] else ''}>
  <td>{html.escape(d['nom'] or '—')}</td>
  <td>{html.escape(d['telephone'] or '—')}</td>
  <td>{html.escape(date)} {html.escape(heure)}</td>
  <td>{html.escape(_NOMS_MOTIFS.get(d['motif'], d['motif'] or '—'))}</td>
  <td>{opt_in}</td>
  <td>{action}</td>
</tr>"""


def _carte_demandes_rappel(demandes):
    lignes = (
        "\n".join(_ligne_tableau_demande(d) for d in demandes)
        if demandes else '<tr><td colspan="6">Aucune demande pour l\'instant.</td></tr>'
    )
    return f"""<div class="carte carte-tableau" id="demandes-rappel" style="margin-bottom:1.5rem">
  <div style="display:flex;justify-content:space-between;align-items:center;padding:1rem 1rem 0">
    <h2 style="margin:0">Demandes de rappel ({len(demandes)})</h2>
  </div>
  <table>
    <thead>
      <tr>
        <th>Nom</th>
        <th>Téléphone</th>
        <th>Heure d'appel</th>
        <th>Motif</th>
        <th>Opt-in marketing</th>
        <th>À rappeler</th>
      </tr>
    </thead>
    <tbody>
      {lignes}
    </tbody>
  </table>
</div>"""


def _ligne_appel_en_cours(c):
    source = _NOMS_SOURCES_APPEL.get(c.get("conversation_initiation_source"), c.get("conversation_initiation_source") or "—")
    debut = c.get("start_time_unix_secs")
    duree = _formater_duree(int(time.time()) - debut) if debut else "à l'instant"
    return f"""<div class="ligne-appel-en-cours">
  <span>{html.escape(source)}</span>
  <span>{duree}</span>
</div>"""


def _carte_appels_en_cours(en_cours):
    if en_cours is None:
        contenu = '<p class="a-venir-message">ElevenLabs indisponible ou trop lent pour l\'instant — réessayez en rechargeant la page.</p>'
    elif not en_cours:
        contenu = '<p class="a-venir-message">Aucun appel en cours.</p>'
    else:
        contenu = "\n".join(_ligne_appel_en_cours(c) for c in en_cours)
    return f"""<div class="carte carte-appels-cours">
  <h2>Appels en cours</h2>
  {contenu}
</div>"""


def _grille_outils(activations):
    def _ligne(cle, libelle):
        actif = activations["outils"][cle]
        classe = "on" if actif else "off"
        description = _DESCRIPTIONS_OUTILS.get(cle, "")
        return f"""<div class="outil">
  <span class="etiquette-outil">{html.escape(libelle)}<span class="info-icone" title="{html.escape(description)}">i</span></span>
  <form method="post" action="/backoffice/activation/{cle}/basculer">
    <button type="submit" class="interrupteur-outil {classe}" title="{'Désactiver' if actif else 'Activer'}">
      <span class="bille-interrupteur"></span>
    </button>
  </form>
</div>"""

    return "".join(_ligne(cle, libelle) for cle, libelle in _NOMS_LISIBLES_ACTIVATION.items())


def _formater_duree(secs):
    if secs is None:
        return "à venir"
    m, s = divmod(secs, 60)
    if m:
        return f'{m} <span class="unite-duree">min</span> {s:02d}'
    return f'{s} <span class="unite-duree">s</span>'


_COULEURS_REPARTITION = [BLEU_FONCE, SAUGE, ROSE, ROUGE, BLEU, "#8fb9c9"]


def _svg_repartition(repartition):
    """Diagramme en anneau (donut) dessiné à la main en SVG — pas de
    librairie de graphiques, cohérent avec "pas de framework front" :
    un cercle par catégorie, découpé via stroke-dasharray."""
    r = 70
    if not repartition:
        return (
            '<svg viewBox="0 0 180 180" width="180" height="180" role="img" aria-label="Aucune donnée">'
            f'<circle cx="90" cy="90" r="{r}" fill="none" stroke="#e6ebee" stroke-width="26"/></svg>'
        )
    total = sum(repartition.values())
    circonference = 2 * 3.14159265 * r
    segments = []
    decalage = 0.0
    for i, (outil, n) in enumerate(sorted(repartition.items(), key=lambda kv: -kv[1])):
        longueur = (n / total) * circonference
        couleur = _COULEURS_REPARTITION[i % len(_COULEURS_REPARTITION)]
        segments.append(
            f'<circle cx="90" cy="90" r="{r}" fill="none" stroke="{couleur}" stroke-width="26" '
            f'stroke-dasharray="{longueur:.2f} {circonference - longueur:.2f}" '
            f'stroke-dashoffset="{-decalage:.2f}" transform="rotate(-90 90 90)"/>'
        )
        decalage += longueur
    return f'<svg viewBox="0 0 180 180" width="180" height="180" role="img" aria-label="Motifs d\'appels">{"".join(segments)}</svg>'


def _legende_repartition(repartition):
    if not repartition:
        return '<p class="a-venir-message">Pas encore de données.</p>'
    total = sum(repartition.values())
    items = sorted(repartition.items(), key=lambda kv: -kv[1])
    return "".join(
        f'<div class="legende-item"><span class="pastille-legende" '
        f'style="background:{_COULEURS_REPARTITION[i % len(_COULEURS_REPARTITION)]}"></span>'
        f'{html.escape(_NOMS_LISIBLES.get(outil, outil))} — {round(100 * n / total)}%</div>'
        for i, (outil, n) in enumerate(items)
    )


def _svg_repartition_horaire(compteurs):
    """Histogramme en barres par tranche de 15 min (96 barres, 0h-23h45),
    dessiné à la main en SVG — même logique "pas de librairie de
    graphiques" que _svg_repartition. Une graduation toutes les 3h pour
    rester lisible sans surcharger l'axe (affinée le 13/10/2026 à la
    demande de l'utilisateur, qui voulait plus de granularité que
    l'heure pleine)."""
    largeur, hauteur = 960, 150
    marge_bas = 20
    hauteur_graphique = hauteur - marge_bas
    maximum = max(compteurs) if any(compteurs) else 1
    total = sum(compteurs)
    largeur_barre = largeur / len(compteurs)

    barres = []
    etiquettes = []
    for i, n in enumerate(compteurs):
        h_barre = (n / maximum) * (hauteur_graphique - 8) if n else 0
        x = i * largeur_barre
        couleur = BLEU_FONCE if n else "#e6ebee"
        heure, minute = i // 4, (i % 4) * 15
        pct = f" ({round(100 * n / total)}%)" if total and n else ""
        barres.append(
            f'<rect x="{x + 1:.1f}" y="{hauteur_graphique - h_barre:.1f}" '
            f'width="{largeur_barre - 2:.1f}" height="{h_barre:.1f}" rx="1.5" fill="{couleur}">'
            f'<title>{heure}h{minute:02d} : {n} appel{"s" if n > 1 else ""}{pct}</title></rect>'
        )
        if i % 12 == 0:
            etiquettes.append(
                f'<text x="{x + largeur_barre / 2:.1f}" y="{hauteur - 4}" '
                f'text-anchor="middle" font-size="10" fill="#6b7a82">{heure}h</text>'
            )
    return (
        f'<svg viewBox="0 0 {largeur} {hauteur}" width="100%" height="{hauteur}" '
        f'role="img" aria-label="Répartition des appels par tranche de 15 minutes">'
        f'{"".join(barres)}{"".join(etiquettes)}</svg>'
    )


def _carte_repartition_horaire(compteurs, suffixe_trace):
    return f"""<div class="carte" style="margin-bottom:1.5rem">
  <h2>Appels par tranche de 15 minutes</h2>
  <div class="sous-libelle" style="margin-bottom:0.8rem">{suffixe_trace.lstrip(' —') or 'à venir'} — survolez une barre pour le détail</div>
  {_svg_repartition_horaire(compteurs)}
</div>"""


def _carte_repartition(repartition, suffixe_trace):
    # suffixe_trace vaut déjà " — sur N appels" (voir plus haut) : ne pas
    # additionner un second chiffre à côté, le total des usages d'outils
    # (repartition) n'est de toute façon pas le même compte qu'un nombre
    # d'appels (un appel peut déclencher 0, 1 ou plusieurs outils).
    return f"""<div class="carte carte-repartition">
  <h2>Motifs d'appels</h2>
  <div class="sous-libelle" style="margin-bottom:0.8rem">{suffixe_trace.lstrip(' —') or 'à venir'}</div>
  <div class="donut-bloc">
    {_svg_repartition(repartition)}
    <div class="donut-legende">{_legende_repartition(repartition)}</div>
  </div>
</div>"""


def _carte_ajout_regle(erreur):
    erreur_html = (
        '<p class="erreur-voix">Le mot et la prononciation sont obligatoires tous les deux.</p>'
        if erreur else ""
    )
    return f"""<div class="carte" style="margin-bottom:1.5rem">
  <h2>Signaler une prononciation</h2>
  <form method="post" action="/backoffice/prononciation/ajouter" style="display:flex;gap:0.6rem;flex-wrap:wrap;align-items:flex-end">
    <div>
      <label class="champ-label" style="margin:0 0 0.3rem">Mot ou expression mal prononcé(e)</label>
      <input type="text" name="grapheme" required placeholder="ex. un nom d'arrêt, ou tout autre mot entendu à l'oral"
             style="padding:0.55rem 0.8rem;border-radius:7px;border:1px solid var(--bordure);min-width:18rem">
    </div>
    <div>
      <label class="champ-label" style="margin:0 0 0.3rem">Prononciation voulue</label>
      <input type="text" name="alias" required placeholder="ex. comment ça doit se dire"
             style="padding:0.55rem 0.8rem;border-radius:7px;border:1px solid var(--bordure);min-width:16rem">
    </div>
    <button type="submit" class="bouton accent">Ajouter</button>
  </form>
  {erreur_html}
  <p class="note-a-venir">Pour une erreur récurrente entendue en appel, même sans lien avec un nom d'arrêt. S'applique immédiatement à ce que dit rechercher_arret. Ne modifie pas (encore) le dictionnaire ElevenLabs lui-même.</p>
</div>"""


def _ligne_regle_prononciation(regle, index):
    grapheme_url = quote(regle["grapheme"], safe="")
    badge_classe = "equipe" if regle["origine"] == "équipe" else "reference"
    suppression = (
        f"""<form method="post" action="/backoffice/prononciation/{grapheme_url}/supprimer" style="margin:0;display:inline">
      <button type="submit" class="bouton-voir" title="Revenir à la référence / supprimer">🗑</button>
    </form>"""
        if regle["modifiable"] else ""
    )
    return f"""<tr>
  <td>{html.escape(regle['grapheme'])}</td>
  <td>
    <span class="valeur-prononciation" id="valeur-{index}">{html.escape(regle['alias'])}</span>
    <form method="post" action="/backoffice/prononciation/ajouter" class="form-edition-regle" id="edition-{index}" style="display:none">
      <input type="hidden" name="grapheme" value="{html.escape(regle['grapheme'])}">
      <input type="text" name="alias" value="{html.escape(regle['alias'])}" class="champ-edition-regle" required>
      <button type="submit" title="Enregistrer">✓</button>
    </form>
  </td>
  <td><span class="badge-origine {badge_classe}">{html.escape(regle['origine'])}</span></td>
  <td>
    <button type="button" class="bouton-voir" onclick="ecouterPrononciation('{grapheme_url}')" title="Écouter cette prononciation">🔊</button>
    <button type="button" class="bouton-voir" onclick="editerRegle({index})" title="Modifier">✏️</button>
    {suppression}
  </td>
</tr>"""


def _carte_dictionnaire_prononciation(regles):
    lignes = "\n".join(_ligne_regle_prononciation(r, i) for i, r in enumerate(regles))
    return f"""<div class="carte carte-tableau">
  <div style="padding:1rem 1rem 0;display:flex;justify-content:space-between;align-items:center;gap:1rem;flex-wrap:wrap">
    <h2 style="margin:0">Dictionnaire de prononciation ({len(regles)})</h2>
    <input type="text" id="filtre-regles" placeholder="Filtrer..." oninput="filtrerReglesFichier()"
           style="padding:0.5rem 0.8rem;border-radius:7px;border:1px solid var(--bordure)">
  </div>
  <div class="tableau-scroll">
    <table id="table-regles-fichier">
      <thead>
        <tr><th>Mot</th><th>Prononciation</th><th>Origine</th><th></th></tr>
      </thead>
      <tbody>{lignes}</tbody>
    </table>
  </div>
</div>"""


def _ligne_rgpd(e):
    consentement = "—" if e["opt_in_marketing"] is None else ("oui" if e["opt_in_marketing"] else "non")
    date = html.escape((e["date"] or "")[:16].replace("T", " "))
    return f"""<tr>
  <td><input type="checkbox" name="elements" value="{html.escape(e['cle'])}" checked></td>
  <td>{html.escape(e['type'])}</td>
  <td>{date}</td>
  <td>{html.escape(e['resume'])}</td>
  <td>{consentement}</td>
</tr>"""


def _carte_rgpd(telephone_rgpd, dossier_rgpd, erreur_rgpd):
    """Onglet RGPD (docs/audit-dsi.md, partie 6.6) : recherche par
    téléphone uniquement — voir assistant/backoffice/rgpd.py pour
    pourquoi (appels n'a pas de nom structuré, contrairement aux trois
    autres tables). La sélection de lignes (cases à cocher, toutes
    cochées par défaut) part dans un même formulaire vers deux actions
    possibles (CSV ou version imprimable), ouvertes dans un nouvel
    onglet pour ne pas perdre la recherche en cours."""
    recherche = f"""<div class="carte">
  <h2>Rechercher un appelant</h2>
  <form method="get" action="/backoffice/appels#rgpd">
    <input type="tel" name="telephone_rgpd" placeholder="06 12 34 56 78"
           value="{html.escape(telephone_rgpd)}" required
           style="padding:0.5rem 0.8rem;border-radius:7px;border:1px solid var(--bordure);margin-right:0.5rem">
    <button type="submit" class="bouton accent">Rechercher</button>
  </form>
  {'<p class="erreur-voix">Numéro invalide — format attendu : 10 chiffres, format français (ex. 06 12 34 56 78).</p>' if erreur_rgpd else ''}
  <p class="note-a-venir">Recherche par téléphone uniquement : c'est le seul identifiant présent de façon
  fiable dans les appels, objets perdus, demandes de rappel et SMS envoyés — un nom n'y figure pas toujours
  (voir docs/prochaines-etapes.md, 28/10/2026).</p>
</div>"""

    if dossier_rgpd is None:
        return recherche

    elements = dossier_rgpd["elements"]
    if not elements:
        return recherche + f"""<div class="carte"><p>Aucune donnée trouvée pour {html.escape(dossier_rgpd['telephone'])}.</p></div>"""

    lignes = "\n".join(_ligne_rgpd(e) for e in elements)
    return recherche + f"""<div class="carte carte-tableau">
  <div style="padding:1rem 1rem 0">
    <h2 style="margin:0">{len(elements)} élément(s) lié(s) à {html.escape(dossier_rgpd['telephone'])}</h2>
  </div>
  <form method="post">
    <input type="hidden" name="telephone_rgpd" value="{html.escape(dossier_rgpd['telephone'])}">
    <table>
      <thead><tr><th></th><th>Type</th><th>Date</th><th>Résumé</th><th>Consentement marketing</th></tr></thead>
      <tbody>{lignes}</tbody>
    </table>
    <div style="padding:1rem;display:flex;gap:0.75rem">
      <button type="submit" formaction="/backoffice/rgpd/exporter.csv" formtarget="_blank" class="bouton">⬇️ Exporter la sélection (CSV)</button>
      <button type="submit" formaction="/backoffice/rgpd/imprimer" formtarget="_blank" class="bouton accent">🖨️ Version imprimable (PDF)</button>
      <button type="submit" formaction="/backoffice/rgpd/supprimer" class="bouton danger"
              onclick="return confirm('Supprimer définitivement les éléments cochés ? Pour un appel, seules les données personnelles (transcript, numéro) sont effacées — la durée et le coût restent, voir CLAUDE.md. Action irréversible.')">
        🗑️ Supprimer la sélection (droit à l'effacement)
      </button>
    </div>
  </form>
</div>"""


def page_imprimable_rgpd(telephone, details):
    """Page autonome (pas le chrome du back-office), destinée à être
    imprimée en PDF par le navigateur (Ctrl+P) pour joindre à une
    réponse à une demande d'accès RGPD — voir assistant/backoffice/
    rgpd.py et docs/audit-dsi.md, partie 6.6. Pas de dépendance PDF
    ajoutée au projet : le navigateur suffit.

    Ouverte dans un nouvel onglet (formtarget="_blank" sur le bouton
    qui mène ici) mais sans chrome ni historique de navigation propre
    (atteinte par POST) : un lien de retour explicite évite d'être
    coincé sur cette page (voir docs/prochaines-etapes.md, 29/10/2026).
    Masqué à l'impression (@media print) pour ne pas polluer le PDF."""
    blocs = "\n".join(
        f"""<section>
  <h2>{html.escape(d['type'])} — {html.escape((d['date'] or '')[:16].replace('T', ' '))}</h2>
  <pre>{html.escape(d['contenu'])}</pre>
</section>"""
        for d in details
    )
    retour = f"/backoffice/appels?telephone_rgpd={quote(telephone)}#rgpd"
    return f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<title>Dossier RGPD — {html.escape(telephone)}</title>
<style>
  body {{ font-family: Georgia, serif; max-width: 42rem; margin: 2rem auto; color: #1a1a1a; }}
  h1 {{ font-size: 1.3rem; }}
  section {{ margin-bottom: 1.5rem; border-top: 1px solid #ccc; padding-top: 1rem; }}
  h2 {{ font-size: 1rem; }}
  pre {{ white-space: pre-wrap; font-family: inherit; font-size: 0.92rem; }}
  .meta {{ color: #555; font-size: 0.85rem; }}
  .retour {{ display: inline-block; margin-bottom: 1.2rem; font-family: sans-serif; font-size: 0.85rem; }}
  @media print {{ .retour {{ display: none; }} }}
</style>
</head>
<body>
<a class="retour" href="{retour}">← Retour au dossier RGPD</a>
<h1>Dossier des données détenues — {html.escape(telephone)}</h1>
<p class="meta">Généré le {horodatage()} — réseau Salon Étang Côte Bleue, assistant vocal CRC (expérimentation 2026).</p>
<p class="meta">{len(details)} élément(s) sélectionné(s) ci-dessous.</p>
{blocs}
</body>
</html>"""


def page_backoffice(appels, activations, nb_appels, satisfaction, satisfaction_client, tracabilite,
                     demandes_rappel, en_cours, regles_prononciation, rappels_en_attente=0,
                     repartition_horaire=None, erreur_voix=False, detail_voix="", erreur_prononciation=False,
                     format_sms="emoji", resume_sms=None, site_web_actuel="", erreur_site_web=False,
                     telephone_rgpd="", dossier_rgpd=None, erreur_rgpd=False,
                     periode_horaires=None, periode_suivante=None):
    resume_sms = resume_sms or {"nb_sms_envoyes": 0, "nb_segments": 0}
    repartition_horaire = repartition_horaire or [0] * 96
    bonnes, total_eval = satisfaction
    if total_eval:
        pct = f"{round(100 * bonnes / total_eval)}%"
        libelle_satisfaction = f"{bonnes}/{total_eval} évaluations"
    else:
        pct = "—"
        libelle_satisfaction = "aucune évaluation pour l'instant"

    satisfaits_client, total_client = satisfaction_client
    if total_client:
        pct_client = f"{round(100 * satisfaits_client / total_client)}%"
        libelle_client = f"{satisfaits_client}/{total_client} appelants ont répondu"
    else:
        pct_client = "—"
        libelle_client = "aucune réponse pour l'instant"
    # Taux de réponse à la sollicitation elle-même (distinct du taux de
    # satisfaction ci-dessus) : sur l'ensemble des appels captés, combien
    # ont une réponse enregistrée — donne une idée de la fiabilité du
    # taux de satisfaction (une poignée de réponses sur beaucoup d'appels
    # pèse moins qu'un fort taux de réponse), voir docs/prochaines-etapes.md
    # 13/10/2026.
    taux_reponse_libelle = (
        f"{round(100 * total_client / nb_appels)}% des appels captés ont une réponse"
        if nb_appels else ""
    )

    duree_valeur = _formater_duree(tracabilite["duree_moyenne_secs"])
    cout_valeur = (
        f"{tracabilite['cout_total_usd'] * TAUX_USD_VERS_EUR:.3f} €"
        if tracabilite["cout_total_usd"] is not None else "à venir"
    )
    n_trace = tracabilite["nb_avec_tracabilite"]
    suffixe_trace = f" — sur {n_trace} appel{'s' if n_trace > 1 else ''}" if n_trace else ""

    n_appels_caches = max(0, len(appels) - 10)
    lignes_tableau = (
        "\n".join(_ligne_tableau_appel(a, i, cachee=(i > 10)) for i, a in enumerate(appels, 1))
        if appels else '<tr><td colspan="8">Aucun appel pour l\'instant.</td></tr>'
    )
    details_appels = "\n".join(_detail_appel(a) for a in appels)
    # Filtre par date côté client (JS) : la liste peut vite devenir longue
    # (des centaines d'appels), un filtre évite de tout dérouler à chaque
    # fois. Dates distinctes, les plus récentes d'abord — pas besoin d'un
    # aller-retour serveur, tout est déjà chargé dans la page.
    dates_disponibles = sorted({(a['cree_le'] or '').partition('T')[0] for a in appels if a['cree_le']}, reverse=True)
    options_dates = "".join(f'<option value="{d}">{d}</option>' for d in dates_disponibles)

    return f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<title>Back-office — Assistant vocal CRC, zone Étang</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>{_STYLE}</style>
</head>
<body>
<header class="entete">
  <img class="logo-mark" src="/backoffice/static/logo.png" alt="Salon Étang Côte Bleue">
  <div class="entete-titres">
    <div class="marque">Assistant vocal · zone Étang</div>
    <div class="sous-titre-entete">Salon Étang Côte Bleue — Expérimentation 2026</div>
  </div>
</header>
<div class="mise-en-page">
  <nav class="barre-laterale">
    <button type="button" class="onglet-btn actif" data-cible="suivi" onclick="afficherOnglet('suivi')"><span class="onglet-icone">📊</span> Suivi</button>
    <button type="button" class="onglet-btn" data-cible="live" onclick="afficherOnglet('live')"><span class="onglet-icone">⚙️</span> Paramétrage</button>
    <button type="button" class="onglet-btn" data-cible="prononciation" onclick="afficherOnglet('prononciation')"><span class="onglet-icone">🔤</span> Prononciation</button>
    <button type="button" class="onglet-btn" data-cible="rgpd" onclick="afficherOnglet('rgpd')"><span class="onglet-icone">🔒</span> RGPD</button>
  </nav>
  <main class="contenu-principal">

  <div id="onglet-live" class="contenu-onglet" style="display:none">
    <div class="grille-live-haut">
      {_carte_power(activations)}
      {_carte_voix(erreur_voix, detail_voix)}
      {_carte_format_sms(format_sms)}
      {_carte_site_web(site_web_actuel, erreur_site_web)}
      {_carte_horaires(periode_horaires, periode_suivante)}
      {_carte_appels_en_cours(en_cours)}
      <div class="carte carte-outils">
        <h2>Outils actifs</h2>
        <div class="outils-grille">
          {_grille_outils(activations)}
        </div>
      </div>
    </div>
  </div>

  <div id="onglet-suivi" class="contenu-onglet">

    {_bandeau_horaires(periode_horaires, periode_suivante)}
    {_bandeau_rappels_attente(rappels_en_attente)}

    <div class="section-indicateurs">
      <div class="grille-compteurs">
        <div class="compteur" style="--accent:{BLEU}">
          <div class="icone-compteur">{_ICONES_COMPTEURS['appels']}</div>
          <div class="compteur-corps">
            <div class="valeur">{nb_appels}</div>
            <div class="libelle">Appels captés</div>
            <div class="sous-libelle">&nbsp;</div>
          </div>
        </div>
        <div class="compteur" style="--accent:{SAUGE}">
          <div class="icone-compteur">{_ICONES_COMPTEURS['satisfaction']}</div>
          <div class="compteur-corps">
            <div class="valeur">{pct_client}</div>
            <div class="libelle">Satisfaction client</div>
            <div class="sous-libelle">{libelle_client}</div>
            <div class="sous-libelle">{taux_reponse_libelle}</div>
          </div>
        </div>
        <div class="compteur" style="--accent:{SAUGE}">
          <div class="icone-compteur">👤</div>
          <div class="compteur-corps">
            <div class="valeur">{pct}</div>
            <div class="libelle">Évaluation équipe</div>
            <div class="sous-libelle">{libelle_satisfaction}</div>
          </div>
        </div>
        <div class="compteur{' a-venir' if tracabilite['duree_moyenne_secs'] is None else ''}" style="--accent:{BLEU}">
          <div class="icone-compteur">{_ICONES_COMPTEURS['duree']}</div>
          <div class="compteur-corps">
            <div class="valeur">{duree_valeur}</div>
            <div class="libelle">Durée moyenne d'appel</div>
            <div class="sous-libelle">{suffixe_trace.lstrip(' —') or "à venir"}</div>
          </div>
        </div>
        <div class="compteur{' a-venir' if not resume_sms['nb_sms_envoyes'] else ''}" style="--accent:{BLEU}">
          <div class="icone-compteur">{_ICONES_COMPTEURS['sms']}</div>
          <div class="compteur-corps">
            <div class="valeur">{resume_sms['nb_sms_envoyes'] or 'à venir'}</div>
            <div class="libelle">SMS d'itinéraire envoyés</div>
            <div class="sous-libelle">{f"{resume_sms['nb_segments']} segment(s) facturé(s)" if resume_sms['nb_sms_envoyes'] else "à venir"}</div>
          </div>
        </div>
        <div class="compteur{' a-venir' if tracabilite['cout_total_usd'] is None else ''}" style="--accent:{ROSE}">
          <div class="icone-compteur">{_ICONES_COMPTEURS['cout']}</div>
          <div class="compteur-corps">
            <div class="valeur">{cout_valeur}</div>
            <div class="libelle">Coût ElevenLabs <span class="info-icone" title="ASR/LLM/TTS uniquement, hors Twilio{suffixe_trace} — empreinte carbone : méthode pas encore fiable">i</span></div>
            <div class="sous-libelle">&nbsp;</div>
          </div>
        </div>
      </div>
      {_carte_repartition(tracabilite['repartition_outils'], suffixe_trace)}
    </div>

    {_carte_repartition_horaire(repartition_horaire, suffixe_trace)}

    <div class="carte carte-exports">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.9rem">
        <h2 style="margin:0">Exports</h2>
        <form method="post" action="/backoffice/appels/retraiter-tracabilite" style="margin:0">
          <button type="submit" class="bouton" style="font-size:0.78rem;padding:0.4rem 0.8rem" title="Recalcule durée/coût/modèles/téléphone pour les appels déjà reçus mais enregistrés avant ce chantier (ou avant l'ajout du téléphone, 29/10/2026)">↻ Recalculer la traçabilité</button>
        </form>
      </div>
      <div class="exports-boutons">
        <a class="bouton accent bouton-grand" href="/backoffice/exports/objets_perdus.csv">⬇ Objets perdus <em>(CSV)</em></a>
        <a class="bouton accent bouton-grand" href="/backoffice/exports/demandes_rappel.csv">⬇ Demandes de rappel <em>(CSV)</em></a>
      </div>
    </div>

    <div class="carte carte-tableau">
      <div class="filtre-appels">
        <label for="filtre-date-appels">Filtrer par jour</label>
        <select id="filtre-date-appels" onchange="filtrerAppelsParDate(this.value)">
          <option value="">Tous les jours ({len(appels)} appels)</option>
          {options_dates}
        </select>
      </div>
      <table>
        <thead>
          <tr>
            <th>Call #</th>
            <th>Voix</th>
            <th>Jour</th>
            <th>Heure</th>
            <th>Durée</th>
            <th>Motif</th>
            <th>Satisfaction client</th>
            <th>À rappeler</th>
            <th>Voir</th>
          </tr>
        </thead>
        <tbody id="corps-tableau-appels">
          {lignes_tableau}
        </tbody>
      </table>
      {f'''<div class="pied-tableau-appels" id="pied-tableau-appels">
        <button type="button" class="bouton-chevron" id="bouton-chevron-appels" data-nombre-caches="{n_appels_caches}" onclick="basculerListeAppels()">
          <span id="texte-chevron-appels">&#9660; Voir les {n_appels_caches} appels précédents</span>
        </button>
      </div>''' if n_appels_caches else ''}
    </div>

    <div class="carte carte-detail-appel" id="panneau-detail" style="display:none">
      <button type="button" class="bouton-fermer-detail" onclick="fermerDetail()" title="Fermer">✕</button>
      {details_appels}
    </div>

    {_carte_demandes_rappel(demandes_rappel)}

  </div>

  <div id="onglet-prononciation" class="contenu-onglet" style="display:none">
    {_carte_ajout_regle(erreur_prononciation)}
    {_carte_dictionnaire_prononciation(regles_prononciation)}
  </div>

  <div id="onglet-rgpd" class="contenu-onglet" style="display:none">
    {_carte_rgpd(telephone_rgpd, dossier_rgpd, erreur_rgpd)}
  </div>

  </main>
</div>
<footer class="pied-de-page">
  Expérimentation Transdev — <a href="mailto:contact@transdev.com">contact@transdev.com</a>
</footer>
<script>
function editerRegle(index) {{
  document.getElementById('valeur-' + index).style.display = 'none';
  document.getElementById('edition-' + index).style.display = '';
}}
function filtrerReglesFichier() {{
  var filtre = document.getElementById('filtre-regles').value.toLowerCase();
  document.querySelectorAll('#table-regles-fichier tbody tr').forEach(function(tr) {{
    tr.style.display = tr.textContent.toLowerCase().indexOf(filtre) === -1 ? 'none' : '';
  }});
}}
function ecouterVoix() {{
  var select = document.getElementById('select-voix');
  var voiceId = select.value;
  if (!voiceId) {{
    alert("Choisissez d'abord une voix dans la liste.");
    return;
  }}
  // fetch() plutôt que <audio src=...> directement : un <audio> qui échoue
  // ne donne accès qu'à un événement "error" générique, jamais au corps de
  // la réponse — donc jamais au détail de l'erreur renvoyé par le serveur.
  fetch('/backoffice/voix/' + voiceId + '/apercu')
    .then(function(reponse) {{
      if (!reponse.ok) {{
        return reponse.text().then(function(texte) {{
          throw new Error(texte || ('Erreur ' + reponse.status));
        }});
      }}
      var lecteur = document.getElementById('lecteur-voix');
      lecteur.src = reponse.url;
      return lecteur.play();
    }})
    .catch(function(erreur) {{
      alert('Impossible de lire cet extrait pour le moment — détail : ' + erreur.message);
    }});
}}
function ecouterPrononciation(graphemeUrl) {{
  // blob() plutôt qu'assigner reponse.url à <audio> (contrairement à
  // ecouterVoix ci-dessus) : ici la réponse est l'audio lui-même, pas
  // une redirection vers une URL publique ElevenLabs — <audio> devrait
  // refaire la requête et repasser par l'authentification back-office.
  fetch('/backoffice/prononciation/' + graphemeUrl + '/ecouter')
    .then(function(reponse) {{
      if (!reponse.ok) {{
        return reponse.text().then(function(texte) {{
          throw new Error(texte || ('Erreur ' + reponse.status));
        }});
      }}
      return reponse.blob();
    }})
    .then(function(blob) {{
      var lecteur = document.getElementById('lecteur-voix');
      lecteur.src = URL.createObjectURL(blob);
      return lecteur.play();
    }})
    .catch(function(erreur) {{
      alert('Impossible de lire cette prononciation pour le moment — détail : ' + erreur.message);
    }});
}}
var appelsDeveloppes = false;
function appliquerAffichageAppels() {{
  var date = document.getElementById('filtre-date-appels').value;
  document.querySelectorAll('#corps-tableau-appels tr[data-date]').forEach(function(tr) {{
    var correspond = !date || tr.dataset.date === date;
    // Un filtre sur un jour précis montre toutes les lignes de ce jour,
    // même au-delà des 10 plus récentes repliées par défaut — sinon un
    // appel plus ancien resterait invisible malgré le filtre.
    var dansLimite = !tr.classList.contains('ligne-appel-cachee') || date || appelsDeveloppes;
    tr.style.display = (correspond && dansLimite) ? '' : 'none';
  }});
  var pied = document.getElementById('pied-tableau-appels');
  if (pied) {{ pied.style.display = date ? 'none' : ''; }}
}}
function filtrerAppelsParDate(date) {{
  appliquerAffichageAppels();
}}
function copierChargeBrute(bouton, id) {{
  var texte = document.getElementById('brut-' + id).textContent;
  navigator.clipboard.writeText(texte).then(function() {{
    var texteOriginal = bouton.textContent;
    bouton.textContent = '✅ Copié';
    setTimeout(function() {{ bouton.textContent = texteOriginal; }}, 1500);
  }}).catch(function(erreur) {{
    alert('Impossible de copier automatiquement — détail : ' + erreur.message);
  }});
}}
function basculerListeAppels() {{
  appelsDeveloppes = !appelsDeveloppes;
  var bouton = document.getElementById('bouton-chevron-appels');
  var n = bouton.dataset.nombreCaches;
  document.getElementById('texte-chevron-appels').innerHTML =
    appelsDeveloppes ? '&#9650; Réduire la liste' : ('&#9660; Voir les ' + n + ' appels précédents');
  appliquerAffichageAppels();
}}
function afficherOnglet(nom) {{
  document.querySelectorAll('.contenu-onglet').forEach(function(el) {{
    el.style.display = (el.id === 'onglet-' + nom) ? '' : 'none';
  }});
  document.querySelectorAll('.onglet-btn').forEach(function(b) {{
    b.classList.toggle('actif', b.dataset.cible === nom);
  }});
}}
function afficherDetail(id) {{
  document.querySelectorAll('.detail-appel-contenu').forEach(function(el) {{
    el.style.display = 'none';
  }});
  document.querySelectorAll('.bouton-voir').forEach(function(b) {{
    b.classList.remove('actif');
  }});
  var panneau = document.getElementById('panneau-detail');
  var cible = document.getElementById('detail-' + id);
  if (cible) {{
    cible.style.display = '';
    panneau.style.display = '';
    panneau.scrollIntoView({{ behavior: 'smooth', block: 'nearest' }});
  }}
  var bouton = document.getElementById('bouton-voir-' + id);
  if (bouton) bouton.classList.add('actif');
}}
function fermerDetail() {{
  document.getElementById('panneau-detail').style.display = 'none';
  document.querySelectorAll('.bouton-voir').forEach(function(b) {{
    b.classList.remove('actif');
  }});
}}
document.addEventListener('DOMContentLoaded', function() {{
  if (location.hash === '#suivi' || location.hash.indexOf('#appel-') === 0) {{
    afficherOnglet('suivi');
    var id = location.hash.indexOf('#appel-') === 0 ? location.hash.slice(7) : null;
    if (id) afficherDetail(id);
  }} else if (location.hash === '#prononciation') {{
    afficherOnglet('prononciation');
  }} else if (location.hash === '#rgpd') {{
    afficherOnglet('rgpd');
  }}
}});
</script>
</body>
</html>"""

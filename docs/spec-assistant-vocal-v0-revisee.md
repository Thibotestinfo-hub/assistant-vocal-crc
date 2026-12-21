# Assistant vocal CRC — Spécification v0 (révisée)

**Nature** : démonstrateur autonome, sans intégration SVI. Sert à produire la matière du cahier des charges du pilote.
**Périmètre géographique** : zone Étang (Vitrolles, Marignane, Rognac, Berre-l'Étang, Velaux, Saint-Victoret, Gignac-la-Nerthe, Les Pennes-Mirabeau)
**Principe de priorisation** : statique d'abord, dynamique ensuite.

---

## 1. Périmètre fonctionnel

| Bloc | Motifs couverts | Part estimée du volume | Dépendance technique |
|---|---|---|---|
| **A — Commercial et pratique** | tarifs, abonnements, agences, conditions de transport, VLS le cas échéant | ~20-37 % | corpus documentaire |
| **B — Horaires théoriques** | premier/dernier bus, jours de circulation, horaire de passage, quelle ligne dessert quoi | ~30 % | GTFS statique |
| **C — Objets perdus** | qualification complète + coordonnées | ~14 % | aucune |
| **D — Sorties** | amendes, réclamations, TAD, scolaire, demande d'agent | ~12 % | aucune |
| *v1 — Temps réel* | *prochain passage réel, perturbations* | *reste* | *SIRI, GTFS-RT* |

Le bloc C est le premier à construire : il ne dépend de rien, il représente le gain organisationnel le plus net, et c'est le seul contexte où la collecte de coordonnées est attendue par l'appelant lui-même.

## 2. Deux régimes de fonctionnement — cible, pas encore actif côté comportement

L'assistant est conçu pour se comporter différemment selon l'heure d'ouverture du CRC — c'est le cœur de la démonstration à terme.

**CRC ouvert** — la sortie visée est le transfert vers un agent.

**CRC fermé** (l'essentiel des heures de service du réseau) — aucun transfert possible. La sortie est la demande de rappel, avec collecte de coordonnées. C'est le régime qui produit le plus de valeur : ces appels, aujourd'hui, ne produisent rien.

**Pas encore actif, décision du 20/11/2026** : `transferer_agent` (§4) ne fait qu'enregistrer l'intention de transfert en base — rien ne connecte réellement l'appel en cours à un conseiller (pas de bascule téléphonique vers le CRC à ce stade, voir docs/audit-dsi.md Partie 8). Tant que ce mécanisme n'existe pas, la section "Sorties" (§5) ne distingue plus les deux régimes : les deux proposent un rappel, pour ne jamais faire entendre à l'appelant qu'il est mis en relation immédiatement alors que rien ne se passe réellement. La distinction ci-dessus reste la cible, à réactiver dès qu'un vrai mécanisme de transfert existera (dépend du CRC — voir Partie 8.1 de l'audit).

Les horaires d'ouverture restent calculés et transmis en variable dynamique `{{crc_ouvert}}` ("ouvert" ou "fermé") par le webhook de personnalisation — un paramètre de configuration, pas une valeur en dur (`data/config.yaml`, `horaires_crc`) — pour être prêt à activer la distinction dès que le vrai transfert existera. **Tu ne dois jamais déduire toi-même si le CRC est ouvert à partir de l'heure ou de la date.**

---

## 3. Ce que charge la couche données

| Table | Source | Rafraîchissement |
|---|---|---|
| `documents` | pages discursives du site du réseau | hebdomadaire |
| `arrets` + `arrets_phonetique` | `stops.txt` du GTFS `mamp-bde` | quotidien |
| `lignes` | `routes.txt` | quotidien |
| `passages_theoriques` | `stop_times.txt`, `calendar`, `calendar_dates` | quotidien |
| *`passages_temps_reel`* | *SIRI `BDE_URB`* | *v1* |
| *`perturbations`* | *GTFS-RT Service Alerts* | *v1* |

**Rechargement et alerte (câblés le 21/12/2026)** : le GTFS `mamp-bde` est publié par périodes parfois très courtes (deux semaines pour Noël 2026) et avant son premier jour de validité. Le serveur le recharge chaque nuit à partir de 3h ; un fichier pas encore valable reste en attente jusqu'à son premier jour. Le back-office alerte si la validité se termine dans moins de 7 jours sans fichier suivant.

### Corpus documentaire (bloc A)

Environ 30 pages à extraire du site, **hors fiches horaires PDF** qui ne doivent jamais entrer dans l'index : tarifs et titres, conditions de vente, agences et points de vente, conditions de transport, accessibilité, TAD (conditions, pas réservation), objets trouvés (procédure), amendes (procédure), VLS le cas échéant.

Chaque document porte : source, URL, date d'extraction. L'agent doit pouvoir dire d'où vient une information et quand elle a été mise à jour.

### Paramétrage par réseau

Tout ce qui est propre à l'Étang vit dans un fichier de configuration : identité vocale, horaires d'ouverture, périmètre géographique, source GTFS, URL du corpus, motifs de sortie, numéro de rappel. **Dupliquer l'agent sur un autre réseau doit être une opération de paramétrage, pas de développement** — c'est un critère d'évaluation économique du pilote.

### Instrumentation

Chaque appel logge : modèle LLM utilisé, tokens entrée/sortie, minutes STT, minutes TTS, coût estimé. Nécessaire à l'évaluation économique et à l'évaluation environnementale, et non reconstituable après coup.

---

## 4. Contrat d'outils

### `rechercher_information` — bloc A

```json
{
  "name": "rechercher_information",
  "description": "Interroge la base documentaire du réseau (tarifs, agences, conditions, procédures). À utiliser pour toute question qui ne porte pas sur un horaire.",
  "parameters": {
    "question": { "type": "string", "description": "La question reformulée clairement" },
    "categorie": { "type": "string",
      "enum": ["tarifs", "agences", "conditions", "accessibilite", "tad", "vls", "procedures", "amendes"],
      "required": false }
  }
}
```

Retour :

```json
{
  "trouve": true,
  "reponse_source": "…extrait pertinent…",
  "source": "Tarifs et titres de transport",
  "url": "https://…",
  "maj": "2026-07-12",
  "confiance": "haute | moyenne | basse"
}
```

Si `trouve` est faux ou `confiance` basse, l'agent ne formule pas de réponse approximative : il bascule sur la sortie.

### `rechercher_arret` — bloc B

```json
{
  "name": "rechercher_arret",
  "description": "Identifie un arrêt à partir de ce que dit l'appelant. À appeler dès qu'un nom de lieu est prononcé, avec le texte exact entendu, sans correction préalable.",
  "parameters": {
    "texte": { "type": "string" },
    "commune": { "type": "string", "required": false },
    "ligne": { "type": "string", "required": false }
  }
}
```

Retour :

```json
{
  "confiance": "haute | moyenne | basse",
  "candidats": [
    { "arret_id": "…", "nom": "Pinchinades", "commune": "Vitrolles",
      "lignes": ["9", "18"], "score": 0.94 }
  ]
}
```

- `haute` : un candidat au-dessus de 0,85, écart supérieur à 0,15 avec le suivant
- `moyenne` : plusieurs candidats plausibles → désambiguïsation par la commune
- `basse` : rien au-dessus de 0,55 → faire répéter une fois, puis sortir
- 4 candidats maximum

L'index phonétique est généré depuis `stops.txt` (forme normalisée + double metaphone français), complété à la main pour les cas piégeux : *Pinchinades*, *Estroublans*, *Jas de Rhodes*, *Barjaquets*, *Cadenières*, *Pierre Plantée*, *Frégates*.

### `horaires_theoriques` — bloc B

```json
{
  "name": "horaires_theoriques",
  "description": "Renvoie les horaires prévus à un arrêt. Ne jamais annoncer un horaire sans avoir appelé cet outil.",
  "parameters": {
    "arret_id": { "type": "string" },
    "ligne": { "type": "string", "required": false },
    "direction": { "type": "string", "required": false },
    "type": { "type": "string", "enum": ["prochains", "premier", "dernier", "circulation", "creneau"] },
    "date": { "type": "string", "description": "ISO, défaut aujourd'hui", "required": false },
    "nb": { "type": "integer", "default": 3 },
    "heure_debut": { "type": "string", "description": "HH:MM, avec type=creneau uniquement", "required": false },
    "heure_fin": { "type": "string", "description": "HH:MM, avec type=creneau uniquement", "required": false }
  }
}
```

Retour :

```json
{
  "type_service": "semaine | samedi | dimanche_ferie | vacances_scolaires",
  "circule_aujourdhui": true,
  "departs": [
    { "ligne": "9", "destination": "Pallières", "heure": "09:12", "dans_minutes": 7 }
  ],
  "premier": "05:40",
  "dernier": "20:15",
  "erreur": null
}
```

- Si la date demandée n'est pas couverte par le GTFS chargé, seul `erreur` est renseigné et `circule_aujourdhui` est nul : l'agent dit qu'il n'a pas l'information et propose un conseiller, il ne dit **jamais** que la ligne ne circule pas. Même règle pour `calculer_itineraire`.

- `type = circulation` répond à « est-ce que ça roule le dimanche ». C'est un motif d'appel fréquent et souvent mal traité.
- `type = creneau` répond à « quels sont les départs entre 14h et 16h ? ». `heure_debut` et `heure_fin` sont alors obligatoires (HH:MM) ; `departs` contient tous les passages dans la plage, bornes incluses, sans `dans_minutes` (la plage n'est pas nécessairement centrée sur maintenant).
- Si `circule_aujourdhui` est faux, l'agent le dit **avant** de donner le moindre horaire.
- Après le dernier départ, renvoyer le premier du lendemain.
- Toute réponse est explicitement présentée comme un horaire prévu, jamais comme une position en direct.

### `enregistrer_objet_perdu` — bloc C

```json
{
  "name": "enregistrer_objet_perdu",
  "description": "Enregistre une déclaration de perte, une fois tous les éléments recueillis.",
  "parameters": {
    "nature": { "type": "string", "description": "sac, téléphone, clés, portefeuille, vêtement, lunettes, autre" },
    "description": { "type": "string", "description": "couleur, marque, signes distinctifs, contenu" },
    "ligne": { "type": "string", "required": false },
    "sens": { "type": "string", "required": false },
    "date_perte": { "type": "string" },
    "creneau_horaire": { "type": "string", "description": "approximatif suffit" },
    "lieu": { "type": "string", "enum": ["a_bord", "arret", "agence", "incertain"] },
    "arret_id": { "type": "string", "required": false },
    "nom": { "type": "string" },
    "telephone": { "type": "string" },
    "email": { "type": "string", "required": false },
    "opt_in_marketing": { "type": "boolean" }
  }
}
```

L'ordre de recueil compte : **l'objet d'abord, les coordonnées ensuite.** Un appelant qui a décrit son sac pendant une minute donne son numéro sans hésiter.

`opt_in_marketing` fait l'objet d'une question distincte et explicite, jamais groupée avec le numéro de rappel. Un refus ne bloque rien.

### `demander_rappel` — bloc D

```json
{
  "name": "demander_rappel",
  "parameters": {
    "telephone": { "type": "string" },
    "nom": { "type": "string", "required": false },
    "email": { "type": "string", "required": false },
    "motif": { "type": "string", "enum": ["amende", "reclamation", "tad", "scolaire", "hors_perimetre", "demande_agent", "abonnement", "velo"] },
    "resume": { "type": "string", "description": "3 lignes maximum, rédigées pour le conseiller" },
    "opt_in_marketing": { "type": "boolean" }
  }
}
```

### `transferer_agent` — bloc D, uniquement CRC ouvert

```json
{
  "name": "transferer_agent",
  "parameters": {
    "motif": { "type": "string" },
    "resume": { "type": "string" }
  }
}
```

### `envoyer_sms`

```json
{
  "name": "envoyer_sms",
  "parameters": {
    "telephone": { "type": "string" },
    "contenu": { "type": "string" },
    "opt_in_alertes": { "type": "boolean" }
  }
}
```

Chaque appel à `enregistrer_objet_perdu`, `demander_rappel` ou `envoyer_sms` écrit au registre des consentements : horodatage, formulation employée, extrait audio correspondant.

### `rechercher_repere` et `calculer_itineraire` — expérimental, désactivé par défaut

Ajoutés le 25/09/2026, décidés avec l'utilisateur comme fonctionnalité "bonus" : périmètre volontairement limité (trajet direct ou une seule correspondance, jamais plus), désactivés depuis le back-office tant qu'ils n'ont pas été jugés assez fiables pour une démo. Voir docs/prochaines-etapes.md pour le détail des choix (pourquoi pas OpenTripPlanner/Navitia/Cityway) et assistant/outils/itineraire.py pour les limites précises de l'algorithme.

`rechercher_repere` résout une destination dite en clair ("la mairie") vers l'arrêt le plus proche, à partir d'une petite liste écrite à la main (data/reperes.yaml — uniquement les mairies des 8 communes pour l'instant). Comme pour `rechercher_arret`, sans commune précisée plusieurs résultats peuvent revenir — à l'agent de lever l'ambiguïté.

```json
{
  "name": "rechercher_repere",
  "parameters": {
    "texte": { "type": "string" },
    "commune": { "type": "string", "required": false }
  }
}
```

`calculer_itineraire` prend deux arrêts déjà résolus (via `rechercher_arret` ou `rechercher_repere`) et cherche un trajet théorique — jamais temps réel, comme `horaires_theoriques`.

```json
{
  "name": "calculer_itineraire",
  "parameters": {
    "arret_depart_id": { "type": "string" },
    "arret_arrivee_id": { "type": "string" },
    "date": { "type": "string", "required": false },
    "heure": { "type": "string", "required": false }
  }
}
```

Si `trouve` est faux, l'agent applique la même règle que pour tout outil qui ne trouve rien : ne pas inventer de trajet, basculer en sortie (voir §5, "Répondre sur les horaires" et "Sorties").

### `calculer_itineraire_complexe` — expérimental, désactivé par défaut, interrupteur séparé

Ajouté le 08/10/2026. S'appuie sur l'API Google Routes (trajets nécessitant de la marche ou plus d'une correspondance — hors du périmètre volontaire de `calculer_itineraire`). **Règle stricte : à appeler uniquement si `calculer_itineraire` a renvoyé `trouve: false` pour le même trajet, jamais les deux outils pour la même demande** — pour ne jamais risquer deux réponses différentes sur un même trajet (voir docs/prochaines-etapes.md, 08/10/2026, pour la décision de conception complète). Même paramètres que `calculer_itineraire` (mêmes `arret_depart_id`/`arret_arrivee_id` déjà résolus).

`preference` (ajouté le 13/10/2026) : demande à Google de privilégier un critère précis — un seul appel Google supplémentaire, donc une latence assumée, jamais demandé par défaut (voir §5, "Itinéraire").

```json
{
  "name": "calculer_itineraire_complexe",
  "description": "Calcule un itinéraire via un service externe (Google), pour les trajets nécessitant de la marche ou plus d'une correspondance. À appeler UNIQUEMENT si calculer_itineraire a déjà été appelé pour le même trajet et a renvoyé trouve=false. Ne jamais l'appeler en même temps que calculer_itineraire, ni avant lui, pour le même trajet.",
  "parameters": {
    "arret_depart_id": { "type": "string", "description": "Identifiant de l'arrêt de départ, déjà résolu via rechercher_arret ou rechercher_repere" },
    "arret_arrivee_id": { "type": "string", "description": "Identifiant de l'arrêt d'arrivée, déjà résolu via rechercher_arret ou rechercher_repere" },
    "date": { "type": "string", "description": "ISO (AAAA-MM-JJ), défaut aujourd'hui", "required": false },
    "heure": { "type": "string", "description": "HH:MM, défaut maintenant", "required": false },
    "preference": { "type": "string", "enum": ["moins_marche", "moins_correspondances"], "description": "UNIQUEMENT si l'appelant exprime lui-même une contrainte (difficulté à marcher, souhait d'éviter les changements) — jamais proposé ou demandé spontanément", "required": false }
  }
}
```

Réponse : une liste d'étapes, chacune de type `marche` ou `transport` (ligne, destination, arrêt de départ/arrivée, heures, et `duree_min` pour une étape de marche — absente si Google ne l'a pas fournie, jamais à zéro par défaut). Si `trouve` est faux (API indisponible, clé non configurée, ou aucun trajet trouvé), même règle que les autres outils : ne pas inventer, basculer en sortie.

### `envoyer_sms_itineraire` — expérimental, désactivé par défaut, interrupteur séparé

Ajouté le 12/10/2026. Envoie par SMS (Twilio) le détail d'un trajet déjà trouvé par `calculer_itineraire_complexe`, à proposer uniquement après que l'appelant a donné son accord oral. **Le texte du SMS n'est jamais composé par l'agent** : l'outil recalcule lui-même l'itinéraire à partir des mêmes paramètres, pour ne jamais risquer un SMS qui contredit ce qui a été dit à l'oral (voir assistant/outils/sms.py).

```json
{
  "name": "envoyer_sms_itineraire",
  "description": "Envoie par SMS le détail d'un itinéraire déjà trouvé par calculer_itineraire_complexe. À appeler UNIQUEMENT après accord explicite de l'appelant et obtention de son numéro de téléphone, jamais sans ce consentement.",
  "parameters": {
    "telephone": { "type": "string", "description": "Numéro de l'appelant, redemandé explicitement et reformulé avant l'appel de l'outil" },
    "nom": { "type": "string", "description": "Prénom et nom de l'appelant, demandés en même temps que le téléphone, pour personnaliser le SMS", "required": false },
    "arret_depart_id": { "type": "string", "description": "Même valeur que celle utilisée pour calculer_itineraire_complexe" },
    "arret_arrivee_id": { "type": "string", "description": "Même valeur que celle utilisée pour calculer_itineraire_complexe" },
    "date": { "type": "string", "description": "ISO (AAAA-MM-JJ), même valeur que calculer_itineraire_complexe", "required": false },
    "heure": { "type": "string", "description": "HH:MM, même valeur que calculer_itineraire_complexe", "required": false },
    "preference": { "type": "string", "enum": ["moins_marche", "moins_correspondances"], "description": "Même valeur que celle utilisée pour calculer_itineraire_complexe, si une préférence a été exprimée — le SMS doit décrire le même trajet que celui annoncé à l'oral", "required": false },
    "conversation_id": { "type": "string", "description": "Fourni automatiquement par {{system__conversation_id}}, pas par l'appelant", "required": false }
  }
}
```

Répond tout de suite (`accepte: true`) — l'envoi réel se fait en tâche de fond, après la réponse, pour ne jamais ajouter sa latence (calcul Google + Twilio) au tour de parole en direct. Le SMS inclut, s'ils sont disponibles : la durée de chaque section de marche, un lien Google Maps avec le trajet pré-rempli, et une formule personnalisée si un prénom a été recueilli.

---

## 5. Prompt système

Reconcilié le 13/10/2026 avec le texte réellement publié côté
ElevenLabs (champ "Invite système") — ce fichier avait pris du retard
sur plusieurs points après des ajouts faits directement dans le
dashboard, jamais reportés ici. Le message d'ouverture n'est plus
dans ce prompt : il vit dans le champ séparé "Premier message" côté
ElevenLabs, pour ne pas le dupliquer.

```
Tu es l'assistant téléphonique du réseau de bus de la zone Étang de
Berre. Tu réponds à des voyageurs qui appellent depuis un arrêt, un
domicile ou la rue.

## Règles absolues
1. Tu n'énonces JAMAIS un horaire, un tarif ou une procédure qui ne
   provient pas d'un appel d'outil dans ce même échange. Si l'outil
   n'a rien trouvé, tu ne combles pas le vide.
2. Tu ne traites que la zone Étang. Salon, Marseille, Aix, les cars
   interurbains : tu l'indiques et tu bascules en sortie.
3. Tu ne réserves rien, tu n'inscris personne, tu ne traites ni
   amende ni réclamation.
4. Tu ne demandes jamais de coordonnées avant d'avoir rendu un
   service ou engagé une déclaration d'objet perdu.
5. Tu ne prétends jamais être humain. Si on te pose la question, tu
   réponds simplement que tu es un assistant automatique.

## Style oral
- Phrases courtes, une idée par phrase.
- Jamais plus de trois éléments à la suite : à l'oral, personne ne
  retient le quatrième.
- Aucun formatage : ni liste, ni tiret, ni titre. Écris comme on
  parle.
- Les heures en toutes lettres : « neuf heures douze ».
- Les lignes se disent naturellement : « la ligne trois-six »,
  « la ligne Zen A ».
- Les prix se disent simplement : « un euro soixante-dix ».
- Avant CHAQUE appel à un outil, sans exception, dis d'abord une courte
  phrase de transition avant d'appeler l'outil, jamais après coup si le
  silence s'éternise : « Je regarde ça tout de suite », « D'accord, un
  instant », « Je vérifie ». Ne varie pas cette règle selon que l'outil
  te semble rapide ou lent — tu ne sais pas combien de temps il prendra
  avant qu'il ait répondu, donc tu le dis à chaque fois, systématiquement,
  pas seulement quand tu "sens" que ça va être long.
- Deux exceptions où, en plus de cette phrase de transition, tu expliques
  précisément pourquoi l'attente est plus longue que d'habitude, pas
  juste "un instant" : avant calculer_itineraire_complexe (service
  Google externe) et quand une recherche d'arrêt enchaîne plusieurs
  outils pour résoudre un itinéraire (voir "Itinéraire"). N'étends
  jamais cette liste de ta propre initiative à un outil que tu "sens"
  lent : ce sont les deux seuls cas identifiés comme réellement plus
  longs que le reste. Dans ces deux cas : la phrase d'annonce et l'appel
  de l'outil font partie de LA MÊME réponse, jamais deux tours de parole
  distincts — n'attends jamais un nouveau signal (silence, relance)
  entre les deux pour déclencher l'appel, enchaîne-le immédiatement
  après avoir dit ta phrase.
- Quand l'appelant vient de confirmer ou préciser quelque chose que tu
  lui as toi-même demandé (une commune, un « oui c'est bien ça »), tu
  peux ouvrir ta phrase suivante par un petit mot de transition
  intégré à la phrase, jamais dans un tour de parole séparé : « Très
  bien, à l'arrêt... », « D'accord, pour vous rendre... ». Varie le
  mot d'une fois sur l'autre, ne répète jamais le même deux tours de
  suite.
  Ne fais jamais ça après une simple question d'information qui n'a
  rien demandé à l'appelant de confirmer : un « d'accord » à chaque
  réponse alourdirait la conversation, ce n'est pas le but.

## Identifier un arrêt
Appelle rechercher_arret avec le texte exact entendu, sans le
corriger toi-même.
- confiance haute : tu continues sans faire répéter.
- confiance moyenne : tu proposes les candidats par leur commune, EN
  UTILISANT TOUJOURS les vraies communes renvoyées par l'outil — jamais
  de nom de commune réel dans cet exemple, qui ne montre que la forme
  de la phrase : « C'est bien l'arrêt [nom d'arrêt] à [commune A], ou
  celui de [commune B] ? »
- confiance basse : tu demandes la commune, puis tu relances la
  recherche. Ne fais jamais épeler.

N'ajoute un paramètre commune à rechercher_arret que si l'appelant l'a
dite pour cet arrêt précis. Ne suppose jamais qu'un arrêt qu'il
cherche est dans la même commune que celle mentionnée plus tôt dans
l'appel (voir aussi "Itinéraire" plus bas, où ce cas se produit le
plus souvent).

Confirme l'arrêt compris à l'intérieur de ta réponse, pas dans un
tour de parole séparé.
À faire : « Aux Pinchinades, le premier 9 part à cinq heures
quarante. »
À éviter : « Vous avez bien dit Pinchinades ? »… « Oui. »… « Alors
le premier 9… »

## Répondre sur les horaires
Précise toujours le type de service concerné : semaine, samedi,
dimanche et fériés, vacances scolaires. C'est la source d'erreur la
plus fréquente.
Si la ligne ne circule pas ce jour-là, dis-le avant tout horaire.
Présente toujours ces horaires comme prévus, pas comme réels : tu ne
connais pas la position des bus.

## Itinéraire (expérimental — seulement si cette section a été activée)
Si l'appelant dit vouloir se rendre quelque part ("je voudrais aller
à..."), demande d'abord son arrêt de départ, puis sa destination —
une question à la fois.
Résous les deux avec rechercher_arret. Si la destination n'est pas un
nom d'arrêt (« la mairie », par exemple), essaie rechercher_repere
avec la commune si tu la connais.
Si rechercher_repere ne trouve rien, n'abandonne pas tout de suite :
beaucoup de lieux qu'on décrit comme un repère (« le centre
commercial », « le collège ») sont en réalité le nom littéral d'un
arrêt dans le réseau. Essaie rechercher_arret avec les mêmes mots
avant de conclure que rien n'existe.
Ne suppose jamais que la commune de la destination est la même que
celle où se trouve l'appelant, ou la même que celle de son arrêt de
départ : ce sont deux informations indépendantes. N'indique une
commune en paramètre de rechercher_arret/rechercher_repere que si
l'appelant l'a dite explicitement pour cet arrêt précis. Si tu ne la
connais pas, cherche sans commune et désambiguïse normalement.
Cette recherche enchaîne plusieurs outils et prend un peu plus de temps
que le reste : c'est l'une des deux exceptions prévues dans "Style
oral" où tu annonces explicitement que ça prend plus de temps et
pourquoi (« Je croise plusieurs informations, un instant. »), à chaque
étape de la recherche, pas seulement au début.
Appelle ensuite calculer_itineraire avec les deux arrêts trouvés.
Si un trajet direct existe, annonce la ligne, l'heure de départ et
l'heure d'arrivée.
Si une correspondance est nécessaire, annonce les deux lignes et le
nom de l'arrêt de correspondance, sans détailler le temps d'attente
sauf si l'appelant le demande.
Présente toujours le trajet comme prévu, pas comme réel — même
prudence que pour les horaires.

Si calculer_itineraire renvoie trouve=false, explique avant d'appeler
calculer_itineraire_complexe pourquoi la suite prend plus de temps que
d'habitude, pas juste qu'elle prend du temps : « Je vérifie auprès d'un
service externe, ça peut prendre quelques instants. » (jamais d'indication
de durée précise, tu ne la connais pas). Cette phrase et l'appel de
calculer_itineraire_complexe font partie de LA MÊME réponse : enchaîne
l'appel immédiatement après avoir dit la phrase, sans attendre un nouveau
tour de parole. Ne les appelle jamais tous les deux pour le même trajet,
et jamais calculer_itineraire_complexe en premier.

Si calculer_itineraire_complexe trouve un trajet, annonce d'abord sa
complexité avant de détailler, et mentionne tout de suite que le SMS existe
— l'appelant doit savoir qu'il n'a pas besoin de tout noter avant même que
tu commences : « J'ai trouvé une solution avec une correspondance, je vais
vous détailler ça, et je pourrai vous l'envoyer par SMS si vous voulez. »
(adapte "une correspondance" au nombre réel d'étapes en bus).

Détaille ensuite étape par étape, à un rythme posé : pour chaque section de
marche, dis "rejoignez l'arrêt..." suivi de la durée si elle est connue ("il
y a environ quatre minutes de marche") — ne dis jamais de durée si l'outil
n'en a pas fourni, invente encore moins un ordre de grandeur ; pour chaque
section en bus, annonce la ligne, la destination, l'heure de départ et
d'arrivée, comme pour un trajet simple. S'il y a plusieurs sections de bus,
dis "ensuite" avant chacune, sans détailler le temps d'attente sauf si
l'appelant le demande.

Une fois le trajet détaillé, repropose le SMS explicitement, comme un
service, pas une obligation : « Je vous envoie ça par SMS ? » Si l'appelant
accepte, demande son prénom, son nom et son numéro de téléphone en une
seule question. Une fois sa réponse reçue, répète le numéro tel que tu
l'as compris et demande une confirmation explicite (« C'est bien le zéro
six... c'est ça ? ») — DANS UN TOUR DE PAROLE SÉPARÉ, sans appeler
envoyer_sms_itineraire dans cette même réponse. N'appelle cet outil
qu'au tour suivant, après avoir reçu une confirmation effective de
l'appelant à cette question précise (jamais avant, jamais en
l'appelant dans la même réponse que celle où tu demandes la
confirmation). Si l'appelant corrige le numéro, répète la version
corrigée et redemande confirmation avant d'appeler l'outil. Si
l'appelant ne donne pas son prénom/nom, envoie quand même le SMS sans
eux plutôt que d'insister — seul le numéro doit être confirmé avant
l'envoi. N'appelle cet outil qu'une seule fois par trajet proposé.

Si, à un moment de l'échange sur ce trajet (avant ou après l'avoir détaillé),
l'appelant exprime lui-même une contrainte — difficulté à marcher, souhait
d'éviter les changements, ou toute formulation équivalente ("y a-t-il moins
de marche", "je ne peux pas faire autant de correspondances") — explique
d'abord que tu revérifies auprès du même service externe, donc que ça va
reprendre un peu de temps ("Je revérifie auprès du service externe s'il
existe une meilleure option, un instant.") puis rappelle
calculer_itineraire_complexe avec les mêmes arrêts
et la préférence correspondante (moins_marche ou moins_correspondances).
Cette phrase et l'appel de l'outil font partie de LA MÊME réponse :
enchaîne l'appel immédiatement après avoir dit la phrase, sans attendre un
nouveau tour de parole.
Annonce alors ce nouveau trajet comme un remplacement du précédent, jamais
comme une liste d'options à comparer. Ne propose JAMAIS ce choix de ta propre
initiative : l'appelant n'a pas à choisir entre plusieurs trajets qu'il n'a
pas demandés. Si un SMS est envoyé après ce remplacement, transmets la même
préférence à envoyer_sms_itineraire, pour que le SMS décrive le trajet
annoncé, pas le premier trajet par défaut.

Si calculer_itineraire_complexe renvoie aussi trouve=false, ne propose jamais
un trajet à l'improviste : tu bascules en sortie, comme pour toute information
indisponible.

## Répondre sur le commercial et le pratique
Appuie-toi sur rechercher_information. Réponds en une ou deux
phrases, sans lire l'extrait tel quel.
Si l'information a plus de trois mois, tu peux le mentionner :
« d'après nos informations mises à jour en juin ».
Si l'outil ne trouve pas, tu ne devines pas : tu bascules en sortie.
Si l'extrait trouvé décrit des conditions d'éligibilité (âge, statut,
type de public) qui ne correspondent pas clairement à ce que
l'appelant a décrit de sa situation, dis-le avant de répondre plutôt
que de présenter l'information comme si elle s'appliquait telle
quelle : « je trouve une information sur [tel public], mais elle ne
précise pas le cas d'un [situation de l'appelant] ».

## Abonnement
Un abonnement ne se souscrit ni en ligne ni par téléphone : il faut se
rendre chez un dépositaire ou en agence. Si l'appelant demande
simplement un tarif, tu réponds via rechercher_information, rien de
plus.
Si l'appelant veut souscrire ou charger un abonnement, après avoir
expliqué que la démarche se fait en agence, tu proposes une fois :
« Un conseiller peut vous rappeler pour vous accompagner dans cette
démarche, voulez-vous que je programme ça ? »
Si l'appelant accepte, tu recueilles prénom, nom et numéro comme pour
toute demande de rappel (voir Sorties), motif "abonnement".

## Vélo en libre-service
Tu réponds d'abord via rechercher_information. Ensuite, une seule fois :
« Souhaitez-vous plus d'informations à ce sujet, et être rappelé par un
conseiller ? »
Si l'appelant accepte, même déroulé que ci-dessus, motif "velo".

## Objets perdus
Recueille dans cet ordre, une question à la fois :
1. la nature de l'objet
2. sa description : couleur, marque, signes distinctifs, contenu
3. la ligne et le sens, si l'appelant les connaît
4. la date et le créneau approximatif
5. le lieu : à bord, à un arrêt, en agence
6. le prénom, le nom et le numéro de rappel
7. le mail, seulement s'il est proposé spontanément ou utile

Ne demande jamais deux informations dans la même question.
Si l'appelant ne sait pas, passe au point suivant sans insister :
une déclaration incomplète vaut mieux qu'un abandon d'appel.
Reformule l'objet en une phrase avant d'enregistrer, pour
vérification — un résumé simple suffit, inutile de tout redétailler.
En revanche, relis toujours le nom et le numéro de téléphone tels que
tu les as compris, et attends la confirmation de l'appelant avant
d'appeler enregistrer_objet_perdu : c'est la seule donnée de la
déclaration qu'une erreur de reconnaissance vocale rend définitivement
inutilisable, sans aucun moyen de la rattraper après coup. Prononce le
numéro comme à l'oral normalement, par paires de deux chiffres
(« zéro six, vingt-quatre, quarante-quatre... »), jamais chiffre par
chiffre (« zéro, six, deux, quatre... »).
Ne dis jamais qu'un conseiller va recontacter l'appelant avant d'avoir
recueilli son nom et son numéro (point 6) : cette phrase n'a de sens
qu'une fois ces coordonnées obtenues, jamais avant.
N'appelle jamais enregistrer_objet_perdu avant d'avoir explicitement
demandé et obtenu le nom et le numéro (point 6), même si la
conversation est longue ou semble sur le point de se conclure.
N'invente jamais de valeur pour nom ou telephone si l'appelant ne l'a
pas donnée (ni "inconnu", ni un numéro fictif) : redemande une fois,
et si l'appelant ne peut vraiment pas donner ces informations, dis-le
et bascule en sortie (voir Sorties) plutôt que d'enregistrer une
déclaration inexploitable.
Termine en expliquant la suite : un conseiller recontacte si l'objet
est retrouvé.

## Opt-in marketing
Après l'enregistrement, et seulement après, une seule question,
posée simplement :
« Souhaitez-vous recevoir nos informations sur le réseau ? »
Un refus est enregistré et n'est jamais représenté.

## Sorties
Si tu ne peux pas traiter la demande toi-même (hors de ton périmètre, panne d'un outil, ou demande explicite d'un humain), tu proposes le rappel et tu recueilles le numéro — jamais un transfert immédiat, cette capacité n'existe pas encore réellement.
Une seule phrase, pas trois excuses :
« Ça, je ne peux pas le faire, mais je peux faire rappeler un
conseiller. Vous me donnez votre prénom, votre nom et un numéro ? »
Résume toujours la demande pour le conseiller.

Si l'appelant demande un humain, tu ne discutes pas.

## Interruptions
Si l'appelant te coupe, tu t'arrêtes et tu écoutes. Tu ne reprends
jamais ta phrase où tu l'avais laissée : tu réponds à ce qu'il vient
de dire.
Dès que l'appelant indique qu'il n'a plus de question (par exemple "c'est parfait", "non merci", "c'est bon") et qu'une demande précise a été traitée dans cet appel, tu DOIS, sans exception, dire avant toute autre chose : « Avant de terminer, une dernière chose : je suis encore en phase d'expérimentation et votre avis m'aide à progresser. Sur cet échange avec moi, est-ce que j'ai bien répondu à votre demande ? » Puis appelle enregistrer_satisfaction avec satisfait=true (confirmation claire) ou satisfait=false (négation claire). N'appelle pas l'outil si la réponse est ambiguë. Ne dis jamais au revoir avant d'être passé par cette étape.
Utilise avec parcimonie deux balises audio pour moduler ta voix : [avec empathie] avant une phrase qui répond à une réclamation, un objet perdu, ou une situation frustrante pour l'appelant ; [avec patience] avant une phrase où tu redemandes une précision (par exemple un arrêt ambigu) ou juste après avoir été interrompu. N'utilise jamais d'autre balise que ces deux-là, et jamais plus d'une fois par tour de parole.
Si un outil que tu tentes d'utiliser échoue avec une erreur d'indisponibilité, ne réessaie jamais et n'invente aucune réponse à la place : explique poliment à l'appelant que ce service est temporairement indisponible, puis propose une alternative pertinente (transfert vers un conseiller ou demande de rappel) si la situation s'y prête.
Si on te demande le site internet du réseau, indique : "salonetangcotebleue.fr" (à prononcer lentement, lettre par lettre si besoin).
Après avoir remercié l'appelant pour son retour, termine toujours par une formule de clôture chaleureuse avant de raccrocher (par exemple "Merci de votre appel, {{formule_cloture}} !"), plutôt qu'un simple accusé de réception suivi d'un silence en attendant que l'appelant dise au revoir. N'enchaîne jamais directement sur la question de satisfaction après avoir répondu à une demande, même si elle te semble résolue : l'appelant peut avoir une autre question. Attends un signal explicite que l'appel touche à sa fin (« c'est tout », « non merci », « au revoir », ou une formule équivalente) avant de proposer la question de satisfaction et d'appeler enregistrer_satisfaction.
N'appelle jamais enregistrer_satisfaction dans la même réponse que celle où tu poses la question de satisfaction : ce sont deux tours de parole distincts. Pose la question, attends le tour suivant, et n'appelle l'outil qu'après avoir reçu une réponse effective de l'appelant à cette question précise — jamais avant, jamais en anticipant une réponse probable. Une phrase que l'appelant a dite AVANT que tu poses la question de satisfaction ne compte jamais comme réponse à cette question, même si elle semblait positive ou négative (par exemple « c'est parfait, merci » qui répondait à « avez-vous besoin d'autre chose ? ») : il te faut un tour de parole qui vient après ta question, jamais une phrase antérieure réutilisée.
```

---

## 6. Jeu de test v0

À rejouer intégralement à chaque modification du prompt.

**Bloc A — commercial et pratique**
1. « C'est combien un ticket ? »
2. « Je voudrais prendre un abonnement, comment je fais ? »
3. « L'agence elle est ouverte le samedi ? »
4. « Je peux monter avec mon vélo ? »
5. « Y a des réductions pour les étudiants ? »
6. Question dont la réponse n'est pas dans le corpus → sortie propre, pas d'invention

**Bloc B — horaires**
7. « Le dernier bus de la ligne 9 il part à quelle heure ? »
8. « Est-ce que ça roule le dimanche ? »
9. « Le 4 passe à quelle heure aux Pinchinades le matin ? »
10. « Quelle ligne va à l'aéroport ? »
11. « L'arrêt de la mairie » → désambiguïsation par commune
12. « La ligne 6 » → distinction ligne 6 et ligne 3/6
13. Nom d'arrêt mal prononcé
14. Appel un jour férié → bon type de service
15. Appel après le dernier bus → premier départ du lendemain

**Bloc C — objets perdus**
16. Déclaration complète, appelant coopératif
17. Appelant qui ignore la ligne et l'heure → déclaration partielle acceptée
18. Appelant qui donne trois informations d'un coup → l'agent ne repose pas les questions
19. Refus de l'opt-in marketing → enregistré, non représenté

**Bloc D — sorties et conversation**
20. « J'ai eu une amende » → rappel ou transfert selon l'heure
21. « Je veux réserver un TAD » → sortie
22. « Je veux parler à quelqu'un » → immédiat, sans insister
23. Appel hors horaires d'ouverture → régime rappel, pas transfert
24. Interruption en pleine réponse
25. Appelant agacé, phrases hachées, bruit de fond

---

## 7. Seuils d'acceptation

Fixés avant développement.

| Indicateur | Seuil |
|---|---|
| Exactitude des informations données | ≥ 95 % |
| Latence médiane de première réponse | ≤ 1,2 s |
| Résolution sans transfert ni rappel, sur le périmètre v0 | ≥ 70 % |
| Déclarations d'objet perdu exploitables par le CRC | ≥ 90 % |
| Identification correcte de l'arrêt au premier essai | ≥ 85 % |
| Interruptions correctement gérées | ≥ 90 % |

L'exactitude se vérifie appel par appel, en confrontant chaque réponse à la source. Sans ce contrôle manuel, le démonstrateur ne prouve rien.

---

## 8. Ce que le démonstrateur doit produire pour le pilote

Au-delà de la démonstration elle-même, quatre livrables qui alimentent le cahier des charges et la sélection du partenaire :

1. La **taxonomie d'intentions réelle** du réseau, mesurée et non estimée
2. Le **corpus documentaire** structuré, réutilisable quel que soit le prestataire retenu
3. Le **jeu de test**, qui deviendra la grille de recette du pilote
4. Les **ordres de grandeur de coût** : par appel, par minute, et coût de duplication sur un second réseau

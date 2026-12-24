# LiliumBot

Bot Discord pour la gestion des activités et du système BAL de la guilde.


---

## Fonctionnalités

- **Multi-serveur natif** : le bot se synchronise automatiquement sur tous les serveurs où il est installé, sans configuration manuelle
- Création d'activités de guilde avec inscription par rôle (PF1 + PF2)
- Sélection d'arme et niveau de spécialisation pour les activités PVP
- Liste d'attente automatique pour certains templates (ex : RAID AVA)
- Gestion des templates de compositions (défaut + custom, scopés par serveur)
- Système de recrutement externe configurable par serveur (salon privé par candidature)
- Salons vocaux temporaires (hub → création à la volée, suppression automatique une fois vide)
- Messages de bienvenue / au revoir configurables par serveur
- Panneau `/config` unique pour tout configurer (vocaux temporaires, bienvenue, au revoir)
- Système BAL : paiement, classement, historique des transactions
- Commandes d'administration (kick, ajout forcé, templates custom, taux de rachat)
- Persistance **PostgreSQL** via Railway
- Compatible avec le **site web** [`lilium-site`](https://github.com/NicolasDebras/lilium-site) (builds & compos) — repo et process séparés, voir plus bas

---

## Installation

### Prérequis

- Python 3.11+
- Une application Discord avec un bot et son token ([discord.com/developers](https://discord.com/developers/applications))
- Une base PostgreSQL (Railway, Supabase, ou locale)

### Dépendances

```bash
pip install -r requirements.txt
```

### Variables d'environnement

Créer un fichier `.env` à la racine :

```env
DISCORD_TOKEN=ton_token_discord
DISCORD_GUILD_ID=ton_guild_id          # Serveur principal — utilisé pour les migrations DB (legacy)
DATABASE_URL=postgresql://user:password@host:5432/dbname
ALLOWED_GUILD_IDS=123,456              # Optionnel : si renseigné, le bot quitte tout autre serveur (bot privé)
GITHUB_TOKEN=github_pat_...            # Optionnel : issues GitHub des erreurs (voir « Journal d'erreurs »)
GITHUB_REPO=owner/botDiscord           # Optionnel : dépôt (privé) où ouvrir ces issues
```

> Sur **Railway**, `DATABASE_URL` est injecté automatiquement par le plugin PostgreSQL. Pas besoin de le définir manuellement.

> Le bot n'a besoin d'aucune autre configuration pour être multi-serveur : à chaque démarrage, il synchronise ses commandes sur **tous** les serveurs où il est installé (`bot.guilds`). `DISCORD_GUILD_ID` ne sert plus qu'à identifier le serveur principal pour les anciennes données (migrations DB) et certaines fonctionnalités historiques (voir plus bas).

> 🌍 **Bot public** : le bot peut être invité sur n'importe quel serveur. Chaque serveur a ses propres données et ses propres admins du site (`/webadmin`), strictement cloisonnés par `guild_id` côté bot et côté site. Les abus sont limités par des quotas (500 builds et 100 compos par serveur, tailles de compo bornées). Pour un bot privé, renseigner `ALLOWED_GUILD_IDS` : le bot quitte alors tout autre serveur, au démarrage et à l'invitation.

### Lancement

```bash
python bot.py
```

Les tables SQL sont créées automatiquement au premier démarrage.

### Tests

Tests unitaires sur la logique pure (parsing armes/rôles, formatage, permissions, changelog) — pas de connexion Discord ni Postgres nécessaire, juste des variables d'environnement factices (posées automatiquement par `tests/conftest.py`).

```bash
pip install -r requirements-dev.txt
pytest
```

**CI** (`.github/workflows/tests.yml`) : GitHub lance `pytest` à chaque push et pull request (avec le repo du site cloné à côté, pour le test du guide). `main` est protégée : on ne fusionne que si les tests passent.

> Ces tests ne couvrent pas les fonctions qui appellent réellement Discord ou la base de données (out of scope pour de l'unitaire pur) — seulement la logique qui peut casser silencieusement lors d'un refactor (ex. le parsing `_parse_weapon_slots`/`_sort_roles`, déjà responsable d'un bug réel corrigé cette session).

---

## Commandes

### Activités

| Commande | Accès | Description |
|---|---|---|
| `/acti` | Membre | Créer une activité de guilde |
| `/templates` | Membre | Afficher les templates disponibles |
| `/massup [message]` | Créateur de l'activité, Caller, Officier | Ping tous les inscrits d'une activité (une fois toutes les 2 min par activité ; le message ne peut pas pinger @everyone ni un rôle) ; avec une compo du site, envoie aussi à chacun **l'image de son build en MP** |

**Paramètres de `/acti` :**
- `nametemplate` — Template de composition (optionnel)
- `nbplayer` — Nombre de joueurs max (calculé depuis le template si renseigné, 100 par défaut sans template)
- `heure` — Heure de départ, heure de Paris (optionnel) : `21h`, `21h30`, `21:30` ou avec une date `18/10 21h`. Sans date : prochaine occurrence (`21h` tapé à 22h = demain). L'embed l'affiche dans le fuseau de chaque joueur avec un compte à rebours
- `depart` — Point de départ : `Ville` / `HO` / `Libre` — **défaut : Libre**
- `tier` — Tier requis (champ libre, ex : `T8.3`) — optionnel
- `validation` — Inscriptions sur validation du caller — **défaut : false**

> Sans template, une activité libre est créée avec les rôles HEAL / SUPPORT / DPS et 100 places max.

**Inscriptions sur validation (`/acti … validation:true`)** :
- quand un joueur choisit un rôle, il passe dans la section **« ⏳ En attente de validation »** de l'embed — il **n'occupe pas encore de place** (ni pingé par `/massup`, ni payé par `/finacti`) ;
- le **créateur de l'acti reçoit un MP** (joueur, rôle, build/spé, lien vers l'acti) avec **✅ Accepter / ❌ Refuser** — boutons valables même après un redémarrage du bot ;
- les **Caller / Officiers / GM** (et le créateur) peuvent aussi trancher via le bouton **« ⏳ En attente (n) »** de l'acti — utile si le créateur a ses MP fermés ;
- le menu **« Rôle à attribuer »** permet de placer le joueur sur un autre rôle libre que celui demandé (obligatoire pour un Fill) ;
- à l'acceptation, les places sont revérifiées (si le rôle est devenu plein, la demande reste en attente) ; le joueur reçoit un MP dans les deux cas ;
- passent directement, sans validation : **uniquement le créateur** et un joueur déjà accepté qui change de rôle (les Caller/Officiers/GM passent aussi par la validation, mais peuvent valider les autres). Redemander remplace la demande précédente ; « Se retirer » annule une demande en attente.

**Compos du site (builds imposés)** — une compo créée sur le site `lilium-site` est un ensemble de builds (un build par rôle et par party). Avec `/acti nametemplate:<compo>` :
- juste après l'embed de l'acti, le bot poste une **image de la compo** : fond lilas, une ligne par build, dans la couleur de son rôle (TANK, HEAL, SUPPORT, DPS), rôle en pastille colorée avec pictogramme (épées DPS, bouclier TANK, croix HEAL, étoile SUPPORT) (rôle × nombre, nom, icônes des 8 emplacements, les autres choix possibles en mini-icônes dans le coin de la case, « Au choix » pour une case libre ; en bas, en petit, le nom du serveur et du bot) ;
- plusieurs lignes du même rôle (ex. « TANK · Def tank » + « TANK · Main tank ») sont regroupées dans l'embed sous **une seule catégorie** (🛡️ TANK, compteur cumulé), chaque ligne en sous-bloc avec ses joueurs et ses places libres « -— » ;
- **builds au choix sur une ligne** (compo du site : « Ardent ou Aria ») : `builds[clé] = [ids]`, une seule clé donc **places partagées** ; à l'inscription le bot demande lequel (`RowBuildSelect`), la « spé » du joueur = nom du build, que `/massup` utilise pour lui envoyer la bonne image ; l'embed affiche « Ardent / Aria » ;
- **parts de paie** : si la compo a la case « Parts de paie personnalisées » cochée sur le site, chaque ligne a son nombre de parts (1 par défaut, ex. 2 = double part, 0 = non payé) — enregistré dans `role_multipliers` (clé exacte de la ligne, `PF2:` en PF2), affiché dans l'embed (« 💰 2 parts ») et appliqué par `/finacti`, dont le message de fin liste les pseudos de chaque rôle payé autrement qu'une part (🚫 non payé compris) ;
- à l'inscription, le joueur choisit son **rôle**, puis — si la compo propose plusieurs builds pour ce rôle — son **build** dans un second menu (places restantes affichées) ; le build lui est imposé : il est inscrit directement, sans liste d'armes ni saisie du niveau de spé ;
- `/massup` envoie en plus, en **MP**, à chaque joueur inscrit sur un rôle avec build, une **image de son build** (icônes officielles de l'équipement façon inventaire du jeu, choix multiples, cases « au choix », **sorts et passifs** choisis sur le site — section « Sorts » sous la grille, sort de bottes imposé dans la case Bottes —, précisions, et en bas le nom du serveur et du bot). Un objet peut imposer un **tier minimum et un enchantement** (id au format du jeu, ex. `T8_MAIN_SWORD@1`) : icône de ce tier + pastille « 8.1 » colorée selon l'enchantement, et le MP rappelle qu'un équivalent convient (8.1 = 7.2 = 6.3). Le lanceur reçoit un récap éphémère (nombre de MP envoyés, joueurs aux MP fermés).

Les images sont dessinées par la lib **[AlbionCreateImageBuild](https://github.com/NicolasDebras/AlbionCreateImageBuild)** (dans `requirements.txt`, version figée par un tag). Elle embarque la police et les icônes des objets : les images se génèrent sans réseau, le CDN d'Albion ne sert que de secours pour un objet absent (une icône introuvable s'affiche « ? » sans faire échouer l'image). `Service/build_image.py` ne fait que brancher la lib sur les données du bot, et `lilium_compo.py` lit les compos du site (lignes par party, triées TANK, HEAL, SUPPORT, DPS).

Modifier le rendu ou ajouter des icônes se fait dans la lib (voir son README) : nouveau tag, puis changer le tag dans `requirements.txt` du bot **et** de `lilium-site/api`. Pour tester une modif de la lib sans la publier : `pip install -e ../AlbionCreateImageBuild`.

Une fois l'activité créée :
- Les joueurs choisissent leur rôle via le menu déroulant
- **PVP** : sélection de l'arme puis saisie du niveau de spécialisation (1-1000)
- **PVE** : inscription directe
- Bouton 🔀 **Fill** : le joueur passe **en attente d'un rôle** (section « ⏳ En attente » de l'embed, sans occuper de place) et le créateur est prévenu en MP ; un Caller / Officier / GM (ou le créateur) ouvre **« ⏳ En attente (n) »**, choisit le joueur puis le **rôle libre** à lui donner (ex. Main heal) et accepte — le joueur reçoit un **MP** avec son rôle et le lien de l'acti. Refusé si l'activité est pleine
- Bouton ❌ pour se retirer (slots ou liste d'attente)
- Les activités survivent à un redémarrage du bot (rechargées depuis la base, boutons toujours actifs). Au démarrage, une activité n'est supprimée que si Discord confirme que son message ou son salon/fil n'existe plus ; une autre erreur (API passagère, droits, fil archivé) la conserve et s'inscrit dans `/errors`
- ⚠️ Le bot doit avoir **Voir le salon** et **Lire l'historique des messages** dans le salon de l'activité : sans ça, `/acti` et les inscriptions passent (elles utilisent l'interaction) mais l'embed ne se met plus à jour. Chaque échec est noté dans `/errors` (`activites.refresh`)
- Bouton ⏳ Liste d'attente (sur les templates avec `has_waitlist`)
- Bouton ✏️ Modifier (créateur ou Officier) → change la description, le tier et le départ
- Bouton 🏁 Fin d'activité (organisateur ou Officier) → calcul et crédit BAL automatique
  - Formule : `((recettes VM - réparations) × taux guilde%) + pièces coffre`
  - Les **pièces VM du coffre** s'ajoutent après la taxe guilde (non taxées)
- Bouton 🔴 Annuler le raid (organisateur ou admin)
- Activité oubliée : plus d'un mois après sa création (ou son heure de départ, si elle est plus tardive), une activité jamais clôturée est fermée automatiquement (vérification toutes les 6 h) — message passé en « ⌛ Activité expirée » sans boutons, sans BAL ni compteur d'actis, et absente des stats d'activité du site

---

### BAL

| Commande | Accès | Description |
|---|---|---|
| `/monbal` | Membre | Voir son propre solde BAL |
| `/transferbal @joueur montant` | Membre | Transférer de la BAL à un autre joueur (le receveur reçoit un DM de confirmation) |
| `/classement` | Membre | Voir le classement BAL du serveur (top 20) |
| `/addbal @joueur montant` | Officier | Ajouter des BAL à un joueur (le joueur reçoit un MP avec le montant) |
| `/retirebal @joueur montant motif [raison]` | Officier | Retirer des BAL à un joueur. Motif obligatoire : **Paiement** ou **Amende** ; une amende exige une raison et le joueur reçoit un MP (raison + montant retiré) |
| `/paybal montant` | Officier | Distribuer des BAL à tous les participants d'une activité |
| `/baljoueur @joueur` | Officier | Voir le solde BAL d'un joueur spécifique |
| `/ballog [page] [joueur] [action]` | Officier | Historique BAL sur 6 mois (paginé, filtrable par joueur et par type d'action) |
| `/statbal [jours]` | Officier | Total silver distribué sur une période (défaut : 7 jours), ventilé par type d'action |

> Une activité est en **BAL** (partage du butin en fin d'acti, `/paybal`) quand elle est créée par un **Caller, Officier ou GM** ; créée par un simple **Membre**, elle est **libre** (pas de paiement). `/paybal` ne fonctionne que sur les activités en BAL.

---

### Recrutement

| Commande | Accès | Description |
|---|---|---|
| `/recrutement @joueur` | Recruteur, Officier | Enregistrer une candidature de recrutement |
| `/setup-recrutement` | Admin | Configurer et poster le message de candidature sur ce serveur |
| `/register pseudo` | Tous | Enregistrer son pseudo IG quand l'API Albion Online ne l'a pas trouvé automatiquement |
| `/registeradmin @joueur pseudo` | Recruteur, Officier | Enregistrer ou corriger le pseudo IG d'un joueur (garde sa date d'arrivée et son statut, remet sa fame de départ à celle du nouveau pseudo) |

La commande `/recrutement` ouvre une pop-up avec deux champs :
- **Pseudo IG** — pseudo en jeu du candidat (court)
- **Informations** — classe, stuff, IP, disponibilités, motivation… (paragraphe libre)

Une fois soumise, un embed récapitulatif est posté dans le canal avec la mention Discord du joueur, ainsi que la **fame PvP et PvE** récupérée automatiquement via l'API Albion Online. La fame du moment est enregistrée comme **baseline** pour suivre la progression du joueur.

> Accessible aux membres ayant le rôle **Recruteur** (ID `1473779038106685568`) ou **Officier**.

#### Candidature externe (`/setup-recrutement`)

Système de candidature en libre-service, **configurable indépendamment sur chaque serveur** :

1. Un admin lance `/setup-recrutement` avec :
   - `salon_regles` — salon où poster le message avec le bouton de candidature
   - `role_recrutement` — rôle qui aura accès aux salons de candidature créés
   - `role_candidat` — rôle attribué automatiquement aux nouveaux arrivants
   - `categorie` *(optionnel)* — catégorie où créer les salons de candidature
2. Un candidat clique sur **📋 Déposer ma candidature** → répond à un questionnaire (pseudo IG, découverte, disponibilités, contenu recherché, attentes)
3. Le bot recherche automatiquement la **fame PvE/PvP** du pseudo via l'API Albion Online, renomme le candidat sur Discord avec son pseudo in-game, et enregistre son profil (baseline fame) — l'équivalent de `/recrutement` se fait donc automatiquement, sans ressaisie du pseudo
4. Le bot crée un **salon privé** dédié à cette candidature (visible uniquement par le candidat, le rôle recrutement et le rôle **Officier**) avec un bouton **✅ Valider (Staff)**, puis ping le candidat pour lui demander une **capture d'écran de son écran d'accueil** (sélection de personnage) et une **capture de ses stats** — si son pseudo n'a pas été trouvé sur l'API, le message lui indique d'utiliser `/register` pour l'enregistrer manuellement
5. Un membre du staff (rôle recrutement ou Officier) clique sur **✅ Valider (Staff)** → les rôles "en cours" (rôle candidat, rôle par défaut) sont retirés, le rôle configuré via `/config` → ✅ Rôle après validation candidature est attribué au candidat, puis le salon se ferme automatiquement (suppression après quelques secondes)

`/register pseudo` — si l'API Albion Online n'a pas trouvé le candidat au moment de la candidature (nom introuvable, API indisponible…), il peut enregistrer lui-même son pseudo avec cette commande : le bot recherche la fame, renomme le membre, crée son profil, et prévient le salon de candidature en cours s'il y en a un. **Un profil ne peut être enregistré qu'une seule fois** — si le joueur est déjà enregistré, la commande refuse et invite à contacter le staff, qui corrige avec `/registeradmin @joueur pseudo`.

> Chaque serveur a sa propre configuration (salon, rôles, catégorie) — un serveur sans configuration ne propose pas la fonctionnalité tant que `/setup-recrutement` n'a pas été exécuté.

---

### Configuration (`/config`)

| Commande | Accès | Description |
|---|---|---|
| `/config` | Officier | Panneau interactif pour configurer le serveur |

`/config` ouvre un panneau éphémère (visible seulement par toi) avec un menu déroulant vers 11 sections :

**👥 Rôle Membre**
- Choisis le rôle de tes membres, quel que soit son nom : il donne accès aux inscriptions aux activités et aux commandes « Membre » (`/acti`, BAL…), et sert à repérer les inactifs dans le récap 22h
- Sans réglage, tout rôle nommé « Membre » est accepté, y compris ses variantes (`membre`, `Membres`, `🌸 Membre`…) ; Officiers, Maitre de guilde et admins ont toujours accès
- Bouton **🔕 Désactiver** pour revenir à la détection par le nom

**🔊 Salons vocaux temporaires**
- **➕ Ajouter un hub** — choisis un salon vocal existant qui servira de déclencheur, une catégorie optionnelle pour les salons créés, puis renseigne le nom (`{pseudo}` = pseudo du créateur) et la limite de places
- **✏️ Gérer un hub** — modifier le nom/la limite ou supprimer un hub existant
- Plusieurs hubs possibles par serveur (ex : un hub "Duo", un hub "Squad")
- Rejoindre un salon hub crée automatiquement un salon vocal temporaire et y déplace le membre ; le créateur reçoit les droits de gestion du salon (renommer, limiter les places, déplacer/expulser) ; le salon est supprimé automatiquement dès qu'il est vide — un balayage de sécurité toutes les 2 minutes rattrape les cas où l'événement Discord a été manqué (déconnexion, redémarrage du bot)

**👋 Message de bienvenue** / **🚪 Message d'au revoir**
- Choisis le salon textuel puis renseigne le message dans la pop-up
- Le message de bienvenue accepte aussi une **image/GIF** (URL) affichée dans l'embed
- Placeholders disponibles : `{mention}` `{pseudo}` `{nom}` `{serveur}` `{membercount}`
- Envoyé sous forme d'**embed** (avatar du membre, numéro de membre pour la bienvenue)
- Bouton **🔕 Désactiver** pour couper le message sans perdre la config

**🎭 Rôle par défaut**
- Choisis le rôle attribué automatiquement à tout nouveau membre qui rejoint le serveur
- Bouton **🔕 Désactiver** pour couper l'attribution automatique
- ⚠️ Le rôle du bot doit être placé **au-dessus** du rôle par défaut dans la liste des rôles du serveur, et le bot doit avoir la permission **Gérer les rôles**, sinon l'attribution échoue silencieusement (visible dans les logs du bot)

**📋 Récap recrutement (22h)**
- Choisis le salon où sera posté le récap automatique de 22h (voir plus bas)
- **🎭 Configurer les rôles** — 3 rôles à sélectionner :
  - **Rôle Recruteur** — pingé dans le récap (vérif guilde)
  - **Rôle Membre** — le même que `/config` → 👥 Rôle Membre : accès aux commandes « Membre » et détection des membres inactifs (sans activité depuis 2 semaines)
  - **Rôle Absent** — attribué au joueur lors d'un `/kick` (remplace la valeur hardcodée)
- Bouton **🔕 Désactiver** pour couper le récap sur ce serveur

**🛡️ Vérif guilde Albion**
- **✏️ Guilde Albion** — saisis le pseudo IG d'un membre de la guilde (pré-rempli avec le tien si tu as un profil) : la guilde est détectée via l'API Albion et enregistrée sous son nom officiel. Active la section « Vérif guilde » du récap 22h
- **🏷️ Auto-rename : ON/OFF** — pour les serveurs communauté : renomme les joueurs en `[Gui] Pseudo` (début du nom de leur guilde IG) — tout de suite à l'activation, puis à 22h, à `/register` et à la candidature. Un joueur sans `/register` sur ce serveur est renommé quand même si le bot connaît son pseudo IG via un autre serveur. Pseudo seul s'il n'a pas de guilde ou si ça dépasse 32 caractères
- **🔠 Longueur du tag** — nombre de caractères du nom de guilde gardés dans le tag (3 par défaut, 1 à 15) ; relance le renommage si l'option est active
- **🔕 Désactiver la vérif** — retire la guilde configurée
- Le bot doit avoir **Gérer les pseudos** et être au-dessus des joueurs à renommer (le propriétaire ne peut jamais être renommé)

**✅ Rôle après validation candidature**
- Choisis le rôle attribué automatiquement au candidat quand le staff clique sur **✅ Valider (Staff)** (voir Candidature externe)
- Bouton **🔕 Désactiver** pour couper l'attribution automatique

**🏷️ Rôles à la carte (boutons)**
- **➕ Créer un message de rôles** — choisis le salon de publication, puis jusqu'à 25 rôles dans le menu déroulant, puis renseigne un titre et une description (pop-up) pour l'embed
- Le bot poste un embed avec **un bouton par rôle** ; cliquer sur un bouton **attribue** le rôle s'il ne l'a pas, ou le **retire** s'il l'a déjà (toggle)
- **🗑️ Supprimer un message** — choisis un message existant dans le menu pour le retirer de la config et supprimer le message Discord
- Plusieurs messages de rôles possibles par serveur (ex : un pour les jeux, un pour les fuseaux horaires…)
- 🔒 **Rôles refusés** (ici, pour le rôle d'arrivée et pour le rôle de validation de candidature) : @everyone, rôles d'intégration, rôles de staff (Officier, Maitre de guilde, rôle staff du site ; Membre et Caller aussi sauf pour la validation), rôles avec une permission sensible (administrateur, gérer les rôles/le serveur/les salons/les messages, expulser, bannir, exclure, mentionner @everyone) et rôles pas strictement sous le rôle le plus haut de l'officier qui configure. Le contrôle est refait au clic et à l'arrivée d'un membre.
- Les boutons restent fonctionnels après un redémarrage du bot (vue persistante)

**📢 Annonces de mises à jour**
- Choisis un salon : le bot y poste immédiatement la dernière nouveauté, puis à chaque redémarrage avec une nouvelle version du bot, poste automatiquement les entrées du changelog (`changelog.py`) pas encore annoncées sur ce serveur
- Bouton **🔕 Désactiver** pour couper les annonces sur ce serveur
- Chaque serveur suit sa propre progression dans le changelog (`last_version`), donc configurer le salon plus tard sur un autre serveur ne fait pas manquer les annonces

> Toute la configuration (`/config`, `/setup-recrutement`, `/setrate`, templates custom…) est isolée par serveur (`guild_id`).

### Profil & suivi joueur

| Commande | Accès | Description |
|---|---|---|
| `/info @joueur` | Membre | Voir le profil d'un joueur : pseudo IG, fame Albion, activités terminées (réponses de candidature visibles seulement par les Recruteurs/Officiers) |
| `/ancien @joueur` | Recruteur, Officier | Basculer le statut Nouveau joueur ↔ Membre (n'apparaît plus dans le récap 22h, en pause) |
| `/reporter @joueur` | Recruteur, Officier | Repousser le suivi d'un nouveau joueur d'une semaine (vacances, maladie…) |
| `/kick @joueur` | Recruteur, Officier | Passer un joueur en AFK — retire tous ses rôles, ajoute le rôle Absent, envoie un DM. Impossible sur un Officier, le Maitre de guilde, le propriétaire, un bot ou quelqu'un dont le rôle le plus haut est ≥ au sien |
| `/recap` | Recruteur, Officier | Relancer manuellement le récap — purge immédiate des profils des partis ; si l'auto-rename est actif, affiche le bilan (renommés + joueurs non renommés et pourquoi) |

L'embed `/info` affiche :
- **Pseudo IG** (enregistré via `/recrutement`)
- **Activités terminées** — nombre de fins d'activité auxquelles le joueur était présent
- **Fame PvP / PvE actuelle** (API Albion Online en temps réel, cache si API indisponible)
- **Fame gagnée depuis le recrutement** (différence avec la baseline enregistrée lors du `/recrutement`)
- **Infos recrutement** (notes saisies lors de la candidature)

> Si le joueur n'a jamais été recruté via le bot, seul le compteur d'activités est disponible.

**Rappel automatique 22h** — chaque soir à **22h** (heure de Paris), sur **chaque serveur où le bot est installé et où un salon de récap est configuré** (`/config` → 📋 Salon de récap) :
- **🛡️ Vérif guilde** (si une guilde Albion est configurée ; sur le serveur principal `DISCORD_GUILD_ID`, sans config, c'est la guilde de la majorité des membres) : liste les membres (rôle Membre) dont le pseudo IG n'est plus dans la guilde, avec leur guilde actuelle (ping Recruteur). Rien n'est retiré automatiquement ; un joueur introuvable sur l'API n'est pas listé
- **Auto-rename** (si activé) : renomme chaque joueur connu du bot en `[Gui] Pseudo` — tourne aussi sur les serveurs sans salon de récap
- Met à jour les fames via l'API Albion Online
- Supprime les profils des joueurs qui ont quitté le Discord depuis plus de **3 jours**
- Affiche un **🏆 Top 3** et un **🐌 Flop 3** des joueurs ayant gagné le plus / le moins de fame (PvP + PvE cumulée) cette semaine
- ⏸️ Le récap « suivi recrutement » (< 1 semaine / < 2 semaines / à valider via `/ancien`) est **en pause** (`_RECAP_RECRUTEMENT_ACTIF` dans `Service/joueur.py`)

> Le serveur principal historique (`DISCORD_GUILD_ID`) garde son ancien salon de récap par défaut tant qu'aucun salon n'a été explicitement configuré via `/config` pour lui. Les autres serveurs doivent configurer leur salon de récap via `/config` pour activer le rappel automatique.

> `/recap` permet de déclencher manuellement la même logique avec purge immédiate des profils des partis (sans attendre le délai de 3 jours).

---

### Location d'armes

| Commande | Accès | Description |
|---|---|---|
| `/location @joueur arme duree [caution]` | Officier | Créer une location d'arme |
| `/recaplocation` | Officier | Voir toutes les locations actives avec décompte et montant dû |
| `/closelocation id` | Officier | Clôturer une location et afficher le montant final |

**Tarif :** 100 000 silver / jour.

Le compteur s'incrémente **chaque soir à 22h** — le jour de création ne compte pas.

Chaque location affiche :
- Le joueur locataire et l'arme
- La date de début
- Le nombre de jours comptés et le montant dû
- La caution versée (si renseignée)

Un `id` unique est attribué à chaque location — visible dans `/recaplocation` — à passer à `/closelocation` pour la clôturer.

---

### Administration

| Commande | Accès | Description |
|---|---|---|
| `/kickacti @joueur` | Organisateur, Officier ou Caller | Retirer un joueur d'une activité |
| `/addacti @joueur role` | Officier ou Caller | Ajouter ou déplacer un joueur dans une activité — l'autocomplétion propose les rôles des activités en cours du serveur (lignes de compo du site comme « TANK · Main tank », rôles PF2, rôles perso) ; le menu de choix de l'activité liste les 25 plus récentes (limite Discord) ; rôle avec build imposé : inscription directe ; activité complète ou rôle plein : confirmation ✅ Forcer / ❌ Annuler pour passer outre |
| `/addtemplate` | Officier | Ajouter un template custom (format JSON) |
| `/deltemplate nom` | Officier | Supprimer un template custom |
| `/setimage nom [url]` | Officier | Modifier l'image d'un template (laisser url vide pour retirer) |
| `/setdescription nom [description]` | Officier | Modifier la description d'un template (laisser vide pour retirer) |
| `/setrate taux` | Maitre de guilde | Modifier le taux de rachat guilde (%) |
| `/balpartis [vider]` | Officier | Lister les joueurs qui ont quitté le Discord mais ont encore de la BAL |
| `/totalbal` | Officier, GM | Afficher le total des BAL dues par la guilde (classé par montant) |
| `/errors [page] [commande] [id_erreur]` | Officier | Historique des erreurs de commandes slash (30 jours) — `id_erreur` renvoie la traceback complète en fichier |
| `/helpliliumbot` | Tous | Afficher la liste de toutes les commandes du bot |
| `/webadmin add @membre` / `remove @membre` / `list` | Admin serveur, Maitre de guilde | Gérer les **admins du site web** (niveau au-dessus du staff, accès à la page Admin du site `lilium-site`) |

**Journal d'erreurs (`/errors`)** — toute exception inattendue est enregistrée en base (30 jours glissants) : commandes slash (en plus du message éphémère affiché à l'utilisateur), mais aussi les listeners (arrivée/départ de membre, salons vocaux…) et les tâches de fond (récap 22h, locations, annonces de mise à jour), qui ne passent pas par le même flux et étaient auparavant invisibles sans accès aux logs Railway. `/errors` liste les dernières erreurs (paginé, filtrable par commande) ; `/errors id_erreur:<ID>` renvoie la traceback Python complète en pièce jointe. Une erreur marquée **corrigée** (`error_log.is_fixed`, depuis la page Admin du site — toutes les erreurs de même commande et même type du serveur d'un coup — ou par la fermeture de son issue) est précédée de ✅ ; une nouvelle occurrence repart en non corrigée.

**Issues GitHub automatiques** (`Service/github_issues.py`, si `GITHUB_TOKEN` et `GITHUB_REPO` sont définis) — à la 1ʳᵉ occurrence d'un bug (même commande + même type d'erreur, tous serveurs confondus), le bot ouvre une issue (label `bot-error`, traceback compris) : GitHub te prévient par mail / appli mobile. Les occurrences suivantes y sont rattachées sans nouvelle issue (`error_log.github_issue`, table `error_issues`). Un commit `Fixes #N` sur `main` ferme l'issue ; au démarrage suivant du bot (le déploiement du correctif) puis toutes les heures, ses erreurs passent en corrigées. Si le bug revient après la fermeture, une nouvelle issue « réapparition » est ouverte. Les erreurs de saisie (paramètre invalide, droits manquants…) restent dans `/errors` sans issue. Token **fine-grained** limité au dépôt du bot, permission *Issues : read and write* ; le dépôt doit être **privé** (les tracebacks contiennent ids Discord et pseudos). Un échec de l'API GitHub est seulement affiché dans les logs, jamais enregistré comme erreur (pas de boucle).

> Les tâches planifiées (`@tasks.loop`) de discord.py s'arrêtent **définitivement** si une exception s'en échappe. Chaque salon/serveur traité par ces tâches (nettoyage des salons vocaux temporaires, annonces de mise à jour…) est donc isolé dans son propre `try/except` pour qu'une erreur sur un élément n'interrompe jamais le reste.

**Exemple `/addtemplate` — ZvZ PF1+PF2 avec specs :**
```
/addtemplate
  nom: ZvZ Lilium
  type_acti: PVP
  description: Compo ZvZ 20v20 double party
  json_roles: {"TANK": 2, "SUPPORT": 4, "HEAL": 3, "DPS": 6}
  json_roles_pf2: {"TANK": 1, "SUPPORT": 5, "HEAL": 3, "DPS": 6}
  json_specs: {"TANK": "1H Masse controle · Tank flex", "SUPPORT": "Serpent · Locus · Incube", "HEAL": "Sancti · Naturel druide", "DPS": "Pointes · BR · Brassards · Arc Long"}
  json_specs_pf2: {"TANK": "Second repack (golem)", "SUPPORT": "Bec de Corbin · GA · Locus", "HEAL": "Exalté · Sancti", "DPS": "Spirit · Perma · BR · DPS clap range"}
  image: https://exemple.com/image.png
```

---

## Structure du projet

```
LiliumBot/
├── bot.py              # Point d'entrée, init DB, chargement des cogs
├── config.py           # Token, noms de rôles Discord, couleurs
├── roles_templates.py  # ROLES + templates par défaut — copié tel quel par le site (lilium-site)
├── lilium_compo.py     # Template de compo → lignes de l'image (party, rôle, nombre, build) — copié par le site
├── db.py               # Couche d'accès PostgreSQL (asyncpg)
├── albion_api.py       # Client API Albion Online (fame, recherche joueur)
├── changelog.py        # VERSION + entrées annoncées via /config → 📢 Annonces de mises à jour
├── requirements.txt
└── Service/
    ├── activites.py    # Commandes /acti et /templates, UI des activités
    ├── admin.py        # Commandes d'administration
    ├── bal.py          # Commandes BAL
    ├── massup.py       # Commande /massup (ping participants + image du build en MP)
    ├── build_image.py  # Images PNG build/compo : branche la lib AlbionCreateImageBuild sur les données du bot
    ├── moderation.py   # Surveillance format canal acti-flash
    ├── recrutement.py  # Commande /recrutement (fiche de candidature + baseline fame)
    ├── joueur.py                # /info, /ancien, /reporter, /kick + tâche 22h
    ├── recrutement_externe.py  # Candidature en libre-service (/setup-recrutement, salon privé par candidat)
    ├── vocal_temp.py            # Salons vocaux temporaires (hubs → création/suppression auto)
    ├── bienvenue.py             # Messages de bienvenue / au revoir
    ├── self_roles.py            # Rôles auto-attribuables par boutons (self-service)
    ├── config.py                # Panneau /config (vocaux temp, bienvenue, au revoir, rôles à la carte, staff web)
    ├── errors.py                # Commande /errors — historique des erreurs (voir plus bas)
    ├── github_issues.py         # Issues GitHub des erreurs + synchro des issues fermées (optionnel)
    ├── web_admin.py             # /webadmin — admins du site web (table web_admins, lue par lilium-site)
    └── utils.py                # Helpers partagés (is_admin, ActivitySelect, settings, log_error)
```

---

## Templates par défaut

| Template | Type | Composition |
|---|---|---|
| Donjon Groupe 5 | PVE | TANK ×1, DPS ×3, HEAL ×1 |

**RAID AVA BN** est conservé en commentaire dans `config.py` (juste au-dessus de `DEFAULT_TEMPLATES`) pour réactivation facile ; les autres templates par défaut historiques (RAID AVA, MiddleScale Pentacle, STATIK, HeavyMelee, small Naeeeeej, MONKEY BANANA) ont été supprimés du code. Tous les templates custom (`/addtemplate`) ont également été purgés de la base de données (nettoyage ponctuel au démarrage, une seule fois).

Un template par défaut peut être restreint à certains serveurs via la clé `"guild_ids": [id, ...]` (absente ou vide = visible sur tous les serveurs). Les templates custom (`/addtemplate`) sont stockés en base de données et **scopés par serveur** : un template custom créé sur un serveur n'est visible que sur celui-ci.

---

## Rôles disponibles

| Rôle | Emoji |
|---|---|
| TANK | 🛡️ |
| HEAL | 💚 |
| DPS | ⚔️ |
| SUPPORT | 🔮 |

> Liste volontairement réduite à ces 4 rôles (proposés par l'autocomplétion de `/addtemplate` et le site ; `/addacti` propose ceux des activités en cours). Un ancien template qui utiliserait un autre nom de rôle fonctionne toujours, avec l'emoji 🔹. Copie à garder synchro dans `lilium-site/api/app/constants.py`.

Sur l'image de la compo postée par `/acti`, les builds sont rangés par party (PF1 puis PF2) et, dans chaque party, par rôle : TANK, HEAL, SUPPORT, DPS.

---

## Site web (builds & compos) — repo séparé `lilium-site`

Le site ([`lilium-site`](https://github.com/NicolasDebras/lilium-site) : API FastAPI + Angular) est un **projet et un process séparés**. **Le bot n'en dépend pas** : il ne l'appelle jamais et fonctionne normalement si le site est arrêté.

Ce qu'ils partagent, c'est uniquement **la base PostgreSQL**, dont le bot reste propriétaire (il crée et migre les tables au démarrage) :
- `builds` (colonnes `items` = équipement Albion, `spells` = sorts par objet + `@shoes`) — lue par `/massup` pour envoyer l'image du build en MP ;
- `custom_templates` — les compos du site y sont écrites au même format que `/addtemplate` (+ `builds` / `builds_pf2`), et utilisées par `/acti` ;
- `web_staff_config` (`/config` → 🌐 Rôle staff du site web) et `web_admins` (`/webadmin`) — les droits du site, gérés depuis Discord.
- `activity_log` — une ligne par activité terminée (`/finacti`, fin libre, annulation) : inscrits par rôle, places prévues ; gardée 6 mois, lue par la page Admin du site (stats d'activité).
- `bal_log.entries` de `/finacti` : `{uid, name, delta, total, role, share}` (rôle et parts de chaque joueur, `role: "SCOOT"` pour les scouts) — affichés par le panel Admin du site.
- `bal` / `bal_log` — écrits aussi par le panel Admin du site pour **ajuster un payout de la semaine** (ajout, retrait, montant par joueur ou global) : ligne `ajustbal` liée au payout corrigé par `ref_id`, comptée avec son signe dans le payout de la semaine et `/statbal` ; chaque joueur touché reçoit un MP (envoyé par le site avec le token du bot).
- `public_compos` — modèles de compos publics de la bibliothèque du site (partagés entre tous les serveurs, avec leurs builds figés) ; créée ici, écrite uniquement par le site.

Le bot recharge le cache des templates custom **toutes les 2 minutes** : une compo créée sur le site est utilisable dans `/acti` sans redémarrage.

> Pistes d'évolution : tableau de roster synchronisé aux inscriptions `/acti`, tracking loot/regear, analytics de présence.

---

## Déploiement Railway

1. Push le repo sur GitHub
2. Créer un projet Railway depuis le repo
3. Ajouter le plugin **PostgreSQL** → les variables `DATABASE_URL` et `PGXXX` sont injectées automatiquement
4. Ajouter les variables d'environnement `DISCORD_TOKEN`, `DISCORD_GUILD_ID` (et `ALLOWED_GUILD_IDS` seulement pour un bot privé ; `GITHUB_TOKEN` + `GITHUB_REPO` pour les issues d'erreurs)
5. Inviter le bot sur autant de serveurs Discord que nécessaire — aucune configuration supplémentaire n'est requise, la synchronisation des commandes se fait automatiquement au démarrage
6. Railway build et démarre le bot — les tables sont créées au premier démarrage

> Les soldes BAL, les profils joueurs et les templates custom sont isolés par serveur (`guild_id`). Chaque serveur a son propre pool BAL, son propre taux de rachat (`/setrate`), ses propres profils de recrutement, sa propre configuration de recrutement externe (`/setup-recrutement`) et ses propres templates custom. Les données existantes ont été migrées automatiquement vers le serveur principal (`DISCORD_GUILD_ID`) lors du passage au multi-serveur.

> Les messages personnalisés de `/monbal` et les notifications de limite BAL sont réservés au serveur principal (`DISCORD_GUILD_ID`). La tâche automatique de récap 22h tourne désormais sur **tous** les serveurs ayant un salon configuré via `/config` (le serveur principal garde son ancien salon par défaut).


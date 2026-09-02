# Conception : verrou distant Proton CLI et controle de fraicheur

Date : 2026-09-02
Statut : valide par l'utilisateur

## Contexte

`NSoft Project Manager` stocke ses donnees dans des fichiers CSV places dans un
dossier `Proton Drive` partage, synchronise sur chaque poste par l'integration
Windows de Proton Drive.

Le verrou d'edition actuel (`editlock.py`, fichier `edition.lock`) vit dans ce
dossier synchronise. Il a echoue en production : `Proton Drive` cree des
doublons de fichiers.

### Pourquoi l'implementation actuelle a echoue

Deux causes distinctes, la seconde etant la plus grave.

1. `edition.lock` est un fichier synchronise. Deux postes peuvent le creer ou le
   modifier avant que la synchronisation ne les departage. Un dossier synchronise
   n'offre aucune primitive d'exclusion mutuelle. Aucun arrangement de relectures
   (`READ_RETRY_SECONDS`), d'etat inconnu (`is_unknown`) ou de reprise sur verrou
   perime (`STALE_AFTER_SECONDS`) ne peut corriger cela : ce sont des tentatives
   de faire se comporter un fichier synchronise comme un mutex.

2. `_ensure_no_conflict` compare `expected_updated_at` a une ligne lue dans la
   **copie locale**. Quand cette copie est en retard, la ligne porte encore la
   valeur chargee par le formulaire : aucun conflit n'est signale alors que le
   serveur a deja avance. Plus profondement, `_write_csv` reecrit **chaque CSV en
   entier**. Une ligne creee par un autre poste et non encore synchronisee n'est
   donc pas un conflit : elle est simplement absente, et la reecriture la
   supprime. Une detection de conflit ligne par ligne ne peut structurellement
   pas voir une ligne qu'elle ne recoit pas.

L'exclusion mutuelle seule ne suffit donc pas. Il faut aussi garantir la
**fraicheur** de la copie locale avant toute ecriture.

## Decision d'architecture

Le `CLI` officiel `proton-drive` sert de **backend de verrou distant et de
compteur de generation cote serveur**. Les donnees continuent d'etre lues et
ecrites normalement a travers le dossier Windows synchronise.

Alternatives ecartees :

- *Verrou seul, sans controle de fraicheur* : ne ferme pas la fenetre de
  latence de synchronisation. Les doublons deviennent rares au lieu
  d'impossibles, donc irreproductibles et faussement rassurants.
- *`CLI` comme transport des donnees* (`download` / `upload` a chaque edition) :
  correction maximale, mais latence sur chaque edition et dependance totale au
  `CLI`. Reserve comme evolution possible.

## Faits verifies sur le CLI

Verifie le 2026-09-02 avec `proton-drive.exe` (121 Mo, place dans `dist/`).

- Les commandes necessaires existent : `filesystem create-folder parentPath name`,
  `filesystem list [-t TYPE] path`, `filesystem info path`, `filesystem trash path...`,
  `auth login`, `auth logout`.
- `create-folder` sur un nom existant **echoue** : message
  `A file or folder with that name already exists`, code de sortie `1`.
  C'est la primitive atomique sur laquelle repose toute la conception.
- **Le code de sortie vaut `1` pour toutes les erreurs.** Collision et
  `Node not found` sont indiscernables par le code de sortie.
- **`--json` ne concerne que le chemin de succes.** Une erreur produit une phrase
  en clair et aucun `JSON`.
- Le `JSON` de succes de `list` est un tableau de noeuds portant `name.value`,
  `type`, `creationTime`, `uid`, et `nameAuthor.value` (adresse du compte Proton
  auteur du nom).
- Il n'existe **pas** de commande `auth status`.
- Les arguments ne doivent jamais passer par un shell : `Git Bash` reecrit
  `/my-files` en `C:/Program Files/Git/my-files`. `subprocess` avec une liste
  d'arguments et `shell=False` evite cela.

## Classification des resultats sans lire le texte d'erreur

Puisque le code de sortie ne discrimine rien et que les erreurs ne sont pas en
`JSON`, tout echec de `create-folder` est traite comme "verrou non obtenu"
(comportement deja sur, car ferme). La **cause** est ensuite determinee par une
lecture de suivi, uniquement pour le message affiche :

| Observation apres l'echec | Resultat |
| --- | --- |
| `list` reussit, le dossier de verrou est present | `ALREADY_LOCKED` |
| `list` reussit, le dossier de verrou est absent | `OTHER_ERROR`, un reessai |
| `list` echoue | `NETWORK_ERROR` ou `AUTH_ERROR` |

Il s'agit d'un `create` **puis** `list`, et non du `list` puis `create` interdit :
`create-folder` reste l'unique porte atomique, la lecture ne fait qu'expliquer un
echec deja survenu. Aucune course n'est reintroduite et aucun texte d'erreur
n'est analyse.

## Structures distantes

Toutes dans un dossier dedie du dossier Proton partage, `.nsoft-locks/`, dont le
chemin `CLI` est configure par poste (il ne peut pas etre deduit du chemin
Windows : `/shared-by-me/...` pour le proprietaire, `/shared-with-me/...` pour un
collaborateur).

- **Le mutex** : un dossier `edition`. Sa creation est la prise de verrou
  atomique. L'identite du detenteur n'a besoin d'aucun fichier descripteur :
  `list` fournit deja `nameAuthor.value` et `creationTime`, donnees cote serveur
  et donc plus fiables qu'un fichier auto-declare.
- **Le jalon de generation** : un dossier `stamp-<compteur>-<write_id>` qui publie
  la generation faisant autorite. Seul le detenteur du verrou en cree, le
  compteur ne demande donc aucune coordination.

`meta.json` recoit deux champs : le `write_id` de l'ecriture qui l'a produit, et
un `sha256` par fichier `CSV`.

## Protocole

### Prise du verrou et controle de fraicheur

1. Creer le dossier mutex. Tout resultat autre que le succes signifie lecture seule.
2. `list .nsoft-locks --json`, retenir le compteur le plus eleve : `write_id` faisant autorite **W**.
3. Lire le `meta.json` local, et **verifier que le `sha256` reel de chaque CSV
   correspond a celui qu'il enregistre**.
4. Si `write_id` local vaut **W** et que tous les hachages correspondent, la copie
   locale est prouvee complete et a jour : l'edition est autorisee.
5. Sinon, afficher `Synchronisation Proton en cours...` et re-verifier toutes les
   deux secondes, jusqu'a 120 secondes. A l'expiration, liberer le verrou et
   passer en lecture seule.

L'etape 3 est indispensable : `Proton Drive` synchronise les fichiers
independamment, `meta.json` peut donc arriver avant `tasks.csv`. Verifier le seul
compteur autoriserait une ecriture sur un jeu de donnees a moitie arrive.

### Ecriture, dans cet ordre exact

1. Detenir le mutex, fraicheur confirmee.
2. Creer le jalon distant de la generation N+1, **avant** toute ecriture locale.
3. Ecrire les `CSV` et `meta.json` localement, de facon atomique, comme aujourd'hui.
4. Liberer le mutex ; mettre l'ancien jalon a la corbeille au mieux.

L'ordre de 2 et 3 est delibere. Publier **apres** l'ecriture laisse une fenetre
de panne ou une ecriture terminee n'est jamais annoncee : les autres postes se
croient a jour alors qu'ils ne le sont pas, ce qui est exactement le defaut
d'origine. Publier **avant** echoue dans l'autre sens : apres une panne, tous les
postes attendent puis passent en lecture seule. C'est un blocage, mais un blocage
sur, coherent avec la posture stricte retenue, recuperable par la boite de
dialogue d'expiration, et sa fenetre ne dure que le temps d'une ecriture disque
locale, pas celui d'une synchronisation reseau.

## Degradation

Strictement en lecture seule. Aucun verrou distant signifie aucune ecriture.
L'application reste utilisable pour consulter tableau de bord, `Gantt` et agenda,
avec un bandeau expliquant la cause et un bouton de reconnexion. C'est la seule
option qui garantit reellement l'absence de doublons, ce qui est l'objet meme du
changement.

## Installation minimale

`proton-drive.exe` est livre a cote de l'application. La construction passe de
`PyInstaller --onefile` a `--onedir`, ce qui donne un chemin stable au `CLI` et
evite de re-extraire 121 Mo a chaque lancement.

Assistant de premier lancement :

1. Localiser le `CLI` livre, sans rien demander.
2. Preflight : `filesystem list <dossier-de-verrous> --json`, un seul appel qui
   valide authentification, chemin distant et connectivite. Il n'existe pas de
   commande `auth status`.
3. Si l'authentification manque, lancer `auth login` et expliquer que le
   navigateur va s'ouvrir. La session est conservee par le gestionnaire
   d'identifiants Windows.
4. Decouvrir automatiquement le chemin distant : lister les racines Proton,
   apparier par nom avec le dossier partage Windows configure, et demander une
   seule confirmation. En cas d'ambiguite, proposer un choix. Un champ de saisie
   manuelle reste disponible en dernier recours.

Ce qu'aucun empaquetage ne peut supprimer : `auth login` est une authentification
par navigateur, par utilisateur Windows, avec double facteur, et sa session
expire.

## Nettoyage du code existant

- **Conserver** `_ensure_no_conflict` : peu couteux, il attrape les courses d'un
  meme poste et celles deja synchronisees. Corriger en revanche `README.md` et le
  document de conception du 2026-07-30, qui le presentent comme un filet de
  securite contre la latence `Proton`, ce qu'il n'est pas.
- **Simplifier** `editlock.py` : `edition.lock` devient une donnee d'affichage
  pour le bandeau et `Demander la main`. Retirer la reprise sur verrou perime
  (`STALE_AFTER_SECONDS`) : la decision de reprise appartient desormais au
  deverrouillage force, appuye sur le `creationTime` cote serveur. Retirer
  `is_unknown` et `READ_RETRY_SECONDS`, qui n'ont plus d'objet.
- **Reutiliser** le palier de version : passer `APP_VERSION` a `0.4.0` et lever
  `min_app_version`, afin qu'un poste reste sur `0.3.0` (qui ecrirait sans aucun
  verrou distant) passe en lecture seule pendant le deploiement.

## Structure des fichiers

| Fichier | Responsabilite |
| --- | --- |
| `nsoft_project_manager/protoncli.py` | **Nouveau.** Appel `subprocess` du `CLI` : localisation, delai, `--json`, classification des resultats. Aucune connaissance de `tkinter` ni de l'application |
| `nsoft_project_manager/protonlock.py` | **Nouveau.** `ProtonLockManager` : prise, liberation, deverrouillage force, generation et controle de fraicheur |
| `nsoft_project_manager/config.py` | Ajout de `proton_cli_path`, `proton_remote_lock_dir`, `collaboration_enabled` |
| `nsoft_project_manager/storage.py` | `meta.json` : `write_id` et hachages par fichier ; calcul et verification |
| `nsoft_project_manager/editlock.py` | Simplifie en metadonnees d'affichage |
| `nsoft_project_manager/app.py` | Prise de verrou asynchrone, bandeaux, attente de fraicheur, deverrouillage force, assistant de premier lancement |
| `smoke_test_core.py` | Tests avec un faux `CLI` injecte |
| `smoke_test_proton_manual.py` | **Nouveau.** Test de concurrence a deux comptes reels, manuel |

## Concurrence et interface

Tous les appels `CLI` s'executent sur un thread de travail ; les resultats
reviennent au thread `Tk` par `root.after`. Aucun appel reseau ne doit bloquer
l'interface. La prise automatique du verrou a l'ouverture d'un formulaire est
conservee, mais derriere un voile `Verrouillage en cours...` et annulable.

`protoncli.py` recoit son lanceur de commande par injection, ce qui permet de
substituer un faux `CLI` dans les tests sans reseau ni compte.

## Test de concurrence exige

Manuel, avec les deux comptes Proton collaborants, car la garantie repose
specifiquement sur le comportement serveur de collision de noms :

1. les deux instances visent le meme dossier partage ;
2. `create-folder` simultane sur le meme nom de verrou ;
3. verifier qu'exactement une reussit ;
4. liberer ;
5. verifier que l'autre peut alors prendre le verrou ;
6. verifier que `nameAuthor.value` designe bien le compte collaborateur ;
7. panne : tuer le processus detenteur, verifier la recuperation par
   deverrouillage force ;
8. fraicheur : ecrire depuis A, prendre le verrou immediatement depuis B, et
   verifier que B attend au lieu d'ecrire, et qu'aucun doublon n'apparait.

Le point 8 est celui qui indique si le defaut d'origine est reellement corrige.

## Hypotheses retenues sans arbitrage

Decidees faute de disponibilite de l'utilisateur, a revoir si besoin :

- Delai d'attente de fraicheur : 120 secondes.
- Nom du dossier distant : `.nsoft-locks`, nom du mutex : `edition`.
- Prise automatique du verrou a l'ouverture d'un formulaire : conservee.
- Le fichier descripteur de detenteur n'est pas cree ; `nameAuthor` le remplace,
  sous reserve du point 6 du test de concurrence.

# NSoft Project Manager

Logiciel Windows simple de pilotage de projets pour une equipe utilisant un
dossier Proton Drive partage comme espace de donnees.

## Ce que fait ce logiciel

Application desktop Windows pour:

- gerer plusieurs projets en parallele
- affecter une tache a un ou plusieurs collaborateurs, et un projet a un ou plusieurs responsables
- pre-remplir la date de debut a la date du jour lors d'une creation
- reserver l'edition a un seul poste a la fois grace a un verrou partage
- creer des jalons
- gerer plusieurs dependances par tache avec une selection simple, sans touche `Ctrl`
- suivre les echeances et les blocages
- suivre l'avancement
- afficher un tableau de bord de pilotage avec retards, blocages, echeances et portefeuille actif
- faire defiler verticalement toute la page du tableau de bord sur les petits ecrans
- faire defiler horizontalement chaque tableau lorsque toutes les colonnes ne tiennent pas
- afficher un planning Gantt defilable avec libelles fixes, filtres et vue de toutes les dates
- afficher les liens entre les taches directement dans le Gantt
- afficher un agenda mensuel cliquable pour les indisponibilites et rendez-vous d'entreprise
- enregistrer clairement les modifications via un bouton d'action explicite dans chaque formulaire
- stocker les donnees dans un dossier partage choisi au premier lancement

## Stockage

Les donnees sont enregistrees dans le dossier partage choisi par l'utilisateur:

- `projects.csv`
- `tasks.csv`
- `employees.csv`
- `company_events.csv`
- `activity_log.csv`
- `meta.json`
- `edition.lock`

Les dates sont saisies et affichees au format `JJ/MM/YYYY`.

Le logiciel utilise un verrou local et des ecritures atomiques pour reduire les conflits.

Le chemin du dossier partage est memorise sur chaque PC dans la configuration locale.
Le bouton `Enregistrer` cree une sauvegarde dans le sous-dossier `sauvegardes_nsoft`
sans redemander le chemin.

## Verrou d'edition

Un fichier `edition.lock` place dans le dossier partage indique quel poste detient
le droit de modifier les donnees. Les autres postes restent en lecture seule.

- L'ouverture d'un formulaire prend le verrou automatiquement et le rend a la fermeture.
- Le bouton `Prendre la main` de la barre du haut conserve le verrou pour une session
  d'edition plus longue. Il devient `Liberer la main` une fois le verrou detenu.
- Quand un collegue detient le verrou, le bouton devient `Demander la main`. La demande
  parvient au detenteur une fois son formulaire ferme, dans les vingt secondes, et il peut
  liberer d'un clic.
- Un verrou dont le poste ne donne plus signe de vie pendant cinq minutes peut etre repris,
  apres confirmation.
- Le verrou est libere a la fermeture de l'application.

## Palier de version

Le fichier `meta.json` du dossier partage retient, dans la cle `min_app_version`, la version
la plus recente du logiciel qui a ouvert ce dossier.

- Des qu'un poste est mis a jour, il releve ce palier pour toute l'equipe.
- Un poste reste sur une version plus ancienne le lit et passe en lecture seule : le bandeau
  affiche la version attendue et toute modification est refusee. La consultation, elle, reste
  possible.
- Le palier est relu toutes les trente secondes : un poste en retard bascule en lecture seule
  sans avoir besoin de redemarrer.
- Le bouton `Verifier la version` relit le palier apres l'installation de la mise a jour.
- Si `meta.json` est illisible, le logiciel refuse aussi de modifier plutot que de supposer
  que le palier est libre. Attendez la fin de la synchronisation `Proton Drive`.

Ce mecanisme empeche un poste en retard d'ecrire dans un format qu'il ne sait plus produire,
par exemple en ramenant `EMP-1,EMP-2` a un seul collaborateur. Il ne protege que les postes
disposant deja de cette version : un poste anterieur a `0.3.0` ignore le palier, d'ou la
consigne de deployer sur tous les postes en meme temps.

## Limite importante

Ce mode de stockage est pratique pour un MVP et pour de petits volumes, mais il ne remplace pas un vrai serveur multi-utilisateur.

Si plusieurs postes modifient les memes fichiers exactement au meme moment, `Proton Drive` peut encore produire des conflits de synchronisation.

Le verrou d'edition est consultatif. `Proton Drive` synchronise un dossier avec un delai
et n'offre aucune primitive d'exclusion mutuelle : deux postes peuvent theoriquement prendre
le verrou dans la meme fenetre de synchronisation. Le logiciel verifie donc aussi, au moment
d'enregistrer, que la fiche n'a pas ete modifiee entre-temps, et refuse l'ecriture le cas
echeant.

Cette verification a deux limites qu'il faut connaitre :

- elle compare avec la **copie locale** du fichier `CSV`. Si un collegue enregistre a 10h05
  et que `Proton Drive` n'a pas encore livre le fichier sur votre poste, votre relecture a
  10h06 voit encore l'ancien horodatage : la verification passe et l'ecriture part quand
  meme. C'est un detecteur tardif, pas une barriere : il ne se declenche qu'une fois
  l'ecriture du collegue arrivee sur votre poste ;
- chaque enregistrement reecrit le fichier `CSV` **en entier**. Deux personnes qui modifient
  deux projets differents produisent donc deux versions completes divergentes du meme
  fichier, et c'est `Proton Drive` qui tranche au niveau du fichier. Une verification par
  fiche ne dit rien des autres lignes ainsi ecrasees.

C'est donc bien le verrou d'edition, respecte par toute l'equipe, qui protege les donnees au
quotidien. La verification a l'enregistrement n'est qu'un dernier signal d'alerte.

## Lancement

### En Python

```cmd
python main.py
```

### Build Windows

```cmd
build_project_manager.cmd
install_project_manager.cmd
```

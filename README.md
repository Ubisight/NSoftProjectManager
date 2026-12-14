# NSoft Project Manager

Logiciel Windows simple de pilotage de projets pour une equipe utilisant un
dossier Proton Drive partage comme espace de donnees.

## Ce que fait ce logiciel

Application desktop Windows pour:

- gerer plusieurs projets en parallele
- affecter une tache a un ou plusieurs collaborateurs, et un projet a un ou plusieurs responsables
- pre-remplir la date de debut a la date du jour lors d'une creation
- reserver l'edition a un seul poste a la fois grace a un verrou distant Proton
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
- suivre les sociétés, contacts, échanges et relances avec le bouton `CRM`

## CRM partagé

Synchronisez le dossier CRM complet avec Proton Drive. Au premier clic sur
`CRM`, choisissez le classeur `CRM_NSOFT.xlsx` et indiquez votre nom.
Le dossier voisin `Journal_CRM` contient l'identifiant du registre et les
saisies. Le chemin du classeur, l'identifiant et le nom de l'utilisateur sont
mémorisés sur le poste. La flèche à côté du bouton donne accès aux réglages.
La variable d'environnement facultative `NSOFT_CRM_REGISTRE` permet de limiter
l'application à l'UUID du registre de l'équipe.

Chaque enregistrement produit un fichier distinct dans le journal partagé.
Une fois la synchronisation terminée, les autres postes retrouvent les mêmes
relances. Le bouton `Vérifications` signale les saisies contradictoires ou les
éléments manquants. Saisissez les changements via le CRM et conservez le journal
avec le classeur lors des sauvegardes.

Un seul poste Windows équipé d'Excel consolide les saisies dans le classeur
pendant que Project Manager est ouvert. La configuration existante de ce poste
est conservée. Pour désigner le premier poste de consolidation, exécutez
depuis les sources la commande suivante avec le chemin du classeur existant
(onglets Sociétés, Contacts, Interactions et Actions, en-têtes en ligne 5).

```cmd
python -c "from crm_partage.publication import activer_publication; import sys; activer_publication(sys.argv[1])" "C:\chemin\CRM_NSOFT.xlsx"
```

## Stockage

Les donnees sont enregistrees dans le dossier partage choisi par l'utilisateur:

- `projects.csv`
- `tasks.csv`
- `employees.csv`
- `company_events.csv`
- `activity_log.csv`
- `meta.json`
- `edition.lock` (affichage du detenteur uniquement)

Les dates sont saisies et affichees au format `JJ/MM/YYYY`.

L'exclusion entre postes est assuree par un verrou distant Proton. Le verrou local
`msvcrt` et les ecritures atomiques ne protegent, eux, qu'un seul poste a la fois.

Le chemin du dossier partage est memorise sur chaque PC dans la configuration locale.
Le bouton `Enregistrer` cree une sauvegarde dans le sous-dossier `sauvegardes_nsoft`
sans redemander le chemin.

## Verrou d'edition

L'exclusion entre postes repose sur le CLI officiel `proton-drive`, livre avec
l'application. Elle ne repose **pas** sur un fichier du dossier synchronise :
deux postes peuvent creer ou modifier un tel fichier avant que la
synchronisation ne les departage, ce qui produisait les doublons constates.

- Un dossier distant `.nsoft-locks/edition` sert de verrou. Sa creation est
  atomique cote serveur : elle echoue si le nom existe deja.
- Avant chaque ecriture, l'application verifie en plus que sa copie locale est
  a jour, en comparant un jalon de generation publie sur Proton et une empreinte
  `sha256` de chaque `CSV`. Le verrou seul ne suffirait pas : la copie locale
  peut etre en retard de plusieurs minutes sur le serveur.
- Si les dernieres modifications d'un collegue ne sont pas encore arrivees,
  l'application attend, puis refuse d'enregistrer plutot que d'effacer leur
  travail.
- Sans verrou distant disponible (Proton injoignable, session expiree,
  `proton-drive.exe` absent), l'application passe en **lecture seule stricte**.
  Consultation, tableau de bord, `Gantt` et agenda restent accessibles.
- `edition.lock` subsiste dans le dossier partage, mais seulement pour afficher
  qui detient la main et transporter les demandes de reprise.
- Quand un collegue detient le verrou, l'application propose d'abord de lui
  `Demander la main`. Le deverrouillage force n'est propose qu'ensuite, pour le
  seul cas d'un poste arrete brutalement, et nomme le detenteur d'apres le
  serveur Proton.
- Le verrou est libere a la fermeture de l'application.

### Premier lancement

Chaque poste doit s'authentifier une fois aupres de Proton Drive : le
navigateur s'ouvre, et la session est ensuite conservee par le gestionnaire
d'identifiants Windows. L'application repere seule `proton-drive.exe` et
propose le dossier de verrous distant correspondant au dossier partage.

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
python -m pip install -r requirements.txt
python main.py
```

Les tests du CRM utilisent des registres temporaires.

```cmd
python -m unittest discover -s tests -v
```

### Build Windows

```cmd
build_project_manager.cmd
install_project_manager.cmd
```

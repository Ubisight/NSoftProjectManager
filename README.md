# NSoft Project Manager

Logiciel Windows simple de pilotage de projets pour une equipe utilisant un
dossier Proton Drive partage comme espace de donnees.

## Ce que fait ce logiciel

Application desktop Windows pour:

- gerer plusieurs projets en parallele
- affecter des taches aux collaborateurs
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

Les dates sont saisies et affichees au format `JJ/MM/YYYY`.

Le logiciel utilise un verrou local et des ecritures atomiques pour reduire les conflits.

Le chemin du dossier partage est memorise sur chaque PC dans la configuration locale.
Le bouton `Enregistrer` cree une sauvegarde dans le sous-dossier `sauvegardes_nsoft`
sans redemander le chemin.

## Limite importante

Ce mode de stockage est pratique pour un MVP et pour de petits volumes, mais il ne remplace pas un vrai serveur multi-utilisateur.

Si plusieurs postes modifient les memes fichiers exactement au meme moment, `Proton Drive` peut encore produire des conflits de synchronisation.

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

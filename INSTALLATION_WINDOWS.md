# Installation Windows

## Installation sur chaque PC

Copiez le dossier d'installation sur le PC puis lancez, depuis `CMD` :

```cmd
cd /d "C:\chemin\vers\Logiciel de suivi de projets"
install_project_manager.cmd
```

Le programme est copie dans :

```text
%LOCALAPPDATA%\NSoftProjectManager
```

Un raccourci `NSoft Project Manager` est cree sur le Bureau.

## Premier lancement

Au premier lancement, renseignez :

- le nom de l'entreprise
- le nom de l'utilisateur de ce PC
- le dossier de donnees partage monte par Proton Drive

Ce chemin est memorise dans :

```text
%APPDATA%\NSoftProjectManager\config.json
```

Il n'est donc demande qu'une seule fois sur chaque poste. Le bouton
`Configurer` permet de le modifier plus tard.

## Donnees partagees

Tous les PC doivent pointer vers le meme dossier Proton Drive partage. Les
fichiers CSV sont crees automatiquement. Le bouton `Enregistrer` produit une
copie de sauvegarde dans :

```text
<dossier partage>\sauvegardes_nsoft
```

## Mise a jour: tous les postes en meme temps

L'installation se fait poste par poste, mais la version `0.3.0` doit etre deployee sur
**tous** les PC de l'equipe avant que quiconque l'utilise. Un poste reste sur une version
plus ancienne provoque deux pertes silencieuses :

- il ignore completement le fichier `edition.lock` et ecrit sans tenir compte du verrou
  d'edition detenu par un collegue ;
- il ne connait qu'un seul responsable par projet et un seul assigne par tache : au premier
  enregistrement d'une fiche, il ramene `EMP-1,EMP-2` a une seule valeur, sans avertissement.

Apres installation, verifiez sur chaque poste la version affichee dans la barre de titre du
logiciel.

A partir de la version `0.3.0`, le logiciel se protege lui-meme : le dossier partage retient
la version la plus recente qui l'a ouvert, et un poste reste en arriere passe automatiquement
en lecture seule au lieu d'ecrire. Un poste anterieur a `0.3.0` ignore ce garde-fou, puisqu'il
ne le connait pas. La regle de deploiement groupe reste donc valable pour cette mise a jour.

## Reconstruction de l'executable

Uniquement sur le poste de developpement :

```cmd
cd /d "C:\chemin\vers\NSoftProjectManager"
build_project_manager.cmd
```

L'executable obtenu se trouve dans :

```text
dist\NSoftProjectManager.exe
```

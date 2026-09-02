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


## Proton Drive : ce que chaque utilisateur doit faire

`proton-drive.exe` est **livre avec l'application**. Aucune installation
separee n'est necessaire, et il ne faut pas le deplacer : il doit rester a cote
de `NSoftProjectManager.exe`.

Au premier lancement, chaque utilisateur se connecte une fois a Proton Drive :

1. l'application propose la connexion ;
2. le navigateur s'ouvre sur la page Proton ;
3. la session est ensuite conservee par le gestionnaire d'identifiants Windows.

L'application repere seule le dossier de verrous distant correspondant au
dossier partage, et demande une seule confirmation.

Cette connexion est a refaire si la session Proton expire ou est revoquee.
Tant qu'elle manque, l'application reste utilisable en lecture seule.

## Mise a jour groupee

La version `0.4.0` change la facon dont l'edition est protegee. Un poste reste
en `0.3.0` ecrirait sans verrou distant : il passe donc automatiquement en
lecture seule des qu'un poste a jour ouvre le dossier partage. Prevoyez de
mettre a jour tous les postes le meme jour.

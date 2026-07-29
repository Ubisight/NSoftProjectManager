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

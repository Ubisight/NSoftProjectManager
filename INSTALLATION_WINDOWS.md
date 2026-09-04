# Installation Windows

Trois dossiers differents interviennent. Ils portent des noms proches, d'ou la
confusion possible :

| Dossier | A quoi il sert | Qui le voit |
| --- | --- | --- |
| `C:\...\NSoftProjectManager` | Le code source, sur le poste de developpement | Vous seul |
| `dist\NSoftProjectManager` | **La livraison** : c'est ce dossier que l'on copie sur chaque PC | Vous, puis chaque utilisateur |
| `%LOCALAPPDATA%\NSoftProjectManager` | Ou l'installateur depose le programme sur le PC | Personne, en pratique |

---

# Partie 1 : sur le poste de developpement

A faire une fois par version, par vous.

## Construire la livraison

Placez `proton-drive.exe` a la racine du projet s'il n'y est pas deja
(telechargeable sur `proton.me/drive/download`), puis :

```cmd
cd /d "C:\chemin\vers\NSoftProjectManager"
build_project_manager.cmd
```

Vous obtenez le dossier de livraison :

```text
dist\NSoftProjectManager\
```

Il contient tout ce qui est necessaire :

- `NSoftProjectManager.exe` : le logiciel ;
- `proton-drive.exe` : le CLI Proton, indispensable au verrou d'edition ;
- `install_project_manager.cmd` : l'installateur ;
- un sous-dossier de bibliotheques cree par `PyInstaller` (`_internal`).

Copiez toujours le dossier **entier**. `NSoftProjectManager.exe` seul ne
fonctionne pas.

Si la construction signale que `proton-drive.exe` est introuvable, ne
distribuez pas la livraison : sans lui, le logiciel restera en lecture seule
sur tous les postes.

---

# Partie 2 : sur chaque PC de l'equipe

## Installer

Copiez le dossier `dist\NSoftProjectManager` entier sur le PC (cle USB, dossier
partage, peu importe), ouvrez-le, puis lancez `install_project_manager.cmd`
depuis `CMD` :

```cmd
cd /d "C:\chemin\ou\vous\avez\copie\NSoftProjectManager"
install_project_manager.cmd
```

Le programme est copie dans `%LOCALAPPDATA%\NSoftProjectManager` et un
raccourci `NSoft Project Manager` apparait sur le Bureau. Le dossier que vous
avez copie peut ensuite etre supprime.

`proton-drive.exe` doit rester a cote de `NSoftProjectManager.exe`. Ne le
deplacez pas : le logiciel le cherche la.

## Premier lancement

Renseignez :

- le nom de l'entreprise ;
- le nom de l'utilisateur de ce PC ;
- le dossier de donnees partage monte par Proton Drive.

Ces reponses sont memorisees dans `%APPDATA%\NSoftProjectManager\config.json`
et ne sont donc demandees qu'une fois. Le bouton `Configurer` permet de les
modifier plus tard.

## Se connecter a Proton Drive

Toujours au premier lancement, chaque utilisateur se connecte une fois :

1. le logiciel propose la connexion ;
2. le navigateur s'ouvre sur la page Proton ;
3. la session est ensuite conservee par le gestionnaire d'identifiants Windows.

Le logiciel repere seul le dossier de verrous distant correspondant au dossier
partage, et demande une seule confirmation.

Cette connexion est a refaire si la session Proton expire ou est revoquee. Tant
qu'elle manque, le logiciel reste utilisable, mais **en lecture seule** : sans
le verrou distant, deux postes pourraient ecrire en meme temps et Proton Drive
creerait des doublons.

## Donnees partagees

Tous les PC doivent pointer vers le meme dossier Proton Drive partage. Les
fichiers CSV y sont crees automatiquement. Le bouton `Enregistrer` produit une
copie de sauvegarde dans :

```text
<dossier partage>\sauvegardes_nsoft
```

---

# Deployer une mise a jour

Installez la nouvelle version sur **tous** les postes le meme jour, avant que
quiconque l'utilise.

Le dossier partage retient la version la plus recente qui l'a ouvert. Des qu'un
poste a jour l'ouvre, les postes restes en arriere passent automatiquement en
lecture seule au lieu d'ecrire. C'est une protection, pas une panne.

Ce que ferait un poste en retard sans ce garde-fou :

- **avant `0.4.0`** : il ecrirait sans prendre le verrou distant Proton, donc
  sans verifier que sa copie locale est a jour. C'est exactement ce qui
  produisait les doublons de fichiers ;
- **avant `0.3.0`** : il ne connaitrait qu'un seul responsable par projet et un
  seul assigne par tache, et ramenerait silencieusement `EMP-1,EMP-2` a une
  seule valeur au premier enregistrement. Ces versions ignorent aussi le
  garde-fou lui-meme, puisqu'elles ne le connaissent pas.

Apres installation, verifiez la version affichee dans la barre de titre de
chaque poste.

# Conception : date de debut par defaut, collaborateurs multiples, verrou d'edition

> **Obsolete sur le verrou.** Le verrou decrit ici a echoue en production :
> `edition.lock` vit dans un dossier synchronise et n'offre aucune exclusion
> mutuelle, et `expected_updated_at` compare a une copie locale potentiellement
> en retard alors que `_write_csv` reecrit chaque `CSV` en entier. Voir
> `2026-09-02-verrou-proton-cli-design.md`.

Date : 2026-07-30
Statut : valide par l'utilisateur

## Contexte

`NSoft Project Manager` est une application Tkinter Windows qui stocke ses donnees
dans des fichiers CSV places dans un dossier `Proton Drive` partage.

Architecture actuelle :

- `config.py` : configuration locale par poste (`%APPDATA%`), dossier partage, nom d'utilisateur.
- `storage.py` : `CsvRepository`, listes de colonnes, `FileLock` `msvcrt` de courte duree autour
  de chaque ecriture, ecriture atomique `tempfile` + `os.replace`, journal d'activite.
- `forms.py` : `RecordDialog` generique pilote par `field_specs`
  (`entry`, `combo`, `textarea`, `path`, `multiselect`), validations date / pourcentage / obligatoire.
- `app.py` : classe unique `ProjectManagerApp`, six onglets, `Gantt` dessine au `Canvas`,
  rafraichissement automatique toutes les 30 secondes.

Limite structurante : le `FileLock` `msvcrt` actuel est un verrou local. Il ne traverse pas les
machines, car `Proton Drive` synchronise un dossier et n'offre aucune primitive d'exclusion mutuelle.

## Perimetre

Trois fonctionnalites :

1. Date de debut pre-remplie a aujourd'hui pour les projets et les taches.
2. Plusieurs responsables sur un projet et plusieurs assignes sur une tache.
3. Verrou d'edition partage, avec prise et liberation automatiques, bouton manuel et garde-fou.

Hors perimetre, decide avec l'utilisateur : les taches non rattachees a un projet.
Chaque tache reste obligatoirement liee a un projet.

## Fonctionnalite 1 : date de debut par defaut

`_show_project_dialog` et `_show_task_dialog` placent la date du jour dans le dictionnaire
`initial_values`, avant la fusion `**(initial or {})`.

Consequences voulues :

- creation d'un projet, d'une tache ou d'un jalon : champ pre-rempli a aujourd'hui, modifiable et effacable ;
- modification d'une fiche existante : la valeur enregistree est conservee, y compris une date vide,
  puisque la ligne CSV contient toujours la cle `start_date`.

Correction associee : `add_milestone` passe `initial={"task_type": "Jalon"}`, ce qui rend `initial`
non vide et fait afficher `Enregistrer les modifications` sur une creation. Les constructeurs de
formulaires recoivent un parametre explicite `is_new` pour choisir le libelle du bouton.

## Fonctionnalite 2 : responsables et assignes multiples

### Modele de donnees

Aucune colonne nouvelle. `owner_id` (projets) et `assignee_id` (taches) contiennent une liste
d'identifiants separes par des virgules, par exemple `EMP-1,EMP-2`.

Une valeur unique existante se relit comme une liste d'un seul element : aucune migration des CSV
n'est necessaire. La colonne `dependency_task_ids` utilise deja ce format, le code reste homogene.

### Implementation

- `storage.py` : `split_ids(raw) -> list[str]` et `join_ids(ids) -> str`.
- `dashboard_metrics` : `my_open_tasks` teste l'appartenance de l'utilisateur courant a la liste
  des assignes, au lieu d'une egalite de nom.
- `forms.py` : inchange, le type `multiselect` existe deja et gere la selection sans `Ctrl`.
- `app.py` :
  - `owner_id` et `assignee_id` passent en `multiselect`, libelles `Responsables` et `Assignes` ;
  - un collaborateur inactif deja selectionne reste propose dans la liste, suffixe `(inactif)`,
    sinon un enregistrement le retirerait silencieusement ;
  - helper `_people_names(raw_ids)` pour l'affichage, `Camille, Leo`, tronque en `Camille +2`
    dans les libelles du `Gantt` ou la place est contrainte ;
  - les filtres `collaborateur` de l'onglet `Taches` et de l'onglet `Planning` passent d'une egalite
    a un test d'appartenance ;
  - en-tetes de colonnes mis a jour dans les tableaux concernes.

Points d'appel a reprendre dans `app.py` : lignes 928, 1035, 1058, 1116, 1135, 1252, 1534, 1612, 2449.

## Fonctionnalite 3 : verrou d'edition

### Mecanisme retenu

Verrou global consultatif, complete par un garde-fou optimiste.

Nouveau module `nsoft_project_manager/editlock.py`, pour ne pas alourdir `app.py`.

Fichier `edition.lock` dans le dossier partage, au format `JSON` :

```json
{
  "holder_user": "Marie",
  "holder_host": "PC-MARIE",
  "claim_id": "…",
  "mode": "auto",
  "acquired_at": "2026-07-30 14:32:10",
  "heartbeat": "2026-07-30 14:35:50",
  "requests": [{"user": "Luc", "host": "PC-LUC", "at": "2026-07-30 14:35:12"}]
}
```

Toute ecriture de ce fichier passe par le `FileLock` `msvcrt` et le remplacement atomique deja en place.

Classe `EditLock` : `read_state`, `acquire(mode)`, `release`, `beat`, `request`, `clear_requests`,
`is_held_by_me`, `is_stale`.

Identite du detenteur : `config.user_name` et le nom du poste. Un `claim_id` `uuid` distingue deux
prises successives du meme utilisateur.

### Prise et liberation automatiques

Chaque action `add_*`, `edit_*` et `delete_*` traverse un point d'entree unique qui :

- si le verrou est libre : le prend en mode `auto`, ouvre le formulaire, le libere a l'enregistrement
  ou a l'annulation ;
- s'il est detenu par un autre poste et vivant : affiche
  `Edition en cours par Marie (PC-MARIE) depuis 14:32`, propose `Demander la main`, annule l'action ;
- s'il est detenu mais que le `heartbeat` date de plus de cinq minutes : propose la reprise, en nommant
  l'ancien detenteur.

Un verrou pris manuellement n'est pas libere a la fermeture d'un formulaire.

### Bouton manuel et bandeau d'etat

Bandeau permanent sous l'en-tete indiquant qui detient le verrou, et bouton a trois etats dans la
barre du haut :

- verrou libre : `Prendre la main`, prise en mode `manuel`, persistante ;
- verrou detenu par l'utilisateur : `Liberer la main`, avec affichage des demandes en attente ;
- verrou detenu par un autre : `Demander la main`, et `Reprendre la main` si le verrou est perime.

Le detenteur voit, lors du rafraichissement automatique de 30 secondes, la boite
`Luc demande la main, liberer maintenant ?`.

`heartbeat` toutes les 20 secondes par un `root.after` dedie. Liberation a la fermeture de
l'application via `WM_DELETE_WINDOW`.

### Garde-fou contre la latence de synchronisation

Deux postes peuvent prendre le verrou dans la meme fenetre de synchronisation `Proton Drive`.
Deux verifications supplementaires au moment d'enregistrer :

1. Dans le `on_validate` du `RecordDialog`, qui garde la boite ouverte et la saisie affichee quand
   une `ValueError` est levee : relecture de `edition.lock` et comparaison de l'`updated_at` de la
   fiche.
   - verrou passe a quelqu'un d'autre : la reprise de main est proposee **dans le formulaire**
     (la boite est modale, la barre du haut est inaccessible) ; si elle est refusee ou impossible,
     refus d'enregistrer, formulaire toujours ouvert ;
   - `updated_at` different de celui charge : `Fiche modifiee par Marie entre-temps, actualisez`.
2. Dans `CsvRepository`, parametre `expected_updated_at` sur `upsert_project`, `upsert_task`,
   `upsert_employee`, `upsert_event` et sur les quatre `delete_*` (la suppression est l'operation
   la moins rattrapable, et `delete_project` supprime aussi toutes les taches du projet). Une
   `ConflictError` est levee **a l'interieur** du bloc `locked()`, seul endroit ou la comparaison
   est fiable. `app.py` la rattrape, affiche le message et declenche `refresh_all`.

La verification 1 couvre le cas courant en gardant la saisie ; la verification 2 est un dernier
filet.

Ce que ce filet ne fait pas, et qu'il faut lire avant de s'y fier :

- il compare avec la **copie locale** du `CSV`. Si A enregistre a 10h05 et que `Proton Drive`
  n'a pas encore livre le fichier a B, la relecture de B a 10h06 voit encore l'ancien
  `updated_at` : la comparaison passe et l'ecriture part. C'est un detecteur tardif, qui ne se
  declenche qu'une fois l'ecriture du pair synchronisee localement, pas une garde ;
- `_write_csv` reecrit le fichier **entier**. Deux personnes editant deux projets differents
  produisent deux versions completes divergentes du meme fichier ; la resolution se fait alors
  au niveau fichier par `Proton Drive`. Une verification par fiche n'a rien a dire des autres
  lignes ecrasees.

La protection reelle de l'equipe est le verrou d'edition consultatif, respecte par tous les
postes. Le controle `expected_updated_at` ne fait que signaler les collisions residuelles.

### Limite assumee

Ce verrou est consultatif. `Proton Drive` synchronise un dossier avec un delai, il ne fournit pas
d'exclusion mutuelle. Le garde-fou `updated_at` rattrape les collisions residuelles mais ne les
empeche pas. Cette limite est documentee dans le `README`.

## Tests

- `smoke_test_core.py`, sans `Tkinter` : `split_ids` et `join_ids`, cycle complet du verrou,
  reprise apres expiration du `heartbeat`, conflit `updated_at` levant `ConflictError`.
- `smoke_test_ui.py` etendu : `multiselect` des responsables et des assignes, presence du bandeau et
  des trois etats du bouton de verrou.

## Fichiers touches

| Fichier | Nature |
| --- | --- |
| `nsoft_project_manager/editlock.py` | nouveau |
| `nsoft_project_manager/storage.py` | `split_ids`, `join_ids`, `ConflictError`, `expected_updated_at`, `my_open_tasks` |
| `nsoft_project_manager/app.py` | formulaires, affichages, filtres, bandeau et bouton de verrou, point d'entree d'edition |
| `smoke_test_core.py` | nouveau |
| `smoke_test_ui.py` | extension |
| `README.md` | verrou d'edition et limite assumee |

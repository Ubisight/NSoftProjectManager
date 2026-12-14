"""Bouton CRM natif pour l'édition Windows de NSOFT Project Manager."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from uuid import UUID

from nsoft_project_manager.app import ProjectManagerApp
from nsoft_project_manager.config import CONFIG_DIR

from crm_partage import store
from crm_partage.publication import demarrer_publication
from crm_partage.ui import open_crm


CLASSEUR = "CRM_NSOFT.xlsx"
REGISTRE = os.environ.get("NSOFT_CRM_REGISTRE")
PROFIL = CONFIG_DIR / "crm-connexion.json"


def lire_profil():
    try:
        valeurs = json.loads(PROFIL.read_text(encoding="utf-8-sig"))
        return valeurs if isinstance(valeurs, dict) else {}
    except (OSError, ValueError):
        return {}


def enregistrer_profil(path, auteur):
    registre = verifier_registre(path)
    if store.load_state(path)["registry_id"] != registre:
        raise ValueError("Le classeur ne correspond pas à son journal partagé.")
    PROFIL.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=PROFIL.parent, delete=False) as stream:
        temp = Path(stream.name)
        json.dump({"classeur": str(path), "auteur": auteur, "registry_id": registre},
                  stream, ensure_ascii=False, indent=2)
    try:
        os.replace(temp, PROFIL)
    finally:
        temp.unlink(missing_ok=True)


def proposer_classeur(profil, dossier_projets):
    if chemin := profil.get("classeur"):
        return Path(chemin)
    if dossier_projets:
        dossier = Path(dossier_projets)
        for base in (dossier, dossier.parent):
            for relatif in (Path("Administratif_IA/CRM"), Path("CRM"), Path()):
                candidat = base / relatif / CLASSEUR
                if candidat.is_file():
                    return candidat
    return None


def verifier_registre(chemin, attendu=None):
    if not chemin or chemin.name.casefold() != CLASSEUR.casefold() or not chemin.is_file():
        raise ValueError(f"Choisissez le classeur {CLASSEUR} du dossier CRM partagé dans Proton Drive.")
    try:
        valeur = UUID((chemin.parent / store.JOURNAL / store.MARKER).read_text(encoding="ascii").strip())
    except (OSError, ValueError) as exc:
        raise ValueError("Le journal du CRM est indisponible. Synchronisez le dossier CRM entier dans Proton Drive.") from exc
    if any(identifiant and str(valeur) != identifiant for identifiant in (REGISTRE, attendu)):
        raise ValueError("Ce classeur appartient à un autre registre. Sélectionnez le CRM partagé de NSOFT.")
    return str(valeur)


class GestionnaireCRM(ProjectManagerApp):
    def __init__(self, root):
        self._fenetre_crm = None
        super().__init__(root)
        self.root.after_idle(self._demarrer_publication_connue)

    def _build_shell(self):
        super()._build_shell()
        groupe = ttk.Frame(self.lock_button.master)
        groupe.pack(side="right", padx=(6, 0))
        self.bouton_crm = ttk.Button(groupe, text="CRM", width=5, command=self.ouvrir_crm)
        self.bouton_crm.pack(side="left")
        reglages = ttk.Menubutton(groupe, text="▾", width=2)
        menu = tk.Menu(reglages, tearoff=False)
        menu.add_command(label="Configurer le CRM de ce poste…", command=self.configurer_crm)
        reglages.configure(menu=menu)
        reglages.pack(side="left")

    def _demarrer_publication_connue(self):
        profil = lire_profil()
        chemin = proposer_classeur(profil, self.config.shared_data_folder)
        try:
            verifier_registre(chemin, profil.get("registry_id"))
        except ValueError:
            return
        demarrer_publication(self.root, chemin)

    def configurer_crm(self):
        if self._fenetre_crm is not None and self._fenetre_crm.winfo_exists():
            messagebox.showinfo("Configuration CRM", "Fermez la fenêtre CRM pour modifier les réglages de ce poste.", parent=self.root)
            return False
        profil = lire_profil()
        chemin = proposer_classeur(profil, self.config.shared_data_folder)
        fenetre = tk.Toplevel(self.root)
        fenetre.title("Connexion au CRM NSOFT")
        fenetre.transient(self.root)
        cadre = ttk.Frame(fenetre, padding=18)
        cadre.pack(fill="both", expand=True)
        cadre.columnconfigure(0, weight=1)
        ttk.Label(cadre, text="Classeur du dossier CRM partagé dans Proton Drive").grid(row=0, column=0, columnspan=2, sticky="w")
        fichier = tk.StringVar(fenetre, value=str(chemin) if chemin else "")
        ttk.Entry(cadre, textvariable=fichier, width=68).grid(row=1, column=0, sticky="ew", pady=(4, 13))

        def parcourir():
            dossier = Path(fichier.get()).parent if fichier.get() else Path(self.config.shared_data_folder or Path.home())
            choix = filedialog.askopenfilename(parent=fenetre, title=f"Choisir {CLASSEUR}",
                                               initialdir=dossier, filetypes=[("CRM NSOFT", CLASSEUR)])
            if choix:
                fichier.set(choix)

        ttk.Button(cadre, text="Parcourir…", command=parcourir).grid(row=1, column=1, padx=(8, 0), pady=(4, 13))
        ttk.Label(cadre, text="Nom à inscrire sur vos échanges et vos relances").grid(row=2, column=0, sticky="w")
        auteur = tk.StringVar(fenetre, value=profil.get("auteur") or self.config.user_name)
        ttk.Entry(cadre, textvariable=auteur).grid(row=3, column=0, sticky="w", pady=(4, 12))
        succes = False

        def valider():
            nonlocal succes
            nom = auteur.get().strip()
            try:
                if not nom:
                    raise ValueError("Renseignez le nom de la personne qui saisit sur ce poste.")
                selection = Path(fichier.get().strip()).resolve()
                enregistrer_profil(selection, nom)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Connexion au CRM", str(exc), parent=fenetre)
                return
            succes = True
            fenetre.destroy()

        boutons = ttk.Frame(cadre)
        boutons.grid(row=4, column=0, columnspan=2, sticky="e")
        ttk.Button(boutons, text="Annuler", command=fenetre.destroy).pack(side="left", padx=6)
        ttk.Button(boutons, text="Enregistrer", command=valider).pack(side="left")
        fenetre.bind("<Escape>", lambda _e: fenetre.destroy())
        fenetre.bind("<Return>", lambda _e: valider())
        fenetre.grab_set()
        self.root.wait_window(fenetre)
        return succes

    def ouvrir_crm(self):
        if self._fenetre_crm is not None and self._fenetre_crm.winfo_exists():
            self._fenetre_crm.deiconify()
            self._fenetre_crm.lift()
            return
        profil = lire_profil()
        chemin = proposer_classeur(profil, self.config.shared_data_folder)
        try:
            verifier_registre(chemin, profil.get("registry_id"))
            pret = bool(profil.get("auteur"))
        except ValueError:
            pret = False
        if not pret:
            if not self.configurer_crm():
                return
            profil = lire_profil()
            chemin = proposer_classeur(profil, self.config.shared_data_folder)
        try:
            registre = verifier_registre(chemin, profil.get("registry_id"))
            # Les profils antérieurs à cette version ne mémorisaient que le chemin et l'auteur.
            if not profil.get("registry_id"):
                enregistrer_profil(chemin, profil["auteur"])
            pulse = demarrer_publication(self.root, chemin)
            self._fenetre_crm = open_crm(self.root, chemin, profil["auteur"], on_change=pulse,
                                         registry_id=registre)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Ouverture du CRM", str(exc), parent=self.root)


def launch():
    if sys.argv[1:2] == ["--verifier-connexion"]:
        # Contrôle de l'installateur. Aucun Tk, aucune écriture dans le registre.
        try:
            chemin = Path(sys.argv[2])
            registre = verifier_registre(chemin, lire_profil().get("registry_id"))
            etat = store.load_state(chemin)
            if etat["registry_id"] != registre:
                raise ValueError("Registre inattendu.")
        except (IndexError, ValueError, OSError):
            sys.exit(2)
    else:
        racine = tk.Tk()
        GestionnaireCRM(racine)
        racine.mainloop()


if __name__ == "__main__":
    launch()

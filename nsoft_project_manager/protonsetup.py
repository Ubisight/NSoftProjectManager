from __future__ import annotations

from .protoncli import ProtonCli, node_name
from .protonlock import LOCK_DIR_NAME


# Le meme dossier partage apparait sous des racines differentes selon que le
# compte en est proprietaire ou invite : le chemin distant ne peut donc pas
# etre deduit du chemin Windows.
PROTON_ROOTS = ("/my-files", "/shared-with-me")


def discover_lock_dir(cli: ProtonCli, shared_folder_name: str) -> list[str]:
    """Chemins distants candidats pour le dossier de verrous, meilleur en tete.

    Un nom identique passe avant une correspondance partielle. La liste vide
    signifie qu'il faudra demander le chemin a l'utilisateur.
    """
    target = (shared_folder_name or "").strip().casefold()
    if not target:
        return []
    exact: list[str] = []
    partial: list[str] = []
    for root in PROTON_ROOTS:
        listed = cli.list_nodes(root)
        if not listed.ok:
            continue
        for node in listed.nodes():
            if node.get("type") != "folder":
                continue
            name = node_name(node)
            if not name:
                continue
            path = f"{root}/{name}/{LOCK_DIR_NAME}"
            if name.casefold() == target:
                exact.append(path)
            elif target in name.casefold():
                partial.append(path)
    return exact + partial

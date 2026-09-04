import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path


APP_NAME = "NSoft Project Manager"
APP_DIR = "NSoftProjectManager"
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP_DIR
CONFIG_FILE = CONFIG_DIR / "config.json"


@dataclass
class AppConfig:
    shared_data_folder: str = ""
    user_name: str = ""
    company_name: str = "NSoft"
    # Verrou distant Proton. Le chemin distant ne peut pas etre deduit du
    # chemin Windows : le meme dossier partage apparait sous /shared-by-me
    # pour son proprietaire et sous /shared-with-me pour un invite.
    proton_cli_path: str = ""
    proton_remote_lock_dir: str = ""
    collaboration_enabled: bool = False


def ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)


def load_config() -> AppConfig:
    if not CONFIG_FILE.exists():
        return AppConfig()

    try:
        payload = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return AppConfig()

    return AppConfig(
        shared_data_folder=payload.get("shared_data_folder", ""),
        user_name=payload.get("user_name", ""),
        company_name=payload.get("company_name", "NSoft"),
        proton_cli_path=payload.get("proton_cli_path", ""),
        proton_remote_lock_dir=payload.get("proton_remote_lock_dir", ""),
        collaboration_enabled=bool(payload.get("collaboration_enabled", False)),
    )


def save_config(config: AppConfig) -> None:
    ensure_config_dir()
    CONFIG_FILE.write_text(
        json.dumps(asdict(config), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

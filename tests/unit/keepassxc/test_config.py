"""Configuration de `linuxtools.keepassxc` : lecture et validation du TOML."""

from collections.abc import Callable
from pathlib import Path

import pytest

from linuxtools.keepassxc.config import KeePassXCConfig, load_config
from linuxtools.keepassxc.exceptions import KeePassXCError

EcrireConfig = Callable[[str], Path]


@pytest.fixture
def ecrire_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> EcrireConfig:
    """Écrit le TOML sous un XDG_CONFIG_HOME jetable et le rend."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))

    def ecrire(contenu: str) -> Path:
        chemin = tmp_path / "cfg" / "keepassxc-tools" / "keepassxc.toml"
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(contenu, encoding="utf-8")
        return chemin

    return ecrire


@pytest.fixture
def fichiers(tmp_path: Path) -> Path:
    """Crée une base, un fichier-clé et un fichier de mot de passe factices."""
    for nom in ("base.kdbx", "cle.keyx", "mdp.txt"):
        (tmp_path / nom).write_bytes(b"x")
    return tmp_path


def test_load_config_nominale(ecrire_config: EcrireConfig, fichiers: Path) -> None:
    ecrire_config(
        f'database = "{fichiers}/base.kdbx"\n'
        f'key_file = "{fichiers}/cle.keyx"\n'
        f'password_file = "{fichiers}/mdp.txt"\n'
        "clipboard_delay = 30\n"
    )

    config = load_config()

    assert config == KeePassXCConfig(
        database=fichiers / "base.kdbx",
        key_file=fichiers / "cle.keyx",
        password_file=fichiers / "mdp.txt",
        clipboard_delay=30,
    )


def test_load_config_defauts_et_tilde(
    ecrire_config: EcrireConfig, fichiers: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(fichiers))
    ecrire_config('database = "~/base.kdbx"\nkey_file = "~/cle.keyx"\n')

    config = load_config()

    assert config.database == fichiers / "base.kdbx"
    assert config.password_file is None
    assert config.clipboard_delay == 10


def test_load_config_cle_inconnue_refusee(
    ecrire_config: EcrireConfig, fichiers: Path
) -> None:
    ecrire_config(
        f'database = "{fichiers}/base.kdbx"\nkey_file = "{fichiers}/cle.keyx"\n'
        'password = "en clair"\n'
    )

    with pytest.raises(KeePassXCError, match="password"):
        load_config()


def test_load_config_sans_identifiant_refusee(
    ecrire_config: EcrireConfig, fichiers: Path
) -> None:
    ecrire_config(f'database = "{fichiers}/base.kdbx"\n')

    with pytest.raises(KeePassXCError, match="key_file"):
        load_config()


@pytest.mark.parametrize("delai", [0, -1])
def test_load_config_refuse_delai_nul(
    ecrire_config: EcrireConfig, fichiers: Path, delai: int
) -> None:
    ecrire_config(
        f'database = "{fichiers}/base.kdbx"\nkey_file = "{fichiers}/cle.keyx"\n'
        f"clipboard_delay = {delai}\n"
    )

    with pytest.raises(KeePassXCError, match="clipboard_delay"):
        load_config()


@pytest.mark.parametrize("delai", ["301", '"10"', "true", "1.5"])
def test_load_config_refuse_delai_hors_borne(
    ecrire_config: EcrireConfig, fichiers: Path, delai: str
) -> None:
    ecrire_config(
        f'database = "{fichiers}/base.kdbx"\nkey_file = "{fichiers}/cle.keyx"\n'
        f"clipboard_delay = {delai}\n"
    )

    with pytest.raises(KeePassXCError, match="clipboard_delay"):
        load_config()


def test_load_config_boucle_de_liens(
    ecrire_config: EcrireConfig, fichiers: Path
) -> None:
    (fichiers / "a").symlink_to(fichiers / "b")
    (fichiers / "b").symlink_to(fichiers / "a")
    ecrire_config(f'database = "{fichiers}/base.kdbx"\nkey_file = "{fichiers}/a"\n')

    with pytest.raises(KeePassXCError, match="key_file"):
        load_config()


@pytest.mark.parametrize(
    "ligne", ["database = 3", 'database = "relatif.kdbx"', 'database = "/absent.kdbx"']
)
def test_load_config_chemin_invalide_refuse(
    ecrire_config: EcrireConfig, fichiers: Path, ligne: str
) -> None:
    ecrire_config(f'{ligne}\nkey_file = "{fichiers}/cle.keyx"\n')

    with pytest.raises(KeePassXCError, match="database"):
        load_config()


def test_load_config_sans_database_refusee(
    ecrire_config: EcrireConfig, fichiers: Path
) -> None:
    ecrire_config(f'key_file = "{fichiers}/cle.keyx"\n')

    with pytest.raises(KeePassXCError, match="database"):
        load_config()


def test_load_config_introuvable_cite_l_exemple(
    ecrire_config: EcrireConfig,
) -> None:
    del ecrire_config  # seul XDG_CONFIG_HOME jetable importe : aucun fichier écrit

    with pytest.raises(KeePassXCError, match=r"keepassxc\.example\.toml"):
        load_config()


@pytest.mark.parametrize("contenu", [b"= pas du toml", b"\xff\xfe"])
def test_load_config_illisible_refuse(
    ecrire_config: EcrireConfig, contenu: bytes
) -> None:
    ecrire_config("").write_bytes(contenu)

    with pytest.raises(KeePassXCError, match=r"keepassxc\.toml"):
        load_config()


def test_load_config_base_a_creer_accepte_une_base_absente(
    ecrire_config: EcrireConfig, fichiers: Path
) -> None:
    ecrire_config(
        f'database = "{fichiers}/neuve.kdbx"\nkey_file = "{fichiers}/cle.keyx"\n'
    )

    config = load_config(database_must_exist=False)

    assert config.database == fichiers / "neuve.kdbx"
    with pytest.raises(KeePassXCError, match="database"):
        load_config()


def test_load_config_base_a_creer_suit_le_lien_du_dossier_parent(
    ecrire_config: EcrireConfig, fichiers: Path, tmp_path: Path
) -> None:
    reel = tmp_path / "reel"
    reel.mkdir()
    (tmp_path / "lien").symlink_to(reel)
    ecrire_config(
        f'database = "{tmp_path}/lien/neuve.kdbx"\nkey_file = "{fichiers}/cle.keyx"\n'
    )

    config = load_config(database_must_exist=False)

    assert config.database == reel.resolve() / "neuve.kdbx"


def test_load_config_base_a_creer_refuse_un_dossier_parent_absent(
    ecrire_config: EcrireConfig, fichiers: Path, tmp_path: Path
) -> None:
    ecrire_config(
        f'database = "{tmp_path}/absent/neuve.kdbx"\nkey_file = "{fichiers}/cle.keyx"\n'
    )

    with pytest.raises(KeePassXCError, match="database"):
        load_config(database_must_exist=False)


def test_load_config_absent_ok_accepte_fichier_absent(
    ecrire_config: EcrireConfig, fichiers: Path
) -> None:
    ecrire_config(
        f'database = "{fichiers}/base.kdbx"\n'
        f'key_file = "{fichiers}/neuve.keyx"\n'
        f'password_file = "{fichiers}/neuf.txt"\n'
    )

    config = load_config(absent_ok=frozenset({"key_file", "password_file"}))

    assert config.key_file == fichiers / "neuve.keyx"
    assert config.password_file == fichiers / "neuf.txt"


def test_load_config_absent_ok_exige_le_dossier_parent(
    ecrire_config: EcrireConfig, fichiers: Path, tmp_path: Path
) -> None:
    ecrire_config(
        f'database = "{fichiers}/base.kdbx"\nkey_file = "{tmp_path}/absent/cle.keyx"\n'
    )

    with pytest.raises(KeePassXCError, match="key_file"):
        load_config(absent_ok=frozenset({"key_file"}))


def test_load_config_sans_absent_ok_refuse_fichier_absent(
    ecrire_config: EcrireConfig, fichiers: Path
) -> None:
    ecrire_config(
        f'database = "{fichiers}/base.kdbx"\nkey_file = "{fichiers}/neuve.keyx"\n'
    )

    with pytest.raises(KeePassXCError, match="key_file"):
        load_config()


def test_load_config_absent_ok_ne_touche_que_les_cles_nommees(
    ecrire_config: EcrireConfig, fichiers: Path
) -> None:
    ecrire_config(
        f'database = "{fichiers}/base.kdbx"\n'
        f'key_file = "{fichiers}/neuve.keyx"\n'
        f'password_file = "{fichiers}/neuf.txt"\n'
    )

    with pytest.raises(KeePassXCError, match="password_file"):
        load_config(absent_ok=frozenset({"key_file"}))

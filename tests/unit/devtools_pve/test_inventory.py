"""Tests de ``linuxtools.devtools.pve.inventory``."""

from __future__ import annotations

from pathlib import Path

import pytest

from linuxtools.devtools.pve.inventory import (
    Installation,
    Inventory,
    InventoryError,
    Simulation,
    load,
)

_NOMINAL = """\
host = "proxmox"

[[installation]]
name = "scannethome"
venv = "/opt/scannethome/venv"
repo = "scanNetHome"
package = "scannethome"
extras = []
bin = "scannethome"
units = ["scannethome", "sentinel"]

[[installation.simulations]]
unit = "sentinel"
args = ["--config", "/etc/x/network.toml", "sentinel"]
env_files = ["/etc/x/env", "-/etc/x/optionnel"]
codes = [0, 2]

[[installation.simulations]]
unit = "scannethome"
args = ["reservations"]

[[installation]]
name = "keepass-tools"
venv = "/opt/keepass-tools/venv"
repo = "linuxtools"
package = "linuxtools"
extras = ["keepass"]
bin = "linuxtools-keepassxc"
units = []
"""


def _ecrire(tmp_path: Path, texte: str) -> Path:
    chemin = tmp_path / "outils-pve.toml"
    chemin.write_text(texte, encoding="utf-8")
    return chemin


def test_load_rend_les_installations_dans_l_ordre_du_fichier(tmp_path: Path) -> None:
    inventaire = load(_ecrire(tmp_path, _NOMINAL))

    assert inventaire == Inventory(
        host="proxmox",
        installations=(
            Installation(
                name="scannethome",
                venv=Path("/opt/scannethome/venv"),
                repo="scanNetHome",
                package="scannethome",
                extras=(),
                bin="scannethome",
                units=("scannethome", "sentinel"),
                simulations=(
                    Simulation(
                        unit="sentinel",
                        args=("--config", "/etc/x/network.toml", "sentinel"),
                        env_files=("/etc/x/env", "-/etc/x/optionnel"),
                        codes=frozenset({0, 2}),
                    ),
                    Simulation(unit="scannethome", args=("reservations",)),
                ),
            ),
            Installation(
                name="keepass-tools",
                venv=Path("/opt/keepass-tools/venv"),
                repo="linuxtools",
                package="linuxtools",
                extras=("keepass",),
                bin="linuxtools-keepassxc",
                units=(),
                simulations=(),
            ),
        ),
    )


@pytest.mark.parametrize(
    "contenu",
    [None, b"host = [\n", b"\xff\xfe"],
    ids=["absent", "toml_invalide", "non_utf8"],
)
def test_load_refuse_un_fichier_illisible(
    tmp_path: Path, contenu: bytes | None
) -> None:
    chemin = tmp_path / "outils-pve.toml"
    if contenu is not None:
        chemin.write_bytes(contenu)

    with pytest.raises(InventoryError, match="illisible"):
        load(chemin)


def _modifie(tmp_path: Path, ancien: str, nouveau: str) -> Path:
    """Inventaire nominal avec une seule substitution."""
    assert ancien in _NOMINAL
    return _ecrire(tmp_path, _NOMINAL.replace(ancien, nouveau, 1))


@pytest.mark.parametrize(
    ("ancien", "nouveau", "motif"),
    [
        ('host = "proxmox"', 'host = "proxmox"\nport = 22', "clé inconnue : port"),
        ('bin = "scannethome"', 'bin = "scannethome"\nshell = 1', "inconnue : shell"),
        ("codes = [0, 2]", "codes = [0, 2]\ncode = 1", "clé inconnue : code"),
        ('host = "proxmox"', "", "clé absente : host"),
        ('repo = "scanNetHome"\n', "", "clé absente : repo"),
        ("units = []\n", "", "clé absente : units"),
        ('args = ["reservations"]\n', "", "clé absente : args"),
        ('repo = "scanNetHome"', "repo = 3", "repo"),
        ("extras = []", 'extras = "keepass"', "extras"),
        ('units = ["scannethome", "sentinel"]', "units = [1]", "units"),
        ('args = ["reservations"]', 'args = "reservations"', "args"),
        ('env_files = ["/etc/x/env", "-/etc/x/optionnel"]', "env_files = 1", "env_f"),
        ("codes = [0, 2]", "codes = []", "codes"),
        ("codes = [0, 2]", "codes = [true]", "codes"),
        ("codes = [0, 2]", "codes = [256]", "codes"),
        ("codes = [0, 2]", 'codes = ["0"]', "codes"),
        ("codes = [0, 2]", "codes = 0", "codes"),
    ],
)
def test_load_refuse_un_ecart_au_schema(
    tmp_path: Path, ancien: str, nouveau: str, motif: str
) -> None:
    with pytest.raises(InventoryError, match=motif):
        load(_modifie(tmp_path, ancien, nouveau))


_SANS_SIMULATION = _NOMINAL.partition("[[installation.simulations]]")[0]


@pytest.mark.parametrize(
    "texte",
    [
        'host = "proxmox"\n',
        'host = "proxmox"\ninstallation = []\n',
        'host = "proxmox"\ninstallation = 1\n',
        'host = "proxmox"\ninstallation = [1]\n',
        _SANS_SIMULATION + "simulations = 1\n",
        _SANS_SIMULATION + "simulations = [1]\n",
    ],
    ids=["absente", "vide", "entier", "pas_une_table", "sim_entier", "sim_pas_table"],
)
def test_load_refuse_une_structure_inattendue(tmp_path: Path, texte: str) -> None:
    with pytest.raises(InventoryError, match=r"installation|simulations"):
        load(_ecrire(tmp_path, texte))


_CHAMPS_NOMMES = [
    ('host = "proxmox"', 'host = "{}"'),
    ('name = "scannethome"', 'name = "{}"'),
    ('repo = "scanNetHome"', 'repo = "{}"'),
    ('package = "scannethome"', 'package = "{}"'),
    ('bin = "scannethome"', 'bin = "{}"'),
    ("extras = []", 'extras = ["{}"]'),
    ('units = ["scannethome", "sentinel"]', 'units = ["sentinel", "{}"]'),
]


@pytest.mark.parametrize(("ancien", "gabarit"), _CHAMPS_NOMMES)
@pytest.mark.parametrize(
    "valeur",
    ["", "a b", "-rf", "--index-url=x", ".cache", "a/b", "a;b", "a@b", "a\\n", "é"],
)
def test_load_refuse_un_nom_hors_format(
    tmp_path: Path, ancien: str, gabarit: str, valeur: str
) -> None:
    with pytest.raises(InventoryError, match="nom refusé"):
        load(_modifie(tmp_path, ancien, gabarit.format(valeur)))


@pytest.mark.parametrize(
    "venv",
    [
        "opt/scannethome/venv",
        "/srv/scannethome/venv",
        "/optx/venv",
        "/opt",
        "/opt/",
        "/opt/../etc",
        "/opt/a/../../etc",
        "/opt/a..b",
        "/opt/a/./venv",
        "/opt//venv",
        "/opt/a/venv/",
        "/opt/a b",
        "/opt/-rf",
    ],
)
def test_load_refuse_un_venv_hors_de_opt(tmp_path: Path, venv: str) -> None:
    with pytest.raises(InventoryError, match="venv : chemin refusé"):
        load(_modifie(tmp_path, "/opt/scannethome/venv", venv))


@pytest.mark.parametrize(
    "chemin",
    ["etc/env", "-etc/env", "--/etc/env", "/etc/../env", "/etc/a b", "/etc/*", ""],
)
def test_load_refuse_un_fichier_d_environnement_douteux(
    tmp_path: Path, chemin: str
) -> None:
    with pytest.raises(InventoryError, match="chemin refusé"):
        load(_modifie(tmp_path, '"/etc/x/env"', f'"{chemin}"'))


@pytest.mark.parametrize(
    "option",
    [
        "--apply",
        "--notify",
        "--apply=oui",
        "--notify=1",
        # abréviations qu'argparse accepterait à la place de l'option entière
        "--app",
        "--a",
        "--not=1",
    ],
)
def test_load_refuse_apply_dans_une_simulation(tmp_path: Path, option: str) -> None:
    texte = _modifie(tmp_path, '["reservations"]', f'["reservations", "{option}"]')

    with pytest.raises(InventoryError, match="option à effet"):
        load(texte)


@pytest.mark.parametrize("option", ["--", "--all", "--no-color", "--config=/a"])
def test_load_admet_une_option_sans_effet(tmp_path: Path, option: str) -> None:
    chemin = _modifie(tmp_path, '["reservations"]', f'["reservations", "{option}"]')

    simulation = load(chemin).installations[0].simulations[1]

    assert simulation.args == ("reservations", option)


@pytest.mark.parametrize(
    ("ancien", "nouveau", "motif"),
    [
        ('name = "keepass-tools"', 'name = "scannethome"', "name en double"),
        (
            'venv = "/opt/keepass-tools/venv"',
            'venv = "/opt/scannethome/venv"',
            "venv en double",
        ),
    ],
)
def test_load_refuse_un_doublon(
    tmp_path: Path, ancien: str, nouveau: str, motif: str
) -> None:
    with pytest.raises(InventoryError, match=motif):
        load(_modifie(tmp_path, ancien, nouveau))


def test_load_refuse_une_simulation_hors_des_unites(tmp_path: Path) -> None:
    chemin = _modifie(tmp_path, 'unit = "sentinel"', 'unit = "cron"')

    with pytest.raises(InventoryError, match="unité non déclarée : 'cron'"):
        load(chemin)

"""Tests de ``linuxtools.devtools.policy`` (lecture de la politique)."""

import os
from pathlib import Path

import pytest

from linuxtools.devtools.policy import (
    Derogation,
    Policy,
    PolicyError,
    ProjectEntry,
    load_policy,
)

_BASE = """\
schema = 1

[python]
min = "3.12"

[outils]
ruff = "0.17.6"
mypy = "2.4.1"
uv = "0.12.24"

[build]
backend = "hatchling.build"

[ruff]
line-length = 88
select = ["ALL"]
convention = "google"

[couverture]
fail_under = 100

[ci]
jobs = ["test", "lint", "security", "automerge", "promote"]

[makefile]
cibles = ["help", "install", "hooks", "test", "lint", "format", "clean"]

[maison]
libs = ["linuxtools", "webapitools"]

[[projet]]
nom = "claudetools"

[[projet.derogation]]
regle = "R-22"
motif = "hook pre-commit framework"

[[projet]]
nom = "linuxtools"
"""


def _ecrire(tmp_path: Path, contenu: str = _BASE) -> Path:
    """Écrit une politique de test et retourne son chemin."""
    chemin = tmp_path / "base-commune.toml"
    chemin.write_text(contenu, encoding="utf-8")
    return chemin


def _muter(ancien: str, nouveau: str) -> str:
    """Remplace ``ancien`` par ``nouveau`` dans la politique de référence."""
    assert ancien in _BASE
    return _BASE.replace(ancien, nouveau, 1)


@pytest.mark.parametrize("nom", ["../etc", "a/b", ".caché", "", "x y"])
def test_load_policy_refuse_un_nom_de_projet_qui_sort_de_la_racine(
    tmp_path: Path, nom: str
) -> None:
    chemin = _ecrire(tmp_path, _muter('nom = "linuxtools"', f'nom = "{nom}"'))

    with pytest.raises(PolicyError, match="nom de projet"):
        load_policy(chemin)


def test_load_policy_lit_toutes_les_valeurs_du_fichier(tmp_path: Path) -> None:
    policy = load_policy(_ecrire(tmp_path))

    assert policy.python_min == "3.12"
    assert dict(policy.tools) == {"ruff": "0.17.6", "mypy": "2.4.1", "uv": "0.12.24"}
    assert policy.build_backend == "hatchling.build"
    assert policy.ruff_line_length == 88
    assert policy.ruff_select == ("ALL",)
    assert policy.ruff_convention == "google"
    assert policy.coverage_fail_under == 100
    assert policy.ci_jobs == ("test", "lint", "security", "automerge", "promote")
    assert policy.makefile_targets == (
        "help", "install", "hooks", "test", "lint", "format", "clean",
    )  # fmt: skip
    assert policy.home_libs == ("linuxtools", "webapitools")
    assert policy.projects == (
        ProjectEntry("claudetools", (Derogation("R-22", "hook pre-commit framework"),)),
        ProjectEntry("linuxtools"),
    )
    assert isinstance(policy, Policy)


def test_load_policy_derive_requires_python_et_target_version(
    tmp_path: Path,
) -> None:
    policy = load_policy(_ecrire(tmp_path))

    assert policy.requires_python == ">=3.12"
    assert policy.ruff_target == "py312"


@pytest.mark.parametrize(
    "contenu",
    [
        _muter(
            '[build]\nbackend = "hatchling.build"', '[build]\nbackend = "x"\nfoo = 1'
        ),
        _muter('uv = "0.12.24"', 'uv = "0.12.24"\nblack = "1.2.3"'),
        _muter("[maison]", "[inconnue]\nx = 1\n\n[maison]"),
    ],
)
def test_load_policy_refuse_une_cle_inconnue(tmp_path: Path, contenu: str) -> None:
    with pytest.raises(PolicyError, match="inconnue"):
        load_policy(_ecrire(tmp_path, contenu))


@pytest.mark.parametrize(
    ("ancien", "nouveau"),
    [
        ('[python]\nmin = "3.12"\n\n', ""),
        ('mypy = "2.4.1"\n', ""),
        ("[couverture]\nfail_under = 100\n\n", ""),
        ('nom = "claudetools"', ""),
    ],
)
def test_load_policy_refuse_une_cle_manquante(
    tmp_path: Path, ancien: str, nouveau: str
) -> None:
    with pytest.raises(PolicyError, match="manquante"):
        load_policy(_ecrire(tmp_path, _muter(ancien, nouveau)))


@pytest.mark.parametrize(
    ("ancien", "nouveau"),
    [
        ("fail_under = 100", "fail_under = true"),
        ("line-length = 88", 'line-length = "88"'),
        ('select = ["ALL"]', 'select = "ALL"'),
        ('select = ["ALL"]', "select = [1]"),
        ('select = ["ALL"]', "select = []"),
        ('min = "3.12"', 'min = "3.x"'),
        ('ruff = "0.17.6"', 'ruff = "0.17"'),
        ('ruff = "0.17.6"', "ruff = 17"),
        ('backend = "hatchling.build"', "backend = 3"),
        ("schema = 1", 'schema = "1"'),
        ("schema = 1", "schema = 1.0"),
        ("schema = 1", "schema = true"),
    ],
)
def test_load_policy_refuse_un_type_faux(
    tmp_path: Path, ancien: str, nouveau: str
) -> None:
    with pytest.raises(PolicyError):
        load_policy(_ecrire(tmp_path, _muter(ancien, nouveau)))


def test_load_policy_refuse_un_schema_different_de_1(tmp_path: Path) -> None:
    with pytest.raises(PolicyError, match="schema"):
        load_policy(_ecrire(tmp_path, _muter("schema = 1", "schema = 2")))


def test_load_policy_refuse_un_projet_en_double(tmp_path: Path) -> None:
    contenu = _BASE + '\n[[projet]]\nnom = "linuxtools"\n'

    with pytest.raises(PolicyError, match="double"):
        load_policy(_ecrire(tmp_path, contenu))


def test_load_policy_refuse_deux_derogations_a_la_meme_regle(tmp_path: Path) -> None:
    contenu = _BASE.replace(
        '[[projet]]\nnom = "linuxtools"',
        '[[projet.derogation]]\nregle = "R-22"\nmotif = "autre motif"\n\n'
        '[[projet]]\nnom = "linuxtools"',
    )

    with pytest.raises(PolicyError, match="dérogation en double : R-22"):
        load_policy(_ecrire(tmp_path, contenu))


@pytest.mark.parametrize("motif", ['""', '"   "', "3"])
def test_load_policy_refuse_une_derogation_sans_motif(
    tmp_path: Path, motif: str
) -> None:
    contenu = _muter('motif = "hook pre-commit framework"', f"motif = {motif}")

    with pytest.raises(PolicyError, match="motif"):
        load_policy(_ecrire(tmp_path, contenu))


@pytest.mark.parametrize("regle", ["R22", "r-22", "R-1", "R-123", "x"])
def test_load_policy_refuse_une_derogation_a_identifiant_invalide(
    tmp_path: Path, regle: str
) -> None:
    contenu = _muter('regle = "R-22"', f'regle = "{regle}"')

    with pytest.raises(PolicyError, match="dérogation"):
        load_policy(_ecrire(tmp_path, contenu))


def test_load_policy_refuse_un_toml_invalide(tmp_path: Path) -> None:
    with pytest.raises(PolicyError, match="illisible"):
        load_policy(_ecrire(tmp_path, "schema = = 1"))


def test_load_policy_refuse_une_politique_imbriquee_trop_profondement(
    tmp_path: Path,
) -> None:
    """50 000 niveaux : ``PolicyError`` (sortie 2), pas ``RecursionError``."""
    contenu = "schema = 1\na = " + "[" * 50_000 + "]" * 50_000

    with pytest.raises(PolicyError, match="illisible"):
        load_policy(_ecrire(tmp_path, contenu))


def test_load_policy_refuse_un_entier_enorme(tmp_path: Path) -> None:
    """4301 chiffres : ``ValueError`` du parseur traduite en ``PolicyError``."""
    with pytest.raises(PolicyError, match="illisible"):
        load_policy(_ecrire(tmp_path, "schema = 1\na = " + "9" * 4301))


def test_load_policy_refuse_un_utf8_invalide(tmp_path: Path) -> None:
    chemin = tmp_path / "base-commune.toml"
    chemin.write_bytes(b"\xff\xfe")

    with pytest.raises(PolicyError, match="illisible"):
        load_policy(chemin)


def test_load_policy_refuse_un_fichier_absent(tmp_path: Path) -> None:
    with pytest.raises(PolicyError, match="illisible"):
        load_policy(tmp_path / "absent.toml")


def test_load_policy_refuse_un_fichier_trop_gros(tmp_path: Path) -> None:
    chemin = _ecrire(tmp_path, "#" * 1_048_577)

    with pytest.raises(PolicyError, match=r"illisible.*trop gros"):
        load_policy(chemin)


def test_load_policy_refuse_un_fifo_sans_se_bloquer(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "fifo.toml")

    with pytest.raises(PolicyError, match="illisible"):
        load_policy(tmp_path / "fifo.toml")


def test_load_policy_refuse_un_peripherique_infini() -> None:
    with pytest.raises(PolicyError, match="illisible"):
        load_policy(Path("/dev/zero"))


def test_load_policy_refuse_un_lien_symbolique(tmp_path: Path) -> None:
    (tmp_path / "lien.toml").symlink_to(_ecrire(tmp_path))

    with pytest.raises(PolicyError, match="illisible"):
        load_policy(tmp_path / "lien.toml")


def test_load_policy_refuse_une_table_qui_n_est_pas_une_table(
    tmp_path: Path,
) -> None:
    contenu = _muter('[python]\nmin = "3.12"\n\n', "").replace(
        "schema = 1", 'schema = 1\npython = "3.12"', 1
    )

    with pytest.raises(PolicyError, match=r"\[python\] doit être une table"):
        load_policy(_ecrire(tmp_path, contenu))


def test_load_policy_refuse_une_liste_de_projets_absente(tmp_path: Path) -> None:
    contenu = _BASE.split("[[projet]]", maxsplit=1)[0]

    with pytest.raises(PolicyError, match="projet"):
        load_policy(_ecrire(tmp_path, contenu))


@pytest.mark.parametrize("valeur", ["[]", "3", '["a"]'])
def test_load_policy_refuse_une_liste_de_projets_invalide(
    tmp_path: Path, valeur: str
) -> None:
    contenu = _BASE.split("[python]", maxsplit=1)[0] + f"projet = {valeur}\n\n"
    contenu += (
        "[python]"
        + _BASE.split("[python]", maxsplit=1)[1].split("[[projet]]", maxsplit=1)[0]
    )

    with pytest.raises(PolicyError, match="projet"):
        load_policy(_ecrire(tmp_path, contenu))


def test_load_policy_refuse_une_derogation_qui_n_est_pas_une_table(
    tmp_path: Path,
) -> None:
    contenu = _muter(
        '[[projet.derogation]]\nregle = "R-22"\nmotif = "hook pre-commit framework"\n',
        'derogation = ["x"]\n',
    )

    with pytest.raises(PolicyError, match="dérogation invalide"):
        load_policy(_ecrire(tmp_path, contenu))


def test_load_policy_refuse_une_derogation_qui_n_est_pas_une_liste(
    tmp_path: Path,
) -> None:
    contenu = _muter(
        '[[projet.derogation]]\nregle = "R-22"\nmotif = "hook pre-commit framework"',
        '[projet.derogation]\nregle = "R-22"\nmotif = "m"',
    )

    with pytest.raises(PolicyError, match="derogation"):
        load_policy(_ecrire(tmp_path, contenu))

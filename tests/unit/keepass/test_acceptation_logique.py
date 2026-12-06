"""Logique du test d'acceptation A-11 : empreintes et garde sur l'original."""

import hashlib
from pathlib import Path

import pytest

from linuxtools.keepass import Database, KdfAlgorithm, KdfSettings
from tests.integration.test_keepass_acceptation import (
    divergences,
    empreintes,
    reecrire_copie,
)

_MDP = "mdp-jetable"
_KDF = KdfSettings(algorithm=KdfAlgorithm.AES_KDF, iterations=1000)


@pytest.fixture
def source(tmp_path: Path) -> Path:
    base = Database.create(password=_MDP, kdf=_KDF)
    base.root.add_entry("Serveur", username="alice", password="secret")
    chemin = tmp_path / "source.kdbx"
    base.save(chemin)
    return chemin


def test_reecrire_copie_sans_perte_et_original_intact(
    tmp_path: Path, source: Path
) -> None:
    avant = hashlib.sha256(source.read_bytes()).hexdigest()
    copie = tmp_path / "copie.kdbx"

    resume = reecrire_copie(source, copie, password=_MDP, keyfile=None)

    assert "entrées=1" in resume
    assert "Serveur" not in resume
    assert copie.exists()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == avant


def test_reecrire_copie_refuse_l_original_meme_par_lien(
    tmp_path: Path, source: Path
) -> None:
    lien = tmp_path / "lien.kdbx"
    lien.symlink_to(source)
    avant = source.read_bytes()

    for cible in (source, lien):
        with pytest.raises(ValueError, match="original"):
            reecrire_copie(source, cible, password=_MDP, keyfile=None)

    assert source.read_bytes() == avant


def test_empreintes_distinguent_deux_bases_et_divergences_les_nomme(
    source: Path,
) -> None:
    base = Database.open(source, password=_MDP)
    avant = empreintes(base)
    base.root.add_entry("Autre")

    assert divergences(avant, empreintes(base)) == ["xml"]

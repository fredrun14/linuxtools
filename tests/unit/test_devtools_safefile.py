"""Tests de ``linuxtools.devtools.safefile`` (lecteur sûr unique)."""

import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from linuxtools.devtools.safefile import UnsafeFileError, read_regular_text


def test_read_regular_text_lit_un_fichier_regulier(tmp_path: Path) -> None:
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "f.txt").write_text("bonjour é", encoding="utf-8")

    assert read_regular_text(tmp_path / "p" / "f.txt", tmp_path) == "bonjour é"


def test_read_regular_text_fichier_absent_leve_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_regular_text(tmp_path / "p" / "absent", tmp_path)


def test_read_regular_text_composant_fichier_est_absent(tmp_path: Path) -> None:
    (tmp_path / "p").write_text("x", encoding="utf-8")

    with pytest.raises(FileNotFoundError):
        read_regular_text(tmp_path / "p" / "f", tmp_path)


def test_read_regular_text_composant_disparu_pendant_le_test_du_lien_est_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "p").write_text("x", encoding="utf-8")

    def _echec(*args: object, **kwargs: object) -> os.stat_result:
        raise FileNotFoundError("disparu")

    monkeypatch.setattr(os, "stat", _echec)

    with pytest.raises(FileNotFoundError):
        read_regular_text(tmp_path / "p" / "f", tmp_path)


def test_read_regular_text_refuse_un_lien_sur_un_composant_intermediaire(
    tmp_path: Path,
) -> None:
    dehors = tmp_path / "dehors"
    dehors.mkdir()
    (dehors / "f.toml").write_text("a = 1", encoding="utf-8")
    racine = tmp_path / "racine"
    (racine / "p").mkdir(parents=True)
    (racine / "p" / "d").symlink_to(dehors)

    with pytest.raises(UnsafeFileError, match="lien symbolique"):
        read_regular_text(racine / "p" / "d" / "f.toml", racine)


def test_read_regular_text_refuse_un_lien_sur_le_dernier_composant(
    tmp_path: Path,
) -> None:
    (tmp_path / "vrai").write_text("x", encoding="utf-8")
    (tmp_path / "lien").symlink_to(tmp_path / "vrai")

    with pytest.raises(UnsafeFileError, match="lien symbolique"):
        read_regular_text(tmp_path / "lien", tmp_path)


def test_read_regular_text_traverse_des_dossiers_sans_droit_de_lecture(
    tmp_path: Path, dossier_en_traversee_seule: Callable[[Path], None]
) -> None:
    """La racine et un dossier intermédiaire en traversée seule restent lisibles."""
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "f.txt").write_text("ok", encoding="utf-8")
    dossier_en_traversee_seule(tmp_path / "p")
    dossier_en_traversee_seule(tmp_path)

    assert read_regular_text(tmp_path / "p" / "f.txt", tmp_path) == "ok"


def test_read_regular_text_refuse_un_dossier(tmp_path: Path) -> None:
    (tmp_path / "d").mkdir()

    with pytest.raises(UnsafeFileError, match="pas un fichier"):
        read_regular_text(tmp_path / "d", tmp_path)


def test_read_regular_text_refuse_un_fifo_sans_se_bloquer(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "fifo")

    with pytest.raises(UnsafeFileError, match="pas un fichier"):
        read_regular_text(tmp_path / "fifo", tmp_path)


def test_read_regular_text_refuse_un_fichier_au_dela_du_plafond(
    tmp_path: Path,
) -> None:
    (tmp_path / "f").write_text("a" * 11, encoding="utf-8")

    with pytest.raises(UnsafeFileError, match="trop gros"):
        read_regular_text(tmp_path / "f", tmp_path, max_bytes=10)


def test_read_regular_text_fichier_qui_grossit_apres_fstat_est_borne(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "f").write_text("a" * 100, encoding="utf-8")
    reel = os.fstat

    def _menteur(fd: int) -> SimpleNamespace:
        return SimpleNamespace(st_mode=reel(fd).st_mode, st_size=0)

    monkeypatch.setattr(os, "fstat", _menteur)

    with pytest.raises(UnsafeFileError, match="trop gros"):
        read_regular_text(tmp_path / "f", tmp_path, max_bytes=10)


def test_read_regular_text_refuse_un_utf8_invalide(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"\xff\xfe")

    with pytest.raises(UnsafeFileError, match="UTF-8"):
        read_regular_text(tmp_path / "f", tmp_path)


def test_read_regular_text_erreur_de_lecture_est_illisible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "f").write_text("x", encoding="utf-8")

    def _echec(fd: int, taille: int) -> bytes:
        raise PermissionError("secret")

    monkeypatch.setattr(os, "read", _echec)

    with pytest.raises(UnsafeFileError, match="lecture impossible") as exc:
        read_regular_text(tmp_path / "f", tmp_path)
    assert "secret" not in str(exc.value)


def test_read_regular_text_erreur_d_ouverture_est_illisible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "f").write_text("x", encoding="utf-8")
    reel = os.open

    def _echec(path: Path, flags: int, *, dir_fd: int | None = None) -> int:
        if dir_fd is not None:
            raise PermissionError("secret")
        return reel(path, flags)

    monkeypatch.setattr(os, "open", _echec)

    with pytest.raises(UnsafeFileError, match="lecture impossible"):
        read_regular_text(tmp_path / "f", tmp_path)

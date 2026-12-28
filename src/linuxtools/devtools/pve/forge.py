"""Lecture de la dernière version publiée d'un dépôt sur la forge."""

# stdlib
import re
import tempfile
import tomllib
from dataclasses import dataclass

# local
from linuxtools.commands.base import CommandExecutor
from linuxtools.devtools.manifest import ManifestError, pinned_linuxtools_tags

FORGE_URL = "https://git.ricfasohel.fr/fred"
_FETCH_TIMEOUT = 120
_MAX_DETAIL = 200
# Commit complet : c'est lui que pip installera sur pve.
_COMMIT_RE = re.compile(r"[0-9a-f]{40}")
_VERSION_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+!_-]*")


class ForgeError(Exception):
    """Version publiée illisible (le message nomme le dépôt)."""


@dataclass(frozen=True, slots=True)
class Release:
    """Version publiée sur la branche par défaut."""

    commit: str
    version: str
    linuxtools_version: str


def _git(
    executor: CommandExecutor,
    repo: str,
    cwd: str,
    *args: str,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
) -> str:
    """Lance git dans le dossier temporaire et rend sa sortie.

    ``probe`` : rien n'est modifié hors du dossier temporaire.

    Raises:
        ForgeError: Commande en échec.
    """
    result = executor.run(["git", *args], env=env, cwd=cwd, timeout=timeout, probe=True)
    if not result.success:
        detail = "".join(c for c in result.stderr.strip() if c.isprintable())
        raise ForgeError(
            f"{repo} : git {args[0]} en échec ({result.return_code}) "
            f"{detail[:_MAX_DETAIL]}"
        )
    return result.stdout


def _read_pyproject(text: str) -> tuple[str, set[str]]:
    """Lit la version et les tags de linuxtools d'un ``pyproject.toml``.

    Raises:
        KeyError: ``project.version`` absent.
        TypeError: Type inattendu.
        ValueError: TOML invalide ou version hors format.
    """
    version = tomllib.loads(text)["project"]["version"]
    if not _VERSION_RE.fullmatch(version):
        raise ValueError("version hors format")
    return version, set(pinned_linuxtools_tags(text))


def published(repo: str, package: str, executor: CommandExecutor) -> Release:
    """Lit la version publiée d'un dépôt, sans compte.

    Args:
        repo: Nom du dépôt sur la forge.
        package: Nom du paquet construit par le dépôt.
        executor: Exécuteur local.

    Returns:
        Commit, version et ``linuxtools`` attendu, lus au même commit.

    Raises:
        ForgeError: Dépôt illisible ou contenu inexploitable.
    """
    url = f"{FORGE_URL}/{repo}.git"
    with tempfile.TemporaryDirectory() as directory:
        _git(executor, repo, directory, "init", "-q")
        _git(
            executor,
            repo,
            directory,
            "fetch",
            "-q",
            "--depth",
            "1",
            url,
            "HEAD",
            env={"GIT_TERMINAL_PROMPT": "0"},
            timeout=_FETCH_TIMEOUT,
        )
        commit = _git(executor, repo, directory, "rev-parse", "FETCH_HEAD").strip()
        text = _git(executor, repo, directory, "show", "FETCH_HEAD:pyproject.toml")
    if not _COMMIT_RE.fullmatch(commit):
        raise ForgeError(f"{repo} : commit refusé : {commit[:_MAX_DETAIL]!r}")
    try:
        version, tags = _read_pyproject(text)
    except (KeyError, TypeError, AttributeError, ValueError, ManifestError) as exc:
        raise ForgeError(f"{repo} : pyproject.toml inexploitable") from exc
    if package == "linuxtools":
        return Release(commit, version, version)
    if len(tags) != 1:
        raise ForgeError(f"{repo} : un seul pin linuxtools attendu, {len(tags)} lus")
    return Release(commit, version, tags.pop().removeprefix("v"))

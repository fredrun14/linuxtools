"""Interrogation de pve : installations et unités (lectures seules)."""

# stdlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

# local
from linuxtools.commands.base import CommandExecutor

_TIMEOUT = 60
_OPT = "/opt"
_UNITS_DIR = "/etc/systemd/system"
# Lancé par le python du venv lu : ses distributions et leur direct_url.json.
_DISTRIBUTIONS_SCRIPT = (
    "import json\n"
    "from importlib.metadata import distributions\n"
    "print(json.dumps([[d.metadata['Name'], d.version, "
    "d.read_text('direct_url.json')] for d in distributions()]))\n"
)


class NodeError(Exception):
    """pve illisible (le message ne reprend aucune sortie)."""


# Venvs de <racine>/* et <racine>/*/venv contenant linuxtools. Les versions de
# VenvReleaser vivent dans <parent>/venvs/ : écartées, seul leur lien compte.
_SURVEY_SCRIPT = (
    "import glob, json, os, sys\n"
    "root = sys.argv[1]\n"
    "found = []\n"
    "for path in glob.glob(root + '/*') + glob.glob(root + '/*/venv'):\n"
    "    if 'venvs' in path[len(root):].split('/'):\n"
    "        continue\n"
    "    site = glob.escape(path) + '/lib/python*/site-packages'\n"
    "    if os.path.exists(path + '/bin/python') and glob.glob("
    "site + '/linuxtools-*.dist-info'):\n"
    "        found.append(path)\n"
    "print(json.dumps(sorted(found)))\n"
)


@dataclass(frozen=True, slots=True)
class Installed:
    """Ce qui est installé dans un venv."""

    version: str
    commit: str | None
    linuxtools_version: str | None
    packages: frozenset[str]


def _normalize(name: str) -> str:
    """Normalise un nom de distribution (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _commit(direct_url: str | None) -> str | None:
    """Commit tracé par pip, ou None (installation depuis un dossier).

    Raises:
        KeyError: ``vcs_info`` sans commit.
        TypeError: Type inattendu.
        ValueError: JSON invalide.
    """
    if direct_url is None:
        return None
    data = json.loads(direct_url)
    if not isinstance(data, dict):
        raise TypeError("direct_url.json : objet attendu")
    if "vcs_info" not in data:
        return None
    commit = data["vcs_info"]["commit_id"]
    if not isinstance(commit, str):
        raise TypeError("direct_url.json : commit attendu")
    return commit


def _distributions(text: str) -> dict[str, tuple[str, str | None]]:
    """Lit la sortie du script des distributions.

    Raises:
        TypeError: Type inattendu.
        ValueError: JSON invalide ou ligne incomplète.
    """
    rows = json.loads(text)
    if not isinstance(rows, list):
        raise TypeError("liste attendue")
    found: dict[str, tuple[str, str | None]] = {}
    for name, version, direct_url in rows:
        if not (
            isinstance(name, str)
            and isinstance(version, str)
            and isinstance(direct_url, str | None)
        ):
            raise TypeError("distribution inattendue")
        found[_normalize(name)] = (version, direct_url)
    return found


class PveNode:
    """Seul point de contact avec pve en lecture."""

    def __init__(self, executor: CommandExecutor) -> None:
        """Reçoit l'exécuteur qui atteint pve.

        Args:
            executor: Exécuteur de commandes (SSH en production).
        """
        self._executor = executor

    def installed(self, venv: Path, package: str) -> Installed:
        """Lit les versions et le commit installés dans un venv.

        Args:
            venv: Chemin du venv sur pve.
            package: Distribution de l'outil.

        Returns:
            Version et commit de l'outil, version de linuxtools, paquets.

        Raises:
            NodeError: Venv illisible ou outil absent.
        """
        result = self._executor.run(
            [str(venv / "bin" / "python"), "-I", "-c", _DISTRIBUTIONS_SCRIPT],
            timeout=_TIMEOUT,
            probe=True,
        )
        if not result.success:
            raise NodeError(f"{venv} : lecture en échec (code {result.return_code})")
        try:
            found = _distributions(result.stdout)
            tool = found.get(_normalize(package))
            commit = _commit(tool[1]) if tool else None
        except (KeyError, TypeError, ValueError) as exc:
            # la cause reste chaînée ; le message ne cite aucune sortie
            raise NodeError(f"{venv} : sortie illisible") from exc
        if tool is None:
            raise NodeError(f"{venv} : {package} n'est pas installé")
        linuxtools = found.get("linuxtools")
        return Installed(
            version=tool[0],
            commit=commit,
            linuxtools_version=linuxtools[0] if linuxtools else None,
            packages=frozenset(found),
        )

    def survey(self) -> tuple[Path, ...]:
        """Cherche les venvs de ``/opt`` qui contiennent linuxtools.

        Returns:
            Chemins triés ; les liens sont rendus sous leur nom.

        Raises:
            NodeError: Recherche impossible ou réponse illisible.
        """
        result = self._executor.run(
            ["/usr/bin/python3", "-I", "-c", _SURVEY_SCRIPT, _OPT],
            timeout=_TIMEOUT,
            probe=True,
        )
        if not result.success:
            raise NodeError(
                f"recherche des installations en échec (code {result.return_code})"
            )
        try:
            paths = json.loads(result.stdout)
        except ValueError as exc:
            raise NodeError("installations : sortie illisible") from exc
        if not isinstance(paths, list) or not all(
            isinstance(p, str) and p.startswith(f"{_OPT}/") for p in paths
        ):
            raise NodeError("installations : sortie illisible")
        return tuple(Path(p) for p in paths)

    def units_citing(self, venv: Path) -> frozenset[str]:
        """Cherche les services de ``/etc/systemd/system`` citant un venv.

        Args:
            venv: Chemin du venv sur pve.

        Returns:
            Noms des services, sans ``.service``.

        Raises:
            NodeError: Recherche impossible.
        """
        # « / » final : /opt/x ne doit pas désigner /opt/x-verify
        result = self._executor.run(
            ["grep", "-rlF", "--include=*.service", "--", f"{venv}/", _UNITS_DIR],
            timeout=_TIMEOUT,
            probe=True,
        )
        # 1 : grep n'a rien trouvé
        if result.return_code not in (0, 1):
            raise NodeError(
                f"{venv} : recherche des unités en échec (code {result.return_code})"
            )
        return frozenset(Path(line).stem for line in result.stdout.splitlines())

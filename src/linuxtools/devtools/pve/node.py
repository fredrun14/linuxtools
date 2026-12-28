"""Interrogation de pve : installations et unités (lectures seules)."""

# stdlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

# local
from linuxtools.commands.base import CommandExecutor

_TIMEOUT = 60
_OPT = "/opt"
_UNITS_DIR = "/etc/systemd/system"
# Des unités lancent l'outil par un lien posé ici, sans citer le venv.
_LINKS_DIR = "/usr/local/bin"
_PROPERTIES = ("Id", "LoadState", "UnitFileState", "ActiveState")
# Tout autre état est un service en cours : « activating » (oneshot),
# « deactivating », « reloading »...
_STOPPED = ("inactive", "failed")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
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


# Services citant un préfixe : fichiers d'unité (liens suivis, « systemctl
# link ») et surcharges. Les liens de *.wants et les alias ne comptent pas en
# plus : un fichier d'unité ne désigne qu'un nom. Un lien de la racine des
# commandes qui mène dans le venv vaut le chemin du venv.
_CITING_SCRIPT = (
    "import json, os, re, sys\n"
    "root, prefix = sys.argv[1], os.fsencode(sys.argv[2])\n"
    "links = sys.argv[3]\n"
    # le venv, ou la version vers laquelle il pointe
    "targets = (prefix, os.fsencode(os.path.realpath(sys.argv[2])) + b'/')\n"
    "def leads(path):\n"
    "    for _ in range(20):\n"
    "        if not os.path.islink(path):\n"
    "            break\n"
    "        path = os.path.normpath(os.path.join(\n"
    "            os.path.dirname(path), os.readlink(path)))\n"
    "        if os.fsencode(path).startswith(targets):\n"
    "            return True\n"
    "    return False\n"
    # « (?!...) » : le lien outil ne doit pas désigner outil-verify
    "patterns = [re.escape(prefix)] + [\n"
    "    re.escape(os.fsencode(os.path.join(links, n))) + rb'(?![\\w.-])'\n"
    "    for n in os.listdir(links) if leads(os.path.join(links, n))]\n"
    "cited = re.compile(b'|'.join(patterns))\n"
    "def cites(path):\n"
    "    if not os.path.isfile(path):\n"  # lien mort, masque vers /dev/null
    "        return False\n"
    "    with open(path, 'rb') as stream:\n"
    "        return cited.search(stream.read()) is not None\n"
    "names, dropins, files = sorted(os.listdir(root)), [], {}\n"
    "for name in names:\n"
    "    path = os.path.join(root, name)\n"
    "    if name.endswith('.service.d') and os.path.isdir(path):\n"
    "        if any(n.endswith('.conf') and cites(os.path.join(path, n))\n"
    "               for n in os.listdir(path)):\n"
    "            dropins.append(name[:-len('.service.d')])\n"
    "    elif name.endswith('.service'):\n"
    "        files.setdefault(os.path.realpath(path), []).append(name[:-8])\n"
    "canonical, found = {}, set()\n"
    "for real, units in files.items():\n"
    "    target = os.path.basename(real)[:-8]\n"
    "    main = target if target in units else units[0]\n"
    "    canonical.update(dict.fromkeys(units, main))\n"
    "    if cites(real):\n"
    "        found.add(main)\n"
    "found.update(canonical.get(unit, unit) for unit in dropins)\n"
    "print(json.dumps(sorted(found)))\n"
)


@dataclass(frozen=True, slots=True)
class Installed:
    """Ce qui est installé dans un venv."""

    version: str
    commit: str | None
    linuxtools_version: str | None
    packages: frozenset[str]


@dataclass(frozen=True, slots=True)
class UnitState:
    """État d'un service et de son timer."""

    enabled: str
    timer_active: bool
    running: bool
    failed: bool
    next_run: datetime | None


def _blocks(text: str, count: int) -> list[dict[str, str]]:
    """Découpe la sortie de ``systemctl show``, un bloc par unité demandée.

    Raises:
        ValueError: Nombre de blocs ou propriétés inattendus.
    """
    blocks = [
        dict(line.partition("=")[::2] for line in block.splitlines())
        for block in text.strip().split("\n\n")
    ]
    if len(blocks) != count or any(set(_PROPERTIES) - set(b) for b in blocks):
        raise ValueError("blocs inattendus")
    return blocks


def _next_runs(text: str) -> dict[str, datetime]:
    """Lit le prochain départ de chaque timer (0 ou absent : aucun).

    Raises:
        KeyError: Entrée sans nom d'unité.
        TypeError: Type inattendu.
        ValueError: JSON invalide.
        OverflowError: Date hors limites.
    """
    entries = json.loads(text)
    if not isinstance(entries, list):
        raise TypeError("liste attendue")
    return {
        entry["unit"]: _EPOCH + timedelta(microseconds=entry["next"])
        for entry in entries
        if entry.get("next")
    }


def _state(
    service: dict[str, str], timer: dict[str, str], next_runs: dict[str, datetime]
) -> UnitState:
    """Assemble l'état d'une unité à partir des blocs de ``systemctl show``."""
    # sans timer, c'est le service qui porte l'activation au démarrage
    holder = service if timer["LoadState"] == "not-found" else timer
    return UnitState(
        enabled=holder["UnitFileState"],
        timer_active=timer["ActiveState"] == "active",
        running=service["ActiveState"] not in _STOPPED,
        failed="failed" in (service["ActiveState"], timer["ActiveState"]),
        next_run=next_runs.get(timer["Id"]),
    )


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

        Une surcharge ``<unité>.service.d/*.conf`` désigne son unité ; les
        unités posées en lien sont suivies. Citer un lien de ``/usr/local/bin``
        qui mène dans le venv vaut citer le venv.

        Args:
            venv: Chemin du venv sur pve.

        Returns:
            Noms des services, sans ``.service``.

        Raises:
            NodeError: Recherche impossible ou réponse illisible.
        """
        # « / » final : /opt/x ne doit pas désigner /opt/x-verify
        result = self._executor.run(
            [
                "/usr/bin/python3",
                "-I",
                "-c",
                _CITING_SCRIPT,
                _UNITS_DIR,
                f"{venv}/",
                _LINKS_DIR,
            ],
            timeout=_TIMEOUT,
            probe=True,
        )
        if not result.success:
            raise NodeError(
                f"{venv} : recherche des unités en échec (code {result.return_code})"
            )
        try:
            units = json.loads(result.stdout)
        except ValueError as exc:
            raise NodeError(f"{venv} : unités citantes illisibles") from exc
        if not isinstance(units, list) or not all(isinstance(u, str) for u in units):
            raise NodeError(f"{venv} : unités citantes illisibles")
        return frozenset(units)

    def unit_states(self, units: Sequence[str]) -> dict[str, UnitState]:
        """Lit l'état des services et timers d'une installation.

        Args:
            units: Noms d'unités, sans suffixe.

        Returns:
            État par nom. ``enabled`` est celui du timer, ou du service s'il
            n'a pas de timer ; ``next_run`` est en UTC.

        Raises:
            NodeError: Unité inconnue ou réponse illisible.
        """
        if not units:
            # « systemctl show » sans nom décrirait le gestionnaire
            return {}
        names = [f"{unit}.{kind}" for unit in units for kind in ("service", "timer")]
        options = [arg for prop in _PROPERTIES for arg in ("-p", prop)]
        shown = self._systemctl("show", *names, *options)
        listed = self._systemctl("list-timers", "--all", "--output=json")
        try:
            blocks = _blocks(shown, len(names))
            next_runs = _next_runs(listed)
        except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as exc:
            raise NodeError("unités : sortie illisible") from exc
        states: dict[str, UnitState] = {}
        for i, unit in enumerate(units):
            service, timer = blocks[2 * i], blocks[2 * i + 1]
            if service["LoadState"] == "not-found":
                raise NodeError(f"unité inconnue : {unit}")
            states[unit] = _state(service, timer, next_runs)
        return states

    def _systemctl(self, verb: str, *args: str) -> str:
        """Lance une lecture ``systemctl`` et rend sa sortie.

        Raises:
            NodeError: Commande en échec.
        """
        result = self._executor.run(
            ["systemctl", verb, *args], timeout=_TIMEOUT, probe=True
        )
        if not result.success:
            raise NodeError(f"systemctl {verb} en échec (code {result.return_code})")
        return result.stdout

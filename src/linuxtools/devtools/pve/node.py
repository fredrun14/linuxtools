"""Interrogation de pve : installations, unités et simulations sans effet."""

# stdlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

# local
from linuxtools.commands.base import CommandExecutor
from linuxtools.devtools.pve.inventory import Simulation

_TIMEOUT = 60
_OPT = "/opt"
_UNITS_DIR = "/etc/systemd/system"
# Des unités lancent l'outil par un lien posé ici, sans citer le venv.
_LINKS_DIR = "/usr/local/bin"
_RUNTIME_MAX = 300
_SIMULATE_TIMEOUT = _RUNTIME_MAX + 30
_SIMULATE_PROPERTIES = ("User", "WorkingDirectory", "EnvironmentFiles")
# Première ligne du masqueur : sans elle, rien n'est rendu à l'appelant.
_MARKER = "masqueur:ok\n"
# Tourne sur pve dans l'unité transitoire, autour de la commande simulée : la
# sortie ne quitte pve qu'une fois les valeurs d'environnement remplacées.
_MASKER = r"""
import json, os, re, subprocess, sys
from urllib.parse import quote, quote_plus, unquote

STANDARD = {
    "PATH", "HOME", "LANG", "USER", "LOGNAME", "SHELL", "PWD",
    "INVOCATION_ID", "JOURNAL_STREAM", "SYSTEMD_EXEC_PID",
}
LIMIT = 65536
# interrupteurs : valeurs exactes, sans rien de secret, laissées visibles
VISIBLE = {"0", "1", "yes", "no", "true", "false", "on", "off"}
# mot de passe d'une URL « schéma://compte:motdepasse@hôte » ; une expression,
# pas urlsplit : une liste d'URL y passe, et une URL invalide ne lève rien
PASSWORD = re.compile(r"://[^/?#\s@:]*:([^/?#\n]+)@")


def forms(value):
    # brute, sans les espaces de bord, encodée URL, échappée (repr, JSON)
    found = set()
    for text in (value, value.strip()):
        raw = os.fsencode(text)
        encoded = [quote(raw), quote(raw, safe=""), quote_plus(raw)]
        encoded += [re.sub("%..", lambda m: m[0].lower(), e) for e in encoded]
        plain = raw.decode("utf-8", "replace")
        encoded += [repr(plain)[1:-1], json.dumps(plain)[1:-1],
                    json.dumps(plain, ensure_ascii=False)[1:-1]]
        found.update([raw], (e.encode("utf-8", "replace") for e in encoded))
    found.discard(b"")
    return found


def mask(output, secrets):
    # tous les intervalles sont relevés sur la sortie d'origine puis fondus :
    # remplacer valeur après valeur laisserait le reste d'un chevauchement
    spans = []
    for secret in secrets:
        start = output.find(secret)
        while start >= 0:
            spans.append((start, start + len(secret)))
            start = output.find(secret, start + 1)
    parts, done_to = [], 0
    for start, end in sorted(spans):
        if start >= done_to:
            parts += [output[done_to:start], b"***"]
        done_to = max(done_to, end)
    return b"".join(parts) + output[done_to:]


def main():
    done = subprocess.run(sys.argv[1:], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    secrets, withheld = set(), False
    for name, value in os.environ.items():
        if name in STANDARD or name.startswith(("LC_", "MEMORY_PRESSURE_")):
            continue
        if value in VISIBLE:
            continue
        # trop courte pour être remplacée sans la trahir : rien ne sort
        withheld = withheld or 0 < len(value.strip()) < 4
        secrets |= forms(value)
        # un outil peut n'afficher qu'une ligne d'une valeur qui en a plusieurs ;
        # une ligne très courte (« { », « e ») brouillerait toute la sortie
        for line in value.splitlines():
            if len(line.strip()) >= 4:
                secrets |= forms(line)
        for found in PASSWORD.findall(value):
            # surrogateescape : les octets non UTF-8 sont rendus tels quels
            plain = unquote(found, errors="surrogateescape")
            withheld = withheld or len(plain) < 4
            secrets |= forms(found) | forms(plain)
    output = b"sortie retenue\n" if withheld else mask(done.stdout, secrets)
    # l'exécuteur décode en mode strict : UTF-8 valide, puis borne en octets
    # sur un caractère entier (après masquage, jamais avant)
    output = output.decode("utf-8", "replace").encode()[:LIMIT]
    output = output.decode("utf-8", "ignore").encode()
    sys.stdout.buffer.write(b"masqueur:ok\n" + output)
    sys.stdout.flush()
    return done.returncode if done.returncode >= 0 else 128 - done.returncode


# aucune trace Python : un message d'exception pourrait citer une valeur
try:
    code = main()
except BaseException:
    code = 70
sys.exit(code)
"""
# Tourne sur pve avant systemd-run : les directives « Environment= » de
# l'unité sont lues là (JSON de D-Bus, sans les guillemets de systemctl show)
# et confiées à systemd-run par son environnement (« -E NOM ») : leurs valeurs
# ne passent ni par le poste ni par une ligne de commande, et EnvironmentFile=
# l'emporte sur elles comme dans l'unité.
_LAUNCHER = r"""
import json, os, shutil, subprocess, sys

SYSTEMD = "org.freedesktop.systemd1"


def environment(unit, scope):
    def busctl(*args):
        done = subprocess.run(["busctl", *scope, "--json=short", *args],
                              capture_output=True, check=True, timeout=30)
        return json.loads(done.stdout)["data"]

    path = busctl("call", SYSTEMD, "/org/freedesktop/systemd1",
                  SYSTEMD + ".Manager", "LoadUnit", "s", unit)[0]
    return busctl("get-property", SYSTEMD, path,
                  SYSTEMD + ".Service", "Environment")


def main():
    unit, command = sys.argv[1], sys.argv[2:]
    scope = ["--user"] if command[1:2] == ["--user"] else []
    env = dict(os.environ)
    program = shutil.which(command[0])
    options = []
    for entry in environment(unit, scope):
        name, _, env[name] = entry.partition("=")
        options += ["-E", name]
    split = command.index("--")
    command[split:split] = options
    os.execve(program, command, env)


# aucune trace Python : un message d'exception pourrait citer une valeur
try:
    main()
except BaseException:
    sys.exit(70)
"""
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
# Lancé par le même python : paquet puis extras déclarés. Un extra est absent
# s'il manque une distribution que ses « Requires-Dist » ajoutent ici ; les
# marqueurs sont évalués par le « packaging » embarqué dans le pip du venv.
# Toute lecture impossible fait échouer le script.
_EXTRAS_SCRIPT = r"""
import json, re, sys
from importlib.metadata import distributions

from pip._vendor.packaging.requirements import Requirement


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


found = {}
for dist in distributions():
    found.setdefault(normalize(dist.metadata["Name"]), dist)


def provided(dist, extra):
    # nom écrit par le paquet, ou None s'il ne connaît pas l'extra
    for name in dist.metadata.get_all("Provides-Extra") or []:
        if normalize(name) == normalize(extra):
            return name
    return None


def complete(dist, extra, seen):
    if (dist.metadata["Name"], extra) in seen:
        return True
    seen.add((dist.metadata["Name"], extra))
    for line in dist.requires or []:
        wanted = Requirement(line)
        marker = wanted.marker
        # seules les exigences que l'extra ajoute sur cet interpréteur
        if not marker or marker.evaluate({"extra": ""}):
            continue
        if not marker.evaluate({"extra": extra}):
            continue
        dependency = found.get(normalize(wanted.name))
        if dependency is None:
            return False
        for nested in wanted.extras:
            name = provided(dependency, nested)
            if name and not complete(dependency, name, seen):
                return False
    return True


tool = found[normalize(sys.argv[1])]
missing, unknown = [], []
for extra in sys.argv[2:]:
    name = provided(tool, extra)
    if name is None:
        unknown.append(extra)
    elif not complete(tool, name, set()):
        missing.append(extra)
print(json.dumps({"missing": missing, "unknown": unknown}))
"""


class NodeError(Exception):
    """pve illisible (le message ne reprend aucune sortie)."""


# Venvs de <racine>/* et <racine>/*/venv contenant linuxtools. Les versions de
# VenvReleaser vivent dans <parent>/venvs/ : écartées, seul leur lien compte.
_SURVEY_SCRIPT = r"""
import glob, json, os, sys

root = sys.argv[1]
found = []
for path in glob.glob(root + '/*') + glob.glob(root + '/*/venv'):
    if 'venvs' in path[len(root):].split('/'):
        continue
    site = glob.escape(path) + '/lib/python*/site-packages'
    if os.path.exists(path + '/bin/python') and glob.glob(
            site + '/linuxtools-*.dist-info'):
        found.append(path)
print(json.dumps(sorted(found)))
"""


# Services citant un préfixe : fichiers d'unité (liens suivis, « systemctl
# link ») et surcharges. Les liens de *.wants et les alias ne comptent pas en
# plus : un fichier d'unité ne désigne qu'un nom. Un lien de la racine des
# commandes qui mène dans le venv vaut le chemin du venv.
_CITING_SCRIPT = r"""
import json, os, re, sys

root, prefix = sys.argv[1], os.fsencode(sys.argv[2])
links = sys.argv[3]
# le venv, ou la version vers laquelle il pointe
targets = (prefix, os.fsencode(os.path.realpath(sys.argv[2])) + b'/')


def leads(path):
    for _ in range(20):
        if not os.path.islink(path):
            break
        path = os.path.normpath(os.path.join(
            os.path.dirname(path), os.readlink(path)))
        if os.fsencode(path).startswith(targets):
            return True
    return False


# « (?!...) » : le lien outil ne doit pas désigner outil-verify
patterns = [re.escape(prefix)] + [
    re.escape(os.fsencode(os.path.join(links, n))) + rb'(?![\w.-])'
    for n in os.listdir(links) if leads(os.path.join(links, n))]
cited = re.compile(b'|'.join(patterns))


def cites(path):
    if not os.path.isfile(path):  # lien mort, masque vers /dev/null
        return False
    with open(path, 'rb') as stream:
        return cited.search(stream.read()) is not None


names, dropins, files = sorted(os.listdir(root)), [], {}
for name in names:
    path = os.path.join(root, name)
    if name.endswith('.service.d') and os.path.isdir(path):
        if any(n.endswith('.conf') and cites(os.path.join(path, n))
               for n in os.listdir(path)):
            dropins.append(name[:-len('.service.d')])
    elif name.endswith('.service'):
        files.setdefault(os.path.realpath(path), []).append(name[:-8])
canonical, found = {}, set()
for real, units in files.items():
    target = os.path.basename(real)[:-8]
    main = target if target in units else units[0]
    canonical.update(dict.fromkeys(units, main))
    if cites(real):
        found.add(main)
found.update(canonical.get(unit, unit) for unit in dropins)
print(json.dumps(sorted(found)))
"""


@dataclass(frozen=True, slots=True)
class Installed:
    """Ce qui est installé dans un venv."""

    version: str
    commit: str | None
    linuxtools_version: str | None
    packages: frozenset[str]
    # extras déclarés : incomplets, ou que le paquet installé ne connaît pas
    missing_extras: tuple[str, ...] = ()
    unknown_extras: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """Résultat d'une simulation, sortie déjà masquée sur pve."""

    code: int
    output: str
    missing_env_file: str | None = None


@dataclass(frozen=True, slots=True)
class UnitState:
    """État d'un service et de son timer."""

    enabled: str
    timer_active: bool
    running: bool
    failed: bool
    next_run: datetime | None
    # « Type=oneshot » du service : son échec dure jusqu'au passage suivant
    oneshot: bool = False
    # faux pour un service sans timer : ``timer_active`` n'y dit alors rien
    has_timer: bool = False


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


def _simulation_context(text: str) -> tuple[str, str, list[str]]:
    """Lit le compte, le dossier et les fichiers d'environnement d'une unité."""
    user = directory = ""
    env_files: list[str] = []
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key == "User":
            user = value
        elif key == "WorkingDirectory" and value:
            # « ! » : dossier facultatif, écrit « - » dans une unité
            directory = f"-{value[1:]}" if value.startswith("!") else value
        elif key == "EnvironmentFiles":
            path, _, flag = value.rpartition(" (ignore_errors=")
            env_files.append(f"-{path}" if flag == "yes)" else path)
    return user, directory, env_files


def _state(
    service: dict[str, str], timer: dict[str, str], next_runs: dict[str, datetime]
) -> UnitState:
    """Assemble l'état d'une unité à partir des blocs de ``systemctl show``."""
    # sans timer, c'est le service qui porte l'activation au démarrage
    has_timer = timer["LoadState"] != "not-found"
    holder = timer if has_timer else service
    return UnitState(
        enabled=holder["UnitFileState"],
        timer_active=timer["ActiveState"] == "active",
        running=service["ActiveState"] not in _STOPPED,
        failed="failed" in (service["ActiveState"], timer["ActiveState"]),
        next_run=next_runs.get(timer["Id"]),
        oneshot=service.get("Type") == "oneshot",
        has_timer=has_timer,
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


def _extras(text: str, declared: Sequence[str]) -> tuple[tuple[str, ...], ...]:
    """Lit la sortie du script des extras : absents puis inconnus, triés.

    Raises:
        KeyError: Liste attendue absente.
        TypeError: Type inattendu.
        ValueError: JSON invalide ou extra non déclaré.
    """
    data = json.loads(text)
    found = []
    for key in ("missing", "unknown"):
        names = data[key]
        if not isinstance(names, list):
            raise TypeError("liste attendue")
        if not set(names) <= set(declared):
            raise ValueError("extra non déclaré")
        found.append(tuple(sorted(names)))
    return tuple(found)


class PveNode:
    """Seul point de contact avec pve en lecture et en simulation."""

    def __init__(self, executor: CommandExecutor) -> None:
        """Reçoit l'exécuteur qui atteint pve.

        Args:
            executor: Exécuteur de commandes (SSH en production).
        """
        self._executor = executor

    def installed(
        self, venv: Path, package: str, extras: Sequence[str] = ()
    ) -> Installed:
        """Lit les versions et le commit installés dans un venv.

        Args:
            venv: Chemin du venv sur pve.
            package: Distribution de l'outil.
            extras: Extras attendus de l'outil.

        Returns:
            Version et commit de l'outil, version de linuxtools, paquets,
            extras absents et inconnus.

        Raises:
            NodeError: Venv ou extras illisibles, ou outil absent.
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
        missing, unknown = self._read_extras(venv, package, extras)
        return Installed(
            version=tool[0],
            commit=commit,
            linuxtools_version=linuxtools[0] if linuxtools else None,
            packages=frozenset(found),
            missing_extras=missing,
            unknown_extras=unknown,
        )

    def _read_extras(
        self, venv: Path, package: str, extras: Sequence[str]
    ) -> tuple[tuple[str, ...], ...]:
        """Constate les extras d'un venv, sans rien lire s'il n'y en a pas.

        Returns:
            Extras absents, puis inconnus du paquet.

        Raises:
            NodeError: Lecture impossible : jamais tenue pour « présents ».
        """
        if not extras:
            return (), ()
        result = self._executor.run(
            [
                str(venv / "bin" / "python"),
                "-I",
                "-c",
                _EXTRAS_SCRIPT,
                package,
                *extras,
            ],
            timeout=_TIMEOUT,
            probe=True,
        )
        if not result.success:
            raise NodeError(
                f"{venv} : lecture des extras en échec (code {result.return_code})"
            )
        try:
            return _extras(result.stdout, extras)
        except (KeyError, TypeError, ValueError) as exc:
            raise NodeError(f"{venv} : extras : sortie illisible") from exc

    def starts(self, venv: Path, binary: str) -> bool:
        """Vrai si la commande d'un venv répond à ``--help``.

        La sortie n'est pas reprise.

        Args:
            venv: Chemin du venv sur pve.
            binary: Nom de la commande dans ``<venv>/bin``.

        Returns:
            True si le code de retour est nul.

        Raises:
            NodeError: Sortie non UTF-8.
        """
        command = venv / "bin" / binary
        try:
            result = self._executor.run(
                [str(command), "--help"], timeout=_TIMEOUT, probe=True
            )
        except UnicodeDecodeError as exc:
            # l'exécuteur décode en mode strict
            raise NodeError(f"{command} --help : sortie illisible") from exc
        return result.success

    def link_target(self, venv: Path) -> Path | None:
        """Lit la cible du lien d'un venv.

        Args:
            venv: Chemin du venv sur pve.

        Returns:
            Cible du lien, ou None si le chemin n'est pas un lien.

        Raises:
            NodeError: Lecture impossible (ni lien ni réponse négative) ou
                cible non UTF-8.
        """
        try:
            result = self._executor.run(
                ["readlink", "--", str(venv)], timeout=_TIMEOUT, probe=True
            )
        except UnicodeDecodeError as exc:
            raise NodeError(f"{venv} : readlink : sortie illisible") from exc
        if result.success:
            return Path(result.stdout.strip())
        if result.return_code != 1:
            raise NodeError(f"{venv} : readlink en échec (code {result.return_code})")
        return None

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
        # « Type » à part : un bloc de timer ne le rend pas
        options = [arg for prop in (*_PROPERTIES, "Type") for arg in ("-p", prop)]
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

    def simulate(
        self, simulation: Simulation, venv: Path, binary: str
    ) -> SimulationResult:
        """Lance une commande sans effet dans le contexte de son unité.

        systemd charge les fichiers d'environnement, et les directives
        ``Environment=`` de l'unité sont reprises sur pve ; ni leur contenu
        ni leurs valeurs ne sont lus d'ici, et la sortie est masquée avant de
        quitter pve.

        Args:
            simulation: Unité, arguments et fichiers déclarés.
            venv: Venv dont l'outil est lancé.
            binary: Nom de la commande dans ``<venv>/bin``.

        Returns:
            Code de retour de l'outil et sortie masquée.

        Raises:
            NodeError: Unité illisible ou simulation non aboutie.
        """
        options = [arg for prop in _SIMULATE_PROPERTIES for arg in ("-p", prop)]
        shown = self._systemctl("show", f"{simulation.unit}.service", *options)
        user, directory, env_files = _simulation_context(shown)
        env_files += simulation.env_files
        for path in env_files:
            if not path.startswith("-") and not self._is_file(path):
                return SimulationResult(code=-1, output="", missing_env_file=path)
        properties = [f"RuntimeMaxSec={_RUNTIME_MAX}"]
        properties += [f"User={user}"] if user else []
        properties += [f"WorkingDirectory={directory}"] if directory else []
        properties += [f"EnvironmentFile={path}" for path in env_files]
        result = self._executor.run(
            [
                "/usr/bin/python3",
                "-I",
                "-c",
                _LAUNCHER,
                f"{simulation.unit}.service",
                "systemd-run",
                "--wait",
                "--pipe",
                "--quiet",
                "--collect",
                # sans quoi systemd développerait les « $VAR » des arguments
                "--expand-environment=no",
                *(arg for prop in properties for arg in ("-p", prop)),
                "--",
                "/usr/bin/python3",
                "-I",
                "-c",
                _MASKER,
                str(venv / "bin" / binary),
                *simulation.args,
            ],
            timeout=_SIMULATE_TIMEOUT,
        )
        # sortie ou stderr bruts : jamais repris. Code négatif : délai dépassé.
        if result.return_code < 0 or not result.stdout.startswith(_MARKER):
            # le code ne distingue pas un dépassement d'un autre échec ; la durée, si
            overrun = result.duration >= _RUNTIME_MAX
            limit = f" : limite de {_RUNTIME_MAX} s dépassée" if overrun else ""
            raise NodeError(
                f"{venv} : simulation de {simulation.unit} non aboutie "
                f"(code {result.return_code}){limit}"
            )
        output = result.stdout.removeprefix(_MARKER)
        return SimulationResult(code=result.return_code, output=output)

    def _is_file(self, path: str) -> bool:
        """Teste la présence d'un fichier sans le lire.

        Raises:
            NodeError: Test impossible (ni présent ni absent).
        """
        result = self._executor.run(["test", "-f", path], timeout=_TIMEOUT, probe=True)
        if result.return_code not in (0, 1):
            raise NodeError(f"{path} : test en échec (code {result.return_code})")
        return result.success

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

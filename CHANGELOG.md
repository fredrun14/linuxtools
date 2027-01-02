# Changelog

## [Non publié]

## [6.8.0] - 2027-01-02

### Ajouté

- feat(network): `AsusRouterScanner(..., online_only=True)` écarte les clients que le
  routeur dit hors ligne ou qui ne sont que mémorisés dans `custom_clientlist` ; un
  client sans `isOnline` est gardé. Défaut inactif (T1).
- feat(network): `NetworkScanner.offline_skipped` compte les appareils écartés au
  dernier scan (0 pour les scanners ARP et nmap) (T1).

## [6.7.0] - 2027-01-01

### Ajouté

- feat(keepassxc): `list_attributes(attributes)` rend le libellé et les attributs non
  protégés (`EntryView`) des entrées qui portent ces attributs, corbeille exclue (T2).
- feat(keepassxc): `update_attributes(query, attributes, expected=None)` écrit des
  attributs sur une seule entrée. Préfixe `linuxtools:` et attributs protégés refusés ;
  avec `expected`, refus si l'entrée a changé depuis sa lecture (T3, T5, T7).
- feat(keepass): `Entry.protected_properties` nomme les champs personnalisés protégés.
- feat(devtools): sous-commande `upgrade-pve` (`make upgrade-pve`, outil de mainteneur) :
  met à niveau les outils Python installés sur pve d'après un inventaire TOML. Version
  neuve construite à côté, versions et démarrage contrôlés, simulations avant et après,
  bascule atomique, retour arrière si un contrôle échoue, arrêt à la première
  installation en échec ; `--only`, `--dry-run`, secrets masqués sur pve (T1-T11).

### Modifié

- feat(deploy): `VenvReleaser.release` et `VenvInstaller.install` acceptent aussi une
  exigence pip (`source_dir: Path | str`), transmise telle quelle à pip : elle ne doit
  pas venir d'une source non fiable. Une sous-classe qui redéfinit ces méthodes avec
  `source_dir: Path` sera signalée par mypy.
- feat(deploy): `legacy_version` donne le chemin du venv réel migré à la bascule (F14).

### Corrigé

- fix(identity): un nom Unix suivi d'un retour à la ligne est désormais refusé. Un
  appelant qui le passait reçoit `ValueError` (T1).
- fix(scripts): même refus pour `PythonCliConfig.name` (T8).
- fix(deploy): `VenvReleaser.release` tient son contrat « ne lève jamais » : une
  exception de l'exécuteur ou de `verify` est rendue dans `ReleaseOutcome` au lieu de
  remonter, et la version construite est supprimée (F08).
- fix(deploy): après une bascule sans réponse (coupure SSH, délai, signal), la version
  construite n'est supprimée que si le lien désigne une autre cible, et la remise en
  place du répertoire d'origine n'est plus affirmée (F10, F13, F34).
- fix(deploy): une interruption (Ctrl-C) supprime la version construite et le lien
  temporaire de bascule (F16).

## [6.6.0] - 2026-12-28

### Ajouté

- feat(gpgkeys): commande `linuxtools-gpgkeys import <coffre.kdbx> [--dry-run]` :
  importe sur le poste les sous-clés d'un coffre KeePass dédié, après contrôle que la
  clé maître n'y est pas ; confiance ultime, contrôle `sec#`, preuve de signature et de
  chiffrement, `gpg.conf` proposé sans jamais modifier un fichier présent (T9-T12).
- feat(gpgkeys): briques communes à la future session live (`runtime.py`, stdlib
  seule) : trousseaux, coffres, contrôle LUKS + ext4, publication sans écrasement,
  vérification des coffres (T1-T8).
- feat(pki): module `linuxtools.pki` (extra `pki`, `cryptography>=50.0.0`) : `check`
  juge le nom, l'autorité, l'usage et les dates d'un certificat et donne toutes les
  causes de refus ; `fetch_presented` lit celui d'un service TLS, qui doit prouver
  posséder sa clé (T1-T4, T6-T16).
- feat(pki): commande `linuxtools-pki check (--file | --connect) --name --usage
  (--public | --root)`, codes 0, 1 et 2 (T5).
- feat(pki): `Slot` dépose une clé et sa chaîne dans un seul PEM en `0600`, remplacé d'un
  coup : chemin contrôlé à chaque niveau, verrou, dossier de travail privé, `SlotError` et
  `SlotBusyError` (T17-T30).
- feat(pki): `Token` et `StepCa` obtiennent (`enroll`) et renouvellent (`rekey`) un
  certificat auprès d'une CA privée par `step`, et vérifient qu'elle répond (`health`) :
  jeton jamais affiché ni passé en argument, racine comparée avant tout envoi, paire
  rendue non jugée, `TokenError` et `StepError` (T31-T45).
- feat(pki): déroulés `enroll` et `renew` réglés par un TOML (`PkiConfig`,
  `load_config`, `ConfigError`) : paire jugée avant dépôt, renouvellement dans la marge
  seulement, rechargement du service relancé tant qu'il n'a pas réussi, simulation qui
  garde le jeton (T46-T49).
- feat(pki): commandes `linuxtools-pki enroll CONFIG --token-file F|- [--replace]` et
  `linuxtools-pki renew CONFIG`, avec `--dry-run` ; codes 0, 1, 2 et 3 (réenrôlement
  nécessaire) (T50).
- test(pki): `enroll` et `renew` vérifiés en CI avec les vrais `step` 0.31.1 et `step-ca`
  0.31.0, téléchargés à somme fixée (`tests/integration/fetch_step.sh`) ; README :
  marche à suivre si une clé est compromise (T51-T55).

### Sécurité

- fix(gpgkeys): durcissements issus de la revue, avant toute version publiée : contrôle
  du coffre à échec fermé, tmpfs prouvé, noms non UTF-8, messages d'un import
  interrompu (T19-T25, T27-T29).
- fix(pki): durcissements issus de la revue, avant toute version publiée : valeurs de
  `PkiConfig` validées, jeton refusé en argument, certificat refusé identifié, messages
  d'échec complets ; nom du fichier PEM limité à 235 octets ; `renew` refuse une clé
  inchangée ou une expiration qui recule (F01, F02, F04-F11).


## [6.5.0] - 2026-12-20

### Ajouté

- feat(keepassxc): `init --generate-key-file` et `--generate-password` (et
  `KeePassXC.create(generate_key_file=, generate_password=)`) génèrent le fichier-clé
  (32 octets aléatoires) et le mot de passe (32 caractères) de la base dédiée, en
  `0600`, sans jamais écraser ; sur échec, seuls les fichiers générés par l'appel sont
  retirés ; rappel de sauvegarde sur stderr, aucun secret en sortie (T3, T4). Aucun
  orphelin ni base indéchiffrable après une erreur d'E/S survenue après le lien : base
  liée, rien n'est retiré ; sinon seuls les fichiers générés par l'appel le sont, sans
  masquer l'erreur d'origine, le retrait (ou son échec) étant journalisé (T6, T10).

### Modifié

- feat(keepassxc): `load_config(absent_ok=…)` : `key_file` et `password_file` que
  `init` va générer n'ont pas à exister (défaut inchangé) (T2).

## [6.4.0] - 2026-12-20

### Ajouté

- feat(keepassxc): `KeePassXC.mkdir(folder)` et sous-commande `mkdir` créent un
  dossier et ses niveaux intermédiaires en une écriture atomique ; idempotent (`True`
  si créé, `False` si présent) ; mêmes garde-fous que `add` (marqueur, noms, niveau
  ambigu, corbeille, `DatabaseChangedError`) (T1-T4).

### Modifié

- feat(keepassxc): `add` sous la corbeille, dossier absent ou ambigu, signale la
  corbeille (et non plus un dossier absent ou ambigu) : la corbeille est vérifiée
  avant toute descente ; message commun « dossier dans la corbeille : refusé ».

## [6.3.0] - 2026-12-20

### Ajouté

- feat(keepassxc): clé privée SSH (OpenSSH ou PEM, multiligne) dans le mot de passe
  d'une entrée marquée `linuxtools:kind=ssh-key` (constantes `SSH_KEY_ATTRIBUTE`,
  `SSH_KEY_KIND`) ; aller-retour par `add`, `update` et la bibliothèque vérifié (T1).
- feat(keepassxc): `KeePassXC.ssh_add(query, *, lifetime=None)` écrit la clé sur le
  stdin de `ssh-add [-t N] -`, terminée par un seul saut de ligne ; refus sans rien
  lancer si le marqueur ou l'en-tête de clé privée manque ; rend le code de `ssh-add`,
  127 s'il est introuvable (T2).
- feat(keepassxc): sous-commande `linuxtools-keepassxc ssh-add [--lifetime N]
  REQUÊTE…`, code de sortie de `ssh-add` (T3).
- test(keepassxc): clé `ssh-keygen` restituée à un `ssh-agent` jetable puis listée
  par `ssh-add -l` (A-25) ; `openssh-client` installé au job d'intégration de la
  CI (T4).
- feat(keepass): pièces jointes KDBX 4 — `Entry.attachments` (nom → octets), clé
  `attachments` de `add_entry` (aucune version) et `update` (une version, l'historique
  garde l'ancien contenu), `Entry.delete_attachment(name)` (`KeyError` si absente) ;
  nom contrôlé comme une clé `custom` à l'écriture (`ValueError`), contenu autre que
  `bytes` → `TypeError` ; référence au pool absente, invalide ou hors du pool, ou
  `<Value>` portant son contenu en ligne (valide en KDBX, non produit par KeePassXC,
  non pris en charge) → `CorruptedDatabaseError`, sans contenu dans les messages
  (T6, F01, F03, F10, F12).
- test(keepass): interopérabilité des pièces jointes avec `keepassxc-cli` (A-26) —
  écrites par `keepass` et exportées par `attachment-export`, importées par
  `attachment-import` et relues par `keepass`, réécriture sans perte (T7) ; contenu
  remplacé exporté, pièce supprimée absente pour `keepassxc-cli` (F02).
- feat(keepassxc): clé SSH en pièce jointe, au format de l'agent SSH de KeePassXC —
  `ssh_key_attachments(path)` rend `{nom du fichier: clé, "KeeAgent.settings": XML}`
  (fichier 0600 sans lien, en-tête de clé privée exigé, fichier nommé
  `KeeAgent.settings` refusé) ; `NewEntry.attachments` (hors `repr`) ;
  `linuxtools-keepassxc add … --attach-key CHEMIN` contrôle la clé avant de lire
  stdin et pose le marqueur `linuxtools:kind=ssh-key`, le secret lu sur stdin étant
  la phrase de la clé (T8, F06, F08).
- feat(keepassxc): `ssh_add` en mode pièce jointe — la clé est l'unique pièce jointe
  hors `KeeAgent.settings` (plus d'une : refus sans rien lancer, message constant qui
  le dit), le mot de passe sa phrase, fournie par `SSH_ASKPASS_REQUIRE=force` et la
  nouvelle commande `linuxtools-keepassxc-askpass`, qui la lit dans un tube hérité
  (`pass_fds`) fermé en écriture avant le lancement : l'environnement ne porte que le
  chemin de l'aide et le numéro du descripteur ; phrase de plus de 1023 octets
  (`ASKPASS_MAX_BYTES`, limite de lecture d'OpenSSH) ou aide absente → refus sans
  rien lancer ; l'aide sans descripteur valide écrit une ligne sur stderr et rend 1
  (T9, F01, F02, F03, F04, F05, F07).
- docs: README, § keepassxc — stocker une clé SSH (mode champ, mode pièce jointe),
  `ssh-add`, aide askpass et limites ; trois commandes installées (T3, T10).

### Modifié

- refactor(keepass): les vues `Entry` et `Group` portent le pool de binaires du
  document (pièces jointes) : leur constructeur (réservé à `Database`) prend un
  nouvel argument `pool` obligatoire ; comportement inchangé (T5, F13).

### Corrigé

- fix(keepass): un nouveau champ `String` s'insère avant les `Binary` de l'entrée,
  dans l'ordre écrit par KeePassXC (F05).

## [6.2.0] - 2026-12-19

### Ajouté

- feat: commandes `linuxtools-keepassxc` et `linuxtools-chain` déclarées dans
  `[project.scripts]`, posées dans `~/.local/bin/` par `uv tool install` ;
  `linuxtools-keepassxc` exige l'extra `keepass` ; `python -m` reste équivalent
  (T1, T2, T3).
- docs: installation, mise à jour (nouveau tag ; `--force` seulement si un
  exécutable du même nom existe déjà) et désinstallation des commandes (F3) ;
  exemples des modules `chain` et `keepassxc` réécrits avec elles (T5).

### Corrigé

- fix(keepass): extra `keepass` absent : le message nomme l'extra et donne la
  réinstallation `uv tool install "linuxtools[keepass] @ …"` en plus de
  `pip install 'linuxtools[keepass]'` (F1).
- fix(keepassxc, chain): `--help` et les erreurs d'usage affichent
  `linuxtools-keepassxc` et `linuxtools-chain` au lieu de `python -m …` (F2).

## [6.1.0] - 2026-12-19

### Ajouté

- feat(keepassxc): module `linuxtools.keepassxc` (extra `keepass`), client `KeePassXC`
  d'une base KeePassXC dédiée aux scripts : base refusée sans le mot
  `linuxtools-keepassxc:scripts` dans sa description ; fichier-clé et fichier de mot de
  passe lus sans suivre de lien, propriétaire et mode `0600` exigés (T6).
- feat(keepassxc): configuration `~/.config/keepassxc-tools/keepassxc.toml` à schéma
  fermé, exemple `keepassxc.example.toml` empaqueté ; modèles `NewEntry`, `EntryQuery`
  et exceptions (`KeePassXCError`, `EntryNotFoundError`, `AmbiguousEntryError`,
  `EntryExistsError`, `DatabaseChangedError`) ; présents depuis 5.1.0 sans entrée (T4, T5).
- feat(keepassxc): `get_secret`, une seule entrée désignée par un mot entier du titre
  et/ou des attributs, corbeille exclue, échec fermé si aucune ou plusieurs (T7).
- feat(keepassxc): `add`, inscription sans jamais écraser, secret généré à défaut ;
  écriture refusée si le fichier a changé depuis sa lecture (T8).
- feat(keepassxc): `update_secret`, remplacement du secret d'une entrée existante
  (une version d'historique), pour la rotation d'un jeton (T8bis).
- feat(keepassxc): `copy_to_clipboard` (`wl-clipboard`), effacement après 1 à 300 s,
  seulement si le presse-papiers contient encore le secret (T9).
- feat(keepassxc): `pipe_secret`, secret écrit sur le stdin d'une commande, sans shell,
  argv ni environnement ; code de la commande, 127 si introuvable (T10).
- feat(keepassxc): `KeePassXC.create`, création exclusive de la base dédiée, marqueur
  posé, en `0600`, sans jamais écraser un chemin existant (T11bis).
- feat(keepassxc): CLI `python -m linuxtools.keepassxc` : `init`, `add`, `update`,
  `clip`, `pipe … -- …` ; secret lu sur stdin ou par `getpass`, jamais sur stdout ;
  `clip` interrompu par SIGINT, SIGHUP ou SIGTERM efface puis rend 130, 129 ou 143 (T11).
- test(keepassxc): interopérabilité `keepassxc-cli` sur des bases créées par
  `KeePassXC.create` (T13).
- feat(keepass): `custom` dans `EntryFields`, champs personnalisés posés à la création ;
  feat(filesystem): `write_bytes_atomic` ; feat(logging): `StderrLogger` ; présents
  depuis 5.1.0 sans entrée (T1, T2, T3).
- feat(keepass): `CreateOptions`, `EntryFields`, `EntryUpdate`, `EntryCriteria`,
  `GroupFields`, `GroupUpdate` et `GroupCriteria` sont exportés par
  `linuxtools.keepass` (types des signatures publiques) (F02).

## [6.0.0] - 2026-12-17

### ⚠️ Rupture

- refactor(webapi)!: `OAuth2Auth` exige `token_url` (mot-clé, sans défaut) ; le défaut
  Spotify est retiré et un `token_url` vide lève `ValueError`. Un socle générique ne
  porte aucun défaut propre à un fournisseur. Migration :
  `OAuth2Auth(id, secret, refresh, token_url="https://accounts.spotify.com/api/token")`
  (T1, T2, F05).

## [5.2.4] - 2026-12-17

### Modifié

- fix(credentials): `DotEnvCredentialProvider` lit le fichier sans interpolation :
  `${VAR}` reste littéral au lieu d'être résolu depuis `os.environ` ou une autre clé,
  même entre guillemets simples. Un `.env` qui s'appuyait sur `${VAR}` n'est plus résolu
  (T1, F05).

## [5.2.3] - 2026-12-13

### Corrigé

- fix(errors): `ErrorHandlerChain.handle_and_exit` est annotée `-> NoReturn` au lieu de
  `-> None` ; elle termine toujours par `sys.exit`, et les appelants n'ont plus besoin d'un
  `raise SystemExit` « jamais atteint » pour mypy. Aucun changement d'exécution (T1).

## [5.2.2] - 2026-12-13

### Corrigé

- fix(jobnotify): « -- » ajouté après `busctl --user` dans l'appel Notify ; un résumé
  commençant par « - » n'est plus lu comme une option (T1, F03). Les jobs déjà
  installés gardent l'ancien appel jusqu'à leur réinstallation.
- fix(notification): « -- » ajouté avant le titre et le message de `notify-send`
  (`DesktopNotifier`) ; un titre commençant par « - » ne fait plus échouer l'envoi (T2, F04).
- fix(notification): même correctif dans la fonction bash générée par
  `NotificationConfig.to_bash_function` (T3, F04).

## [5.2.1] - 2026-12-13

### Corrigé

- fix(chain): la notification bureau de succès (expiration -1) n'était pas envoyée,
  busctl lisant -1 comme option ; « -- » ajouté avant la commande (T1, T2).

## [5.2.0] - 2026-12-13

### Ajouté

- feat(credentials): `SystemdCredentialProvider`, lecture seule de
  `$CREDENTIALS_DIRECTORY/<clé en minuscules>` (secrets de `LoadCredential=` et
  `LoadCredentialEncrypted=`) ; nom hors dossier refusé (`None` + avertissement),
  exporté à la racine (T1, T2).
- fix(credentials): `SystemdCredentialProvider` rend les fins de ligne `\r\n` et `\r`
  intactes (lecture binaire puis décodage UTF-8) (T6, F02).
- test(credentials): test d'intégration `systemd-run --user` avec `LoadCredential=` (T4).
- feat(chain): module `linuxtools.chain`, chaîne de services systemd décrite en TOML :
  un timer, trois unités générées, runtime stdlib seule copié sur la cible (T1, T2) ;
  schéma TOML fermé, scope système ou utilisateur, notification Gotify ou bureau (T3).
- feat(chain): `python -m linuxtools.chain install|uninstall <toml>`, local ou SSH,
  `--dry-run` ; sondes en lecture seule, refus d'une étape non `oneshot` (T4, T5, T6).
- feat(chain): une seconde exécution simultanée de la chaîne est sautée et notifiée
  (T1, T2).
- feat(chain): « rien à faire » par `ExecCondition=` : le runtime lit la fin du job dans
  le journal (0 = à faire, 1-254 = rien à faire sans alerte, 255 = échec, `Condition*=`
  = succès ; attente bornée de 4,5 s, journal illisible = échec) (T19, F-04, A-12, A-13).
- feat(chain): clé TOML `nothing_to_do` (booléen strict) et argv `--step <unité>=nothing`
  à la place de `nothing_exit`, jamais publié : aucune migration ; `nothing_exit` est
  refusé comme clé inconnue (T20, F-04, A-09).
- feat(chain): l'installeur exige une ligne `ExecCondition=` sans `ignore_errors=yes`
  sur une étape `nothing_to_do` (sonde en lecture seule, dry-run compris) ; plus de
  lecture de `SuccessExitStatus` (T21, A-09).
- test(chain): tests d'intégration sur un vrai gestionnaire systemd user (unités
  jetables) : condition à 1, 255 et 0 (T22, A-12 à A-14).
- feat(chain): message pour un déclencheur d'étape non-timer conservé (T14, F08) ;
  refus d'une étape nommée comme une unité de la chaîne (T15, F09) ; argv invalide du
  runtime notifié quand le canal est lisible (T13, F05).
- feat(systemd): champ `exec_condition` de `ServiceConfig` et des loaders de service :
  rendu de `ExecCondition=` avant `ExecStart=` (T1).
- feat(chain): clé TOML `notify_success` (booléen strict, faux par défaut) : le runtime
  notifie un succès unique, seulement si toutes les étapes ont réussi ; option
  `--notify-success` du service `run` (T2, T3).
- test(chain): dry-run de l'installeur et banc systemd réel de la notification de
  succès (T4).

### Modifié

- feat(credentials): `CredentialChain.default()` et `CredentialManager.from_dotenv`
  placent `systemd-creds` en tête : un secret systemd gagne sur une variable
  d'environnement de même nom ; hors systemd, rien ne change (T3).
- `deploy.timer_deployer` : `probe_linger` devient une fonction de module (T4).
- refactor(chain): motifs et bornes uniques du runtime, importés par `spec` et
  l'installeur (T10, F02) ; fichier de la chaîne reconnu par une `Description` ancrée
  (T16, F10) ; durcissement des unités limité au scope système (T12, F04).
- refactor(chain): niveaux de notification en table `LEVELS` (icône, urgence,
  expiration, priorité Gotify) ; `CHANNELS[...]` reçoit le niveau (T3).

### Corrigé

- fix(chain): une unité à tiret initial est refusée et `--` précède les unités dans les
  commandes `systemctl` (T9, F01) ; installation rejouable après un échec partiel,
  `daemon-reload` avant le traitement des timers individuels (T11, F03).
- fix(chain): le rejeu d'une installation ne tolère l'échec de `disable --now` d'un
  timer que si son fichier est déjà absent (T17, F16).

## [5.1.0] - 2026-12-12

### Ajouté

- feat(webapi): `ForgejoClient.anonymous(...)`, client sans jeton ni en-tête
  `Authorization` pour la lecture publique (10 s, une tentative) ; le constructeur
  authentifié est inchangé (T1).
- feat(webapi): `ForgejoClient.get_latest_tag(owner, repo)` rend le nom du dernier tag
  ou `None` ; réponse mal formée : `ApiError` à message constant. `_latest_tag_name` lui
  délègue (T2).
- feat(updates): `check_and_notify_update(...)`, vérification de version contre le
  dernier tag, sans jamais lever (hors `ValueError` pour un nom de paquet invalide) ;
  tag validé en ASCII, causes d'échec à texte fixe (T3).
- feat(updates): une ligne de journal et une notification (gabarits par issue :
  nouvelle version, à jour, impossible) ; échec de notification en warning (T4).
- feat(updates): `check_and_notify_update` exportée à la racine (import paresseux,
  extra `http`) et dans `linuxtools.updates` ; docstring de `check_for_update`
  (client authentifié ou anonyme) (T5).

### Modifié

- `check_for_update` sur une réponse `tags` mal formée rend `checked=False` au lieu de
  lever une exception (T2).

### Corrigé

- fix(webapi): `ForgejoClient.anonymous()` crée sa session par défaut avec
  `trust_env = False` : `~/.netrc` / `$NETRC` ne peut plus injecter d'en-tête
  `Authorization` ; proxy et CA ambiants ignorés, session injectable (T7, F01).
- fix(updates): `check_and_notify_update` distingue des causes à texte fixe (réseau,
  réponse inattendue, accès refusé 401/403, dépôt introuvable 404, injoignable HTTP) ;
  toute exception du notifier est absorbée (nom de classe seul dans le warning) ;
  métadonnées sans version (y compris `KeyError` de Python 3.14+) : « version installée
  non reconnue » (T8 à T11, F02 à F07).
- fix(devtools): `bump-consumers` écrit le trailer `Assisted-by: Claude <noreply@anthropic.com>`
  au lieu de `Co-Authored-By: Claude Sonnet 5.5 <…>`, conformément à la règle des
  dépôts (jamais de co-auteur). L'option `--co-authored-by` devient `--assisted-by`
  (outil de mainteneur hors API publique).

## [5.0.0] - 2026-12-08

### ⚠️ Rupture

- refactor(deps)!: l'extra `network` (qui tirait `webapitools`) est supprimé, ainsi que
  la source uv et `allow-direct-references` : linuxtools ne dépend plus d'aucun projet
  maison, le cycle linuxtools ⇄ webapitools est cassé (T5).
- Migration des imports : `webapitools.core.<m>` → `linuxtools.webapi.core.<m>`,
  `webapitools.apps.{asus_router,router_actuator,forgejo}` →
  `linuxtools.webapi.apps.{…}`, `webapitools.apps._shared` (partie LAN) →
  `linuxtools.webapi.core.lan` ; installer `linuxtools[http]` au lieu de
  `linuxtools[network]`.

### Ajouté

- feat(webapi): paquet `linuxtools.webapi` (extra `http` = `requests`) : socle des
  clients d'API web (`core` : exceptions, auth, client, json_payload, pagination, lan)
  et clients `AsusRouterClient`, `AsusRouterActuator`, `ForgejoClient`, copiés à
  l'identique depuis webapitools 0.19.1 ; garde d'import qui indique
  `pip install 'linuxtools[http]'` si `requests` manque (T1 à T3, T7).

### Modifié

- refactor(webapi): `network.router` et `updates` utilisent `linuxtools.webapi` (T4).

- feat(devtools): `bump-consumers --open-prs` ouvre la PR de chaque consommateur par push
  AGit (`refs/for/<base>`, SSH, sans jeton), base lue depuis `origin/HEAD`, URL de la PR
  dans le rapport ; incompatible avec `--no-push` ; sans l'option, rien ne change.

## [4.1.0] - 2026-12-06

### Ajouté

- feat(keepass): module `linuxtools.keepass` (extra `keepass`) — codec KDBX 4 bas
  niveau : lecture (`load`) et écriture (`dump`, `KdbxFile.new`) ; chiffrements AES-256 et ChaCha20 ; dérivation
  AES-KDF, Argon2d et Argon2id ; clé composite mot de passe et/ou fichier-clé (binaire,
  hexadécimal, XML v1 et v2) ; extra `keepass` (`pycryptodomex`, `argon2-cffi`) ;
  exceptions `KeePassError`, `CredentialsError`, `CorruptedDatabaseError`,
  `UnsupportedFormatError` (T1 à T8).
- feat(keepass): KDBX 3 et Twofish refusés (`UnsupportedFormatError`) avant toute
  dérivation de clé (T1 à T8).
- feat(keepass): API publique du lot 2, exportée par `linuxtools.keepass` (`__all__`) :
  `Database` (`create`, `open`, `from_bytes`, `to_bytes`, `save`, `root`,
  `recycle_bin`), `Group` et `Entry` (lecture, `update`, champs personnalisés, `add_entry`,
  `add_group`, `move_to`, `delete`, `find_entries`, `find_groups`, `group_at`, sans XPath),
  `AutoType`, `Cipher`, `KdfAlgorithm`, `KdfSettings` et les exceptions (T9 à T12).
- feat(keepass): `Database.save()` atomique : sérialisation complète avant toute
  ouverture, temporaire du dossier cible, mode conservé (sinon 0600), `os.replace`, `fsync`
  du fichier et du dossier, lien symbolique conservé, temporaire supprimé sur exception ;
  chemin retenu en absolu (T12, F33).
- test(keepass): intégration KeePassXC (`keepassxc-cli`) : base écrite par le module
  relue par KeePassXC et inversement ; job d'intégration de la CI (T13, F24).
- feat(keepass): historique des entrées (une version par mutation, borné par
  `HistoryMaxItems`, vues en lecture seule), corbeille (`trash()`,
  `Database.empty_recycle_bin()`), écriture des tags, des icônes et de la saisie
  automatique (T14 à T16, F31, F34).
- feat(keepass): `Database.deref(texte)` résout les références
  `{REF:<T|U|P|A|N|I>@<T|U|P|A|N|I>:<texte>}` (recherche exacte depuis la racine,
  première entrée trouvée, imbrication bornée à 10 niveaux ; référence non résolue
  laissée telle quelle) (T17) ; recherche corbeille comprise (F39) ; au plus 1000
  résolutions par appel et sortie d'au plus 1 Mio, au-delà la référence en cours est
  laissée telle quelle (F38).
- feat(keepass): `Database.name`, `description` et `recycle_bin_enabled`
  modifiables, avec leurs dates `…Changed` ; `cipher` et `kdf` en lecture seule (T18).
- test(keepass): aller-retour par fonction (écrire, `to_bytes`, `from_bytes`, relire)
  sur la fixture KeePassXC riche, pièces jointes conservées octet pour octet (T19, A-09).
- test(keepass): test d'acceptation A-11 sur copies de bases réelles
  (`tests/integration/test_keepass_acceptation.py`, T20) : **à lancer à la main par
  l'utilisateur avant le tag**, jamais par `make test` ni la CI ; non exécuté à ce jour.

### Sécurité

- fix(keepass): tout texte écrit (champs standards et personnalisés, nom de groupe,
  nom de base, `create(name=...)`) est contrôlé en un point unique : un caractère hors
  XML 1.0 lève `ValueError` sans la valeur, avant toute modification, et `save()` ne
  remplace donc jamais une base saine par une base illisible (F19).

- fix(keepass): bornes de coût des paramètres KDF (Argon2 : 10 000 passes, 4 Gio, 256
  voies ; AES-KDF : 10^9 tours), contrôlées avant toute dérivation ; version Argon2
  lue et honorée ; fichier-clé XML avec DOCTYPE haché tel quel (F01 à F04).

### Corrigé

- fix(keepass): icône booléenne et booléens non `bool` refusés (`TypeError`) à
  l'écriture (F36, F37) ; `HistoryMaxItems` validé avant toute écriture, `update()` sans
  champ sans effet (ni version ni date), tag bordé d'espaces refusé (F41 à F43) ;
  `trash()` d'un nœud déjà dans la corbeille ou contenant la corbeille : `ValueError`
  (F44, F45).

- fix(devtools): `bump-consumers` expose le venv du bumper en `.venv` dans le worktree
  temporaire ; un hook `pre-commit` qui lit `.venv/bin/ruff` (via `make lint`) ne
  faisait plus échouer le bump (`fedora-post-install`).

## [4.0.0] - 2026-12-06

### Ajouté

- feat(devtools): sous-commande `check-conformity` de `linuxtools.devtools` (outil de
  mainteneur, hors API publique) : contrôle en lecture seule la conformité des projets
  à la base commune décrite par la politique `base-commune.toml` (schéma fermé,
  dérogations motivées par projet, R-00 non dérogeable) et rend un tableau Markdown
  `Projet | Règle | Écart`
  sur stdout, règles non évaluées et dérogations appliquées comprises ; journal sur
  stderr. Sortie 0 (aucun écart et toutes les règles évaluées), 1 (au moins un écart ou
  une règle non évaluée), 2 (usage, politique invalide
  ou extra absent, sans rapport sur stdout). Un projet n'est « OK » que sans écart ni
  règle non évaluée ; `make check-conformity` ajoute une ligne lisible sur stderr au
  code 1 (T32, T35). Options `--root`, `--policy`,
  `--only` / `--exclude` ; cible `make check-conformity` (T2, T3, T8, T10, T11).
- feat(devtools): règles R-00 (fichier de projet absent ou illisible) et R-01 à R-23 :
  `pyproject.toml`, backend de build, épinglage de ruff et mypy, `ci.yml`, `py.typed`,
  ruff, mypy strict, couverture, bandit, cibles du Makefile, hook `pre-commit`, dépôt
  git (T4 à T7, T9). R-12, R-13 et R-20 reconnaissent le programme réellement lancé
  (variables de make résolues, séparateurs, préfixes et options de uv) ; R-18 les modules
  de la lib maison ; R-05 vérifie le layout quel que soit le backend (T14, T15, T20,
  T22, T25, T29). Une ligne de commande abandonnée (au-delà de 2000 caractères, brute
  ou après résolution) ou un budget d'analyse dépassé (200 000 caractères résolus par
  projet) donne un écart, jamais un silence ; les lancements sont calculés une fois par
  projet, sous forme compacte, l'écart d'analyse n'étant émis qu'une fois, par R-12
  (T33, T37). Un lancement n'est **bloquant** (R-13 : mypy, R-22 : `make lint` et
  `make test` du hook) que sous une forme reconnue : une commande ou une chaîne de
  `&&`, sans `|`, `||`, `;`, `&`, antislash final ni préfixe `-` de make, sans `if:`,
  `continue-on-error` ni `set +e`, sans `.IGNORE`, `-i`/`-k`/`--ignore-errors` ni
  `MAKEFLAGS` équivalent, sans `exit` qui précède le lancement ; les lignes continuées
  d'une recette sont jointes. Tout autre cas est douteux : écart. R-12 attend l'inverse (pip-audit advisory) et ne reconnaît que
  `continue-on-error: true` ou `${{ true }}`, ou une commande finissant par `|| true` /
  `|| :` sans autre séparateur (T36). La ligne « non évalué » indique le motif d'un
  `src` ou d'un `.git` illisible ; aucun projet à contrôler (tous exclus) sort en 2
  (T37). Sémantique du hook (R-22) : l'échec doit arrêter le hook (`set -e`,
  `set -eu`, `-o errexit` ou `|| exit N`), `set +e` / `set +o errexit`
  l'annule, un `exit` non nul littéral (garde) ne coupe plus l'analyse ; `MAKEFLAGS`
  avec `export` / `override` reconnu ; jonction des lignes continuées linéaire ; motif
  « illisible » donné règle par règle ; README : limites connues (T38). Une chaîne de
  `&&` ne garde que sa dernière commande (R-13 et R-22, règle partagée ; toute la chaîne
  avec `|| exit N`) ; limite connue `if true; then exit 0; fi` (T39).
- feat(devtools): lecture des fichiers durcie, entrées non fiables comprises : lecteur
  sûr unique (liens symboliques jamais suivis, plafond de taille), `read_project` ne
  lève jamais pour un fichier de projet, un défaut de parseur rend le fichier
  illisible (R-00), un défaut inattendu sur un projet devient un écart R-00 « contrôle
  interrompu » sans que les autres projets soient perdus. Un alias YAML rend `ci.yml`
  illisible (R-00) ; un `src/` ou un `.git` illisible rend les règles concernées (R-05,
  R-14, R-23) non évaluables au lieu d'un faux constat ; le motif d'un fichier rejeté par
  son parseur et l'avertissement d'un contrôle interrompu portent le type de l'exception,
  jamais son message (T12, T13, T21, T26 à T28, T30, T35).
- feat(devtools): politique plus stricte : dérogation en double, schéma non strict ou
  trop imbriqué refusés ; sélection `--only` / `--exclude` partagée avec
  `bump-consumers` (T18, T21, T22) ; une dérogation à R-00 est refusée (T32).
- feat(devtools): le journal du contrôle part sur stderr, stdout est réduit au tableau
  (T16).
- build(devtools): extra optionnel `conformity` (PyYAML, lecture des `ci.yml`), importé
  à l'exécution seulement ; `types-PyYAML` dans le groupe `dev` (T1).
- feat(devtools): le nom du dépôt de la politique par défaut (`python-base`) est
  provisoire, à confirmer ; en attendant, passer `--policy`.

### Modifié

- **Rupture** : Python 3.12 minimum (`requires-python = ">=3.12"`, matrice CI 3.12 à
  3.14) ; `ConfigFileLoader[T]` en syntaxe PEP 695 (T6).
- build(deps): outillage de la base commune : ruff 0.17.1, mypy 2.3.1, `setup-uv`
  0.13.10 ; `noqa: PLR0917` motivé sur 3 signatures (T3, T4, T5).
- refactor(devtools): `Makefile` source unique des commandes : `PATHS`, cible `format`,
  `format-check` absorbée par `lint` (ruff, format, bandit, mypy), `test-unit` alias de `test`, `ci.yml` validé par un test YAML ; hook et CI appellent
  `make lint` et `make test` (T1). Concaténations implicites parenthésées (T2).

### Corrigé

- fix(devtools): `ARGS` et `TAG` de `make bump-consumers` ne sont plus développés par
  make (une valeur `$(shell …)` ne s'exécute plus) : le Makefile les retire de
  l'environnement et n'exporte que leur texte brut (T17).

## [3.3.0] - 2026-11-28

### Ajouté

- feat(jobnotify): sonde `FwupdProbe` (kind `fwupd`) au catalogue fermé : détecte un
  firmware préparé qui attend le redémarrage (`UpdateState == 4` dans
  `fwupdmgr get-devices --json`, lu par le runtime avec une commande fixe). Issues :
  `SUCCESS_RESTART` (prime sur `FAILURE`), `NOTHING`, `DONE_NO_DETAIL`, `FAILURE`,
  `INTERRUPTED`, jamais `SUCCESS` ; `end_texts` doit couvrir ces cinq issues.
  Sortie plafonnée à 1 Mio et analysée défensivement ; rien du JSON (numéros de série,
  noms) n'est conservé ni journalisé. `PROBE_COMMANDS` et `DESCRIPTOR_VERSION` sont
  inchangés. Exportée par `linuxtools.jobnotify` et `linuxtools`.

## [3.2.1] - 2026-11-28

### Corrigé

- fix(systemd): `SystemdExecutor.get_status` lit l'état par `probe` (lecture seule), donc
  même en `--dry-run` : `NotifiedJobInstaller.sync` et `run_in_progress` détectent un
  run en cours en simulation (revue F02 de `fedora_post_install`). En dry-run,
  `get_status` et `is_active` exécutent donc réellement `systemctl show`, y compris
  sur l'hôte distant via `SshCommandExecutor` (une connexion ssh est ouverte). Il en va
  de même, par la même sonde, pour toutes les autres lectures seules : `show_environment`,
  `show_property`, `is_enabled`, `is_masked`, `list_units`, `list_unit_files` et
  `list_timers` (replis texte compris). Les mutations (`daemon-reload`, `enable`,
  `disable`, `start`, `stop`, `restart`, `mask`, `unmask`) restent simulées en dry-run.
- fix(systemd): en dry-run, un échec réel de `show_environment`, `show_property`,
  `list_units`, `list_unit_files` ou `list_timers` (bus injoignable, `systemctl`
  absent) lève désormais `RuntimeError` là où la simulation rendait un résultat vide.
  En scope `user`, `NotifiedJobInstaller` lit désormais en dry-run le vrai
  environnement et le vrai `UnitPath` du gestionnaire.

## [3.2.0] - 2026-11-27

### Ajouté

- feat(jobnotify): module `linuxtools.jobnotify`, brique « job systemd notifié » : un
  `NotifiedJob` (données seules, validées, `to_descriptor()` JSON strict) décrit un
  service surveillé ; `NotifiedJobInstaller` (`sync(*, enabled, dry_run)`,
  `run_in_progress()`) installe ou retire le runtime, le descripteur, le compagnon
  `systemd-inhibit` (si `lock=True`), le drop-in et l'autostart, avec un seul
  `daemon-reload`. Notifications de début, de fin selon l'issue (`Outcome`) et de
  rattrapage à la reconnexion, en scope `system` (chaque session graphique) ou `user`.
  Sondes `NoProbe`, `FingerprintProbe`, `Dnf5Probe` ; exports depuis `linuxtools`,
  chargés à la demande (T1 à T7).
- feat(jobnotify): `runtime.py` en stdlib seule, copié tel quel sur le poste et lancé
  par `/usr/bin/python3 -I` hors venv, qui rend toujours 0 ; descripteur relu en échec
  fermé (`O_NOFOLLOW`, propriétaire, droits, schéma). Test de contrat : stdlib seule,
  binaires en chemins absolus, ni `exec` ni import dynamique, `subprocess` confiné
  (T2 à T5).
- feat(jobnotify): catalogue fermé (en lecture seule) de sondes `PROBE_COMMANDS` : la commande d'une sonde
  `fingerprint` est fixée (aujourd'hui `/usr/bin/flatpak list` et ses options
  `--system`, `--user`, `--app`, `--runtime`, `--columns=`), contrôlée par
  `NotifiedJob` et par le runtime ; toute autre commande est refusée (T15, T18, T20,
  T22).
- feat(systemd): `SystemdExecutor.show_environment()` et
  `SystemdExecutor.show_property(property_name, unit_name=None)`, publiques et héritées
  par `UserSystemdExecutor` : environnement du gestionnaire (`show-environment`) et
  propriété d'une unité (`show -p --value`) ; un échec de `systemctl` lève
  `RuntimeError`, jamais une valeur vide (T18, T20).

### Modifié

- feat(jobnotify): en scope `user`, les `XDG_DATA_HOME`, `XDG_CONFIG_HOME` et
  `XDG_STATE_HOME` sont lus dans l'environnement du gestionnaire `systemd --user` et
  fixés dans les unités et l'autostart ; le dossier des unités vient de `UnitPath`. Un
  lien symbolique du home (stow) est suivi si sa cible reste sous le home ; en système
  tout lien est refusé (T16, T18, T19, T20).
- feat(jobnotify): après chaque installation réelle (`sync(enabled=True)`, hors dry-run)
  en scope `user`, post-condition : le dossier des unités figure dans `UnitPath` et les
  unités chargées (`LoadState=loaded`) référencent les fichiers écrits, sinon
  `RuntimeError`. Une unité surveillée `not-found` ou masquée, ou un compagnon masqué,
  n'est qu'un avertissement ; tout autre état non chargé est une erreur (T20, T23, T24).
- fix(systemd): `SystemdExecutor.get_status()` lit `ActiveState` (`show -p … --value`)
  au lieu de `is-active` : mêmes valeurs rendues, mais les codes 3 et 4 de `is-active`
  ne sont plus journalisés en ERROR par l'exécuteur de commandes (T24). Prérequis :
  `show --value` exige systemd >= 230 (valeur vide sur un hôte plus ancien).

### Corrigé

- fix(jobnotify): passes de revue 1 à 5 (T15 à T24) : nom du job dans les lignes `Exec`,
  constantes de validation uniques, retrait des `ids/<uid>` et des dossiers vides sous
  `/run`, refus de l'installeur `user` en root, retrait tolérant un lien orphelin ou un
  composant illisible sans sudo, journalisation d'un reload en échec sans masquer
  l'erreur d'origine (y compris quand le retrait est appelé depuis un `except`),
  catalogue `PROBE_COMMANDS` en lecture seule.

## [3.1.1] - 2026-11-23

### Corrigé

- fix(deploy): le `run.sh` généré par `UsbExporter` (mode `venv`) ne glisse plus de `--`
  dans les arguments du CLI : `run.sh --help` et les options placées avant la commande
  (`--config …`) sont transmises telles quelles. Test de contrat qui exécute le vrai
  `run.sh` (T1). Les clés déjà exportées gardent l'ancien `run.sh` jusqu'au prochain export.

## [3.1.0] - 2026-11-22

### Ajouté

- feat(vaults): module `linuxtools.vaults` : `VaultCatalog` (`load`, `roles`, `root`,
  `role_of`, `domaines`) et `VaultCatalogError` (sous-classe de `ConfigurationError`),
  exportés depuis `linuxtools`. Catalogue des vaults par rôle, lu dans
  `~/.config/vault-tools/vaults.toml` (XDG, sans cascade `/etc`) ; emplacements et
  domaines lus dans les notes de conventions de l'utilisateur via un parseur privé de
  tableaux Markdown (blocs de code CommonMark ignorés, segments vides refusés).
  Échec fermé : toute anomalie (TOML ou UTF-8 invalide, chemin relatif, `~utilisateur`
  inconnu, boucle de liens) lève `VaultCatalogError` nommant le fichier et, le cas
  échéant, la clé. Exemple empaqueté `vaults.example.toml`. Aucun nom de vault dans `src/`, garde de test
  associée ; test de contrat sur fixtures anonymisées et test sur la configuration
  réelle du poste (sauté si absente).
- test(api): test global « tout booléen public est mot-clé seul » : un cas par
  paramètre booléen (annotation `bool` ou `bool | None` résolue, y compris
  `Optional`, `Union`, `Annotated`, `Literal[True]`, alias (simple affectation
  `Flag = bool` ; `NewType`, `TypeVar` et PEP 695 non reconnus, aucun alias de `bool`
  de ce type dans `src/`) et chaînes `__future__`, ou défaut `True`/`False`) de chaque fonction, `__init__`, `__new__`, `__call__`,
  méthode publique (bases non exportées et classes imbriquées comprises) exportée par
  `__all__` ou définie dans un module de paquet sans `__all__` (`linuxtools.devtools`) :
  64 cas. Les champs de dataclass (24) et de `NamedTuple` (`AutomountSettings`) restent
  positionnels (décision 3.0.0) : seuls le `__init__` et le `__new__` générés sont
  exemptés. Dérogations `EXCEPTIONS` (identifiant → raison) vide ; une raison vide,
  une entrée périmée ou inutile fait échouer. Un module du paquet qui ne s'importe pas
  fait échouer explicitement ; seule l'absence d'un extra optionnel connu (`webapitools`,
  `pydantic`, `dotenv`, `keyring`) est tolérée, tout autre import tiers manquant, ou
  sous-module introuvable d'un extra installé, fait échouer. Aucun changement de `src/`.

### Modifié

- chore: version 3.1.0 (module `vaults`).
- build: backend de build hatchling à la place de setuptools (base commune 6/6) ;
  contenu du wheel identique (`linuxtools/**` et `py.typed`, seul `dist-info` change :
  plus de `top_level.txt`). `allow-direct-references` activé pour l'extra `network`
  (webapitools épinglé par URL git) ; sdist borné : il gagne `tests/`, `examples/`,
  `CHANGELOG.md`, `Makefile`, `.githooks/pre-commit`, `.forgejo/workflows/ci.yml`
  (nécessaires aux tests du sdist) et `.gitignore` (ajouté d'office par hatchling), et
  perd `setup.cfg` et `*.egg-info`. Garde-fou ajouté : aucune référence directe dans
  `[project].dependencies` ni dans les extras, hors liste blanche `network`.
  `make clean` garde `build/` (résidu setuptools des clones existants) et vise
  `src/*.egg-info/` au lieu de `*.egg-info/` à la racine.
- test(couverture): couverture portée à 100 % (lignes et branches), `fail_under` = 100
  (base commune 5/6). Code injoignable supprimé : `venv_release._prune`, `line_editor`
  (garde de section et boucle de `_uncomment_line`), `network` scanner et reservations
  (gardes et `_normalize_ip`), stubs de Protocol réduits à leur docstring. Aucun
  changement d'API publique.
- refactor(lint): ruff ALL appliqué à src/ (base commune 4b/6) : le bloc temporaire de
  per-file-ignores est retiré ; aucun changement d'API publique ni de comportement
  nominal, sauf `BashScriptInstaller.__init__` qui lève désormais
  `TypeError("file_manager est requis")` si `file_manager` est None, au lieu d'un
  `AttributeError` différé au premier appel. Cas limites : les `assert` d'invariant
  deviennent des `RuntimeError("invariant rompu …")` (actifs aussi sous `-O`) ; un
  chemin vide `""` lève `IsADirectoryError` au lieu de `FileNotFoundError` (toujours
  un `OSError`). Les `# noqa` restants portent leur raison
  (imports locaux contre les cycles d'import ou les dépendances optionnelles,
  `subprocess` sur commandes construites, `print` des modules de sortie console).

### Corrigé

- test(couverture): les tests de couverture ne dépendent plus de la machine : la
  détection d'interface réseau (`_detect_interface`) est testée sur un faux arbre sysfs
  (constante `_SYS_NET`, aucun changement de comportement), et l'échec de création d'un
  point de montage est simulé au lieu de viser `/root` et `/etc` (le test écrivait hors de
  `tmp_path` quand il tournait en root). La CI en conteneur root sans Wi-Fi passe à 100 %.
- fix(systemd): `_write_unit_content` ferme le descripteur de fichier si `fchmod` échoue
  après l'`os.open` ; il restait ouvert (fuite de fd sur ce chemin d'erreur). Le motif
  `os.open(O_NOFOLLOW)` + `os.fchmod` est inchangé.
- fix(dotconf): le décommentage d'une ligne par `SectionAwareEditor.ensure_block`
  conserve désormais son indentation et sa fin de ligne d'origine (`\r\n` comme
  `\n`) ; il supprimait l'une et transformait l'autre (CRLF devenait LF).
- fix(devtools): `bump-consumers` n'expose plus `UV_NO_SOURCES` au `git commit` du
  consommateur : le verrou étant déjà régénéré sans sources, `UV_FROZEN=1` couvre
  `uv run` (avec ou sans `--frozen` / `--no-sync`). Un hook qui lance `uv run --frozen`
  (`fedora_post_install`) ne fait plus échouer le commit (« the argument '--frozen'
  cannot be used with '--no-sources' »). Limite : un hook qui passe `--locked`
  explicite n'est pas couvert (uv ignore alors `UV_FROZEN` ; même effet attendu pour
  `--no-frozen`), documentée dans le README.
- fix(devtools)!: `UV_NO_SOURCES` rejoint les variables d'environnement refusées par
  `bump-consumers` (avec `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `UV_FROZEN`,
  `UV_LOCKED`, `UV_NO_SYNC`, `UV_PROJECT`, `UV_PROJECT_ENVIRONMENT`) : exportée par
  l'opérateur, elle fuitait dans le hook de commit. La liste du [3.0.0] ci-dessous
  est donc complétée de cette variable.

## [3.0.0] - 2026-11-19

### Ajouté

- feat(devtools): commande `bump-consumers vX.Y.Z` (package
  `linuxtools.devtools`, outil de mainteneur hors API publique, lancé par
  `python -m linuxtools.devtools`, sans point d'entrée). Elle monte le pin
  `linuxtools @ git+https://git.ricfasohel.fr/fred/linuxtools.git@vX.Y.Z` des
  projets consommateurs sur une branche `chore/pin-linuxtools-X-Y-Z`, dans un
  worktree temporaire basé sur `origin/<défaut>` : réécriture du seul pin,
  entrée « Modifié » du CHANGELOG, régénération d'`uv.lock` (changements
  limités à la fermeture de `linuxtools`), `uv sync --no-sources`, contrôles
  du consommateur, commit puis push vérifié vers `origin`. Options `--root`,
  `--only`/`--exclude` (exclusives), `--dry-run`, `--no-push`,
  `--co-authored-by`. Statuts À JOUR, EN ATTENTE, SIMULÉ, POUSSÉ, COMMITÉ
  (succès), REFUSÉ, BLOQUÉ, ÉCHEC, PUSH ÉCHOUÉ (code 1) ; usage ou
  environnement invalide : code 2. Jamais de PR, de tag ni de force ; refus en
  root et si `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `UV_FROZEN`,
  `UV_LOCKED`, `UV_NO_SYNC`, `UV_PROJECT` ou `UV_PROJECT_ENVIRONMENT` est
  défini ; tag vérifié par `git ls-remote` sur l'URL Forgejo de linuxtools
  (T1 à T8, F01 à F28).
- feat(devtools): contrat `[tool.linuxtools.consumer]` du `pyproject.toml`
  consommateur, **obligatoire** (sans lui : REFUSÉ) : `sync-args` (liste
  blanche : `--all-extras`, `--all-groups`, `--extra NOM`, `--group NOM`) et
  `checks` (liste d'argv exécutés depuis le venv temporaire) (T1, F10).
- build(make): cible `bump-consumers TAG=vX.Y.Z [ARGS=...]` ; `TAG` et `ARGS`
  passent par l'environnement, jamais interprétés par le shell (T8, T20/F11).
- build(make): cible `format-check` (`ruff format --check` sur `src/` et les
  tests de `linuxtools.devtools`), source unique du gate de format appelée par
  `make lint`, le hook pre-commit et la CI (T21/F12, T31/F22).
- test(devtools): test d'intégration de `ConsumerBumper` avec un vrai git
  (origin nu) et un `uv` bouchonné (T9).

### Modifié

- **BREAKING** refactor(lint): ruff `FBT` sur `src/` : tout paramètre booléen
  devient **mot-clé seul** (`*,` avant lui). Les paramètres à défaut qui
  suivent le booléen deviennent eux aussi mot-clé seul (ex. `stdin` de `run`,
  `timeout` et `logger` des notifiers, sauf `timeout` de `TelegramNotifier`
  qui reste positionnel). Un appel positionnel lève `TypeError`.
  Touchés, par module :
  - `commands` : `CommandExecutor` (`run`, `run_streaming`, sans `__init__`),
    `LinuxCommandExecutor` (`__init__`, `run`, `run_streaming`),
    `CommandBuilder.with_option_if`, `CommandFormatter` et
    ses sous-classes (`format_start`, `format_start_streaming`,
    `format_dry_run`, `format_line` : `is_root` mot-clé seul) ;
  - `cli` : `DryRunContext.__init__` (`dry_run`) ;
  - `config` : `XdgAppConfig.init_config_file` ;
  - `deploy` : `Deployer.__init__` et `Deployer.for_target`,
    `SshCommandExecutor.run` / `run_streaming`, `VenvInstaller.install` ;
  - `identity` : `UserManagerBase.ensure_user`, `LinuxUserManager.ensure_user` ;
  - `logging` : `FileLogger.__init__`, `RotatingFileLogger.__init__` ;
  - `notification` : `DesktopNotifier`, `SmtpEmailNotifier`, `TelegramNotifier`
    (`__init__`), `ExecutionReport.add_step` et `ExecutionReport.step`
    (`reraise`) ;
  - `scripts` : `CliInstaller.install`, `LinuxCliInstaller.install` ;
  - `systemd` : `install_mount_unit`, `enable_mount` (`with_automount`),
    `disable` (`ignore_errors`), `SystemdExecutor.enable_unit` (`now`) /
    `disable_unit`, `AutomountInstaller.install`, `SystemdUnitExporter.export`
    et `SystemdUnitExporter.to_toml` (`enabled`, `requires_exec`),
    `SystemdUnitRestorer.restore`, `__init__` des gestionnaires d'unités
    (`remote_write` mot-clé seul) : celui de `UnitManager` (hérité par
    `LinuxMountUnitManager` et les bases service/timer), celui de
    `UserUnitManager`, et le propre `__init__` de
    `Linux{Service,Timer,UserService,UserTimer}UnitManager`.
    L'`__init__(logger, executor)` de `LinuxMountUnitManager` n'a pas
    changé ;
  - `devtools` : `BumpConsumersCommand.make_executor` (`dry_run`),
    `ExecutorFactory` devient un `Protocol`
    (`__call__(logger, *, dry_run)`).
  - Les dataclasses `WriteOutcome` et `PhaseOutcome` ne changent pas : leurs
    champs restent positionnels (`WriteOutcome(True)` fonctionne toujours).
    Écrire `success=` reste recommandé pour la lisibilité, sans être imposé.
  - `CommandFormatter._prefix` (méthode privée, mais appelée par les
    formatters tiers depuis leur `_decorate`) : `is_root` est mot-clé seul ;
    un appel `self._prefix(is_root)` lève `TypeError`, écrire
    `self._prefix(is_root=is_root)`.

  Migration : repérer les appels positionnels avec `mypy --strict` (au minimum
  `--check-untyped-defs`) sur le code consommateur (« Too many positional
  arguments »), puis nommer l'argument. Sans l'une de ces options, mypy ne
  contrôle pas le corps des fonctions non annotées (`def main(args)`).
  `ruff check --select FBT` n'est qu'un appoint : il ne signale que
  les booléens littéraux (`DryRunContext(True)`) et pas
  `DryRunContext(args.dry_run)`, et il signale aussi des appels qui ne cassent
  pas (`WriteOutcome(True)`).
  Ex. `Deployer(t, i, v, log, True)` ->
  `Deployer(t, i, v, log, dry_run=True)` ;
  `executor.run(cmd, None, None, None, True)` -> `executor.run(cmd, probe=True)` ;
  `DryRunContext(args.dry_run)` -> `DryRunContext(dry_run=args.dry_run)`.
- refactor(lint): ruff `ALL` (base commune 3/6) : règles de la base commune
  activées, `tests/` entièrement corrigé (445 alertes) et désormais contrôlé
  par `ruff check src/ tests/` (Makefile, hook, CI) ; les règles encore en
  alerte sur `src/` sont ignorées dans un bloc temporaire, retiré à l'étape 4/6.
- chore(git): `.git-blame-ignore-revs` (commit de reformatage à 88, base commune
  2/6), activé par `make hooks` (`blame.ignoreRevsFile`) ; fichier parasite
  `=2.0` retiré de la racine.
- refactor(format): longueur de ligne ruff portée de 79 à 88 (base commune
  2/6) ; `src/` et `tests/` reformatés par `ruff format` seul (AST identique
  avant/après) ; le gate `make format-check` couvre désormais tout `src/` et
  `tests/` (T1 à T3).
- build(lint): `make lint` exécute d'abord `format-check`, et la CI et le hook
  pre-commit appellent la même cible (T21, T31/F22).
- refactor(pyproject): outillage de développement en `[dependency-groups]`
  (`dev`, `test`) au lieu des extras du même nom, qui ne sont plus publiés
  dans le wheel ; `dev` ne recopie plus les dépendances d'exécution ; CI en
  `uv sync --all-extras` ; `allowed-confusables` et convention Google de ruff
  ajoutés. Base commune, étape 1/6.

### Corrigé

- fix(devtools): ne plus importer `linuxtools.updates` (extra `network`) ;
  job `test-integration` rouge (F29).

## [2.11.1] - 2026-11-10

### Corrigé

- fix(systemd): `validate_unit_name` et `validate_full_unit_name` acceptent
  les séquences d'échappement `\xNN` (`\x` + 2 chiffres hexadécimaux
  minuscules) produites par `systemd-escape --path`, donc
  `SystemdExecutor` et `UnitPorter` ne rejettent plus
  `media-nas\x2dbackup.mount`. Restent refusés : tout autre backslash, `\x`
  tronqué, `\xZZ` ou majuscule, `/` littéral et `..`, et les échappements de
  caractères de contrôle (`\x00` à `\x1f`, `\x7f`, ex. `\x0a`).
  **Changement de comportement** : un échappement n'est pas admis en premier
  caractère du radical (`\x2ecache-x.mount`, `\x2dx.mount` refusés, le premier
  caractère reste alphanumérique). `validate_service_name` est inchangé
  (T1, T2, T7).
- fix(systemd): `path_to_unit_name`, `MountConfig` et `AutomountConfig`
  (`where`) refusent un backslash littéral dans le chemin (`ValueError`) :
  `/media/a\x2fb` donnait un nom d'unité refusé par systemd et en collision
  avec un nom légitime (T4, T5).
- fix(systemd): `ServiceConfig.syslog_identifier` refuse tout backslash,
  donc `\xNN` n'y est pas admis (T6).

## [2.11.0] - 2026-11-08

### Ajouté

- feat(logging): `purge_old_logs(log_dir, pattern, *, max_age_days=90,
  keep=None, dry_run=False)` (exportée par `linuxtools.logging`, avec
  `DEFAULT_RETENTION_DAYS`) supprime les fichiers de logs de plus de
  `max_age_days` jours dans un dossier (T1, T2). Seuls les fichiers réguliers
  dont le nom correspond au motif (`fnmatch`, sans séparateur de chemin) sont
  visés : liens symboliques, sous-dossiers et fichiers hors motif sont
  conservés, `keep` (suivi si lien symbolique) n'est jamais supprimé. Parcours
  par descripteur de dossier (`O_NOFOLLOW`, `dir_fd`), identique de Python 3.11
  à 3.14 ; best-effort, aucune `OSError` propagée ; retourne les fichiers
  supprimés (T4, F01 F02 F03 F05 F07 F10).

### Modifié

- feat(deploy): `open_deploy_journal` reçoit `retention_days` (défaut 90) et
  supprime à l'ouverture les `deploy_*.log` plus anciens de son dossier
  `deploy/`, sauf le nouveau journal ; `retention_days=None` désactive la
  purge, aucune purge en dry-run. **Changement de comportement** : des
  journaux de plus de 90 jours disparaissent sans action de l'appelant (T3).

## [2.10.0] - 2026-11-08

### Ajouté

- feat(config): `XdgAppConfig.find_config_file` cherche aussi dans les dossiers
  de `XDG_CONFIG_DIRS` (défaut XDG `/etc/xdg/<app>`), en troisième niveau :
  `$XDG_CONFIG_HOME/<app>` → `/etc/<app>` → `XDG_CONFIG_DIRS` (T1, T2).
  Nouvelle propriété `xdg_config_dirs` (`list[Path]`) : chemins absolus
  seulement (entrées vides ou relatives écartées, quelle que soit la version de
  `platformdirs`, T3), doublons supprimés en gardant l'ordre (T6). `/etc/<app>`
  reste lu avant ce niveau : les fichiers posés par `linuxtools.deploy` sont
  toujours trouvés. Un fichier présent seulement dans `/etc/xdg/<app>/`, jusque-là
  ignoré, est maintenant retourné. Tests de priorité et d'ordre (T4, T7).
- feat(logging): `default_log_dir(app_name)` (exportée par `linuxtools.logging`)
  retourne le dossier de logs par défaut : `/var/log/<app>` sous root,
  `$XDG_STATE_HOME/<app>` (`~/.local/state/<app>`) sinon, via `platformdirs`
  (T1, T2). Le dossier n'est pas créé, `FileLogger` crée son dossier parent ;
  `FileLogger` et `RotatingFileLogger` sont inchangés.

- feat(systemd): `ServiceConfig` reçoit `after`, `requires_mounts_for`, `nice`,
  `io_scheduling_class` et `syslog_identifier`, rendus dans l'unité. Nouveau
  `validate_dependency_unit_name` (accepte `.target`, refusé par
  `validate_full_unit_name`). `nice` n'accepte que des entiers de -20 à 19 (T1, A2, A10).
- feat(deploy): création exclusive d'un fichier : `WriteDestination.write(...,
  if_exists="replace"|"keep")` retourne `WriteOutcome(success, detail, kept)`.
  En local `O_CREAT|O_EXCL|O_NOFOLLOW` (fichier partiel supprimé en cas d'échec) ;
  à distance sonde, fichier temporaire puis `ln -T` atomique. Un dossier ou un
  lien existant n'est jamais écrasé (T2, T3, A5 à A7).
- feat(deploy): `SecretsSpec.values_from="source"|"target"` (défaut `source`).
  En mode `target`, le fichier d'environnement est créé avec `CLE=` sans valeur,
  sans rien lire ni appeler la factory de secrets ; un fichier existant est conservé (T4, A8).
- feat(deploy): sonde du linger en lecture seule (`id -un`, `loginctl show-user`),
  jamais d'`enable-linger` ; le constat est remonté dans le rapport (T5).
- feat(deploy): le dry-run affiche les unités rendues et le squelette de secrets (T6).
- feat(deploy): `open_deploy_journal(app_name, label, *, dry_run, log_dir=None)`
  retourne un `DeployJournal(logger, path)` : fichier 0600 dans un dossier 0700,
  label validé, horodatage UTC suffixé `Z`, lien symbolique refusé, aucun fichier en dry-run (T7, A1, A9).

### Corrigé

- fix(systemd): `UserUnitManager` écrit les unités utilisateur dans
  `$XDG_CONFIG_HOME/systemd/user/` (`~/.config/systemd/user/` si la variable n'est pas
  définie), comme systemd les lit, via `platformdirs` (T1). Avant, le chemin
  `~/.config/systemd/user` était figé : avec `XDG_CONFIG_HOME` ailleurs, l'unité
  était écrite hors du dossier lu par `systemctl --user`. `SYSTEMD_USER_UNIT_PATH`
  garde son type et sa valeur ; la surcharger par une sous-classe désactive la
  résolution XDG. Les unités déjà installées dans l'ancien dossier ne sont pas
  déplacées. Docstrings alignées (T2, T3), tests de contrat (T4).

### Modifié

- feat(deploy)!: **rupture** : `SecretsProvisioner.provision` et
  `TimerDeployer.deploy` retournent un `PhaseOutcome(success, messages)` au lieu
  d'un booléen. Un `PhaseOutcome` est toujours vrai dans un test booléen : un
  appelant externe resté sur `if provision(...)` prendrait un échec pour un
  succès. Utiliser `.success`. Seul `Deployer` appelait ces méthodes dans les
  projets maison (T4, T5).
- build(deps): `platformdirs>=4.12` (au lieu de `>=4.0`), dépendance runtime et
  extra `dev`. `platformdirs` écarte les entrées relatives de `XDG_CONFIG_DIRS`,
  comme le veut la spécification XDG, depuis la 4.11.8 ; le plancher 4.12 couvre
  ce comportement et le filtre de `xdg_config_dirs` reste en défense en profondeur
  (T8, T9). Les projets qui consomment le socle doivent résoudre `platformdirs`
  en 4.12 ou plus.
- ci(promote): le miroir de push vers GitHub s'authentifie par clé SSH (deploy key
  avec write access, sans expiration) au lieu d'un PAT ; diagnostics du job
  `promote` réécrits en conséquence.
- build(make): les cibles `test`, `test-unit`, `test-integration`, `test-verbose`,
  `test-cov` et `lint` du Makefile lancent `pytest`, `ruff`, `bandit` et `mypy`
  via `uv run` (venv du projet, comme le hook `pre-commit`) et non les outils du
  `PATH`. `test-integration` n'applique plus le seuil de couverture de 90 %
  (`--no-cov`) : il ne portait que sur un sous-ensemble des tests, donc la cible
  échouait toujours.
- build(make): `install` lance `uv sync --all-extras` (venv du projet en mode
  éditable, avec tous les extras : un `uv sync` partiel désinstallerait par
  exemple `webapitools` et casserait mypy), `install-dev` devient un alias de
  `install` + `hooks`, `uninstall` lance `uv pip uninstall linuxtools` et `build`
  lance `uv build`, au lieu de `pip` et `python -m build`. Commentaire du hook
  `pre-commit` corrigé : il joue `make lint` + `make test-unit`, pas la CI complète
  (T1, T2).

## [2.9.2] - 2026-10-18

### Corrigé

- fix(deploy): `RemoteDestination` crée le répertoire parent distant avant
  l'écriture. `install -m ... -T /dev/stdin <dest>` (sans `-D`) échouait quand
  le parent de `dest` n'existait pas sur l'hôte cible (constaté sur un nœud
  vierge, `/etc/webapitools/` absent). Un `mkdir -p -- <parent>` est exécuté
  via l'`executor` avant `install`, sans mode explicite (umask root) ; `install`
  n'est pas tenté si `mkdir` échoue. `remote_write.py` inchangé.

## [2.9.1] - 2026-10-14

### Modifié

- chore(deps): `uv.lock` n'est plus versionné (retiré du suivi, ajouté au
  `.gitignore`) : les sources frères éditables le périmaient à chaque bump.
- chore(deps): outils de dev épinglés avec `==` dans les extras `dev` et `test` :
  pytest 9.0.3, pytest-cov 7.1.0, pytest-mock 3.15.1, mypy 2.1.0,
  ruff 0.15.15, bandit 1.9.4, pip-audit 2.10.1 (versions identiques à l'ancien
  lock ; toute montée future sera volontaire).
- Comportement CI (`ci.yml` inchangé) : sans lock suivi, `uv sync` résout à
  neuf et `pip-audit` audite la résolution du jour.

## [2.9.0] - 2026-10-14

### Ajouté

- feat(deploy): constante publique `DEFAULT_RSYNC_OPTIONS`
  (`-a --delete --mkpath`), défaut de `RsyncTransport`, exportée par
  `linuxtools.deploy`.
- feat(deploy): `Deployer.for_target(rsync_options=None)` — options rsync
  personnalisées transmises au `RsyncTransport` (ex. exclusions).
  `None` conserve le comportement actuel (rétrocompatible).

## [2.8.2] - 2026-10-14

### Déprécié

- fix(network): `AsusRouterDhcpManager` émet désormais un
  `DeprecationWarning` à l'instanciation (une fois par instance,
  `stacklevel=2`), citant la suppression en 3.0.0 et le remplaçant
  (`webapitools router-dhcp` / `AsusRouterActuator`). Jusque-là, la
  dépréciation annoncée en 2.8.0 n'était que dans la docstring. Aucun autre
  comportement modifié ; le README signale la dépréciation.

## [2.8.1] - 2026-10-13

### Corrigé

- fix(network): `DhcpIntent.from_clients()` — un client désactivé
  (`enabled = false`) ne participe plus à la détection d'IP en double, ni
  face aux actifs ni entre désactivés : il n'est jamais poussé au routeur,
  remplacer un appareil sur la même IP n'est donc plus refusé. Inchangés :
  IP en double entre deux actifs, MAC en double (toute entrée) et collision
  d'une réservation routeur conservée avec l'IP d'une active (`ValueError`,
  messages sans MAC). Réactiver un client reste une édition explicite,
  refusée à ce moment-là si l'IP est prise par un actif.

## [2.8.0] - 2026-10-13

### Ajouté

- feat(network): module `linuxtools.network.reservations` (stdlib seule,
  aucun import de `network.router`) — `DhcpIntent` (`from_clients`,
  `target`), `compare_reservations`, `DriftReport` (`has_drift`,
  `actionable`, `format_summary`), `DriftItem` (`out_of_scope`) et
  `DriftKind`. Portage du comparateur de scanNetHome, rendu partageable
  entre la relecture après écriture (webapitools) et le contrôle de dérive
  (scanNetHome). `target()` conserve les réservations non déclarées (jamais
  supprimées) ; MAC en double (intention ou routeur), IP en double et
  collision d'IP avec une réservation conservée lèvent `ValueError`
  (messages sans MAC).

### Déprécié

- `AsusRouterDhcpManager` : remplacé par `AsusRouterActuator` de webapitools ;
  suppression prévue en 3.0.0.

## [2.7.1] - 2026-10-11

### Corrigé

- fix(network): `load_lan_clients()` — les erreurs `ValueError` levées par
  `name_validator` / `ip_validator` citent désormais l'entrée fautive en
  suffixe `(client '<MAC>')` (MAC normalisée), comme les erreurs de clé
  inconnue, `enabled` et `note`. Le message d'origine reste en préfixe,
  l'ordre des erreurs est inchangé et les autres types d'exception se
  propagent sans modification.

## [2.7.0] - 2026-10-11

### Ajouté

- feat(network): `LanClient.enabled` (`bool`, défaut `True`) et
  `LanClient.note` (`str | None`, défaut `None`), ajoutés en fin de
  dataclass (construction positionnelle inchangée). `load_lan_clients()`
  les lit : `enabled` doit être un booléen strict, `note` une chaîne
  (`ValueError` sinon). Le chargeur ne filtre jamais `enabled` : les
  clients désactivés sont rendus et comptent pour la dédup MAC/nom et
  `require_non_empty`.

### Modifié

- feat(network): le schéma `[[client]]` de `load_lan_clients()` est
  fermé : clés admises `mac`, `name`, `ip`, `enabled`, `note` ; toute
  autre clé lève `ValueError` listant les clés admises. Validation plus
  stricte livrée en mineure (les consommateurs actuels ne lisent que
  `mac`/`name`/`ip`). Signature inchangée. Les erreurs de clé inconnue,
  `enabled` et `note` citent la MAC de l'entrée fautive.

## [2.6.0] - 2026-10-11

### Ajouté

- feat(network): `LanClient` (client LAN déclaré, immuable : `mac`
  normalisée en majuscules, `name` et `pinned_ip` optionnels) et
  `load_lan_clients()` (nouveau module `network/clients.py`) : charge une
  liste de tables TOML (clés `mac`, `name`, `ip`) en tuple de `LanClient`.
  Validation de forme, MAC via `validate_mac`, dédoublonnage MAC
  inconditionnel ; règles nom/IP injectées par `Callable`
  (`name_validator`, `ip_validator`), dédoublonnage de nom
  (`dedup_names`) et liste non vide (`require_non_empty`) en option.
  Distinct de `NetworkDevice` (déclaré vs observé). Exporté depuis
  `linuxtools.network` et `linuxtools`. Ajout rétro-compatible.

## [2.5.1] - 2026-10-11

### Corrigé

- fix(network): `validate_mac`, `validate_cidr` et `validate_hostname`
  utilisent `re.fullmatch` au lieu de `re.match` avec `^...$`. Un saut de
  ligne final (ou tout caractère hors format) est désormais rejeté
  (`ValueError`) au lieu d'être toléré par `$`.

### Ajouté

- feat(network): `validate_mac` accepte `case="lower"|"upper"` (défaut
  `"lower"`, comportement inchangé) pour choisir la casse de la valeur
  retournée. Toute autre valeur lève `ValueError`. Ajout rétro-compatible
  (2.5.1).

## [2.5.0] - 2026-10-08

### Ajouté

- feat(notification): `TelegramNotifier` envoie chaque notification à N
  chats Telegram via un même bot (`Mapping` libellé → `chat_id`), en
  stdlib uniquement. Exporté depuis `linuxtools.notification` et
  `linuxtools`.
  - Titre seul par défaut (`include_message=False`) : le détail ne part
    chez le tiers qu'avec `include_message=True` (messages de bot non
    chiffrés de bout en bout).
  - Isolation par destinataire : un échec n'empêche pas les autres envois ;
    une seule `NotificationSendError` agrégée, qui ne cite que libellés et
    raisons fixes.
  - Aucun nouvel essai (429 compris) ; texte tronqué à 4096 unités UTF-16.
  - Validations strictes à la construction : `timeout` (`int`/`float`,
    pas un booléen) dans `]0, 3600]` s ; `include_message` doit être un
    vrai `bool` (échec fermé : `"false"` d'un `.env` est refusé).
  - Substituts isolés (`surrogateescape`) tolérés localement dans le
    texte : comptés pour 1 unité UTF-16, aucune exception avant l'envoi.
    Le JSON les échappe ; Telegram peut toutefois les refuser (400).
  - Le token n'est jamais exposé dans les exceptions, les logs ni `repr()`.
  - Limite : chaque destinataire doit avoir démarré le bot (`/start`),
    sinon son envoi échoue (403/400).

## [2.4.0] - 2026-10-06

### Ajouté

- feat(scripts): `InstallReport.deps_managed_by_uv` (`bool`, `False` par
  défaut) indique que les dépendances sont résolues par uv à
  l'installation (déploiement `uv tool`, aucune sonde pip).

### Corrigé

- fix(scripts): le contrôle de dépendances de `LinuxCliInstaller` est
  désormais correct pour un déploiement `uv tool` (`venv_path=None`).
  `LinuxScriptChecker.check_dependencies` sondait le `pip3` système,
  qui ne voit pas l'environnement isolé de l'outil : faux négatif pour
  root (`linuxtools (non installé)` alors que le déploiement réussit),
  faux positif pour un utilisateur (reliquat `~/.local` accepté sans
  que la version requise soit jamais comparée). En mode `uv tool`, les
  dépendances sont résolues par uv à l'installation : plus aucune
  sonde pip, `missing`/`installed` vides, `total` inchangé. Le rapport
  (`InstallReport.deps_managed_by_uv`, nouveau champ à `False` par
  défaut) affiche `Dépendances : gérées par uv`. Comportement inchangé
  quand `venv_path` est fourni.

## [2.3.3] - 2026-10-06

### Corrigé

- fix(commands): `LinuxCommandExecutor.run_streaming` ne se bloque plus
  quand le processus écrit plus de ~64 Ko sur stderr. Un fil daemon
  vide désormais stderr en continu ; `result.stderr` contient la sortie
  d'erreur complète. `merge_stderr=True` n'est plus nécessaire contre
  ce deadlock (il reste utile pour fusionner les flux).
- fix(commands): le `timeout` de `run_streaming` est désormais appliqué
  pendant la lecture de stdout (chien de garde `threading.Timer`). Un
  processus qui ne ferme pas stdout est tué à l'échéance : code retour
  -1, sorties partielles conservées. Auparavant le délai n'était
  appliqué qu'après la lecture, donc jamais tant que stdout restait
  ouvert. Le processus est lancé dans son propre groupe
  (`process_group=0`) et le délai tue désormais tout le groupe de
  processus (`os.killpg`, SIGKILL), pas seulement le processus direct :
  avec `sh` = dash/busybox, `sh` fork ses commandes et un petit-fils
  gardait stdout ouvert. Sur Ctrl-C, le groupe est tué, puis
  l'exception est relancée.

## [2.3.2] - 2026-10-04

### Corrigé

- fix(deploy): `UsbExporter` n'exporte plus les artefacts d'outillage
  local. Motifs ajoutés à la liste d'exclusion par défaut :
  `.integration-runs`, `.claude`, `.idea`, `.vscode`, `.coverage`,
  `coverage.xml`, `.tox`, `.nox`, `.hypothesis`. Un `.integration-runs/`
  (disques de VM, plusieurs Go) était copié en mode `sources` et
  menaçait de saturer la clé. Motifs exacts, appliqués à tout niveau de
  l'arborescence ; un nom proche (`idea.md`, `integration-runs-doc/`)
  reste copié.
- fix(deploy): le venv produit par `UsbExporter` (mode `venv`) est
  désormais autonome. Il installait `linuxtools` en éditable vers la
  machine source (`__editable__.linuxtools-*.pth`), donc `import
  linuxtools` échouait sur une autre machine. L'installation passe
  maintenant `--no-sources` (ignore le `tool.uv.sources` du projet) et,
  si linuxtools est local, `--override` avec un fichier temporaire
  `linuxtools @ file://...` qui impose la copie non éditable (le pin git
  du projet entrerait sinon en conflit). Sans linuxtools local,
  `--no-sources` seul : la dépendance se résout depuis son pin (réseau
  requis à l'export).

## [2.3.1] - 2026-10-03

### Corrigé

- fix(deploy): `UsbExporter` retrouve `uv` sous `sudo`. Le `PATH` de root
  n'inclut pas `~/.local/bin` ; la résolution tombe désormais sur
  `~/.local/bin/uv` puis `~/.cargo/bin/uv` du home de `$SUDO_USER`
  (via `pwd.getpwnam`). En mode `venv`, un `uv` introuvable lève une
  `InstallationError` explicite, avant toute écriture sur la cible, au
  lieu de `[Errno 2] No such file or directory: 'uv'`.
- Le rapport dry-run affiche aussi la ligne `uv` en mode `venv`, avec un
  avertissement si `uv` est introuvable (l'export réel échouera).
- Sécurité : un `uv` trouvé chez `$SUDO_USER` (exécuté en root) est refusé
  si lui ou son répertoire parent est modifiable par le groupe ou les
  autres ; un avertissement est logué et le candidat suivant est tenté.
  Les liens symboliques sont résolus et contrôlés sur leur cible réelle
  (le chemin résolu est celui exécuté), et le propriétaire doit être
  root ou `$SUDO_USER`. Les raisons du refus sont reprises dans
  l'`InstallationError` et dans l'avertissement dry-run, même sans
  logger. Limites : le propriétaire peut toujours remplacer son `uv` ;
  les répertoires ancêtres (`~/.local`, home) ne sont pas contrôlés.
- Mode `sources` : l'avertissement `uv introuvable` (export réel et
  dry-run) reprend les candidats refusés et leur raison ; quand le
  candidat est un lien, la raison nomme la cible résolue fautive
  (`(cible : …)`).

### Modifié

- Chaînes observables : l'avertissement du mode `sources` devient
  `uv introuvable — à copier manuellement sur la cible.` et le libellé
  dry-run `(absent du PATH)` devient `(introuvable)`. Le dry-run du mode
  `sources` émet désormais cet avertissement quand `uv` est introuvable.

## [2.3.0] - 2026-09-29

### Ajouté

- feat(deploy): bascule atomique du venv déployé, opt-in
  (`DeployConfig.atomic_swap=True`). Corrige l'incident du 2026-09-29
  16:25:07 (`webapitools-asus-block-blocage-reseaux-soir-tel.service`
  en `203/EXEC` pendant un redéploiement) : `VenvInstaller.install
  (recreate=True)` faisait `rm -rf <venv>` → `python3 -m venv` → `pip
  install --force-reinstall` **en place**, laissant `<venv>/bin/<cli>`
  absent pendant plusieurs dizaines de secondes.
  - Nouveau module `linuxtools.deploy.venv_release` :
    `VenvReleaser` construit chaque version neuve sous
    `<parent>/venvs/<name>-<horodatage>/`, la vérifie là (chemins de
    vérification redirigés via `verifier.rebase_verification`), puis
    bascule le lien symbolique `venv_path` par une opération atomique
    (`ln -sfn` + `mv -T`, `rename(2)` même répertoire). Zéro fenêtre
    d'absence de `<venv_path>/bin/<cli>` en régime établi.
  - Migration d'un `venv_path` répertoire réel (premier déploiement
    atomic_swap sur un hôte) : un seul processus distant
    `<version>/bin/python -I -c <script constant>` fait les deux
    `rename(2)`, avec compensation si le second échoue (jamais de
    `venv_path` absent).
  - Rétention configurable (`DeployConfig.keep_versions`, défaut 2,
    active incluse) : `select_versions_to_prune` purge les versions
    excédentaires en best-effort après bascule réussie, sans jamais
    toucher à la version active et à la version de repli (précédente),
    cette dernière protégée à vie quel que soit `keep_versions`
    (avenant CDC Q-05 — N=1 conserve donc 2 versions en pratique), ni
    à un id postérieur (déploiement concurrent) ni à un id d'un outil
    voisin partageant le même parent.
  - Rollback : `activate()` sert aussi de primitive de rollback
    (rebascule du lien vers la version de repli, sans copie). Pas de
    rebascule automatique sur un échec post-bascule (CONFIG/SECRETS/
    TIMER) — comportement conservé, `DeployReport.rolled_back` reste
    `False` dans ce cas.
  - `DeployConfig.recreate_venv` est ignoré (avec message dans le
    rapport) en mode `atomic_swap` : chaque version est neuve par
    construction.
  - `DeployReport.active_version` / `fallback_version` exposent les
    chemins des versions activée et de repli.
  - `DeployPhase.ACTIVATE` (entre `VERIFY` et `ROLLBACK`).
  - CLI `deploy` : `--atomic-swap` et `--keep-versions` (défaut 2).
  - Sécurité : validation pure des chemins avant toute commande sur
    l'hôte (absolu, normalisé, parent ≠ `/`), ids de version
    namespacés par nom d'outil (`re.escape`) et reconstruits en
    Python (jamais depuis une sortie de commande brute), refus si
    `venv_path` est un lien non géré ou un fichier, refus si
    `venvs/` est un lien. `VenvInstaller.backup_venv` refuse désormais
    un `venv_path` lien (le mode en place le corromprait) — **y compris
    en mode classique** (sans `atomic_swap`) : c'est un changement de
    comportement volontaire pour tous les consommateurs, pas seulement
    ceux activant `atomic_swap=True`.

### Modifié

- Les 6 noms du routeur (`AsusRouterClient`, `AsusRouterDhcpManager`,
  `AsusRouterMacFilterManager`, `AsusRouterScanner`, `RouterAuthError`,
  `RouterConfig`) sont désormais déclarés dans `linuxtools.__all__`, comme
  ceux de `updates`. Aucun changement de comportement à l'import :
  `from linuxtools import *` sans l'extra `network` échoue déjà (`ImportError`
  via les noms de `updates`). Complète l'entrée `2.2.2`.

## [2.2.2] - 2026-09-19

### Corrigé

- fix(network): import paresseux des noms dépendant de l'extra `network` —
  `import linuxtools` (et tout sous-module : `linuxtools.cli`,
  `linuxtools.config`, `linuxtools.network`…) n'exige plus `webapitools`.
  Depuis `2.1.0`, l'import du paquet échouait sans l'extra, car
  `linuxtools/__init__.py` importait `network.router` et `updates.checker`.
  Les noms concernés (`AsusRouterClient`, `AsusRouterDhcpManager`,
  `AsusRouterMacFilterManager`, `AsusRouterScanner`, `RouterAuthError`,
  `RouterConfig`, `UpdateCheckResult`, `check_for_update`,
  `format_update_notice`) sont désormais réexportés paresseusement
  (PEP 562, helper privé `linuxtools/_lazy.py`).
- L'échec net (`ImportError`, CDC-20260910 Q-02) n'a plus lieu à
  `import linuxtools` : il n'a lieu qu'à l'accès à l'un de ces noms
  (`linuxtools.X`, `linuxtools.network.X`) ou à l'import direct de
  `linuxtools.network.router` / `linuxtools.updates`. Correction de la
  phrase de `[2.2.1]` qui laissait entendre que seul l'import de « ces
  modules » échouait : en réalité tout le paquet échouait.
- Cas limite : `from linuxtools import *` sans l'extra lève `ImportError`
  (les 3 noms `updates` figurent dans `__all__`). Les 6 noms routeur ne
  figurent pas dans `__all__` de `linuxtools` (inchangé) ; ils figurent dans
  celui de `linuxtools.network`, dont `import *` lève donc la même erreur.
  Aucun changement pour qui installe l'extra `network`.

## [2.2.1] - 2026-09-10

> Les tags `v2.1.0` et `v2.2.0` avaient été coupés directement (`git tag`)
> sans jamais faire passer leur contenu par une section CHANGELOG dédiée —
> même oubli que celui corrigé dans `v2.0.1` (cf. entrée ci-dessous). Cette
> section couvre donc, en plus du correctif `v2.2.1` lui-même, l'ensemble
> du contenu resté sous `[Non publié]` depuis `v2.0.1` : cassage du cycle
> de dépendance (`v2.1.0`) et secrets multi-services (`v2.2.0`).

### Corrigé

- fix(dotconf): sérialiser correctement un array-of-tables (liste de dict)
  dans `ConfTomlExporter.export_mapping` — corrige la config TOML déposée
  par le pipeline `deploy` quand la source contient `[[section]]`

### Modifié

- feat(deploy)!: secrets multi-services — SecretsSpec/SecretsProvisioner/
  Deployer.for_target résolvent chaque clé via son propre service (factory
  injectée)
- feat(deps): extraire webapitools dans un extra network optionnel (casse
  le cycle de dépendance) — `webapitools` quitte `[project.dependencies]`
  pour rejoindre un nouvel extra `[project.optional-dependencies] network`.
  Seuls `network/router/*.py` et `updates/checker.py` en dépendaient
  réellement ; tout consommateur d'un autre extra (`linuxtools[credentials]`,
  cas de `webapitools` lui-même) n'hérite plus de cette dépendance,
  supprimant le cycle de résolution `pip` qui bloquait le déploiement
  distant de `webapitools/pihole-schedule`. Aucun changement de
  comportement pour qui installe l'extra `network` ; sans lui, l'import de
  ces modules échoue net (`ImportError`), comportement assumé (cf.
  `docs/CDC-20260910-Casser-Cycle-Webapitools.md`). Précision apportée en
  `[2.2.2]` : sans l'extra, c'est en réalité `import linuxtools` tout entier
  qui échouait en `2.1.0`–`2.2.1`, pas seulement ces modules.

## [2.0.1] - 2026-09-06

> Pin `webapitools` bumpé sur `v0.13.0` : `get_latest_release` y retombe
> désormais sur les tags Git nus si le dépôt n'a aucune Release Forgejo
> publiée — nécessaire en pratique, la quasi-totalité des dépôts du
> homelab (dont `linuxtools` lui-même) n'ont que des tags, pas de Release.
>
> Ce tag corrige un oubli : le pin `webapitools@v0.13.0` (PR #62) avait
> été mergé sur `master` sans qu'un nouveau tag `linuxtools` soit coupé
> derrière — `v2.0.0` pointait encore vers l'ancien pin `v0.11.2`
> (PR #59, sans rapport avec le module `updates`). Découvert le 2026-09-06
> via un conflit de résolution `pip` réel sur le pilote
> `backup-py-manager` (celui-ci épingle `webapitools@v0.13.0` en direct,
> incompatible avec `linuxtools@v2.0.0` qui traînait `v0.11.2` en
> transitif).

### Ajouté

- Nouveau module `updates` : `check_for_update(package, owner, repo,
  client, logger=None)` compare la version installée
  (`importlib.metadata.version`) à la dernière release publiée sur un
  dépôt Forgejo, sans jamais lever d'exception pour un cas attendu
  (paquet non installé, Forgejo injoignable/auth/quota, aucune
  release publiée, format de version non reconnu) —
  `UpdateCheckResult.checked`/`.detail` portent toujours
  l'information. `format_update_notice(result)` formate un message
  prêt à afficher (ou `None` si rien à signaler). Fonction de
  bibliothèque réutilisable par toute CLI du homelab déjà installée
  chez un utilisateur final, distincte de
  `deploy.check_target_version` (source local vs cible de
  déploiement, pas installé vs dernière release).

## [2.0.0] - 2026-09-05

> Majeure : retrait d'API publique sans dépréciation (voir « Supprimé »).
> L'impact réel est nul — `grep` confirme zéro consommateur — mais le
> numéro le dit quand même.

### Modifié (dépendances)

- `webapitools` : `v0.11.1` → `v0.11.2`. Apporte le `User-Agent` exigé
  par le firmware ASUS au `POST /login.cgi` : sans lui, le routeur sert
  sa page de login HTML en HTTP 200 au lieu du JSON portant
  `asus_token`. Répare les trois modules qui délèguent à ce client
  (`network/router/dhcp.py`, `scanner.py`, `mac_filter.py`), inopérants
  face au routeur depuis le rapatriement du client en 0.11.0.

### Sécurité

- Écriture distante — **fenêtre de permissions** et **suivi de
  symlink** corrigés sur les deux sites qui écrivaient un fichier sur
  une cible distante via la séquence `tee <dest>` puis
  `chmod <mode> <dest>` : `deploy/destinations.py::RemoteDestination.write`
  (secrets `0600`, config `0644`, scripts USB `0755`) et
  `systemd/base.py::_write_unit_content_remote` (unités systemd,
  écrites en root dans `/etc/systemd/system/`). La séquence en deux
  temps laissait le fichier lisible au mode par défaut du compte
  distant pendant toute la durée du transfert, et `tee` suivait un
  éventuel symlink planté à l'avance sur le chemin de destination —
  redirigeant silencieusement l'écriture vers sa cible. Remplacée par
  une commande unique `install -m <mode> -T /dev/stdin <dest>` : le
  mode est appliqué dès la création (aucun état intermédiaire
  permissif) et `-T` (`--no-target-directory`) empêche `install` de
  suivre un lien ou de créer un fichier fantôme si la destination est
  un répertoire. `scripts/installer.py` était déjà sûr par un
  mécanisme différent (`mktemp` en `0600` + `test -L` + `mv`) et n'est
  pas concerné.
  **Changement de comportement observable** : une destination distante
  qui est un symlink est désormais **remplacée** par un fichier
  régulier au lieu d'être traversée (la cible du lien n'est plus
  altérée). Le chemin local reste inchangé : il refuse toujours
  d'écrire sur un symlink (`OSError` via `O_NOFOLLOW`).

### Modifié

- La construction de la commande `install -m <mode> -T /dev/stdin
  <dest>` était dupliquée dans `deploy/destinations.py::RemoteDestination.write`
  et `systemd/base.py::_write_unit_content_remote`, sans mécanisme
  garantissant qu'elle le resterait identique dans les deux sites.
  Extraite dans une primitive pure unique,
  `commands/remote_write.py::build_remote_write_command(mode, dest)`,
  appelée par les deux sites. **Refactor interne uniquement** :
  aucune API publique touchée (la primitive n'est pas exportée dans
  `commands.__all__`, seulement importée par chemin de sous-module) et
  aucun comportement observable ne change — la commande produite est
  byte-identique à l'ancienne (vérifié par les tests de non-régression
  existants des deux appelants, laissés inchangés).

- `deploy/content_writer.py::deposit_content()` restait le dernier
  endroit du module `deploy` où l'incohérence executor/cible restait
  structurellement représentable (signature
  `deposit_content(executor, content, dest_path, mode, *, is_remote,
  logger)`), en violation de l'invariant « destination typée » posé
  par PR #52. Unifié sur les destinations typées déjà introduites pour
  le TOML : nouveau `deploy/destinations.py` (`WriteOutcome`,
  `WriteDestination`, `LocalDestination`, `RemoteDestination`,
  fabrique `destination_for(target, executor)`) et nouveau
  `deploy/sinks.py` (`ContentSink` pour un texte déjà rendu,
  `TomlSink` qui rend un mapping en TOML puis délègue à
  `ContentSink`). `ConfigDeployer`, `SecretsProvisioner` et
  `UsbExporter` utilisent désormais ce socle unique. **Changement de
  comportement assumé** : le niveau de log d'un dépôt en échec passe
  de `log_warning` (ancien `TomlSink`) à `log_error`, aligné sur le
  comportement de l'ancien `deposit_content` — un dépôt en échec fait
  abandonner la phase de déploiement, c'est une erreur. Second
  changement observable : le message de succès du chemin TOML passe
  de `"Configuration déposée (local) : …"` à `"Contenu déposé
  (local) : …"`, le log étant désormais émis par `ContentSink`
  commun. Aucun consommateur n'assertait l'ancien texte.

- `ConfigurationManager` avait une interface superficielle (détecté par la
  nouvelle grille « modules profonds » de l'agent `conseiller-architectural`) :
  `get_section()`/`list_profiles()` en wrappers sur `get()` — identiques au
  comportement précédent pour un nom de section sans point (cas normal),
  mais `get_section()` avec un nom contenant un point se comporte
  désormais comme un chemin pointé hérité de `get()`, pas comme un lookup
  de clé littérale (restriction assumée et documentée dans
  `ConfigManager.get_section`) — et `deploy_via()` détournait la classe en
  écrivain TOML pour son unique appelant. `ConfigManager` (ABC) dégonflée
  à 3 méthodes abstraites
  (`get`, `get_profile`, `create_default_config`) ; `deploy_via()`
  supprimée, remplacée par `TomlSink`/`LocalDestination`/`RemoteDestination`
  (nouveau `deploy/toml_sink.py`), qui rend l'incohérence
  executor/cible-distante structurellement irreprésentable ;
  `ConfigurationManager.validate()` route désormais par le loader injecté
  (`ConfigLoader.validate()`, méthode concrète) plutôt que par un privé
  d'une autre classe. `ConfigDeployer` n'instancie plus de
  `ConfigurationManager`. **Breaking change interne** : `deploy_via()`
  disparaît sans dépréciation (vérifié : aucun consommateur externe ne
  l'utilisait).

### Supprimé

- `deploy/content_writer.py::deposit_content()` et
  `deploy/toml_sink.py` (`TomlDestination`, ancien `TomlSink`) —
  remplacés par `deploy/destinations.py` et `deploy/sinks.py`.
  `deposit_content` quitte `deploy/__init__.py.__all__`. **Breaking
  change d'API publique, sans dépréciation** : `grep` confirme zéro
  consommateur externe (`backup-py-manager`, `obsidian-vault-tools`,
  `fedora_post_install`, `claudetools`), même précédent que la
  suppression de `deploy_via()` en PR #52.

## [1.26.1] - 2026-08-30

### Corrigé

- `__version__` était figé en dur (`"1.14.0"`), désynchronisé de
  `pyproject.toml` depuis des dizaines de commits. Lu désormais
  dynamiquement via `importlib.metadata.version("linuxtools")`, avec
  repli `"0.0.0+unknown"` (PEP 440) si le paquet n'est pas installé
  (import direct sans `pip install -e .`). PR #49.
- CI : le job `test-integration` s'affichait en rouge sur chaque run
  (11+ builds consécutifs) — `tests/integration/` est encore vide, donc
  `pytest -m integration` collecte 0 test et sort en code 5 ("no tests
  collected"), non couvert par le `--no-cov` déjà en place. Désormais
  toléré explicitement (`|| [ $? -eq 5 ]`) sans masquer un vrai échec
  futur (vérifié avec un test factice en échec). Sans impact sur
  `automerge`, déjà protégé par `continue-on-error`. PR #50.

## [1.26.0] - 2026-08-30

### Ajouté

- `ServiceConfig.on_failure` — nouveau champ optionnel rendu comme
  `OnFailure=` dans la section `[Unit]` du fichier `.service` généré.
  Permet de chaîner une notification d'échec (ex. un template
  `notify-failure@%N.service`) sans dépendre d'un drop-in systemd créé à
  la main hors du dépôt appelant.

## [1.25.0] - 2026-08-27

### Ajouté

- `SystemdExecutor.list_unit_files(unit_type=None, state=None)` :
  liste les fichiers d'unité systemd connus (`systemctl
  list-unit-files --output=json`, pass-through direct des clés
  `unit_file`/`state`/`preset`), distincte de `list_units()` qui ne
  rapporte que les unités chargées en mémoire. Filtres optionnels
  `--type`/`--state` traduits 1:1 en flags systemctl. Fallback sur un
  parsing texte (`--no-legend`, filtres propagés) si le JSON n'est pas
  supporté par la version de systemd installée — même stratégie que
  `list_units()`. `UserSystemdExecutor` hérite la méthode sans
  modification (seule `_run_systemctl` ajoute `--user`). Répond au
  besoin de `fedora_post_install/core/systemd_service_manager.py`, qui
  contournait `SystemdExecutor` avec un `CommandBuilder("systemctl")`
  brut faute de cette méthode.

## [1.24.1] - 2026-08-26

### Corrigé

- `ensure_shared_group_directory` : l'étape ACL devient **best-effort**
  au lieu de bloquante. Retour d'expérience réel sur un vrai NAS Proxmox
  (partage NFSv4 monté, `1.24.0` en production) : `setfacl -d -m
  g:<group>:rwx` échoue systématiquement sur ce type de montage (NFSv4 ne
  transporte pas les ACL POSIX classiques), et `nfs4_setfacl` (repli
  natif NFSv4 envisagé) échoue lui aussi sur ce serveur précis (l'export
  côté serveur ne supporte pas non plus les ACL NFSv4 — hors périmètre
  de `linuxtools`). La fonction essaie désormais `setfacl` puis, en cas
  d'échec, `nfs4_setfacl` (ACE `A:fdig:<group>:RWX`, syntaxe non vérifiée
  en conditions réelles faute d'export NFSv4 avec ACL serveur actives —
  sans risque puisque l'appel est best-effort) ; si les deux échouent,
  un `log_warning` explicite est émis (groupe et setgid restent posés,
  mais les droits d'écriture des nouveaux fichiers pour le groupe
  dépendront de l'umask du poste créateur) au lieu de lever
  `CommandExecutionError`. Le `chown`/`chmod` (groupe + setgid), validés
  en réel, restent inchangés et toujours bloquants.

## [1.24.0] - 2026-08-26

### Ajouté

- `linuxtools.identity.audit` : `group_gid_drift(name, expected_gid)` et
  `user_uid_drift(name, expected_uid)`, deux fonctions pures en lecture
  seule (`grp`/`pwd`) qui renvoient l'ID réel uniquement si le
  groupe/utilisateur existe avec un ID différent de l'attendu (`None`
  si conforme ou absent — l'absence reste un cas de création, à
  traiter via `LinuxGroupManager.ensure_group`/`LinuxUserManager.
  ensure_user`, déjà idempotents). Répond au besoin d'audit d'écart
  d'UID/GID sur un LAN où plusieurs postes montent les mêmes partages
  NFSv4 (qui ne transportent que des numéros).
- `linuxtools.filesystem.ensure_shared_group_directory(path, group,
  *, mode=0o2770, executor=None, logger=None)` : pose le groupe
  propriétaire et le bit setgid sur un répertoire déjà existant de
  façon TOCTOU-safe (``os.open`` avec ``O_NOFOLLOW`` + fchown/fchmod
  par descripteur, même modèle que `_open_secure` dans
  `filesystem/linux.py`), puis une ACL par défaut `g:<group>:rwx` via
  `setfacl`. Le nom de groupe est validé par `_valider_nom` avant
  insertion dans la chaîne ACL (anti-injection via `:`/`,`). Fenêtre
  TOCTOU résiduelle documentée entre le chown/chmod par descripteur et
  le `setfacl` par chemin (`setfacl` n'a pas d'équivalent par
  descripteur) — risque jugé faible et assumé, pas traité.

## [1.23.0] - 2026-08-16

### Ajouté

- `SystemdExecutor.list_units()` : liste toutes les unités systemd
  connues (`systemctl list-units --output=json`, pass-through direct
  des clés `unit`/`load`/`active`/`sub`/`description`), avec fallback
  sur un parsing texte (`--no-legend --plain`) si le JSON n'est pas
  supporté par la version de systemd installée — même stratégie que
  `list_timers()` côté managers de timer. `UserSystemdExecutor`
  hérite la méthode sans modification (seule `_run_systemctl` ajoute
  `--user`).

## [1.22.0] - 2026-08-16

### Ajouté

- Module `deploy.usb_export` : prépare une clé USB de déploiement
  offline pour un projet consommateur, sans dépendre d'un hôte
  joignable (à la différence de `Deployer`/`DeployTarget`). Deux
  modes : `"sources"` (copie du binaire `uv`, des sources du projet
  et de `linuxtools` détecté en éditable, + script `install.sh`
  généré appelant `uv tool install` — réseau requis sur la machine
  cible) et `"venv"` (venv Python autonome précompilé via `uv venv` +
  `uv pip install`, copié sans symlink résiduel — non-régression
  exFAT/FAT/NTFS —, + script `run.sh` généré, aucun réseau requis sur
  la cible).
- Nouvelles dataclasses `UsbExportConfig` (`target_dir`, `mode`,
  `project_src`, `user_config_dir`, `cli_entry_point`, `dry_run`) et
  `UsbExportReport` (`created_paths`, `warnings`), et classe
  `UsbExporter` (`executor`/`logger` injectés).
- `UsbExportConfig.target_dir` est utilisé tel quel, sans
  sous-répertoire imposé — rupture volontaire avec l'outil dont la
  logique a été généralisée (`fedora_post_install.UsbExportManager`,
  qui imposait un sous-répertoire `fpi/`) : c'est à l'appelant de
  choisir un sous-dossier dédié.
- `UsbExportConfig.cli_entry_point` (`"paquet.module:fonction"`) est
  **requis** en mode `"venv"` — `linuxtools` ne devine pas le point
  d'entrée d'un projet consommateur quelconque ; absence du champ en
  mode `"venv"` lève `ValidationError` explicitement.
- Réutilise `deploy.discovery` (`find_project_source`,
  `find_editable_source`), `deploy.content_writer.deposit_content`
  et `filesystem.backup` (`copytree_secure`, `LinuxFileBackup`) —
  aucune primitive dupliquée.

## [1.21.1] - 2026-08-15

### Corrigé

- **`SectionAwareEditor.ensure_block()` (`dotconf/line_editor.py`)** —
  appliquer une nouvelle valeur sur une clé `clé=valeur` déjà active
  (ex. `key = 2` alors que `key = 1` est présent) ajoutait une seconde
  ligne au lieu de remplacer la première : le fichier se retrouvait
  avec deux lignes actives pour la même clé, la valeur effective
  dépendant alors de l'ordre de lecture du programme consommateur.
  Le même bug se produisait aussi via le chemin décommentage
  (ex. `# key = 2\nkey = 1\n` + `ensure_block("key = 2")` matchait la
  ligne commentée en premier et décommentait au lieu de remplacer,
  laissant deux lignes actives `key`). `ensure_block` détecte
  désormais ce cas (bloc mono-ligne avec `=`, clé déjà présente sur
  une ligne active du périmètre — fichier entier ou section ciblée)
  et remplace la ligne existante en place au lieu d'en ajouter une
  seconde ou de décommenter une ligne obsolète — ce remplacement est
  maintenant prioritaire sur le décommentage. Le formatage de la
  ligne remplacée (indentation, fin de ligne CRLF/LF) est préservé.
  Nouvelle méthode privée `_is_key_replaceable(content, section)`
  (usage intra-paquet) pour interroger ce comportement sans dupliquer
  sa logique de détection.
- `ConfigApplier._apply_block` (`dotconf/applier.py`) émet désormais
  `"Replaced: ..."` (au lieu de `"Added to [...]"` / `"Appended:"` /
  `"Uncommented:"`) quand ce remplacement a eu lieu, pour que le log
  reflète la réalité.

## [1.21.0] - 2026-08-15

### Modifié

- **Typage précis de `ConfigLoader.load()` / `FileConfigLoader.load()`**
  (`config/loader.py`) — `dict[str, Any] | Any` s'effondre en `Any` pour
  mypy, ce qui rendait tout appel à `.load(...)` invisible au typage
  statique, avec ou sans `schema`. Ajout d'une paire d'`@overload`
  (nouveau `TypeVar _TSchema` non lié) : `schema=None` (ou omis) retourne
  désormais `dict[str, Any]`, `schema=type[X]` retourne `X`. Aucun
  changement de comportement à l'exécution — précédent comparable :
  `ConfigurationManager.validate()` (`config/manager.py`), déjà typé sur
  ce modèle.
- **Impact potentiel côté consommateurs** : `linuxtools` étant `py.typed`
  (PEP 561), les appels à `.load(...)` chez les 8 projets consommateurs
  recevaient jusqu'ici un retour `Any` (donc non vérifié). Ils recevront
  désormais un type précis — un usage qui présumait déjà (à tort) un
  autre type que ce que `schema` implique peut faire échouer
  `mypy --strict` chez ce consommateur à la prochaine mise à jour de la
  dépendance.

## [1.20.0] - 2026-08-15

### Ajouté

- Module `deploy.version_checker` : compare la version du
  `pyproject.toml` source local à la version effectivement installée
  dans le venv cible (locale ou distante via SSH), sans jamais
  déclencher de déploiement — la fonction informe, elle ne décide
  pas. `read_source_version(source_dir)` lit `[project].name` et
  `[project].version` via `tomllib` ; `VersionChecker.check(...)`
  interroge la cible via `importlib.metadata.version` (exécuté dans
  le Python du venv cible, via `CommandExecutor.probe` — reste
  utilisable en dry-run) ; `check_target_version(...)` est la façade
  combinant les deux, symétrique de `Deployer.for_target`.
- Nouvelle dataclass `VersionCheckResult` (`package`,
  `source_version`, `installed_version`, `up_to_date`).
- Sous-commande CLI `deploy check-version` (`CheckVersionCommand`),
  qui sort en code 0 si la cible est à jour, 1 si elle est obsolète
  (ou le paquet non installé), 2 en cas d'erreur (source introuvable,
  `pyproject.toml` illisible).

## [1.19.1] - 2026-08-14

### Corrigé
- Dépendance `webapitools` déclarée via URL git directe au lieu d'une
  contrainte de version (`webapitools` n'est publié sur aucun index de
  paquets) — `linuxtools >= 1.19.0` était installable en développement
  local (`uv sync` avec dépôt frère `../webapitools`) mais pas comme
  dépendance externe d'un autre projet (`pip`/`uv` cherchaient
  `webapitools` sur PyPI et échouaient). `[tool.uv.sources]` reste actif
  pour le développement local, inchangé.

## [1.19.0] - 2026-08-14

### Modifié

- `AsusRouterClient` déplacé vers `webapitools` (transport HTTP factorisé
  sur `BaseApiClient`, retry/mapping d'erreurs mutualisés). **`linuxtools`
  gagne ici sa première dépendance de production non-stdlib**
  (`webapitools>=0.11.1`) — jusqu'ici documentée « stdlib uniquement ».
  Ce chantier résout la tension pour le module routeur (le transport qui
  forçait `urllib` pur part vers `webapitools`, qui dépend déjà de
  `requests`) au lieu de l'aggraver.
- `linuxtools.network.router` ne garde que `RouterConfig`,
  `RouterAuthError` et les 3 adaptateurs métier (`AsusRouterScanner`,
  `AsusRouterDhcpManager`, `AsusRouterMacFilterManager`).
  `AsusRouterClient` reste importable depuis `linuxtools.network(.router)`
  (ré-export) — aucun changement pour les consommateurs existants (Q-03
  du CDC cross-repo).
- `webapitools.core.exceptions.AuthError` levée par
  `AsusRouterClient.login()` est traduite en `RouterAuthError` à la
  frontière de chacun des 3 adaptateurs (contrat documenté sur les ABC
  `network/base.py` préservé).
- Le `logger` (ABC `linuxtools.logging.base.Logger`) des 3 adaptateurs
  n'est plus transmis au client `webapitools.AsusRouterClient` : son
  paramètre `logger` attend un `logging.Logger` (stdlib), incompatible
  avec l'ABC maison (méthodes `log_info`/`log_warning`/`log_error` vs
  `info`/`warning`). Chaque adaptateur continue de journaliser lui-même
  via `self._logger` ; seul le logging interne bas niveau du client HTTP
  (`webapitools`) est désormais silencieux côté `linuxtools`.

## [1.18.0] - 2026-08-13

### Ajouté

- **Filtrage MAC Wi-Fi du routeur ASUS** — ABC `MacFilterManager`
  (`network/base.py`), dataclass `MacFilterStatus` (`network/models.py`),
  implémentation `AsusRouterMacFilterManager`
  (`network/router/mac_filter.py`) et `AsusRouterClient.set_mac_filter()`
  (`network/router/client.py`). Même mécanique que
  `AsusRouterDhcpManager`/`RouterDhcpManager` déjà en place pour les
  réservations DHCP, transposée au filtre MAC Wi-Fi (`wl{band}_macmode` /
  `wl{band}_maclist_x`). `mode` et `bands` validés dans la bibliothèque
  elle-même (pas seulement côté appelant).

## [1.17.1] - 2026-08-13

### Corrigé

- **`AsusRouterDhcpManager.read_reservations()` retournait 0 réservation
  alors que le routeur en avait bien** — `_parse_nvram_reservations`
  (`_nvram.py`) ne décodait pas les entités HTML `&#60`/`&#62` (sans `;`
  terminal) que le firmware ASUS utilise pour encoder `<`/`>` dans la
  réponse JSON du hook `nvram_get`. Même décodage littéral déjà appliqué à
  `_parse_custom_clientlist`, désormais répercuté ici. Faux négatif
  découvert en conditions réelles : un `push-dhcp` réussi (12 réservations)
  était rapporté comme vide par `read_reservations()`.

## [1.17.0] - 2026-08-13

### Ajouté

- **`RouterConfig.verify_tls` (défaut `False`)** — `AsusRouterClient`
  construit désormais un contexte SSL permissif par défaut sur ses 4 appels
  HTTPS (`login`, `logout`, `_hook`, `set_static_reservations`), pour
  fonctionner avec le certificat auto-signé des interfaces d'admin des
  routeurs grand public (ASUS/Merlin inclus). L'URL reste restreinte aux
  plages LAN privées par `_validate_router_url()` (protection SSRF
  inchangée). Un déploiement avec certificat valide peut repasser en
  vérification stricte via `verify_tls=True`.

## [1.16.0] - 2026-08-13

### Changements incompatibles

#### Module `scripts` — `CommandExecutor` injecté

- **`LinuxCliInstaller.__init__` passe de `(logger, checker)` à
  `(checker, executor, logger=None)`** et **`LinuxScriptChecker.__init__`
  de `(logger)` à `(executor, logger=None)`** — les deux classes
  appelaient `subprocess.run` en dur, hors de l'abstraction
  `CommandExecutor` utilisée partout ailleurs (`VenvInstaller` dans
  `deploy`, par exemple). Elles ne pouvaient donc pas cibler un hôte
  distant en SSH. L'appelant construit désormais **un seul** exécuteur et
  le partage entre les deux : `_run_uv_install`, `_find_uv`,
  `check_python`, `check_venv`, `check_script_syntax` et
  `check_dependencies` passent tous par `probe()`/`run()`.
  ⚠ **`backup-py-manager`, seul consommateur externe connu, doit migrer.**
- **Écriture du wrapper bash** — abandon de
  `os.open(O_NOFOLLOW)` + `fchmod` (local uniquement) au profit d'une
  séquence `mktemp` + `tee` + `chmod` + `mv` passée à l'exécuteur : `mv`
  ne suit jamais un lien symbolique en position destination, la garantie
  TOCTOU est équivalente, et le chemin de code devient identique en local
  et en distant.
- Effet de bord : les 5 constats Bandit du module `scripts` tombent à 0,
  plus aucun `subprocess.run` n'y subsistant.

### Nouvelles fonctionnalités

#### Module `deploy` — scope utilisateur pour `TimerDeploySpec`

- **`TimerDeploySpec.scope: Literal["system", "user"] = "system"`** —
  `TimerDeployer` sait désormais installer le service+timer soit en mode
  **système** (`/etc/systemd/system/`, comportement historique inchangé,
  toujours le défaut, nécessite root), soit en mode **utilisateur**
  (`~/.config/systemd/user/`, `systemctl --user`, sans élévation de
  privilèges). Bloquant réel rencontré lors d'un premier déploiement d'un
  outil personnel (`backup-py-manager deploy`) sur poste Fedora : sauvegarder
  son propre home ne doit pas exiger root.
- Les briques utilisateur (`UserSystemdExecutor`,
  `LinuxUserServiceUnitManager`, `LinuxUserTimerUnitManager`) existaient
  déjà dans `linuxtools.systemd` depuis le 2026-07-19 mais n'étaient
  mobilisées par aucun module — `TimerDeployer.deploy()` les câble
  désormais dans une méthode privée dédiée (`_deploy_user`), symétrique de
  `_deploy_system` (copie stricte de l'ancien corps de `deploy()`, aucune
  régression possible sur le chemin système existant).
  ⚠ **`service_timer_installer.py` non modifié, volontairement** :
  `SystemdServiceTimerInstaller` reste typé aux seules ABCs système
  (`ServiceUnitManager`/`TimerUnitManager`) — les classes utilisateur sont
  des classes sœurs, pas des sous-types, et les y faire transiter aurait
  cassé `mypy --strict` ou élargi le risque à une classe partagée par
  d'autres consommateurs de `linuxtools.systemd`. `_deploy_user()` orchestre
  donc directement les 3 étapes (`install_service_unit_with_name` →
  `install_timer_unit` → `enable_timer`) sur les managers utilisateur —
  petite duplication assumée plutôt qu'une abstraction commune prématurée.
- Fonctionne aussi en cible SSH distante (`remote_write` propagé comme côté
  système) — cohérent avec l'agnosticisme local/distant du reste du module.
- Hors périmètre, assumé : `loginctl enable-linger` (survie du timer
  utilisateur après déconnexion) n'est ni automatisé ni signalé — à la
  charge de l'appelant si nécessaire.

### Corrections

#### `RsyncTransport` — création des répertoires parents manquants

- **`extra_options` par défaut passe de `("-a", "--delete")` à
  `("-a", "--delete", "--mkpath")`** — sans `--mkpath`, un premier
  déploiement vers un chemin dont aucun ancêtre n'existait encore sur la
  cible (locale ou distante) échouait avec `mkdir "..." failed: No such
  file or directory (2)`. `--mkpath` (rsync ≥ 3.2.3) crée récursivement les
  répertoires parents manquants de la destination. Bug réel trouvé via
  `backup-py-manager deploy --profile home` sur poste Fedora neuf.

### Outillage

- **`uv.lock` resynchronisé** — le fichier de verrouillage était resté à
  `version = "1.14.0"` après la release 1.15.0, qui n'avait touché que
  `pyproject.toml`. Sans incidence à l'installation (`source = { editable
  = "." }`), mais l'écart laissait un fichier modifié en permanence dans
  l'arbre de travail.

## [1.15.0] - 2026-08-06

### Nouvelles fonctionnalités

#### Module `deploy` — config TOML, secrets et timer systemd

- **`Deployer` gagne trois collaborateurs optionnels** — `ConfigDeployer`,
  `SecretsProvisioner` et `TimerDeployer`, sur le modèle de
  `Transport`/`VenvInstaller`/`InstallVerifier` : **best-effort et non
  transactionnels**, actifs indifféremment sur cible locale ou SSH. Le
  déployeur ne gère donc plus seulement le **code**, mais aussi la config
  runtime, les secrets et la planification.
- **Secrets jamais déposés par le `rsync` du `source_dir`** — fichier
  séparé en `0600` (`KEY=value`), référencé depuis l'unit par
  `EnvironmentFile=`. `ServiceConfig` gagne `environment_file`, rendu
  **avant** les `Environment=` inline : les secrets ne transitent jamais
  par le fichier unit, lisible en `0644`.

Ce chantier a exigé de corriger l'abstraction sous-jacente plutôt que de
contourner localement dans `deploy` (contournement rejeté en revue) :

- **`CommandExecutor.run(stdin: str | None)`** — permet de piper du
  contenu vers une commande distante (`tee`, `chmod`).
- **`SystemdExecutor` / `UserSystemdExecutor`** reçoivent un
  `CommandExecutor` injecté (défaut local, rétrocompatible) au lieu du
  `subprocess.run` codé en dur dans `_run_systemctl` ; nouvelle méthode
  `run_raw()`.
- **`UnitManager` / `UserUnitManager` : drapeau explicite `remote_write`**
  — écriture locale inchangée (TOCTOU-safe, `os.open(O_NOFOLLOW)`),
  écriture distante via l'exécuteur injecté (`tee` + `chmod`).
- **`ConfigurationManager.deploy_via()`** — même schéma pour le dépôt du
  fichier TOML.
- ⚠ **Annotation corrigée** sur `get_status()`, `get_mount_status()`,
  `get_timer_status()` et `get_service_status()` : `str | None` devient
  `str` — `CommandResult.stdout` ne renvoie jamais `None` depuis le
  passage à `CommandExecutor`, et aucun appelant ne testait `is None`.

Toutes les API existantes restent rétrocompatibles.

### Outillage

- **Hook `pre-commit`** (`.githooks/pre-commit`) — bloque le commit local
  sur exactement le même gate que la CI (`make lint` + `make test`), joué
  sur l'arbre `src/`+`tests/` complet et non sur les seuls fichiers
  indexés : un commit vert en local garantit un run de CI vert.
  Contournement explicite : `git commit --no-verify`. Récupéré
  automatiquement via le `core.hooksPath=.githooks` déjà en place sur le
  dépôt (`make hooks`).

### Documentation

- **Docstrings de package harmonisées** — `config`, `errors`,
  `filesystem`, `identity`, `integrity`, `logging`, `scripts` et
  `validation` avaient un docstring de package réduit à une ligne
  (`"""Module de configuration."""` etc.), en retrait du gabarit
  posé par `cli`/`commands`/`dotconf`/`systemd` (résumé, catégories
  d'exports, exemple d'utilisation). Alignées sur ce gabarit. Aucun
  changement de comportement, `make lint`/`make test` inchangés
  (1561 tests, couverture 96.68%).

### Métadonnées

- **`[project.urls]` désignent Forgejo** — les cinq URLs pointaient
  `github.com/fredrun14/linuxtools`, c'est-à-dire la sauvegarde. Or elles
  sont embarquées dans le wheel publié : `Issues` routait les rapports de
  bug vers une forge que personne ne surveille. Elles désignent désormais
  `git.ricfasohel.fr/fred/linuxtools`, la forge de référence. `Changelog`
  a été transposé en `/src/branch/master/CHANGELOG.md` — la syntaxe de
  permalien de Forgejo, `/blob/master/…` y renvoyant un 404. Aucune
  incidence sur l'API : pas de bump de version.

## [1.14.0] - 2026-07-28

### Nouvelles fonctionnalités

#### Module `commands` — façade `probe()`

- **`CommandExecutor.probe()`** — Nouvelle méthode concrète sur l'ABC
  (pas `@abstractmethod`) : pure façade de `run(..., probe=True)`.
  `self._executor.probe(cmd)` remplace `run(cmd, probe=True)` au point
  d'appel — une seule façon évidente d'exprimer une sonde en lecture
  seule, le nom de la méthode porte le contrat, et un drapeau qu'on
  n'écrit plus est un drapeau qu'on ne peut plus apposer par erreur
  sur une commande mutante. `run(probe=...)` reste inchangé, aucune
  rupture.
- **`LinuxCommandExecutor`** et **`SshCommandExecutor`** héritent de
  `probe()` sans redéfinition : la méthode s'exprime entièrement via
  `run()`, qui reste abstraite. Pour `SshCommandExecutor`, l'héritage
  passe par sa propre surcharge de `run()`, qui propage `probe` à
  l'exécuteur local sous-jacent — la substituabilité (LSP) est donc
  préservée.

#### Nouveau module `distro`

- **`linuxtools.distro.fedora_version(executor)`** — Déduplication de
  l'implémentation identique présente jusqu'ici dans
  `package_manager.py` et `repo_manager.py` côté `fedora_post_install`.
  Entorse assumée à l'agnosticisme de la bibliothèque (« pour systèmes
  Linux ») : contenue volontairement dans un module isolé et
  documenté comme tel, extractible d'un bloc si une distribution
  non-RPM entre un jour dans le parc.
  ⚠ **Changement de comportement** par rapport à
  `package_manager._fedora_version` : la version lib retient la
  variante défensive (déjà en place dans `repo_manager._fedora_version`)
  et renvoie `""` sur code retour non nul, là où
  `package_manager._fedora_version` renvoyait la sortie brute de
  `rpm --eval %fedora` sans tester le code retour. Comportement
  strictement identique à `repo_manager`, différent pour
  `package_manager` — voulu, à vérifier chez les appelants qui
  résolvent `${FEDORA_VERSION}`.

## [1.13.0] - 2026-07-28

### Nouvelles fonctionnalités

#### Module `commands` — Sondes en lecture traversant le dry-run

- **`CommandExecutor.run()` / `LinuxCommandExecutor.run()`** — Nouveau
  paramètre `probe: bool = False` (dernière position, rétrocompatible).
  Quand `probe=True`, la commande s'exécute réellement même en mode
  `dry_run` : réservé aux sondes en lecture seule sans effet de bord
  (`rpm -q`, `dnf5 repolist`, `flatpak info`), sur lesquelles le mode
  simulation s'appuie pour décider quoi faire. `run_streaming()` n'est
  pas concerné (réservé aux opérations mutantes).
- **`SshCommandExecutor.run()`** — `probe` propagé tel quel à
  l'exécuteur local sous-jacent, pour rester substituable à
  `LinuxCommandExecutor` (LSP).

## [1.12.0] - 2026-07-25

### Outillage

#### Annotation `config` des loggers fichier

- **`FileLogger`/`RotatingFileLogger`** — Annotation `config` élargie via un
  `Protocol _SupportsGet` (`get()` positionnel-only), alignée sur la
  docstring et `_resolve_config` : `dict[str, Any] | _SupportsGet | None`.
  Un `ConfigurationManager` passe désormais la vérification de types chez
  le consommateur (utile grâce à `py.typed`).

#### CI Forgejo-first et promotion GitHub sur vert

- **Forgejo** devient la forge de référence : `.forgejo/workflows/ci.yml`
  exécute la CI complète (lint, mypy strict, tests, build) ; le hook
  `post-commit` n'y pousse plus qu'elle.
- **GitHub** devient un miroir promu : un job `promote` déclenche la
  synchro d'un miroir de push Forgejo→GitHub une fois la CI verte
  (`lint`/`test`/`build`), et `.github/workflows/release.yml` publie une
  GitHub Release (wheel + sdist) sur tag `v*` — sans publication PyPI.

## [1.11.0] - 2026-07-24

### Outillage

#### Typage exposé (PEP 561) et zéro dette mypy

`linuxtools` était entièrement typé (PEP 484) mais ce typage restait invisible
et non vérifié en amont. Ce chantier l'expose et le verrouille :

- **`py.typed`** — Ajout du marqueur PEP 561 à la racine du paquet. Les
  consommateurs (`backup-py-manager`, `obsidian-vault-tools`,
  `fedora_post_install`, `nas-diy-tools`) bénéficient désormais de la
  vérification mypy sur `linuxtools`.
- **Zéro dette `mypy --strict`** — Correction des 33 erreurs strictes
  latentes (générique non paramétré, retour `Any`, gardes de nullabilité
  manquantes) réparties sur 13 fichiers. Aucun `# type: ignore` ni `cast()`
  ajouté : chaque cause a été corrigée à la source.
- **`credentials.chain.CredentialChain`** — `get()` et `get_with_source()`
  gardent désormais explicitement `provider is not None` en complément de
  `value is not None` (comportement inchangé, type prouvé par mypy).
- **Verrouillage CI** — `mypy src/linuxtools/` intégré à `make lint` et à un
  nouveau step « Type check (mypy strict) » du job `test` de la CI, pour
  empêcher toute régression future du typage.

## [1.10.0] - 2026-07-19

### Nouvelles fonctionnalités

#### Module `deploy` — Déploiement/mise à jour d'un outil Python sur hôte

Nouveau module factorisant le rituel de déploiement d'un outil Python maison sur un
hôte (poste ou serveur), en local ou à distance via SSH. Orchestre **4 phases** —
transport → (ré)installation venv → vérification post-install → **rollback
automatique** — auparavant réécrites à la main projet par projet. **stdlib
uniquement**, injection de dépendances systématique, exposé en API Python et en
`CliCommand`. Le déployeur gère le **code**, pas la config runtime ni les secrets.

- **`Deployer`** — Orchestrateur des 4 phases. `Deployer.for_target(target)` fabrique
  les collaborateurs standards ; `deploy(config)` retourne un `DeployReport`. Rollback
  automatique du venv si l'installation ou une vérification échoue et qu'un backup
  existe.
- **`SshCommandExecutor` (`CommandExecutor`)** — Exécute à distance en enveloppant
  chaque commande dans `ssh [opts] user@host -- <cmd>` (interpolation `shlex`-safe),
  déléguant l'exécution locale du binaire `ssh` à un `LinuxCommandExecutor`. Rend
  `Deployer`, `VenvInstaller` et `InstallVerifier` agnostiques local/distant.
- **`Transport` (ABC) + `RsyncTransport`** — Acheminement du source via `rsync`
  (local → local ou local → `user@host:`), toujours lancé en local.
- **`VenvInstaller`** — Sauvegarde du venv (`.bak-<horodatage>`), (ré)installation via
  le `pip` du venv (`--force-reinstall`), restauration et purge. Le backup est pris
  **avant** toute installation ; son échec lève `DeployError` (pas d'install sans filet).
- **`InstallVerifier` + `VerificationSpec`** — Vérifications déclaratives : imports à
  tester, sous-commandes attendues (`<cli_bin> <sub> --help`), commande de
  non-régression optionnelle rejouée sur l'hôte.
- **`DeployCommand` (`CliCommand`)** — Sous-commande `deploy` prête à enregistrer dans
  le `CliApplication` d'un projet consommateur, avec mode `--dry-run`.
- **Auto-détection du source** — `find_project_source()` (remontée robuste vers
  `pyproject.toml`) et `find_editable_source()` (`direct_url.json` d'une install
  éditable) ; `DeployConfig.source_dir` est optionnel.
- **Modèles** — `DeployConfig`, `DeployTarget`, `DeployReport` (`format_summary()`),
  `CheckResult`, enum `DeployPhase`, exception `DeployError`.

Sécurité : interpolation `ssh`/`rsync` via `shlex.quote`/`shlex.join` ; jamais de
`pip` système (pas de heurt PEP 668 sur Fedora 41+) ; mypy `--strict` et Bandit sans
alerte. Couverture du module ≥ 99 % (110 tests dédiés).

## [1.9.0] - 2026-07-14

### Nouvelles fonctionnalités

#### Module `systemd` — Installateurs TOML service+timer et mount+automount

- **`SystemdServiceTimerInstaller`** — Installe un couple service + timer sans script
  wrapper, avec `install()` et `install_from_toml()`.
- **`SystemdAutomountInstaller`** — Installe un couple mount + automount (NFS/CIFS)
  avec `install()` et `install_from_toml()`.
- **`ServiceConfigLoader`** lit désormais les directives de durcissement
  (`no_new_privileges`, `protect_system`, …) depuis le TOML.
- **`MountConfigLoader.load_with_automount()`** + `AutomountSettings` pour piloter le
  montage automatique.

## [1.8.0] - 2026-07-13

### Nouvelles fonctionnalités

#### Module `systemd` — Directives de durcissement sur `ServiceConfig`

`ServiceConfig` expose désormais cinq champs optionnels de durcissement, rendus
dans `to_unit_file()` uniquement s'ils sont activés (rétro-compatible : sans
surcharge, le fichier `.service` produit est identique aux versions ≤ 1.7.0) :

- `no_new_privileges: bool` → `NoNewPrivileges=true`
- `protect_system: str` (`""` | `true` | `full` | `strict`, validé) → `ProtectSystem=`
- `protect_home: bool` → `ProtectHome=true`
- `private_tmp: bool` → `PrivateTmp=true`
- `read_write_paths: tuple[str, ...]` → `ReadWritePaths=` (chemins espacés,
  filtrés contre l'injection de caractères de contrôle)

## [1.7.0] - 2026-07-08

### Nouvelles fonctionnalités

#### Module `notification` — Notifications multi-canaux et comptes rendus

Extension du module `notification` (jusqu'ici limité au générateur bash
`NotificationConfig`) avec une API Python d'envoi de notifications multi-canaux et
de comptes rendus de fin d'exécution de scripts (backup, post-install…). **stdlib
uniquement**, injection de dépendances systématique, `NotifierChain` best-effort
calquée sur `ErrorHandlerChain`.

- **`Notifier` (ABC)** — Interface d'un canal de diffusion : `send(notification)`.
- **`NotifierChain`** — Diffuse une notification/un rapport à tous les notifiers
  enregistrés en best-effort : l'échec d'un canal n'empêche pas les suivants.
- **Modèles** — `Notification` (immuable, validée), `Urgency` (`LOW`/`NORMAL`/
  `CRITICAL`), `StepResult`, et `ExecutionReport` (accumulation d'étapes + résumé,
  `to_notification()`, context manager `step()` qui chronomètre et absorbe les
  exceptions par défaut).
- **Notifiers concrets** :
  - `DesktopNotifier` — `notify-send`, mode session courante ou `all_users=True`
    (portage Python de la boucle `loginctl`/`runuser` pour timers systemd en root).
  - `GotifyNotifier` — push vers un serveur Gotify auto-hébergé (`urllib`).
  - `SmtpEmailNotifier` — email SMTP avec STARTTLS par défaut (`smtplib`).
  - `JournaldNotifier` — écriture sur le socket natif journald (multiligne géré) ;
    consultation via `journalctl -t <app_name>`.
- **Exceptions** — `NotificationError` / `NotificationSendError`, rattachées à
  `ApplicationError`.

Le token Gotify et le mot de passe SMTP se chargent via `CredentialChain` — jamais
en dur.

```python
report = ExecutionReport(script_name="backup-nas")
with report.step("rsync documents"):
    executor.run([...])
report.finish()

chain = NotifierChain(logger=logger)
chain.add_notifier(GotifyNotifier(base_url="https://gotify.lan", token=token))
chain.add_notifier(JournaldNotifier(app_name="backup-nas"))
chain.send_report(report)
```

## [1.4.0] - 2026-04-05

### Nouvelles fonctionnalités

#### Module `cli` — Framework CLI Command Pattern

- **`CliCommand` (ABC)** — Interface abstraite pour les sous-commandes CLI. Méthodes abstraites : `name` (property), `register(subparsers)`, `execute(args)`.
- **`CliApplication`** — Orchestrateur CLI basé sur le Command Pattern. Prend une liste de `CliCommand`, construit le parser argparse, et dispatche vers la commande sélectionnée via `run()`.

```python
class SyncCommand(CliCommand):
    @property
    def name(self) -> str:
        return "sync"

    def register(self, subparsers: Any) -> None:
        subparsers.add_parser(self.name, help="Synchronise les données")

    def execute(self, args: argparse.Namespace) -> None:
        print("sync exécuté")

app = CliApplication(
    prog="mon-outil",
    description="Mon outil CLI",
    commands=[SyncCommand()],
)
app.run()
```

#### Module `logging` — `ConsoleLogger`

- **`ConsoleLogger`** — Implémentation légère de `Logger` écrivant sur stdout/stderr sans créer de fichier. Les `log_info()` vont sur stdout, `log_warning()` et `log_error()` sur stderr. Idéal pour les dry-run, scripts légers et tests.

```python
from linuxtools import ConsoleLogger

logger = ConsoleLogger()
logger.log_info("Démarrage...")      # → stdout
logger.log_warning("Absent")        # → stderr : WARNING: Absent
logger.log_error("Échec")           # → stderr : ERROR: Échec
```

### Corrections

- **`__init__.py`** : `ConsoleLogger`, `SecurityLogger`, `SecurityEvent`, `SecurityEventType` ajoutés aux exports publics du package.
- **`__init__.py`** : `PathCheckerPermission` et `PathCheckerWorldWritable` étaient dans `__all__` mais pas importés (bug NameError) — corrigé.

---

## [1.3.0] - 2026-02-21

### Nouvelles fonctionnalités

#### Module `commands` — Distinction root/user dans les logs et la console

- **`CommandFormatter` (ABC)** — Interface abstraite de formatage des messages de commandes (nouveau fichier `commands/formatter.py`). Méthodes : `format_start()`, `format_start_streaming()`, `format_dry_run()`, `format_line()`.
- **`PlainCommandFormatter`** — Formateur texte brut pour les logs fichier : préfixe `[ROOT]` pour les exécutions root (uid=0), préfixe `[user]` pour les utilisateurs standard. Aucun code ANSI : compatible avec `grep`, éditeurs de texte et fichiers de log.
- **`AnsiCommandFormatter`** — Formateur ANSI coloré pour la console : jaune-or gras (`\033[1;33m`) pour root, vert (`\033[0;32m`) pour user, gris (`\033[0;90m`) pour dry-run. Désactivé automatiquement hors TTY (pipes, redirections).
- **`CommandResult.executed_as_root`** — Nouveau champ `bool` (défaut `False`) indiquant si la commande a été exécutée avec les privilèges root. Utile pour les appelants souhaitant adapter leur comportement.
- **`LinuxCommandExecutor`** — Nouveau paramètre `console_formatter: Optional[CommandFormatter]`. Détecte automatiquement `os.getuid() == 0` à l'initialisation. Utilise `PlainCommandFormatter` pour tous les messages logger (logs fichier propres), et le `console_formatter` fourni pour l'affichage console coloré indépendant.

### Utilisation

```python
# Logs fichier avec préfixe [ROOT]/[user] (comportement par défaut)
executor = LinuxCommandExecutor(logger=logger)

# Console colorée + logs fichier
executor = LinuxCommandExecutor(
    logger=FileLogger("/var/log/app.log"),  # sans console_output=True
    console_formatter=AnsiCommandFormatter(),
)

# Accéder au contexte d'exécution
result = executor.run(["systemctl", "restart", "nginx"])
print(result.executed_as_root)  # True si lancé en root
```

### Tests

- +40 nouveaux tests dans `test_commands.py` (34 → 74) :
  - `TestCommandResultExecutedAsRoot` : valeur par défaut, immutabilité, assignation explicite
  - `TestPlainCommandFormatter` : préfixes [ROOT]/[user], absence de codes ANSI, format_line
  - `TestAnsiCommandFormatter` : styles ANSI avec/sans TTY, dry-run en gris, héritage ABC
  - `TestLinuxCommandExecutorPrefixeLogs` : préfixes dans les messages de log (root et user)
  - `TestLinuxCommandExecutorConsoleFormatter` : appels formatter sur run/streaming/dry-run
  - `TestLinuxCommandExecutorExecutedAsRoot` : valeur dans tous les résultats (succès, échec, dry-run)
- Total : 474 tests (était 310 avant l'ajout du module network et de cette version)

---

## [1.2.0] - 2026-02-16

### Sécurité

- **MOYENNE** : Élimination TOCTOU dans `_write_unit_file()` — remplacement du pattern `islink()` + `open()` par `os.open(O_NOFOLLOW)` qui refuse atomiquement les liens symboliques. Pas de fenêtre de course exploitable.
- **MOYENNE** : Élimination TOCTOU dans `_remove_unit_file()` — remplacement du pattern `exists()` + `remove()` par `try/except FileNotFoundError`.
- **MOYENNE** : Permissions explicites 0o644 sur les fichiers unit — `os.fchmod(fd, 0o644)` après création, indépendant du umask.
- **MOYENNE** : Validation des noms d'unités dans `SystemdExecutor` — tous les noms passés à `enable_unit()`, `disable_unit()`, `start_unit()`, `stop_unit()`, `restart_unit()`, `get_status()` et `is_enabled()` sont validés via `validate_unit_name()`.
- **MOYENNE** : Validation des noms dans les méthodes timer — `enable_timer()`, `disable_timer()`, `remove_timer_unit()`, `get_timer_status()` valident via `validate_unit_name()` dans `timer.py` et `user_timer.py`.
- **MOYENNE** : Validation des noms dans les méthodes service — `start_service()`, `stop_service()`, `restart_service()`, `enable_service()`, `disable_service()`, `remove_service_unit()`, `get_service_status()`, `is_service_enabled()` valident via `validate_service_name()` dans `service.py` et `user_service.py`.
- **BASSE** : Réduction des `except Exception` dans `executor.py` — `get_status()` et `is_enabled()` capturent désormais `(subprocess.SubprocessError, OSError)` au lieu de `Exception`.
- **BASSE** : Validation de `ServiceConfig.type` — restreint aux 7 types systemd connus (`simple`, `exec`, `forking`, `oneshot`, `dbus`, `notify`, `idle`).
- **BASSE** : Validation de `ServiceConfig.restart` — restreint aux 7 politiques connues (`no`, `always`, `on-success`, `on-failure`, `on-abnormal`, `on-abort`, `on-watchdog`).
- **BASSE** : Protection contre l'injection via `Environment=` dans `ServiceConfig` — les clés contenant `=` ou `\n` et les valeurs contenant `\n` sont rejetées.

### Refactoring

- **DRY** : Factorisation de `_write_unit_file()` et `_remove_unit_file()` dans les classes de base `UnitManager` et `UserUnitManager` (`base.py`). Suppression des 5 copies dupliquées dans `service.py`, `timer.py`, `mount.py`, `user_service.py` et `user_timer.py`.
- **DRY** : Factorisation de `_ensure_unit_directory()` dans `UserUnitManager` (`base.py`). Suppression des copies dans `user_service.py` et `user_timer.py`.
- **LSP** : Les méthodes `install_service_unit()` et `install_service_unit_with_name()` capturent désormais `ValueError` des validators et retournent `False` avec un log d'erreur, respectant le contrat `bool` de l'ABC.

### Tests

- 310 tests (était 276) — ajout de 34 tests couvrant :
  - Validation `ServiceConfig.type`, `ServiceConfig.restart` et `ServiceConfig.environment`
  - Protection anti-symlink TOCTOU de `_write_unit_file()`
  - Permissions 0o644 des fichiers unit créés
  - Suppression idempotente via `_remove_unit_file()`
  - Validation des noms dans `SystemdExecutor` et `UserSystemdExecutor`
  - Validation dans `start_service()`, `stop_service()`, `enable_service()`
  - Contrat LSP : `install_service_unit()` retourne `False` sur nom invalide

## [1.1.0] - 2026-02-15

### Sécurité

- **CRITIQUE** : Suppression de `eval()` dans `dotconf/section.py` — `parse_validator()` n'accepte plus que des listes de valeurs autorisées. Les validateurs callable doivent être passés directement en Python via `set_validators()`.
- **HAUTE** : Échappement des paramètres bash dans `notification/config.py` — utilisation de `shlex.quote()` dans `to_bash_call_success()` et `to_bash_call_failure()` pour prévenir les injections de commandes.
- **HAUTE** : Utilisation du context manager `with` pour `subprocess.Popen` dans `commands/runner.py` — garantit la fermeture des pipes en cas d'erreur.
- **HAUTE** : Protection anti-symlink dans les modules systemd — vérification `os.path.islink()` avant l'écriture des fichiers unit dans `service.py`, `timer.py`, `mount.py`, `user_service.py` et `user_timer.py`.
- **MOYENNE** : Validation des noms d'unités systemd — nouveau module `validators.py` avec `validate_unit_name()` et `validate_service_name()` (regex + anti-traversée).
- **MOYENNE** : Validation de `MountConfig` — `where` doit être absolu, `what` validé selon le type de montage (NFS, CIFS, device).
- **BASSE** : Réduction des `except Exception` dans `sha256.py` — `verify_file()` et `verify()` capturent `OSError` au lieu de `Exception`.
- **BASSE** : Parsing robuste de `list_timers()` — utilisation de `--output=json` avec fallback texte, gestion `FileNotFoundError`/`OSError`.

### Changements incompatibles

- `parse_validator()` n'accepte plus de strings lambda. Seules les listes `list[str]` sont acceptées.
- `set_validators()` accepte désormais directement des callables Python en plus des listes.
- Le format de sortie de `to_bash_call_success()` et `to_bash_call_failure()` utilise `shlex.quote()` au lieu de doubles quotes manuelles.
- `ServiceConfig` lève `ValueError` si `type` ou `restart` contient une valeur non reconnue par systemd.
- `ServiceConfig` lève `ValueError` si une clé d'environnement contient `=` ou `\n`, ou si une valeur contient `\n`.

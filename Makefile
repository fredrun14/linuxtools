# Makefile pour linuxtools

.PHONY: format help install install-dev uninstall test test-unit test-integration test-verbose test-cov lint clean build all hooks bump-consumers check-conformity upgrade-pve

# Périmètre de ruff, défini une fois ; `.` formaterait aussi les blocs de code de README et CHANGELOG.
PATHS ?= src/ tests/

# Cible par défaut
help:
	@echo "Commandes disponibles:"
	@echo "  make install        Installer le projet, tous les extras et le groupe dev (uv sync --all-extras)"
	@echo "  make install-dev    Alias de install + activation des hooks Git"
	@echo "  make uninstall      Retirer linuxtools du venv (uv pip uninstall)"
	@echo "  make test           Lancer les tests"
	@echo "  make test-unit      Lancer uniquement les tests unitaires"
	@echo "  make test-integration  Lancer uniquement les tests d'intégration"
	@echo "  make test-verbose   Lancer les tests en mode verbose"
	@echo "  make test-cov       Lancer les tests avec couverture"
	@echo "  make format         Corriger le style (ruff check --fix) et reformater (ruff format)"
	@echo "  make lint           Vérifier le style : ruff, format, bandit et typage (mypy)"
	@echo "  make clean          Nettoyer les fichiers générés"
	@echo "  make build          Construire wheel + sdist (uv build)"
	@echo "  make hooks          Activer les hooks Git versionnés (.githooks) et l'ignore-revs de blame"
	@echo "  make all            Lint + tests + build"
	@echo "  make bump-consumers TAG=vX.Y.Z [ARGS=...]  Monter le pin des consommateurs"
	@echo "  make check-conformity [ARGS=...]  Contrôler la conformité des projets à la base commune"
	@echo "  make upgrade-pve [ARGS=...]  Mettre à niveau les outils Python installés sur pve"

# Installation
# `--all-extras` est obligatoire : uv sync est « exact » et désinstallerait
# les extras non demandés (ex. requests, extra `http`, requis par mypy). Le groupe `dev`
# (outillage, PEP 735) est installé par défaut par `uv sync`.
install:
	uv sync --all-extras

# Alias : l'outillage de dev est le groupe `dev`, installé par défaut par `install`.
install-dev: install hooks

# Hooks Git versionnés : pointe core.hooksPath vers .githooks/ et rend
# les hooks exécutables, et fait ignorer par `git blame` les commits listés
# dans .git-blame-ignore-revs. À lancer une fois après un clone.
hooks:
	git config core.hooksPath .githooks
	git config blame.ignoreRevsFile .git-blame-ignore-revs
	chmod +x .githooks/*
	@echo "Hooks Git activés (core.hooksPath -> .githooks, blame.ignoreRevsFile)"

# Effet temporaire : le prochain `uv run` (test, lint...) réinstalle le projet
# dans le venv. Cible conservée pour un retrait ponctuel.
uninstall:
	uv pip uninstall linuxtools

# Tests
test:
	uv run pytest tests/unit/ -m "not integration and not slow"

test-unit: test

test-integration:
	uv run pytest tests/integration/ -m integration --no-cov

test-verbose:
	uv run pytest tests/ -v

test-cov:
	uv run pytest tests/ --cov-report=term-missing

# Linting
format:
	uv run ruff check --fix $(PATHS)
	uv run ruff format $(PATHS)

lint:
	uv run ruff check $(PATHS)
	uv run ruff format --check $(PATHS)
	uv run bandit -ll -r src/linuxtools/
	uv run mypy

# Nettoyage
clean:
	rm -rf build/
	rm -rf dist/
	rm -rf src/*.egg-info/
	rm -rf .pytest_cache/
	rm -rf .coverage
	rm -rf htmlcov/
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true

# Build
build: clean
	uv build

# TAG et ARGS viennent de l'utilisateur : make ne doit jamais les développer
# (`ARGS='$(shell …)'` exécuterait la commande, même sans `$(ARGS)` dans la
# recette, car make développe toute variable qu'il exporte). On les retire
# donc de l'environnement et on exporte leur texte brut (`$(value …)`) sous
# TAG_BRUT / ARGS_BRUT, que seul le shell lit (`$$TAG_BRUT`).
unexport TAG ARGS
export TAG_BRUT := $(value TAG)
export ARGS_BRUT := $(value ARGS)

# Répercute un tag linuxtools sur les projets consommateurs (outil de
# mainteneur, sans point d'entrée). Exemple :
#   make bump-consumers TAG=v2.11.1 ARGS="--dry-run --only claudetools"
# ARGS est découpé en mots (set -f : pas de glob) ; la validation du tag est
# faite côté Python.
bump-consumers:
	@test -n "$$TAG_BRUT" || { echo "Usage: make bump-consumers TAG=vX.Y.Z [ARGS=...]"; exit 2; }
	@set -f; uv run python -m linuxtools.devtools bump-consumers "$$TAG_BRUT" $$ARGS_BRUT

# Contrôle la conformité des projets à la base commune. Exemple :
#   make check-conformity ARGS="--only claudetools"
# Code 1 (écarts ou règles non évaluées) : une ligne lisible sur stderr, le code de
# la commande et l'échec restent inchangés (make ajoute son « Error 1 »).
check-conformity:
	@set -f; uv run python -m linuxtools.devtools check-conformity $$ARGS_BRUT; code=$$?; \
	if [ $$code -eq 1 ]; then \
		echo "check-conformity : écarts ou règles non évaluées (code 1)" >&2; \
	fi; \
	exit $$code

# Met à niveau les outils Python installés sur pve (outil de mainteneur) : la
# commande lit la forge et agit sur pve par SSH. Exemple :
#   make upgrade-pve ARGS="--dry-run --only keepass-tools"
upgrade-pve:
	@set -f; uv run python -m linuxtools.devtools upgrade-pve $$ARGS_BRUT

# Tout lancer
all: lint test build

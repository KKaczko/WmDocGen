# Short commands for everyday work. `make` lists them.
#
# Settings come from `.env` (see `.env.example`); a value on the command line wins:
#     make describe PACKAGE=OrdersCore DETAIL=thorough
# ARGS adds any other option of the command:
#     make describe PACKAGE=OrdersCore ARGS="--redo-drafts"
#
# The recipes run in cmd.exe and in sh, so they use nothing but plain commands and "...".

MAKEFLAGS += --no-builtin-rules --no-print-directory
.DEFAULT_GOAL := help

-include .env

# Approving is deliberate: it takes only names typed with the command, never those of `.env`.
from_command_line = $(if $(findstring command line,$(origin $(1))),$($(1)))
APPROVE_SERVICE := $(call from_command_line,SERVICE)
APPROVE_PACKAGE := $(call from_command_line,PACKAGE)

# $(call setting,NAME,kind,default): trim a value, drop quotes, use `/` in paths.
text = $(strip $(subst ",,$(1)))
path = $(subst \,/,$(call text,$(1)))
define setting
override $(1) := $$(or $$(call $(2),$$($(1))),$(3))
endef

$(eval $(call setting,PACKAGES,path))
$(eval $(call setting,PACKAGE,text))
$(eval $(call setting,INCLUDE,text))
$(eval $(call setting,EXCLUDE,text))
$(eval $(call setting,DOCS_DIR,path,service-docs))
$(eval $(call setting,OUT,path,out))
$(eval $(call setting,CONFIG,path))
$(eval $(call setting,EXTERNAL_SYSTEMS,path))
$(eval $(call setting,PLATFORM_SERVICES,path))
$(eval $(call setting,PROCESSES,path))
$(eval $(call setting,MODEL,text))
$(eval $(call setting,STRONG_MODEL,text))
$(eval $(call setting,KEEP_UNVERIFIED,text))
$(eval $(call setting,OLLAMA_URL,text,http://localhost:11434))
$(eval $(call setting,PROVIDER,text))
$(eval $(call setting,ALLOW_REMOTE,text))
$(eval $(call setting,DETAIL,text))
$(eval $(call setting,LENGTH,text))
$(eval $(call setting,NUM_CTX,text))
$(eval $(call setting,PARALLEL,text))
$(eval $(call setting,INSTRUCTIONS,path))
$(eval $(call setting,GLOSSARY,path))
$(eval $(call setting,API_KEY_ENV,text))
$(eval $(call setting,GRAPHS,text))
$(eval $(call setting,PORT,text,8765))
$(eval $(call setting,DESCRIPTIONS,text))
$(eval $(call setting,TESTS,path))
$(eval $(call setting,NODE,path))

# The token reaches wm-doc through the environment, never as an argument.
ifneq ($(API_KEY_ENV),)
export $(API_KEY_ENV)
endif

WM_DOC := uv run wm-doc

empty :=
space := $(empty) $(empty)

# --- options ---------------------------------------------------------------------------------

option = $(if $($(2)),$(1) "$($(2))")
flag = $(if $(filter 1 yes true on,$($(2))),$(1))
need = $(if $($(1)),,$(error Set $(1) in .env or on the command line: make $@ $(1)=$(2)))

scan_options = $(call option,--config,CONFIG) $(call option,--platform-services,PLATFORM_SERVICES) \
  $(foreach name,$(INCLUDE),--include-package "$(name)") \
  $(foreach name,$(EXCLUDE),--exclude-package "$(name)")
fact_options = $(scan_options) $(call option,--external-systems,EXTERNAL_SYSTEMS)
all_options = $(fact_options) $(call option,--processes-file,PROCESSES)
server_options = $(call option,--api-key-env,API_KEY_ENV) \
  $(call flag,--allow-remote-provider,ALLOW_REMOTE)
model_options = --model "$(MODEL)" --ollama-url "$(OLLAMA_URL)" $(server_options) \
  $(call option,--provider,PROVIDER) $(call option,--num-ctx,NUM_CTX) \
  $(call option,--parallel,PARALLEL) $(call option,--instructions,INSTRUCTIONS) \
  $(call option,--glossary,GLOSSARY) $(call flag,--keep-unverified,KEEP_UNVERIFIED)
# Services and entry points have a length, overviews do not.
length_option = $(call option,--length,LENGTH)
# Show descriptions only once there are some.
docs_option = $(if $(wildcard $(subst $(space),\ ,$(DOCS_DIR))/.),--docs-dir "$(DOCS_DIR)")

services = $(foreach name,$(1),--service "$(name)")
# What to describe: ALL=1, else SERVICE, else NAMESPACE, else PACKAGE.
selection = $(or $(call flag,--all,ALL),$(call services,$(SERVICE)),$(strip \
  $(call option,--namespace,NAMESPACE)),$(strip $(call option,--package,PACKAGE)),$(error \
  Say what to describe: PACKAGE=OrdersCore, SERVICE=orders.api:createOrder, NAMESPACE=orders.api or ALL=1))
overview_selection = $(or $(call flag,--all --server,ALL),$(strip \
  $(call option,--package,PACKAGE)),$(error Say which overview to write: PACKAGE=OrdersCore or ALL=1))
entry_selection = $(or $(call flag,--all,ALL),$(strip \
  $(foreach name,$(ENTRY),--entry "$(name)")),$(strip $(call option,--package,PACKAGE)),$(error \
  Say which entry points to describe: PACKAGE=OrdersCore, ENTRY=orders.triggers:onOrder or ALL=1))
# The `docs` commands take whole packages: ALL=1, else PACKAGE.
docs_selection = $(or $(call flag,--all,ALL),$(strip $(call option,--package,PACKAGE)),$(error \
  Say what to describe: PACKAGE=OrdersCore or ALL=1))
approve_selection = $(or $(call services,$(APPROVE_SERVICE)),$(if \
  $(APPROVE_PACKAGE),--package "$(APPROVE_PACKAGE)"),$(error Name what you reviewed with the \
  command: make approve SERVICE=orders.api:createOrder or PACKAGE=OrdersCore))

# --- help --------------------------------------------------------------------------------------

# Indents: make drops plain blanks at the start of `$(info ...)`.
i := $(space)$(space)
ii := $(subst x,$(i)$(i)$(space),xxx)$(i)$(i)

.PHONY: help
help:
	$(info Usage: make <command> [NAME=value ...] [ARGS="--any-other-option"])
	$(info )
	$(info Start)
	$(info $(i)install          install the Python dependencies (uv sync))
	$(info $(i)env              create .env from .env.example, if there is none)
	$(info $(i)settings         show the values in use)
	$(info )
	$(info Document a server)
	$(info $(i)stats            counts and names, to plan the work             -> $(OUT)/stats.md)
	$(info $(i)site             technical documentation site                   -> $(OUT)/site)
	$(info $(i)focus            only one service or package and what it calls  -> $(OUT)/focus)
	$(info $(ii)SERVICE=orders.api:createOrder or PACKAGE=OrdersCore [DEPTH=2])
	$(info $(i)probe            check the model server)
	$(info $(i)describe         draft service descriptions                     -> $(DOCS_DIR))
	$(info $(ii)PACKAGE=, SERVICE=, NAMESPACE= or ALL=1)
	$(info $(i)entrypoints      draft what happens per trigger and endpoint: PACKAGE=, ENTRY= or ALL=1)
	$(info $(i)overview         draft package overviews: PACKAGE=, or ALL=1 with the server overview)
	$(info $(i)status           which descriptions are missing, draft, approved, outdated or rejected)
	$(info $(i)approve          mark reviewed descriptions: SERVICE= or PACKAGE=, typed with the command)
	$(info $(i)comments         Designer comment texts per package             -> $(OUT)/designer-comments)
	$(info )
	$(info Descriptions of a whole package or server: describe, entrypoints and overview in one)
	$(info $(ii)PACKAGE= or ALL=1; an interrupted command continues when started again)
	$(info $(i)docs             only what is missing or changed)
	$(info $(i)docs-preview     how much `docs` would write and why, without the model)
	$(info $(i)docs-rejected    only what the model failed at, with STRONG_MODEL)
	$(info $(i)docs-update      also drafts of another model, detail level or older prompts)
	$(info $(i)docs-regenerate  a clean generation: every unedited draft, with new answers)
	$(info )
	$(info Explorer)
	$(info $(i)explorer         build it from your packages, then serve it     -> http://127.0.0.1:$(PORT)/)
	$(info $(i)explorer-build   build only                                     -> $(OUT)/explorer)
	$(info $(i)explorer-serve   serve the last build)
	$(info $(i)demo             build and serve it on generated demo data)
	$(info )
	$(info Develop wm-doc)
	$(info $(i)check            lint, types and tests)
	$(info $(i)test             tests; TESTS=tests/unit/test_sql_analysis.py for a part)
	$(info $(i)test-slow        the slow scale tests)
	$(info $(i)lint, types      ruff, mypy)
	$(info $(i)decode           print what a JDBC adapter node holds: NODE=path/to/node.ndf)
	$(info $(i)ui-install       install the explorer app's dependencies (npm ci))
	$(info $(i)ui-build         rebuild the explorer app and its data contract)
	$(info $(i)ui-check         its contract, format, types, lint and unit tests)
	$(info $(i)ui-e2e           its browser tests)
	@:

.PHONY: install env settings
install:
	uv sync

env:
	uv run python -c "import os, shutil; print('.env is already there') if os.path.exists('.env') else print('Created', shutil.copy('.env.example', '.env'))"

settings:
	$(foreach name,PACKAGES PACKAGE INCLUDE EXCLUDE DOCS_DIR OUT CONFIG EXTERNAL_SYSTEMS \
	  PLATFORM_SERVICES PROCESSES MODEL STRONG_MODEL OLLAMA_URL PROVIDER ALLOW_REMOTE DETAIL LENGTH NUM_CTX \
	  PARALLEL KEEP_UNVERIFIED INSTRUCTIONS GLOSSARY API_KEY_ENV GRAPHS PORT DESCRIPTIONS,$(info $(name)=$($(name))))
	@:

# --- document a server ----------------------------------------------------------------------------

.PHONY: stats site focus probe describe entrypoints overview status approve comments
stats:
	$(call need,PACKAGES,D:/IntegrationServer/instances/default/packages)
	$(strip $(WM_DOC) stats "$(PACKAGES)" --output "$(OUT)/stats.md" $(scan_options) $(ARGS))

site:
	$(call need,PACKAGES,D:/IntegrationServer/instances/default/packages)
	$(strip $(WM_DOC) analyze "$(PACKAGES)" --output "$(OUT)/site" $(docs_option) $(all_options) $(call option,--render-graphs,GRAPHS) $(ARGS))

focus:
	$(call need,PACKAGES,D:/IntegrationServer/instances/default/packages)
	$(strip $(WM_DOC) analyze "$(PACKAGES)" --output "$(OUT)/focus" $(or $(strip $(call option,--target-service,SERVICE)),$(strip $(call option,--target-package,PACKAGE)),$(error Say what to focus on: SERVICE=orders.api:createOrder or PACKAGE=OrdersCore)) $(call option,--dependency-depth,DEPTH) $(docs_option) $(all_options) $(call option,--render-graphs,GRAPHS) $(ARGS))

probe:
	$(strip $(WM_DOC) provider-probe --url "$(OLLAMA_URL)" $(call option,--model,MODEL) $(server_options) $(ARGS))

describe:
	$(call need,PACKAGES,D:/IntegrationServer/instances/default/packages)
	$(call need,MODEL,qwen3.8:27b)
	$(strip $(WM_DOC) describe "$(PACKAGES)" $(selection) --docs-dir "$(DOCS_DIR)" $(model_options) $(call option,--detail,DETAIL) $(length_option) $(all_options) $(ARGS))

entrypoints:
	$(call need,PACKAGES,D:/IntegrationServer/instances/default/packages)
	$(call need,MODEL,qwen3.8:27b)
	$(strip $(WM_DOC) entrypoints "$(PACKAGES)" $(entry_selection) --docs-dir "$(DOCS_DIR)" $(model_options) $(length_option) $(all_options) $(ARGS))

overview:
	$(call need,PACKAGES,D:/IntegrationServer/instances/default/packages)
	$(call need,MODEL,qwen3.8:27b)
	$(strip $(WM_DOC) overview "$(PACKAGES)" $(overview_selection) --docs-dir "$(DOCS_DIR)" $(model_options) $(all_options) $(ARGS))

# The three steps build on each other: entry points and overviews quote the service texts.
.PHONY: docs docs-preview docs-update docs-regenerate docs-rejected
docs-preview: docs_run = --dry-run
docs-update: docs_run = --update-drafts
docs-regenerate: docs_run = --regenerate
docs-rejected: docs_run = --rejected
docs-rejected: override MODEL := $(or $(STRONG_MODEL),$(MODEL))

docs docs-preview docs-update docs-regenerate docs-rejected:
	$(call need,PACKAGES,D:/IntegrationServer/instances/default/packages)
	$(call need,MODEL,qwen3.8:27b)
	$(strip $(WM_DOC) describe "$(PACKAGES)" $(docs_selection) --docs-dir "$(DOCS_DIR)" $(model_options) $(call option,--detail,DETAIL) $(length_option) $(all_options) $(docs_run) $(ARGS))
	$(strip $(WM_DOC) entrypoints "$(PACKAGES)" $(docs_selection) --docs-dir "$(DOCS_DIR)" $(model_options) $(length_option) $(all_options) $(docs_run) $(ARGS))
	$(strip $(WM_DOC) overview "$(PACKAGES)" $(docs_selection) $(call flag,--server,ALL) --docs-dir "$(DOCS_DIR)" $(model_options) $(all_options) $(docs_run) $(ARGS))

status:
	$(call need,PACKAGES,D:/IntegrationServer/instances/default/packages)
	$(strip $(WM_DOC) status "$(PACKAGES)" --docs-dir "$(DOCS_DIR)" $(all_options) $(ARGS))

approve:
	$(strip $(WM_DOC) approve --docs-dir "$(DOCS_DIR)" $(approve_selection) $(ARGS))

comments:
	$(strip $(WM_DOC) export-comments --docs-dir "$(DOCS_DIR)" --output "$(OUT)/designer-comments" $(ARGS))

# --- explorer ---------------------------------------------------------------------------------------

.PHONY: explorer explorer-build explorer-serve demo
explorer: explorer-build
	$(strip $(WM_DOC) explorer serve "$(OUT)/explorer" --port $(PORT))

explorer-build:
	$(call need,PACKAGES,D:/IntegrationServer/instances/default/packages)
	$(strip $(WM_DOC) explorer build "$(PACKAGES)" --output "$(OUT)/explorer" $(docs_option) $(call option,--descriptions,DESCRIPTIONS) $(all_options) $(ARGS))

explorer-serve:
	$(strip $(WM_DOC) explorer serve "$(OUT)/explorer" --port $(PORT) $(ARGS))

demo:
	$(strip $(WM_DOC) explorer demo --output "$(OUT)/explorer-demo" $(ARGS))
	$(strip $(WM_DOC) explorer serve "$(OUT)/explorer-demo" --port $(PORT))

# --- develop wm-doc ----------------------------------------------------------------------------------

.PHONY: check test test-slow lint types decode ui-install ui-build ui-check ui-e2e
check: lint types test

test:
	uv run pytest $(TESTS) $(ARGS)

test-slow:
	uv run pytest -m slow $(TESTS) $(ARGS)

lint:
	uv run ruff check .

types:
	uv run mypy

decode:
	$(call need,NODE,path/to/node.ndf)
	uv run python scripts/decode_adapter.py "$(NODE)" $(ARGS)

ui-install:
	npm --prefix explorer-ui ci --ignore-scripts

ui-build:
	uv run python -m wm_doc.explorer.contract
	npm --prefix explorer-ui run gen:contract
	npm --prefix explorer-ui run build

ui-check:
	npm --prefix explorer-ui run check

ui-e2e:
	npm --prefix explorer-ui run e2e

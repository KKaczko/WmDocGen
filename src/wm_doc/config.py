from __future__ import annotations

from enum import StrEnum
from fnmatch import fnmatchcase
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from wm_doc.ir import ClassificationMatch, ClassificationResult, Importance, Layer


class ImportanceRuleSet(BaseModel):
    fullName: list[str] = Field(default_factory=list)
    serviceName: list[str] = Field(default_factory=list)


class ImportanceRules(BaseModel):
    important: ImportanceRuleSet = Field(default_factory=ImportanceRuleSet)
    neverImportant: ImportanceRuleSet = Field(default_factory=ImportanceRuleSet)


class ClassificationConfig(BaseModel):
    importance: ImportanceRules = Field(default_factory=ImportanceRules)
    layers: dict[str, list[str]] = Field(default_factory=dict)


class ExtractionMode(StrEnum):
    REDACT = "redact"
    INCLUDE = "include"
    OMIT = "omit"


class LiteralExtractionConfig(BaseModel):
    # Literal values are the filenames, keys and flags a reader needs to understand a
    # service. The secret guard runs before this mode is consulted, so secret-like
    # literals stay redacted regardless of the setting.
    mode: ExtractionMode = ExtractionMode.INCLUDE


class FreeTextExtractionConfig(BaseModel):
    mode: ExtractionMode = ExtractionMode.INCLUDE


class ExtractionConfig(BaseModel):
    literals: LiteralExtractionConfig = Field(default_factory=LiteralExtractionConfig)
    freeText: FreeTextExtractionConfig = Field(default_factory=FreeTextExtractionConfig)


DEFAULT_PACKAGE_EXCLUDES = ("Wm*", "Default")


class PackageSelectionConfig(BaseModel):
    """Which package roots are analysed. Globs match the package directory name."""

    # When non-empty, only packages matching one of these globs are analysed.
    include: list[str] = Field(default_factory=list)
    # Software AG / IBM product packages and the Default package are skipped by default.
    exclude: list[str] = Field(default_factory=lambda: list(DEFAULT_PACKAGE_EXCLUDES))
    # Skip packages whose manifest.v3 declares system_package=yes.
    skipSystemPackages: bool = True

    def exclusion_reason(self, name: str, system_package: bool) -> str | None:
        """Return why a package is excluded, or None when it is analysed."""
        if self.include and not any(glob_match(pattern, name) for pattern in self.include):
            return "not matched by the include patterns"
        for pattern in self.exclude:
            if glob_match(pattern, name):
                return f"matches exclude pattern `{pattern}`"
        if self.skipSystemPackages and system_package:
            return "system package (manifest.v3 system_package=yes)"
        return None


ANALYZE_ALL_PACKAGES = PackageSelectionConfig(exclude=[], skipSystemPackages=False)


class DescribeFieldLimits(BaseModel):
    """The most characters `wm-doc describe` keeps of each field of a model's answer.

    A guard against a rambling answer, not a style rule. Names are checked on the whole
    answer before anything is cut, and a cut ends at a sentence or a word, never inside a
    name. A field set to null is kept whole; `enabled: false` keeps every field whole.
    """

    enabled: bool = True
    purpose: int | None = Field(default=400, ge=1)
    usage: int | None = Field(default=400, ge=1)
    dataEffects: int | None = Field(default=900, ge=1)
    errorHandling: int | None = Field(default=300, ge=1)
    # One item of Main steps, and one item of the detailed flow.
    step: int | None = Field(default=200, ge=1)
    detailedStep: int | None = Field(default=600, ge=1)
    designerComment: int | None = Field(default=600, ge=1)

    def limit(self, field: str) -> int | None:
        """The cap of one field (a name above), or None when it is kept whole."""
        return getattr(self, field) if self.enabled else None


class DescribeConfig(BaseModel):
    fieldLimits: DescribeFieldLimits = Field(default_factory=DescribeFieldLimits)

    @field_validator("fieldLimits", mode="before")
    @classmethod
    def _switched_off(cls, value: object) -> object:
        # `fieldLimits: false` (or `off`, which YAML reads as false) turns every cap off.
        return {"enabled": False} if value is False else value


class EntryPointConfig(BaseModel):
    """What the owner declares as the start of processing, by globs (matched without case).

    Nothing in the packages may show how such services are started, so this is a statement of
    the owner, never a guess from a name. See `entrypoints.find_entry_points`.
    """

    model_config = ConfigDict(extra="forbid")

    # Package names: their FLOW services that nothing in the analysed packages starts.
    packages: list[str] = Field(default_factory=list)
    # Service full names (`namespace:service`): FLOW and Java services, also called ones.
    services: list[str] = Field(default_factory=list)
    # Service full names that the two lists above never declare.
    exclude: list[str] = Field(default_factory=list)

    @field_validator("packages", "services", "exclude", mode="before")
    @classmethod
    def _one_pattern(cls, value: object) -> object:
        return [value] if isinstance(value, str) else value


class AppConfig(BaseModel):
    classification: ClassificationConfig = Field(default_factory=ClassificationConfig)
    extraction: ExtractionConfig = Field(default_factory=ExtractionConfig)
    packages: PackageSelectionConfig = Field(default_factory=PackageSelectionConfig)
    # Settings of `wm-doc describe` only; they never change the analysis or its cache.
    describe: DescribeConfig = Field(default_factory=DescribeConfig)
    # Which services get an entry-point page; read from the finished analysis, never part of it.
    entryPoints: EntryPointConfig = Field(default_factory=EntryPointConfig)


# Generic defaults only. Project-specific namespace rules belong in a config file
# (see examples/wm-doc.yml) passed with --config.
DEFAULT_CONFIG = AppConfig(
    classification=ClassificationConfig(
        importance=ImportanceRules(
            important=ImportanceRuleSet(
                serviceName=["*Service", "process*"],
            ),
            neverImportant=ImportanceRuleSet(
                fullName=["*utils*", "*common.helpers*", "pub.*", "wm.*"],
                serviceName=["convert*", "format*", "log*"],
            ),
        ),
        layers={
            "CHANNEL": ["*.channel:*"],
            "CORE": ["*.core:*"],
            "ADAPTER": ["*.adapter:*"],
            "UTILITY": ["*.utils:*", "*.util:*"],
        },
    )
)


class ConfigError(ValueError):
    """A configuration file that cannot be used; the message names the place, not the value."""


def load_config(path: Path | None) -> AppConfig:
    """The configuration of *path*; a section the file leaves out keeps its default."""
    if path is None:
        return DEFAULT_CONFIG
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark is not None else ""
        raise ConfigError(
            f"The configuration is not valid YAML{where}. Put patterns with `*` in quotes, "
            'for example "*Channel*".'
        ) from exc
    except UnicodeDecodeError as exc:
        raise ConfigError("The configuration is not UTF-8 text.") from exc
    if not isinstance(data, dict):
        raise ConfigError("Configuration root must be a mapping.")
    data.setdefault("classification", DEFAULT_CONFIG.classification)
    try:
        return AppConfig.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)[:5]
        )
        raise ConfigError(f"The configuration has invalid settings: {problems}.") from exc


def classify_service(full_name: str, service_name: str, config: AppConfig) -> ClassificationResult:
    never_match = _match_rule_set(
        "neverImportant", full_name, service_name, config.classification.importance.neverImportant
    )
    important_match = _match_rule_set(
        "important", full_name, service_name, config.classification.importance.important
    )

    if never_match is not None:
        importance = Importance.LOW
        importance_match = never_match
    elif important_match is not None:
        importance = Importance.IMPORTANT
        importance_match = important_match
    else:
        importance = Importance.NORMAL
        importance_match = None

    layer = Layer.UNKNOWN.value
    layer_match: ClassificationMatch | None = None
    for layer_name, patterns in config.classification.layers.items():
        for pattern in patterns:
            if glob_match(pattern, full_name):
                layer = layer_name
                layer_match = ClassificationMatch(
                    category="layer",
                    field="fullName",
                    pattern=pattern,
                    value=full_name,
                    explanation=f"Service full name matched layer rule {layer_name}:{pattern}.",
                )
                break
        if layer_match is not None:
            break

    return ClassificationResult(
        importance=importance,
        layer=layer,
        importance_match=importance_match,
        layer_match=layer_match,
    )


def _match_rule_set(
    category: str, full_name: str, service_name: str, rules: ImportanceRuleSet
) -> ClassificationMatch | None:
    for field_name, value, patterns in (
        ("fullName", full_name, rules.fullName),
        ("serviceName", service_name, rules.serviceName),
    ):
        for pattern in patterns:
            if glob_match(pattern, value):
                return ClassificationMatch(
                    category=category,
                    field=field_name,
                    pattern=pattern,
                    value=value,
                    explanation=f"{field_name} matched {category} glob {pattern}.",
                )
    return None


def glob_match(pattern: str, value: str) -> bool:
    """Whether *value* matches the glob, without regard to case."""
    return fnmatchcase(value.casefold(), pattern.casefold())

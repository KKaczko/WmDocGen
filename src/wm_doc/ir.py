from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from wm_doc.secret_guard import SECRET_GUARD_STRATEGY_VERSION


class FindingStatus(StrEnum):
    SUPPORTED = "SUPPORTED"
    PARTIALLY_SUPPORTED = "PARTIALLY_SUPPORTED"
    UNKNOWN = "UNKNOWN"
    MALFORMED = "MALFORMED"
    UNRESOLVED = "UNRESOLVED"


class FindingSeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class FactBasis(StrEnum):
    CONFIRMED = "CONFIRMED"
    RECONSTRUCTED = "RECONSTRUCTED"
    INFERRED = "INFERRED"
    UNRESOLVED = "UNRESOLVED"


class Confidence(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ServiceType(StrEnum):
    FLOW = "FLOW"
    JAVA = "JAVA"
    OPAQUE = "OPAQUE"
    SPECIFICATION = "SPECIFICATION"
    UNKNOWN = "UNKNOWN"


class ServiceAnalysisStatus(StrEnum):
    FULL = "FULL"
    PARTIAL = "PARTIAL"
    OPAQUE = "OPAQUE"


class ServiceDescriptionStatus(StrEnum):
    SOURCE_DESCRIPTION = "SOURCE_DESCRIPTION"
    NO_DESCRIPTION = "NO_DESCRIPTION"
    DESCRIPTION_REDACTED = "DESCRIPTION_REDACTED"
    DESCRIPTION_OMITTED = "DESCRIPTION_OMITTED"
    DESCRIPTION_BLOCKED_SECRET = "DESCRIPTION_BLOCKED_SECRET"
    DESCRIPTION_MALFORMED = "DESCRIPTION_MALFORMED"


class ProcessDescriptionStatus(StrEnum):
    SOURCE_DESCRIPTION = "SOURCE_DESCRIPTION"
    NO_DESCRIPTION = "NO_DESCRIPTION"
    DESCRIPTION_REDACTED = "DESCRIPTION_REDACTED"
    DESCRIPTION_OMITTED = "DESCRIPTION_OMITTED"
    DESCRIPTION_BLOCKED_SECRET = "DESCRIPTION_BLOCKED_SECRET"
    DESCRIPTION_MALFORMED = "DESCRIPTION_MALFORMED"


class ProcessEntrypointStatus(StrEnum):
    RESOLVED = "RESOLVED"
    NOT_FOUND = "NOT_FOUND"
    DUPLICATE = "DUPLICATE"
    AMBIGUOUS = "AMBIGUOUS"


class ProcessDocumentRelationshipRole(StrEnum):
    ENTRYPOINT_INPUT = "ENTRYPOINT_INPUT"
    ENTRYPOINT_OUTPUT = "ENTRYPOINT_OUTPUT"
    SERVICE_INPUT = "SERVICE_INPUT"
    SERVICE_OUTPUT = "SERVICE_OUTPUT"
    SERVICE_INPUT_OUTPUT = "SERVICE_INPUT_OUTPUT"
    DOCUMENT_DEPENDENCY = "DOCUMENT_DEPENDENCY"


class TechnicalEntrypointCandidateKind(StrEnum):
    TECHNICAL_ENTRYPOINT_CANDIDATE = "TECHNICAL_ENTRYPOINT_CANDIDATE"


class CallType(StrEnum):
    INVOKE = "INVOKE"
    MAPINVOKE = "MAPINVOKE"
    JAVA_INVOKE = "JAVA_INVOKE"


class DependencyKind(StrEnum):
    INVOKES = "INVOKES"
    USES_TRANSFORMER = "USES_TRANSFORMER"


ANALYSIS_SCHEMA_VERSION = "analysis.v13"


class SignatureOrigin(StrEnum):
    """Where a service's signature came from."""

    SERVICE = "SERVICE"
    SPECIFICATION = "SPECIFICATION"


class DocumentDependencyKind(StrEnum):
    REFERENCES_DOCUMENT = "REFERENCES_DOCUMENT"
    USES_DOCUMENT = "USES_DOCUMENT"


class DocumentReferenceOwnerKind(StrEnum):
    DOCUMENT = "DOCUMENT"
    SERVICE_SIGNATURE = "SERVICE_SIGNATURE"


class DocumentFieldType(StrEnum):
    STRING = "STRING"
    OBJECT = "OBJECT"
    RECORD = "RECORD"
    DOCUMENT_REFERENCE = "DOCUMENT_REFERENCE"
    UNKNOWN = "UNKNOWN"


class DocumentDimensionKind(StrEnum):
    SCALAR = "SCALAR"
    LIST = "LIST"
    MULTIDIMENSIONAL = "MULTIDIMENSIONAL"
    UNKNOWN = "UNKNOWN"


class ServiceDocumentUsageRole(StrEnum):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"
    INPUT_OUTPUT = "INPUT_OUTPUT"


class JavaSourceStatus(StrEnum):
    SOURCE_AND_FRAGMENT_MATCH = "SOURCE_AND_FRAGMENT_MATCH"
    SOURCE_ONLY = "SOURCE_ONLY"
    FRAGMENT_ONLY = "FRAGMENT_ONLY"
    SOURCE_FRAGMENT_MISMATCH = "SOURCE_FRAGMENT_MISMATCH"
    SOURCE_METHOD_NOT_FOUND = "SOURCE_METHOD_NOT_FOUND"
    SOURCE_METHOD_AMBIGUOUS = "SOURCE_METHOD_AMBIGUOUS"
    SOURCE_IDENTITY_MISMATCH = "SOURCE_IDENTITY_MISMATCH"
    SOURCE_PARTIAL_PARSE = "SOURCE_PARTIAL_PARSE"


class JavaFragmentKind(StrEnum):
    COMPLETE_COMPILATION_UNIT = "COMPLETE_COMPILATION_UNIT"
    CLASS_FRAGMENT = "CLASS_FRAGMENT"
    METHOD_FRAGMENT = "METHOD_FRAGMENT"
    METHOD_BODY = "METHOD_BODY"
    GENERATED_FRAGMENT = "GENERATED_FRAGMENT"
    UNKNOWN_FRAGMENT = "UNKNOWN_FRAGMENT"


class JavaParserMode(StrEnum):
    COMPLETE_SOURCE = "COMPLETE_SOURCE"
    FRAGMENT_FALLBACK = "FRAGMENT_FALLBACK"
    METADATA_ONLY = "METADATA_ONLY"


class JavaImportProvenance(StrEnum):
    COMPLETE_SOURCE = "COMPLETE_SOURCE"
    NODE_IDF = "NODE_IDF"
    BOTH = "BOTH"


class JavaTypeCategory(StrEnum):
    WEBMETHODS_API = "WEBMETHODS_API"
    JAVA_STANDARD_LIBRARY = "JAVA_STANDARD_LIBRARY"
    PACKAGE_LOCAL_CLASS = "PACKAGE_LOCAL_CLASS"
    THIRD_PARTY_LIBRARY = "THIRD_PARTY_LIBRARY"
    UNKNOWN = "UNKNOWN"


class JavaReferenceKind(StrEnum):
    DECLARED_IMPORT = "DECLARED_IMPORT"
    REFERENCED_TYPE = "REFERENCED_TYPE"


class JavaPipelineAccessKind(StrEnum):
    READ = "READ"
    WRITE = "WRITE"
    REMOVE = "REMOVE"
    UNKNOWN_ACCESS = "UNKNOWN_ACCESS"


class JavaCursorScope(StrEnum):
    ROOT_PIPELINE = "ROOT_PIPELINE"
    NESTED_IDATA = "NESTED_IDATA"
    UNKNOWN_CURSOR = "UNKNOWN_CURSOR"


class JavaInvocationTargetStatus(StrEnum):
    STATIC_TARGET = "STATIC_TARGET"
    PARTIALLY_STATIC_TARGET = "PARTIALLY_STATIC_TARGET"
    DYNAMIC_TARGET = "DYNAMIC_TARGET"
    MALFORMED_TARGET = "MALFORMED_TARGET"


class FlowNodeType(StrEnum):
    FLOW = "FLOW"
    SEQUENCE = "SEQUENCE"
    BRANCH = "BRANCH"
    BRANCH_CASE = "BRANCH_CASE"
    LOOP = "LOOP"
    # Designer's REPEAT step, serialized as <RETRY> in flow.xml.
    REPEAT = "REPEAT"
    MAP = "MAP"
    INVOKE = "INVOKE"
    MAPINVOKE = "MAPINVOKE"
    EXIT = "EXIT"


class CaseLabelKind(StrEnum):
    """What a BRANCH case label is, read from the file before the free-text policy applies.

    The kind is structure, not text: `$default` and `$null` are keywords, and that a label is
    blank, a /pattern/ or other text says nothing about what it says.
    """

    DEFAULT = "default"
    NULL = "null"
    BLANK = "blank"
    PATTERN = "pattern"
    TEXT = "text"


class InterpretationConfidence(StrEnum):
    CONFIRMED = "CONFIRMED"
    PARTIALLY_INTERPRETED = "PARTIALLY_INTERPRETED"
    RAW_ONLY = "RAW_ONLY"


class MappingOperationType(StrEnum):
    COPY = "COPY"
    SET = "SET"
    DELETE = "DELETE"


class TransformerBindingDirection(StrEnum):
    INTO_TRANSFORMER = "INTO_TRANSFORMER"
    FROM_TRANSFORMER = "FROM_TRANSFORMER"


class LiteralDisclosure(StrEnum):
    REDACTED = "REDACTED"
    INCLUDED = "INCLUDED"
    OMITTED = "OMITTED"
    BLOCKED_SECRET = "BLOCKED_SECRET"
    NOT_PRESENT = "NOT_PRESENT"


class TextDisclosure(StrEnum):
    REDACTED = "REDACTED"
    INCLUDED = "INCLUDED"
    OMITTED = "OMITTED"
    BLOCKED_SECRET = "BLOCKED_SECRET"


class AttributeClassification(StrEnum):
    TECHNICAL_VALUE = "TECHNICAL_VALUE"
    FREE_TEXT = "FREE_TEXT"
    SECRET_SENSITIVE_TEXT = "SECRET_SENSITIVE_TEXT"
    STRUCTURAL_IDENTIFIER = "STRUCTURAL_IDENTIFIER"
    UNKNOWN = "UNKNOWN"


class Importance(StrEnum):
    IMPORTANT = "IMPORTANT"
    NORMAL = "NORMAL"
    LOW = "LOW"


class Layer(StrEnum):
    CHANNEL = "CHANNEL"
    CORE = "CORE"
    ADAPTER = "ADAPTER"
    UTILITY = "UTILITY"
    UNKNOWN = "UNKNOWN"


class SourceReference(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    artifact_type: str | None = None
    xml_path: str | None = None
    source_node: str | None = None
    line: int | None = None
    column: int | None = None
    end_line: int | None = None
    end_column: int | None = None
    class_name: str | None = None
    method_name: str | None = None


class AnalysisFinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: FindingStatus
    code: str
    message: str
    source: SourceReference
    severity: FindingSeverity | None = None
    confidence: str | None = None
    occurrence_count: int = 1
    sample_source_references: list[SourceReference] = Field(default_factory=list)


class ClassificationMatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    category: str
    field: str
    pattern: str
    value: str
    explanation: str


class ClassificationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    importance: Importance
    layer: str
    importance_match: ClassificationMatch | None = None
    layer_match: ClassificationMatch | None = None


class ServiceIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)

    package: str
    namespace: str
    name: str
    full_name: str
    basis: FactBasis
    source: SourceReference


class SignatureField(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    data_type: str | None = None
    dimensions: int | None = None
    optional: bool | None = None
    document_reference: str | None = None
    wrapper_type: str | None = None
    children: list[SignatureField] = Field(default_factory=list)
    source: SourceReference


class ServiceSignature(BaseModel):
    model_config = ConfigDict(frozen=True)

    inputs: list[SignatureField] = Field(default_factory=list)
    outputs: list[SignatureField] = Field(default_factory=list)
    source: SourceReference


class SecretGuardSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    enabled: bool = True
    strategy_version: str = SECRET_GUARD_STRATEGY_VERSION


class ExtractionPolicySnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    literal_mode: str = "redact"
    free_text_mode: str = "include"
    secret_guard: SecretGuardSnapshot = Field(default_factory=SecretGuardSnapshot)


class TextValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    present: bool
    role: str
    disclosure: TextDisclosure
    length: int | None = None
    marker: str | None = None
    value: str | None = None
    source: SourceReference | None = None


class AttributeValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    classification: AttributeClassification
    present: bool = True
    value: str | None = None
    text: TextValue | None = None
    source: SourceReference


class PipelinePath(BaseModel):
    model_config = ConfigDict(frozen=True)

    raw_path: str
    segments: list[str] = Field(default_factory=list)
    is_absolute: bool
    contains_index: bool
    contains_wildcard: bool
    contains_document_ref: bool


class MappingEndpoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    raw_path: str
    path: PipelinePath
    source: SourceReference


class LiteralValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    present: bool
    declared_type: str | None = None
    declared_field_name: str | None = None
    length: int | None = None
    is_empty: bool | None = None
    is_null_like: bool | None = None
    disclosure: LiteralDisclosure = LiteralDisclosure.NOT_PRESENT
    marker: str | None = None
    value: str | None = None
    source: SourceReference | None = None


class JavaSourceReference(BaseModel):
    model_config = ConfigDict(frozen=True)

    primary: SourceReference
    corroborating: SourceReference | None = None
    token_ordinal: int | None = None


class JavaMethodRange(BaseModel):
    model_config = ConfigDict(frozen=True)

    start_line: int
    start_column: int
    end_line: int
    end_column: int
    source: SourceReference


class JavaSourceSet(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: JavaSourceStatus
    node_path: str
    fragment_path: str | None = None
    complete_source_path: str | None = None
    related_helper_sources: list[str] = Field(default_factory=list)
    matched_class: str | None = None
    matched_method: str | None = None
    method_range: JavaMethodRange | None = None
    fragment_kind: JavaFragmentKind = JavaFragmentKind.UNKNOWN_FRAGMENT
    token_match: bool | None = None
    parser_mode: JavaParserMode = JavaParserMode.METADATA_ONLY
    confidence: InterpretationConfidence = InterpretationConfidence.RAW_ONLY
    primary_source: SourceReference | None = None
    corroborating_source: SourceReference | None = None


class JavaImport(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    service: str
    declaration: str
    is_static: bool = False
    is_wildcard: bool = False
    imported_name: str
    declaration_order: int
    provenance: JavaImportProvenance
    category: JavaTypeCategory
    source: SourceReference


class JavaTypeReference(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    service: str
    reference_kind: JavaReferenceKind = JavaReferenceKind.REFERENCED_TYPE
    type_name: str
    resolved_import: str | None = None
    category: JavaTypeCategory
    token_ordinal: int
    source: JavaSourceReference


class JavaPipelineAccess(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    service: str
    access_kind: JavaPipelineAccessKind
    api_form: str
    field_key: str | None = None
    dynamic_key: bool = False
    cursor_scope: JavaCursorScope
    evidenced_java_type: str | None = None
    token_ordinal: int
    source: JavaSourceReference
    confidence: InterpretationConfidence = InterpretationConfidence.CONFIRMED


class JavaInvocationOccurrence(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    caller: str
    api_form: str
    target_status: JavaInvocationTargetStatus
    declared_target: str | None = None
    canonical_target: str | None = None
    synchronous: bool | None = None
    token_ordinal: int
    source: JavaSourceReference
    resolved: bool = False
    target_type: ServiceType | None = None
    confidence: InterpretationConfidence = InterpretationConfidence.RAW_ONLY


class JavaServiceAnalysis(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    identity: ServiceIdentity
    source_set: JavaSourceSet
    signature: ServiceSignature
    imports: list[JavaImport] = Field(default_factory=list)
    referenced_types: list[JavaTypeReference] = Field(default_factory=list)
    pipeline_accesses: list[JavaPipelineAccess] = Field(default_factory=list)
    invocation_occurrences: list[JavaInvocationOccurrence] = Field(default_factory=list)
    findings: list[AnalysisFinding] = Field(default_factory=list)
    metrics: AnalysisMetrics = Field(default_factory=lambda: AnalysisMetrics())


class DocumentIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)

    package: str
    namespace: str
    name: str
    full_name: str
    basis: FactBasis
    source: SourceReference
    declared_package: str | None = None


class DocumentField(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    raw_field_type: str | None = None
    field_type: DocumentFieldType
    raw_dimension: str | None = None
    dimension: DocumentDimensionKind
    optional: bool | None = None
    wrapper_type: str | None = None
    document_reference: str | None = None
    declared_order: int
    structural_path: str
    field_path: str
    source: SourceReference
    technical_metadata: dict[str, str] = Field(default_factory=dict)
    text_metadata: dict[str, TextValue] = Field(default_factory=dict)
    unknown_metadata: list[AttributeValue] = Field(default_factory=list)
    children: list[DocumentField] = Field(default_factory=list)


class DocumentType(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    identity: DocumentIdentity
    description: TextValue | None = None
    fields: list[DocumentField] = Field(default_factory=list)
    source: SourceReference
    confidence: InterpretationConfidence = InterpretationConfidence.CONFIRMED
    findings: list[AnalysisFinding] = Field(default_factory=list)


class DocumentReferenceOccurrence(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    owner_kind: DocumentReferenceOwnerKind
    owner_name: str
    owner_id: str | None = None
    source_field_id: str | None = None
    source_field_path: str
    declared_target: str
    canonical_target: str | None = None
    resolved: bool
    dimension: DocumentDimensionKind
    raw_dimension: str | None = None
    dependency_kind: DocumentDependencyKind
    usage_role: ServiceDocumentUsageRole | None = None
    source: SourceReference


class DocumentDependency(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    source_document: str
    target_document: str
    dependency_kind: DocumentDependencyKind
    resolved: bool
    occurrence_count: int
    occurrence_ids: list[str] = Field(default_factory=list)
    source_samples: list[SourceReference] = Field(default_factory=list)


class ServiceDocumentDependency(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    service: str
    target_document: str
    dependency_kind: DocumentDependencyKind
    usage_role: ServiceDocumentUsageRole
    resolved: bool
    occurrence_count: int
    occurrence_ids: list[str] = Field(default_factory=list)
    source_samples: list[SourceReference] = Field(default_factory=list)


class ProcessDefinition(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    process_id: str
    name: str
    description_status: ProcessDescriptionStatus = ProcessDescriptionStatus.NO_DESCRIPTION
    description: TextValue | None = None
    entrypoint_ids: list[str] = Field(default_factory=list)
    source: SourceReference
    id_source: SourceReference
    name_source: SourceReference
    description_source: SourceReference | None = None
    findings: list[AnalysisFinding] = Field(default_factory=list)


class ProcessEntrypoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    process_id: str
    declared_target: str
    status: ProcessEntrypointStatus
    resolved_service: str | None = None
    source: SourceReference


class ProcessServiceMembership(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    process_id: str
    service: str
    service_type: ServiceType
    service_analysis_status: ServiceAnalysisStatus
    entrypoint: bool
    minimum_depth: int
    directly_called_from_entrypoint: bool
    reached_from_entrypoint_ids: list[str] = Field(default_factory=list)
    representative_path_dependency_ids: list[str] = Field(default_factory=list)


class ProcessDependencyEdge(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    process_id: str
    dependency_id: str
    source_service: str
    target_service: str
    source_membership_id: str
    target_membership_id: str
    dependency_kind: DependencyKind
    occurrence_count: int


class ProcessUnresolvedCall(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    process_id: str
    source_service: str
    target_service: str
    dependency_kind: DependencyKind
    occurrence_count: int
    occurrence_ids: list[str] = Field(default_factory=list)
    source_samples: list[SourceReference] = Field(default_factory=list)


class ProcessDocumentRelationship(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    process_id: str
    role: ProcessDocumentRelationshipRole
    target_document: str
    resolved: bool
    occurrence_count: int
    service: str | None = None
    source_document: str | None = None
    dependency_id: str | None = None
    relationship_kind: DocumentDependencyKind = DocumentDependencyKind.USES_DOCUMENT


class TechnicalEntrypointCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    service: str
    service_type: ServiceType
    service_analysis_status: ServiceAnalysisStatus
    candidate_kind: TechnicalEntrypointCandidateKind = (
        TechnicalEntrypointCandidateKind.TECHNICAL_ENTRYPOINT_CANDIDATE
    )
    incoming_resolved_dependency_count: int = 0
    outgoing_dependency_count: int = 0
    importance: Importance
    layer: str
    reason: str
    source: SourceReference


class MapSchemaMetadata(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: str
    field_count: int | None = None
    confidence: InterpretationConfidence = InterpretationConfidence.PARTIALLY_INTERPRETED
    source: SourceReference


class MappingOperation(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    service: str
    flow_map_id: str
    operation_type: MappingOperationType
    order: int
    map_operation_order: int
    document_traversal_order: int | None = None
    structural_path: str
    confidence: InterpretationConfidence
    source: SourceReference
    raw_attrs: dict[str, str] = Field(default_factory=dict)
    technical_attrs: dict[str, str] = Field(default_factory=dict)
    text_attrs: dict[str, TextValue] = Field(default_factory=dict)
    unknown_attrs: list[AttributeValue] = Field(default_factory=list)
    source_endpoint: MappingEndpoint | None = None
    target_endpoint: MappingEndpoint | None = None
    delete_endpoint: MappingEndpoint | None = None
    literal: LiteralValue | None = None
    transformer_binding_ids: list[str] = Field(default_factory=list)


class TransformerBinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    service: str
    transformer_service: str
    call_occurrence_id: str
    flow_map_id: str
    mapping_operation_id: str
    direction: TransformerBindingDirection
    order: int
    structural_path: str
    transformer_endpoint: MappingEndpoint | None = None
    pipeline_endpoint: MappingEndpoint | None = None
    literal: LiteralValue | None = None
    source: SourceReference


class FlowMap(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    service: str
    mode: str | None = None
    order: int
    structural_path: str
    parent_flow_path: list[str] = Field(default_factory=list)
    parent_call_occurrence_id: str | None = None
    confidence: InterpretationConfidence = InterpretationConfidence.CONFIRMED
    source_schema: MapSchemaMetadata | None = None
    target_schema: MapSchemaMetadata | None = None
    operation_ids: list[str] = Field(default_factory=list)
    raw_attrs: dict[str, str] = Field(default_factory=dict)
    technical_attrs: dict[str, str] = Field(default_factory=dict)
    text_attrs: dict[str, TextValue] = Field(default_factory=dict)
    unknown_attrs: list[AttributeValue] = Field(default_factory=list)
    source: SourceReference


class FlowNode(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    type: FlowNodeType
    structural_path: str
    source: SourceReference
    label: TextValue | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
    text_attributes: dict[str, TextValue] = Field(default_factory=dict)
    unknown_attributes: list[AttributeValue] = Field(default_factory=list)
    parent_id: str | None = None
    children: list[FlowNode] = Field(default_factory=list)
    exit_on: str | None = None
    form: str | None = None
    switch: str | None = None
    evaluate_labels: bool | None = None
    is_default_case: bool | None = None
    case_kind: CaseLabelKind | None = None  # BRANCH_CASE: the label's kind, in every mode
    # BRANCH_CASE of a BRANCH with label expressions: the `%field%` references of its label as
    # pipeline paths, in every mode; None when there is no expression or it cannot be split.
    condition_refs: list[str] | None = None
    in_array: str | None = None
    out_array: str | None = None
    exit_from: str | None = None  # EXIT: a reserved scope ($flow, $parent, $loop, $iteration)
    exit_label: TextValue | None = None  # EXIT FROM a step label, under the free-text policy
    exit_target_id: str | None = None  # EXIT FROM a label: the enclosing step it names
    signal: str | None = None
    failure_message: TextValue | None = None  # under the free-text policy, secret guard first
    target: str | None = None
    call_occurrence_id: str | None = None


class CallOccurrence(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    caller: str
    target: str
    call_type: CallType
    dependency_kind: DependencyKind
    order: int
    parent_flow_path: list[str] = Field(default_factory=list)
    structural_path: str
    resolved: bool
    target_type: ServiceType | None = None
    target_analysis_status: ServiceAnalysisStatus | None = None
    target_classification: ClassificationResult
    source: SourceReference


class UniqueDependency(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    source_service: str
    target_service: str
    dependency_kind: DependencyKind
    resolved: bool
    target_type: ServiceType | None = None
    target_analysis_status: ServiceAnalysisStatus | None = None
    target_classification: ClassificationResult
    occurrence_count: int
    occurrence_ids: list[str] = Field(default_factory=list)
    source_samples: list[SourceReference] = Field(default_factory=list)


class AnalysisMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    call_occurrence_count: int = 0
    flow_call_occurrence_count: int = 0
    java_static_call_occurrence_count: int = 0
    java_dynamic_call_occurrence_count: int = 0
    total_call_occurrence_count: int = 0
    unique_dependency_count: int = 0
    service_type_counts: dict[str, int] = Field(default_factory=dict)
    service_analysis_status_counts: dict[str, int] = Field(default_factory=dict)
    service_description_status_counts: dict[str, int] = Field(default_factory=dict)
    opaque_service_count: int = 0
    opaque_service_with_description_count: int = 0
    opaque_service_without_description_count: int = 0
    resolved_call_occurrence_target_type_counts: dict[str, int] = Field(default_factory=dict)
    resolved_unique_dependency_target_type_counts: dict[str, int] = Field(default_factory=dict)
    flow_unique_dependency_count: int = 0
    java_unique_dependency_count: int = 0
    total_unique_dependency_count: int = 0
    resolved_call_occurrence_count: int = 0
    unresolved_call_occurrence_count: int = 0
    resolved_unique_dependency_count: int = 0
    unresolved_unique_dependency_count: int = 0
    call_type_counts: dict[str, int] = Field(default_factory=dict)
    unique_dependency_kind_counts: dict[str, int] = Field(default_factory=dict)
    flow_node_counts: dict[str, int] = Field(default_factory=dict)
    flow_map_count: int = 0
    mapping_operation_count: int = 0
    mapping_operation_type_counts: dict[str, int] = Field(default_factory=dict)
    transformer_binding_count: int = 0
    transformer_binding_direction_counts: dict[str, int] = Field(default_factory=dict)
    partially_interpreted_mapping_count: int = 0
    document_type_count: int = 0
    document_field_count: int = 0
    document_reference_occurrence_count: int = 0
    resolved_document_reference_count: int = 0
    unresolved_document_reference_count: int = 0
    unique_document_dependency_count: int = 0
    service_document_dependency_count: int = 0
    process_definition_count: int = 0
    process_with_description_count: int = 0
    process_without_description_count: int = 0
    declared_entrypoint_count: int = 0
    resolved_entrypoint_count: int = 0
    unresolved_entrypoint_count: int = 0
    technical_entrypoint_candidate_count: int = 0
    process_service_membership_count: int = 0
    process_entrypoint_membership_count: int = 0
    process_dependency_edge_count: int = 0
    process_unresolved_call_count: int = 0
    process_document_relationship_count: int = 0
    processes_with_findings_count: int = 0
    services_in_multiple_processes_count: int = 0
    services_in_no_declared_process_count: int = 0
    java_service_analysis_count: int = 0
    java_source_match_count: int = 0
    java_source_only_count: int = 0
    java_fragment_only_count: int = 0
    java_source_mismatch_count: int = 0
    java_source_method_not_found_count: int = 0
    java_source_method_ambiguous_count: int = 0
    java_source_identity_mismatch_count: int = 0
    java_source_partial_parse_count: int = 0
    java_pipeline_access_count: int = 0
    java_pipeline_access_kind_counts: dict[str, int] = Field(default_factory=dict)
    java_pipeline_cursor_scope_counts: dict[str, int] = Field(default_factory=dict)
    java_invocation_occurrence_count: int = 0


class ServiceSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    identity: ServiceIdentity
    service_type: ServiceType
    source_service_type: str | None = None
    analysis_status: ServiceAnalysisStatus = ServiceAnalysisStatus.FULL
    source: SourceReference


class TriggerDestination(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    kind: str  # "queue", "topic" or "not determined"


class TriggerSubscription(BaseModel):
    """One condition or routing rule: the document it subscribes to and its handler."""

    model_config = ConfigDict(frozen=True)

    handler: str | None = None
    document_type: str | None = None


class TriggerDetails(BaseModel):
    """Owner-approved trigger facts (`triggers.py`).

    Kept: the trigger type, the JMS connection alias, destinations with queue or topic,
    subscribed document types and handler services. Filters, message selectors, users and
    tuning values are not read.
    """

    model_config = ConfigDict(frozen=True)

    trigger_type: str | None = None
    kind: str
    connection_alias: str | None = None
    destinations: list[TriggerDestination] = Field(default_factory=list)
    subscriptions: list[TriggerSubscription] = Field(default_factory=list)


class AdapterRole(StrEnum):
    SERVICE = "SERVICE"
    CONNECTION = "CONNECTION"
    NOTIFICATION = "NOTIFICATION"


class AdapterDecoding(StrEnum):
    """How an adapter service's `IRTNODE_PROPERTY` value was read (`adapters.py`)."""

    # The binary document was decoded completely (`idata_binary.py`).
    DECODED = "decoded"
    # The document uses a structure the decoder does not support; only the M12 allow-listed
    # identity fields (template, connection, adapter type, tables) were read by scanning
    # for them, and `AdapterDetails.decode_problem` says why.
    PARTIAL = "partial"


class JdbcField(BaseModel):
    """One position of the parallel input or output arrays of a JDBC adapter service.

    Inputs: `inputField[i]`, `inputFieldType[i]`, `inputJDBCType[i]` (the i-th `?` of the
    SQL). Outputs: `outputField[i]`, `outputFieldType[i]`, `outputJDBCType[i]`,
    `resultField[i]`, `resultFieldType[i]`. None marks a position the array does not have.
    """

    model_config = ConfigDict(frozen=True)

    position: int  # 1-based, the order in the configuration
    field: str | None = None
    field_type: str | None = None  # Java type in the pipeline
    jdbc_type: str | None = None
    result_field: str | None = None  # outputs: where the value lands (`results[].x`)
    result_type: str | None = None


class JdbcVariable(BaseModel):
    """A DynamicSQL variable: `${name}` in the SQL, replaced by the text of an input field."""

    model_config = ConfigDict(frozen=True)

    name: str
    field: str | None = None  # `sqlInputFields[i]`
    field_type: str | None = None  # `sqlInputFieldTypes[i]`


class SqlObject(BaseModel):
    """A table or view the SQL names, as written (quotes removed)."""

    model_config = ConfigDict(frozen=True)

    name: str
    schema_name: str | None = None
    access: str  # read, write or read-write
    clauses: list[str] = Field(default_factory=list)  # FROM, JOIN, INTO, UPDATE, ...


class SqlBind(BaseModel):
    """One JDBC bind parameter (`?`) in the order the SQL text holds them."""

    model_config = ConfigDict(frozen=True)

    position: int
    # The column it is compared with or assigned to, when the SQL shows `column op ?`,
    # `column IN (?)`, `SET column = ?` or an INSERT column list; None otherwise. As written:
    # `table` is what its alias names, when only one table of the statement has that alias.
    column: str | None = None
    table: str | None = None
    operator: str | None = None
    role: str = "value"  # value, row offset or row limit


class SqlPlaceholder(BaseModel):
    """A DynamicSQL `${name}` substitution in the SQL text."""

    model_config = ConfigDict(frozen=True)

    name: str
    occurrences: int
    # Where it stands: value list (`IN (${x})`), comparison, inserted value, ordering, object,
    # schema or procedure name, part of a name, inside a text literal or a comment, other.
    contexts: list[str] = Field(default_factory=list)
    column: str | None = None
    table: str | None = None  # as for SqlBind


class SqlAnalysis(BaseModel):
    """What the SQL template shows, read by `sql_analysis.py` (never executed).

    Only identifiers and structure are kept: literal values in the SQL are never copied
    here. `status` is `analysed` when the statement was read completely, `partial` when
    `notes` name parts that were not understood, `not_analysed` when nothing was read.
    """

    model_config = ConfigDict(frozen=True)

    status: str
    # SELECT, INSERT, UPDATE, DELETE, MERGE, CALL, BLOCK (a PL/SQL block that does more than
    # call one procedure, or statements of several types) or OTHER.
    statement: str | None = None
    objects: list[SqlObject] = Field(default_factory=list)
    procedure: str | None = None
    ctes: list[str] = Field(default_factory=list)
    joins: int = 0
    subqueries: int = 0
    where: bool = False  # of the main statement
    nested_where: bool = False  # in a subquery or a WITH definition
    single_row: bool = False  # one row by its form: an aggregate without GROUP BY, or DUAL
    group_by: bool = False
    order_by: str | None = None  # top level, subquery only, or None
    pagination: list[str] = Field(default_factory=list)  # OFFSET ROWS, FETCH FIRST, ROWNUM ...
    set_operations: list[str] = Field(default_factory=list)  # UNION, MINUS, ...
    for_update: bool = False
    binds: list[SqlBind] = Field(default_factory=list)
    placeholders: list[SqlPlaceholder] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class JdbcServiceConfig(BaseModel):
    """The normalized configuration of a JDBC adapter service (`adapters.py`).

    Only templates whose layout was checked on real samples (`DynamicSQL`, `CustomSQL`) are
    `supported`; for any other template only the identity on AdapterDetails is kept and
    `uninterpreted` lists the property names. Credentials and the user/password override
    settings are never read; `uninterpreted` never lists them.
    """

    model_config = ConfigDict(frozen=True)

    template_kind: str  # simple name of the template class
    supported: bool
    metadata_version: int | None = None
    node_version: int | None = None  # `adapterServiceNodeVersion`
    input_record: str | None = None
    output_record: str | None = None
    # The SQL template exactly as configured, under the free-text policy (secret guard first).
    sql: TextValue | None = None
    sql_field_type: str | None = None
    # DynamicSQL: the output field that returns the statement as run (a technical output).
    sql_output_field: str | None = None
    variables: list[JdbcVariable] = Field(default_factory=list)
    inputs: list[JdbcField] = Field(default_factory=list)
    outputs: list[JdbcField] = Field(default_factory=list)
    # Execution settings as stored (text): "0" rows means no limit set, "-1" the default
    # timeout (IBM JDBC Adapter documentation); "" is kept apart from a missing value.
    max_rows: str | None = None
    query_timeout: str | None = None
    result_row_field: str | None = None
    result_row_field_type: str | None = None
    uninterpreted: list[str] = Field(default_factory=list)
    # Structure problems seen while normalizing (e.g. parallel arrays of different lengths).
    issues: list[str] = Field(default_factory=list)
    sql_analysis: SqlAnalysis | None = None


class AdapterDetails(BaseModel):
    """Allow-listed fields decoded from a JDBC adapter node's `IRTNODE_PROPERTY` (`adapters.py`).

    Services: operation template, connection and tables, and for decoded DynamicSQL and
    CustomSQL services the normalized configuration in `jdbc` (owner decision, M15).
    Connections: datasource class (database product), database name and transaction type.
    Notifications: notification type, connection, tables and published document. Server,
    host, port, user, password, URL and every other connection property are never read.
    """

    model_config = ConfigDict(frozen=True)

    role: AdapterRole
    adapter_type: str | None = None
    template: str | None = None
    operation: str | None = None
    connection: str | None = None
    tables: list[str] = Field(default_factory=list)
    datasource_class: str | None = None
    database_product: str | None = None
    database_name: str | None = None
    transaction_type: str | None = None
    published_document: str | None = None
    # Adapter services only.
    decoding: AdapterDecoding | None = None
    decode_problem: str | None = None  # PARTIAL: the decoder's reason, without any content
    # DECODED with unconfirmed readings (`idata_binary.decode_idata_hypotheses`, owner decision
    # M15 extension): e.g. `length:leb128`; empty when only confirmed rules were needed.
    decode_hypotheses: list[str] = Field(default_factory=list)
    jdbc: JdbcServiceConfig | None = None


class FlowService(BaseModel):
    model_config = ConfigDict(frozen=True)

    identity: ServiceIdentity
    service_type: ServiceType = ServiceType.FLOW
    source_service_type: str | None = None
    analysis_status: ServiceAnalysisStatus = ServiceAnalysisStatus.FULL
    description_status: ServiceDescriptionStatus = ServiceDescriptionStatus.NO_DESCRIPTION
    description: TextValue | None = None
    signature: ServiceSignature
    # `svc_spec` from node.ndf: the specification the service declares it implements.
    specification: str | None = None
    signature_origin: SignatureOrigin = SignatureOrigin.SERVICE
    classification: ClassificationResult
    flow_tree: FlowNode | None = None
    metrics: AnalysisMetrics = Field(default_factory=AnalysisMetrics)
    call_occurrences: list[CallOccurrence] = Field(default_factory=list)
    unique_dependencies: list[UniqueDependency] = Field(default_factory=list)
    flow_maps: list[FlowMap] = Field(default_factory=list)
    mapping_operations: list[MappingOperation] = Field(default_factory=list)
    transformer_bindings: list[TransformerBinding] = Field(default_factory=list)
    # FLOW steps and mapping lines marked DISABLED="true": left out of the tree and of every
    # call, mapping and effect, because they never run.
    disabled_steps: int = 0
    # JDBC adapter services: the allow-listed configuration (see AdapterDetails).
    adapter: AdapterDetails | None = None
    java_analysis: JavaServiceAnalysis | None = None
    document_reference_occurrences: list[DocumentReferenceOccurrence] = Field(default_factory=list)
    service_document_dependencies: list[ServiceDocumentDependency] = Field(default_factory=list)
    extraction_policy: ExtractionPolicySnapshot = Field(default_factory=ExtractionPolicySnapshot)
    findings: list[AnalysisFinding] = Field(default_factory=list)
    source: SourceReference


class AnalyzedPackage(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    root: str
    services: list[FlowService] = Field(default_factory=list)
    document_types: list[DocumentType] = Field(default_factory=list)
    service_index: list[ServiceSummary] = Field(default_factory=list)
    findings: list[AnalysisFinding] = Field(default_factory=list)

    @property
    def java_service_analyses(self) -> list[JavaServiceAnalysis]:
        """Derived from the services; stored once, on each Java service."""
        return sorted(
            (service.java_analysis for service in self.services if service.java_analysis),
            key=java_service_analysis_sort_key,
        )


class ExcludedPackage(BaseModel):
    """A package root that was found but deliberately not analysed."""

    model_config = ConfigDict(frozen=True)

    name: str
    root: str
    reason: str


class NamespaceArtifact(BaseModel):
    """A namespace node that is neither a supported service nor a document type.

    Triggers, REST/SOAP descriptors, adapter connections and notifications land here. They
    are listed by their declared node type. Only triggers and JDBC adapter connections and
    notifications have their content read, through the approved readers.
    """

    model_config = ConfigDict(frozen=True)

    full_name: str
    package: str
    probable_type: str
    node_type: str | None = None
    trigger: TriggerDetails | None = None
    adapter: AdapterDetails | None = None
    source: SourceReference


class ReferenceTargetKind(StrEnum):
    SERVICE = "SERVICE"
    DOCUMENT = "DOCUMENT"
    ARTIFACT = "ARTIFACT"


class ArtifactReference(BaseModel):
    """A value inside an artifact's node.ndf that exactly names a known node.

    Found without knowing the artifact's schema: any string value equal to the full name
    of an analysed service, document type or other namespace node counts. The key path
    (names only, no values) shows where in node.ndf the reference sits.
    """

    model_config = ConfigDict(frozen=True)

    source_name: str
    source_kind: str
    target_name: str
    target_kind: ReferenceTargetKind
    key_path: str
    source: SourceReference


class AnalysisResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: str = ANALYSIS_SCHEMA_VERSION
    tool_version: str
    packages: list[AnalyzedPackage] = Field(default_factory=list)
    metrics: AnalysisMetrics = Field(default_factory=AnalysisMetrics)
    extraction_policy: ExtractionPolicySnapshot = Field(default_factory=ExtractionPolicySnapshot)
    document_reference_occurrences: list[DocumentReferenceOccurrence] = Field(default_factory=list)
    document_dependencies: list[DocumentDependency] = Field(default_factory=list)
    service_document_dependencies: list[ServiceDocumentDependency] = Field(default_factory=list)
    processes: list[ProcessDefinition] = Field(default_factory=list)
    process_entrypoints: list[ProcessEntrypoint] = Field(default_factory=list)
    process_service_memberships: list[ProcessServiceMembership] = Field(default_factory=list)
    process_dependency_edges: list[ProcessDependencyEdge] = Field(default_factory=list)
    process_unresolved_calls: list[ProcessUnresolvedCall] = Field(default_factory=list)
    process_document_relationships: list[ProcessDocumentRelationship] = Field(default_factory=list)
    technical_entrypoint_candidates: list[TechnicalEntrypointCandidate] = Field(
        default_factory=list
    )
    excluded_packages: list[ExcludedPackage] = Field(default_factory=list)
    namespace_artifacts: list[NamespaceArtifact] = Field(default_factory=list)
    artifact_references: list[ArtifactReference] = Field(default_factory=list)
    findings: list[AnalysisFinding] = Field(default_factory=list)

    # Server-wide views. Each item is stored once in analysis.json, on the service or
    # package it belongs to; these properties rebuild the sorted cross-service lists.

    @property
    def services(self) -> list[FlowService]:
        return [service for package in self.packages for service in package.services]

    @property
    def call_occurrences(self) -> list[CallOccurrence]:
        items = [item for service in self.services for item in service.call_occurrences]
        return sorted(items, key=call_sort_key)

    @property
    def unique_dependencies(self) -> list[UniqueDependency]:
        items = [item for service in self.services for item in service.unique_dependencies]
        return sorted(items, key=unique_dependency_sort_key)

    @property
    def flow_maps(self) -> list[FlowMap]:
        items = [item for service in self.services for item in service.flow_maps]
        return sorted(items, key=flow_map_sort_key)

    @property
    def mapping_operations(self) -> list[MappingOperation]:
        items = [item for service in self.services for item in service.mapping_operations]
        return sorted(items, key=mapping_operation_sort_key)

    @property
    def transformer_bindings(self) -> list[TransformerBinding]:
        items = [item for service in self.services for item in service.transformer_bindings]
        return sorted(items, key=transformer_binding_sort_key)

    @property
    def document_types(self) -> list[DocumentType]:
        items = [item for package in self.packages for item in package.document_types]
        return sorted(items, key=document_type_sort_key)

    @property
    def java_service_analyses(self) -> list[JavaServiceAnalysis]:
        items = [item for package in self.packages for item in package.java_service_analyses]
        return sorted(items, key=java_service_analysis_sort_key)

    @property
    def java_imports(self) -> list[JavaImport]:
        items = [item for analysis in self.java_service_analyses for item in analysis.imports]
        return sorted(items, key=java_import_sort_key)

    @property
    def java_type_references(self) -> list[JavaTypeReference]:
        items = [
            item for analysis in self.java_service_analyses for item in analysis.referenced_types
        ]
        return sorted(items, key=java_type_reference_sort_key)

    @property
    def java_pipeline_accesses(self) -> list[JavaPipelineAccess]:
        items = [
            item for analysis in self.java_service_analyses for item in analysis.pipeline_accesses
        ]
        return sorted(items, key=java_pipeline_access_sort_key)

    @property
    def java_invocation_occurrences(self) -> list[JavaInvocationOccurrence]:
        items = [
            item
            for analysis in self.java_service_analyses
            for item in analysis.invocation_occurrences
        ]
        return sorted(items, key=java_invocation_sort_key)


def call_sort_key(call: CallOccurrence) -> tuple[str, int, str, str]:
    return (call.caller.casefold(), call.order, call.id, call.target.casefold())


def unique_dependency_sort_key(dependency: UniqueDependency) -> tuple[str, str, str]:
    return (
        dependency.source_service.casefold(),
        dependency.dependency_kind.value,
        dependency.target_service.casefold(),
    )


def flow_map_sort_key(flow_map: FlowMap) -> tuple[str, int, str, str]:
    return (flow_map.service.casefold(), flow_map.order, flow_map.structural_path, flow_map.id)


def mapping_operation_sort_key(operation: MappingOperation) -> tuple[str, int, str, str]:
    return (operation.service.casefold(), operation.order, operation.structural_path, operation.id)


def transformer_binding_sort_key(binding: TransformerBinding) -> tuple[str, int, str, str]:
    return (binding.service.casefold(), binding.order, binding.structural_path, binding.id)


def document_type_sort_key(document: DocumentType) -> tuple[str, str]:
    return (document.identity.full_name.casefold(), document.id)


def java_service_analysis_sort_key(analysis: JavaServiceAnalysis) -> tuple[str, str]:
    return (analysis.identity.full_name.casefold(), analysis.id)


def java_import_sort_key(java_import: JavaImport) -> tuple[str, int, str]:
    return (
        java_import.service.casefold(),
        java_import.declaration_order,
        java_import.declaration.casefold(),
    )


def java_type_reference_sort_key(reference: JavaTypeReference) -> tuple[str, int, str]:
    return (reference.service.casefold(), reference.token_ordinal, reference.type_name.casefold())


def java_pipeline_access_sort_key(access: JavaPipelineAccess) -> tuple[str, int, str]:
    return (access.service.casefold(), access.token_ordinal, access.id)


def java_invocation_sort_key(invocation: JavaInvocationOccurrence) -> tuple[str, int, str]:
    return (invocation.caller.casefold(), invocation.token_ordinal, invocation.id)


class ArtifactFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    role: str
    active: bool
    size_bytes: int


class ArtifactIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)

    namespace: str | None = None
    name: str | None = None
    full_name: str | None = None
    basis: FactBasis = FactBasis.UNRESOLVED


class ArtifactCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    relative_path: str
    probable_type: str
    source_service_type: str | None = None
    files: list[ArtifactFile] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    confidence: Confidence
    parser_responsibility: str
    status: FindingStatus
    identity: ArtifactIdentity | None = None
    source: SourceReference
    # Top-level (or record-level) `node_type` from node.ndf, recorded as found.
    node_type: str | None = None


class PackageInventory(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    root: str
    evidence: list[str] = Field(default_factory=list)
    manifest: dict[str, str | list[str] | None] = Field(default_factory=dict)
    aliases: list[str] = Field(default_factory=list)
    artifacts: list[ArtifactCandidate] = Field(default_factory=list)
    findings: list[AnalysisFinding] = Field(default_factory=list)


class FileSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    extension: str
    count: int


class InventoryResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: str = "inventory.v0"
    tool_version: str
    scan_root: str
    packages: list[PackageInventory] = Field(default_factory=list)
    excluded_packages: list[ExcludedPackage] = Field(default_factory=list)
    file_summary: list[FileSummary] = Field(default_factory=list)
    findings: list[AnalysisFinding] = Field(default_factory=list)


def source_for(path: Path, scan_root: Path, artifact_type: str | None = None) -> SourceReference:
    return SourceReference(path=stable_relative_path(path, scan_root), artifact_type=artifact_type)


@lru_cache(maxsize=4096)
def stable_relative_path(path: Path, root: Path) -> str:
    """`path` below `root`, after resolving links (slow on Windows, hence the cache).

    One file is named by many facts in a row. `scan_path`, where every analysis starts, clears
    the cache, so a link or working directory changed since then is never read from it.
    """
    resolved_path = path.resolve()
    resolved_root = root.resolve()
    try:
        return resolved_path.relative_to(resolved_root).as_posix()
    except ValueError:
        return resolved_path.as_posix()

"""Finite, source-free Auto-fill failure references for users and operators."""
from __future__ import annotations

import re

from .metadata import ValidationError

VALIDATION_CATEGORIES = frozenset({
    "data_bounds", "file_schema_contract", "response_shape", "publication_response_shape", "port_collection",
    "port_identifier", "schema_contract", "port_metadata", "port_type_or_cardinality",
    "unsupported_port_field", "schema_shape", "duplicate_port", "invocation_shape",
    "evidence_collection", "evidence_reference", "warning_collection", "warning_value",
    "invalid_contract", "publication_field", "publication_claim_shape",
    "publication_evidence_collection", "publication_evidence_required",
    "publication_evidence_reference", "publication_missing_fields", "publication_no_factual_content",
    "publication_logo_candidate", "publication_interface_kind",
    "publication_interface_shape", "publication_interface_unknown_ports",
    "publication_configuration_selection", "publication_configuration_binding", "publication_configuration_array_items", "publication_configuration_reclassification",
    "publication_configuration_type", "publication_configuration_cardinality",
    "publication_configuration_schema_shape", "publication_configuration_schema_fields",
    "publication_configuration_additional_properties", "publication_configuration_nullable",
    "publication_configuration_default", "publication_configuration_references",
    "publication_configuration_required", "publication_configuration_field",
    "publication_configuration_field_type", "publication_configuration_field_schema",
    "publication_port_collection", "publication_port_evidence",
})
HELPER_PHASES = frozenset({"input", "runtime", "sdkImport", "client", "start", "models", "createSession", "send", "response"})
HELPER_CATEGORIES = frozenset({
    "sdk_failure", "controlled_failure", "filesystem_permission", "missing_file_or_executable",
    "network", "runtime_environment", "authentication", "sdk_runtime", "configuration_or_protocol",
    "timeout", "response_missing", "response_too_large", "response_invalid_json", "context_missing", "context_changed", "context_truncated",
})
ERROR_CODES = frozenset({
    "suggestion_invalid", "provider_failed", "provider_unavailable", "provider_timeout",
    "provider_output_limit", "provider_invalid_response", "context_too_large",
    "model_unavailable", "effort_unavailable", "effort_mismatch",
    "autofill_busy", "repository_not_authorized", "source_unavailable", "source_invalid",
    "source_too_large", "source_timeout", "source_rate_limited",
})
_PUBLICATION_FIELDS = (
    "name|fullName|shortName|summary|description|version|notes|headless|license|language|category|"
    "status|maturity|logoIcon|bannerId|websiteUrl|documentationUrl|accessRequirements|"
    "deploymentTargets|workflowSlugs|tags|useCases|runtime|packages|links|distributions|authors|affiliations"
)
_LOCATION = re.compile(
    r"(?:\$|inputs|outputs|evidence|warnings|invocation|publication|missingFields|logoCandidate|"
    r"(?:inputs|outputs|evidence|warnings)\[[0-9]{1,2}\](?:\.(?:name|dataset|nestedSchema|fileSchema))?|"
    r"publication\.(?:" + _PUBLICATION_FIELDS + r")(?:\.evidence(?:\[[0-9]{1,2}\])?)?|"
    r"dataInterface(?:\.(?:configurationPort|transportInputs))?|"
    r"configuration(?:\.(?:type|cardinality|nestedSchema|nullable|defaultValue|required|properties|additionalProperties))?|"
    r"configuration\.properties\[[0-9]{1,2}\](?:\.nestedSchema)?)"
)


def safe_diagnostic(value):
    """Never reflect a model value, source name/path, or arbitrary exception text."""
    if not isinstance(value, dict):
        return {"stage": "service", "category": "analysis_failed"}
    if value.get("stage") == "validation":
        category, location = value.get("category"), value.get("location")
        return {
            "stage": "validation",
            "category": category if isinstance(category, str) and category in VALIDATION_CATEGORIES else "invalid_contract",
            "location": location if isinstance(location, str) and _LOCATION.fullmatch(location) else "$",
        }
    if value.get("stage") == "helper":
        phase, category = value.get("phase"), value.get("category")
        return {
            "stage": "helper",
            "phase": phase if isinstance(phase, str) and phase in HELPER_PHASES else "runtime",
            "category": category if isinstance(category, str) and category in HELPER_CATEGORIES else "sdk_failure",
        }
    return {"stage": "service", "category": "analysis_failed"}


def safe_error_code(value):
    return value if isinstance(value, str) and value in ERROR_CODES else "autofill_failed"


class SuggestionValidationError(ValidationError):
    """A fixed category and structural location, never model/source values."""
    def __init__(self, category: str, location: str, message: str):
        super().__init__(message)
        self.diagnostic = safe_diagnostic({"stage": "validation", "category": category, "location": location})


def safe_provider_observation(value):
    """Keep only finite transport measurements; never source, model text or paths."""
    if not isinstance(value, dict) or not isinstance(value.get("requestContext"), dict):
        return None
    source = value["requestContext"]
    if not isinstance(source.get("sha256"), str) or not re.fullmatch(r"[a-f0-9]{64}", source["sha256"]):
        return None
    context = {"sha256": source["sha256"]}
    for key in ("bytes", "sourceFiles", "sourceBytes", "transformedBytes"):
        item = source.get(key)
        if type(item) is int and 0 <= item <= 1_000_000_000:
            context[key] = item
        elif key == "transformedBytes" and item is None:
            context[key] = None
    for key in ("publicationContractPresent", "transformedObserved", "originalPromptMatched", "transformedContainsOriginal"):
        if type(source.get(key)) is bool:
            context[key] = source[key]
    transformed = source.get("transformedSha256")
    if transformed is None or isinstance(transformed, str) and re.fullmatch(r"[a-f0-9]{64}", transformed):
        context["transformedSha256"] = transformed
    result = {"requestContext": context}
    fields = {
        "advertisedLimits": ("maxPromptTokens", "maxOutputTokens", "maxContextWindowTokens"),
        "usage": ("inputTokens", "outputTokens", "maxPromptTokens", "maxOutputTokens"),
        "contextUsage": ("currentTokens", "tokenLimit", "messagesLength", "systemTokens", "conversationTokens",
                         "toolDefinitionsTokens", "mcpToolsTokens", "totalTokens", "promptTokenLimit", "limit", "bufferTokens"),
        "truncation": ("events", "tokensRemoved"),
    }
    for section, keys in fields.items():
        row = value.get(section)
        if isinstance(row, dict):
            result[section] = {key: row[key] for key in keys
                               if type(row.get(key)) is int and 0 <= row[key] <= 1_000_000_000}
    usage = value.get("usage", {})
    finish = usage.get("finishReason") if isinstance(usage, dict) else None
    if isinstance(finish, str) and finish in {"stop", "length", "max_tokens", "max_output_tokens", "tool_calls", "end_turn", "stop_sequence"}:
        result.setdefault("usage", {})["finishReason"] = finish
    return result

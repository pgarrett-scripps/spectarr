"""MCP resource templates and tool schemas."""

RESOURCES = [
    {
        "uri": "spectarr://processing/profiles",
        "name": "MassSpec processing profiles",
        "description": "Named and revisioned conversion processing profiles",
        "mimeType": "application/json",
    },
    {
        "uri": "spectarr://processing/batches",
        "name": "MassSpec processing batches",
        "description": "Project, experiment, and run batch processing status",
        "mimeType": "application/json",
    },
    {
        "uri": "spectarr://automation/rules",
        "name": "MassSpec automation rules",
        "description": "Configured metadata and processing automation rules",
        "mimeType": "application/json",
    },
    {
        "uri": "spectarr://audit/status",
        "name": "MassSpec audit status",
        "description": "Audit log status visible to the configured credential",
        "mimeType": "application/json",
    },
    {
        "uri": "spectarr://events/outbox/status",
        "name": "MassSpec event outbox status",
        "description": "Publishing status for integration events",
        "mimeType": "application/json",
    },
]

RESOURCE_TEMPLATES = [
    {
        "uriTemplate": "spectarr://processing/batches/{batch_id}",
        "name": "MassSpec processing batch",
        "description": "Aggregate and item-level conversion progress for a batch",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://projects/{project_id}",
        "name": "MassSpec project",
        "description": "Project metadata from the MassSpec library",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://projects/{project_id}/library",
        "name": "MassSpec project filesystem library",
        "description": "Search-ready format directories and manifest paths for a project",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://projects/{project_id}/manifest",
        "name": "MassSpec project manifest",
        "description": "Runs, experiments, artifacts, checksums, and filesystem paths for a project",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://projects/{project_id}/sdrf",
        "name": "Project SDRF metadata",
        "description": "Ordered SDRF table, mappings, validation status, and provenance for a project",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://projects/{project_id}/submission",
        "name": "Project repository submission readiness",
        "description": "Repository package file counts, mappings, and SDRF readiness",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://runs/{run_id}",
        "name": "MassSpec run",
        "description": "Run metadata and source completeness",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://runs/{run_id}/artifacts",
        "name": "MassSpec run artifacts",
        "description": "Source and derived artifacts belonging to a run",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://jobs/{job_id}",
        "name": "MassSpec job",
        "description": "Import or conversion job state",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://artifacts/{artifact_id}/extraction/latest",
        "name": "Latest artifact extraction",
        "description": "Latest versioned metadata extraction for an artifact",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://runs/{run_id}/qc",
        "name": "Run QC summary",
        "description": "Latest normalized quality summary for a run",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "spectarr://instruments/{instrument_id}/agent-status",
        "name": "Instrument agent status",
        "description": "Connectivity and capacity of acquisition agents for an instrument",
        "mimeType": "application/json",
    },
]


TOOLS = [
    {
        "name": "search_external_entries",
        "description": "Search external acquisitions in a project without scanning or hashing. Read next_cursor as after for the next page. External files are not managed or backed up.",
        "inputSchema": {"type": "object", "properties": {
            "project_id": {"type": "string"}, "query": {"type": "string"}, "after": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100}
        }, "required": ["project_id"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "resolve_external_entry",
        "description": "Read external locations, host scope, observation freshness and last verification. Configure an explicit root mapping and recheck local access. Does not initiate filesystem work.",
        "inputSchema": {"type": "object", "properties": {"entry_id": {"type": "string"}},
                        "required": ["entry_id"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "list_projects",
        "description": "List visible projects with stable IDs, run counts, and logical sizes. Use IDs to scope search_runs.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "list_experiments",
        "description": "List visible experiments, optionally within a project, to discover IDs for scoped searches.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "resolve_artifact",
        "description": "Resolve an artifact ID to current availability, API-server library path, rsync location for bulk copies, authenticated download URL, checksum, and provenance IDs. Paths may be inside a container. Existence is checked, content integrity is not reverified. Bundles require filesystem access.",
        "inputSchema": {
            "type": "object",
            "properties": {"artifact_id": {"type": "string"}},
            "required": ["artifact_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_project_sdrf",
        "description": "Get the exact ordered SDRF table and validation state for a project.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_submission_readiness",
        "description": "Get repository package readiness, file counts, bytes, and unmapped SDRF rows.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "generate_project_sdrf",
        "description": "Replace project SDRF metadata from current runs and extracted metadata. Requires write mode and explicit confirmation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "confirm": {"type": "boolean"},
            },
            "required": ["project_id", "confirm"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "validate_project_sdrf",
        "description": "Validate a project SDRF document, optionally with ontology checks. Requires write mode and explicit confirmation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "ontology": {"type": "boolean", "default": False},
                "confirm": {"type": "boolean"},
            },
            "required": ["project_id", "confirm"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "list_processing_profiles",
        "description": "List named conversion profiles and their current revisions.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "list_processing_batches",
        "description": "List recent project, experiment, and run processing batches.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_processing_batch",
        "description": "Get aggregate progress and item errors for one processing batch.",
        "inputSchema": {
            "type": "object",
            "properties": {"batch_id": {"type": "string"}},
            "required": ["batch_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "queue_processing_batch",
        "description": "Queue named profiles for a project, selected experiments, or selected runs. Requires write mode and explicit confirmation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scope_type": {"type": "string", "enum": ["project", "experiments", "runs"]},
                "scope_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 500},
                "recipe_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 20},
                "mode": {"type": "string", "enum": ["missing", "missing_or_stale", "force"], "default": "missing"},
                "confirm": {"type": "boolean"},
            },
            "required": ["scope_type", "scope_ids", "recipe_ids", "confirm"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "get_project_library",
        "description": "Get flat RAW, mzML, MGF, MS2, and other filesystem directories for a project.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_id": {"type": "string"}},
            "required": ["project_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "search_runs",
        "description": "Find runs. Every word in query must match a name, filename, library path, instrument, method, SDRF value (organism, tissue, disease, label), exact run or artifact ID, or full SHA-256 (optionally prefixed sha256:). Returns items, total, and next_offset. Follow next_offset until null to enumerate all matches.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "project_id": {"type": "string"},
                "experiment_id": {"type": "string"},
                "sample_id": {"type": "string"},
                "instrument": {"type": "string", "description": "Instrument model or a part of it, such as timsTOF"},
                "method": {"type": "string", "description": "Acquisition method: DDA, DIA, PRM or SRM"},
                "acquired_after": {"type": "string", "format": "date", "description": "First acquisition day, YYYY-MM-DD"},
                "acquired_before": {"type": "string", "format": "date", "description": "Last acquisition day, YYYY-MM-DD"},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_run",
        "description": "Get metadata and status for one run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "list_run_artifacts",
        "description": "List source and generated artifacts for one run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_job",
        "description": "Get progress and errors for an import or conversion job.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_latest_extraction",
        "description": "Get the latest versioned metadata extraction for an artifact.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string"},
                "result_type": {"type": "string", "default": "metadata"},
            },
            "required": ["artifact_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_run_qc",
        "description": "Get the latest QC summary and extraction provenance for a run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_instrument_agent_status",
        "description": "Get acquisition agent health and capacity for an instrument.",
        "inputSchema": {
            "type": "object",
            "properties": {"instrument_id": {"type": "string"}},
            "required": ["instrument_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "list_automation_rules",
        "description": "List configured automation rules and whether each is enabled.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_audit_status",
        "description": "Get an audit-log health summary. The API credential may require admin scope.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_outbox_status",
        "description": "Get event outbox publishing health and backlog status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "generate_derived_artifact",
        "description": (
            "Queue an allowlisted derivative recipe for a run. "
            "Requires write mode and explicit confirmation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "input_artifact_id": {"type": "string"},
                "recipe_id": {"type": "string"},
                "parameters": {"type": "object"},
                "confirm": {"type": "boolean", "description": "Must be true to queue processing."},
            },
            "required": ["run_id", "input_artifact_id", "recipe_id", "confirm"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "add_run_annotation",
        "description": "Attach a note or QC annotation to a run. Requires write mode and explicit confirmation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "body": {"type": "string", "minLength": 1, "maxLength": 10000},
                "tags": {"type": "array", "items": {"type": "string"}},
                "author": {"type": "string"},
                "confirm": {"type": "boolean"},
            },
            "required": ["run_id", "body", "confirm"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "get_incoming_folder",
        "description": "Get the folder and rsync location where large files are placed before import_incoming_file.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "import_incoming_file",
        "description": (
            "Move a completely copied file or vendor folder from the incoming folder into the library as a new run. "
            "Pass the original size so an incomplete copy is refused. Requires write mode and explicit confirmation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path relative to the incoming folder"},
                "experiment_id": {"type": "string"},
                "run_name": {"type": "string", "maxLength": 255, "description": "Defaults to the file name without its extension"},
                "expected_bytes": {"type": "integer", "minimum": 0},
                "expected_files": {"type": "integer", "minimum": 1},
                "confirm": {"type": "boolean"},
            },
            "required": ["path", "experiment_id", "expected_bytes", "confirm"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "retry_job",
        "description": "Request a retry for a failed job. Requires write mode and explicit confirmation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "confirm": {"type": "boolean"},
            },
            "required": ["job_id", "confirm"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "request_metadata_reextraction",
        "description": (
            "Queue metadata extraction for an artifact. Set force true to create a fresh extraction job. "
            "Requires write mode and explicit confirmation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "string"},
                "extractor": {
                    "type": "string",
                    "enum": ["spectarr-extractor"],
                    "default": "spectarr-extractor",
                },
                "schema_version": {"type": "string", "enum": ["1.0"], "default": "1.0"},
                "force": {"type": "boolean", "default": True},
                "confirm": {"type": "boolean"},
            },
            "required": ["artifact_id", "confirm"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "set_automation_rule_enabled",
        "description": "Enable or disable an automation rule. Requires write mode and explicit confirmation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "rule_id": {"type": "string"},
                "enabled": {"type": "boolean"},
                "confirm": {"type": "boolean"},
            },
            "required": ["rule_id", "enabled", "confirm"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
]

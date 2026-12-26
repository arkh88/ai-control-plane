package aicp.authz

import rego.v1

# Access data lives in policies/data.json: the single source of truth,
# also read by the gateway's route table (app/model_registry.py).
model_access := data.aicp.model_access

# Registered logical model identifiers.
registered_models := {model_id | some model_id, _ in model_access.models}

# Application identifier -> set of approved model identifiers.
application_models := {app_id: {model_id | some model_id in app.models} |
    some app_id, app in model_access.applications
}


# Security rule: deny unless explicitly allowed.
default allow := false

allow if {
    registered_models[input.model_id]
    application_models[input.application_id][input.model_id]
}

# Default reason covers missing or unregistered models.
default reason := "MODEL_NOT_REGISTERED"

reason := "UNKNOWN_APPLICATION" if {
    registered_models[input.model_id]

    # Treat a missing application_id as an empty string.
    app_id := object.get(input, "application_id", "")

    # Unknown or missing applications are denied.
    not application_models[app_id]
}

reason := "MODEL_NOT_ALLOWED" if {
    registered_models[input.model_id]
    application_models[input.application_id]
    not application_models[input.application_id][input.model_id]
}

reason := "ALLOW" if {
    allow
}

# Version of the model-access policy contract.
policy_version := "model-access/v1"

# Content digest of the loaded bundle, from its .manifest (see
# app/policy_bundle.py). "unbundled" when loaded from plain files, as in
# `opa test`; the gateway refuses decisions from an unbundled policy.
default policy_revision := "unbundled"

policy_revision := revision if {
    some name
    revision := data.system.bundles[name].manifest.revision
}

decision := {
    "allow": allow,
    "reason": reason,
    "policy_version": policy_version,
    "policy_revision": policy_revision,
}

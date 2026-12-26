# Access control for OPA's own REST API (loaded with --authorization=basic).
#
# Without this, anything on the Compose network could rewrite policy or data
# at runtime with an unauthenticated PUT (threat T3 in docs/threat-model.md).
# Only the read-only endpoints the gateway and smoke test use are allowed.
package system.authz

import rego.v1

default allow := false

# Gateway: model-access decisions.
allow if {
    input.method == "POST"
    input.path == ["v1", "data", "aicp", "authz", "decision"]
}

# Gateway readiness: is our policy loaded, and which revision is it?
allow if {
    input.method == "GET"
    input.path == ["v1", "data", "aicp", "authz", "policy_version"]
}

allow if {
    input.method == "GET"
    input.path == ["v1", "data", "aicp", "authz", "policy_revision"]
}

# Smoke test: compare the data OPA serves with the gateway's copy.
allow if {
    input.method == "GET"
    input.path == ["v1", "data", "aicp", "model_access"]
}

# Container and operator health checks.
allow if {
    input.method == "GET"
    input.path == ["health"]
}

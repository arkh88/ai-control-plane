package system.authz_test

import rego.v1

import data.system.authz

# 1. The gateway's decision call is allowed.
test_decision_query_allowed if {
    authz.allow with input as {"method": "POST", "path": ["v1", "data", "aicp", "authz", "decision"]}
}

# 2. Readiness and health reads are allowed.
test_readiness_and_health_allowed if {
    authz.allow with input as {"method": "GET", "path": ["v1", "data", "aicp", "authz", "policy_version"]}
    authz.allow with input as {"method": "GET", "path": ["v1", "data", "aicp", "authz", "policy_revision"]}
    authz.allow with input as {"method": "GET", "path": ["health"]}
}

# 3. Writing data at runtime is refused.
test_data_write_denied if {
    not authz.allow with input as {"method": "PUT", "path": ["v1", "data", "aicp", "model_access", "applications", "demo-app"]}
    not authz.allow with input as {"method": "PATCH", "path": ["v1", "data", "aicp", "model_access"]}
}

# 4. Replacing or deleting policies at runtime is refused.
test_policy_write_denied if {
    not authz.allow with input as {"method": "PUT", "path": ["v1", "policies", "evil"]}
    not authz.allow with input as {"method": "DELETE", "path": ["v1", "policies", "model_access.rego"]}
}

# 5. Broad reads (all data, policy source) are refused.
test_broad_reads_denied if {
    not authz.allow with input as {"method": "GET", "path": ["v1", "data"]}
    not authz.allow with input as {"method": "GET", "path": ["v1", "policies"]}
}

# 6. Other query endpoints are refused.
test_other_endpoints_denied if {
    not authz.allow with input as {"method": "POST", "path": ["v1", "query"]}
    not authz.allow with input as {"method": "POST", "path": ["v1", "data", "aicp", "authz", "allow"]}
}

# 7. Bundle metadata and OPA's own data stay private.
test_system_data_denied if {
    not authz.allow with input as {"method": "GET", "path": ["v1", "data", "system", "bundles"]}
    not authz.allow with input as {"method": "PUT", "path": ["v1", "data", "aicp", "authz", "policy_revision"]}
}

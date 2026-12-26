package aicp.authz_test

import rego.v1

import data.aicp.authz

# 1. Demo application may access its approved model.
test_demo_local_allowed if {
    result := authz.decision with input as {
        "application_id": "demo-app",
        "model_id": "local-small",
    }

    result == {
        "allow": true,
        "reason": "ALLOW",
        "policy_version": "model-access/v1",
        "policy_revision": "unbundled"
    }
}

# 2. Demo application cannot access restricted model.
test_demo_restricted_denied if {
    result := authz.decision with input as {
        "application_id": "demo-app",
        "model_id": "restricted-small",
    }

    result == {
        "allow": false,
        "reason": "MODEL_NOT_ALLOWED",
        "policy_version": "model-access/v1",
        "policy_revision": "unbundled"
    }
}

# 3. Finance application may access restricted model.
test_finance_restricted_allowed if {
    result := authz.decision with input as {
        "application_id": "finance-assistant",
        "model_id": "restricted-small",
    }

    result == {
        "allow": true,
        "reason": "ALLOW",
        "policy_version": "model-access/v1",
        "policy_revision": "unbundled"
    }
}

# 4. Finance application may access local model.
test_finance_local_allowed if {
    authz.allow with input as {
        "application_id": "finance-assistant",
        "model_id": "local-small",
    }
}

# 5. Test application may access local model.
test_test_app_local_allowed if {
    authz.allow with input as {
        "application_id": "test-app",
        "model_id": "local-small",
    }
}

# 6. Test application cannot access restricted model.
test_test_app_restricted_denied if {
    not authz.allow with input as {
        "application_id": "test-app",
        "model_id": "restricted-small",
    }
}

# 7. Unknown model is denied.
test_unknown_model_denied if {
    result := authz.decision with input as {
        "application_id": "demo-app",
        "model_id": "unknown-model",
    }

    result == {
        "allow": false,
        "reason": "MODEL_NOT_REGISTERED",
        "policy_version": "model-access/v1",
        "policy_revision": "unbundled"
    }
}

# 8. Unknown application is denied.
test_unknown_application_denied if {
    result := authz.decision with input as {
        "application_id": "unregistered-app",
        "model_id": "local-small",
    }

    result == {
        "allow": false,
        "reason": "UNKNOWN_APPLICATION",
        "policy_version": "model-access/v1",
        "policy_revision": "unbundled"
    }
}

# 9. Missing application identity is denied.
test_missing_application_denied if {
    result := authz.decision with input as {
        "model_id": "local-small",
    }

    result.allow == false
    result.reason == "UNKNOWN_APPLICATION"
}

# 10. Empty input is denied.
test_empty_input_denied if {
    result := authz.decision with input as {}

    result.allow == false
    result.reason == "MODEL_NOT_REGISTERED"
}

# 11. Approved requests include the policy version.
test_allowed_decision_reports_version if {
    result := authz.decision with input as {
        "application_id": "demo-app",
        "model_id": "local-small",
    }

    result.allow == true
    result.policy_version == "model-access/v1"
}

# 12. Denied requests also include the policy version.
test_denied_decision_reports_version if {
    result := authz.decision with input as {
        "application_id": "demo-app",
        "model_id": "restricted-small",
    }

    result.allow == false
    result.policy_version == "model-access/v1"
}


# 13. Access follows data.json: granting a model in data allows it.
test_access_follows_data_grant if {
    authz.allow with input as {
        "application_id": "demo-app",
        "model_id": "restricted-small",
    }
        with data.aicp.model_access as {
            "models": {"restricted-small": {"provider": "mock-provider"}},
            "applications": {"demo-app": {"models": ["restricted-small"]}},
        }
}

# 14. Removing a model from data makes it unregistered everywhere.
test_unlisted_model_is_not_registered if {
    result := authz.decision with input as {
        "application_id": "finance-assistant",
        "model_id": "restricted-small",
    }
        with data.aicp.model_access as {
            "models": {"local-small": {"provider": "mock-provider"}},
            "applications": {"finance-assistant": {"models": ["local-small"]}},
        }

    result.allow == false
    result.reason == "MODEL_NOT_REGISTERED"
}

# The revision comes from the loaded bundle's manifest.
test_policy_revision_from_bundle_manifest if {
    result := authz.decision with input as {
        "application_id": "demo-app",
        "model_id": "local-small",
    }
        with data.system.bundles as {"policy-bundle.tar.gz": {"manifest": {"revision": "sha256:test"}}}

    result.policy_revision == "sha256:test"
}

test_policy_revision_without_bundle_is_unbundled if {
    authz.policy_revision == "unbundled"
}

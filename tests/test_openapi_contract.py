from __future__ import annotations

import json
import re
import unittest
from collections import Counter
from pathlib import Path

import yaml
from openapi_spec_validator import validate


ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "contracts" / "openapi" / "ingestion.v1.yaml"
WEBHOOK_SPEC_PATH = ROOT / "contracts" / "openapi" / "webhooks.v1.yaml"
ROUTES_PATH = ROOT / "internal" / "httpapi" / "server.go"


class UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys instead of silently overriding them."""


def _construct_unique_mapping(loader: UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False):
    loader.flatten_mapping(node)
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"duplicate key {key!r}",
                key_node.start_mark,
            )
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


class OpenAPIConsumerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with SPEC_PATH.open(encoding="utf-8") as stream:
            cls.spec = yaml.load(stream, Loader=UniqueKeyLoader)
        with WEBHOOK_SPEC_PATH.open(encoding="utf-8") as stream:
            cls.webhook_spec = yaml.load(stream, Loader=UniqueKeyLoader)

    def test_openapi_document_is_valid_and_all_references_resolve(self) -> None:
        validate(self.spec)

    def test_webhook_openapi_document_is_valid_and_all_references_resolve(self) -> None:
        validate(self.webhook_spec)

    def test_every_registered_http_route_is_documented_once(self) -> None:
        source = ROUTES_PATH.read_text(encoding="utf-8")
        registered = set(
            re.findall(r'mux\.HandleFunc\("(GET|POST|PUT|DELETE) ([^"]+)"', source)
        )
        documented = Counter(
            (method.upper(), path)
            for spec in (self.spec, self.webhook_spec)
            for path, path_item in spec["paths"].items()
            for method in ("get", "post", "put", "delete")
            if method in path_item
        )
        self.assertEqual(documented, Counter(registered))

    def test_operation_ids_are_unique_and_every_operation_has_one(self) -> None:
        operation_ids = [
            operation["operationId"]
            for spec in (self.spec, self.webhook_spec)
            for path_item in spec["paths"].values()
            for method, operation in path_item.items()
            if method in {"get", "post", "put", "delete"}
        ]
        self.assertEqual(len(operation_ids), len(set(operation_ids)))
        self.assertTrue(operation_ids)

    def test_webhook_operations_declare_their_required_scopes(self) -> None:
        expected_scopes = {
            ("/v1/webhook-subscriptions", "get"): "webhook:read",
            ("/v1/webhook-subscriptions", "post"): "webhook:write",
            ("/v1/webhook-subscriptions/{subscription_id}", "get"): "webhook:read",
            ("/v1/webhook-subscriptions/{subscription_id}", "put"): "webhook:write",
            ("/v1/webhook-subscriptions/{subscription_id}", "delete"): "webhook:write",
            ("/v1/webhook-subscriptions/{subscription_id}/rotate-secret", "post"): "webhook:write",
            ("/v1/webhook-subscriptions/{subscription_id}/events", "get"): "webhook:read",
            ("/v1/webhook-subscriptions/{subscription_id}/test", "post"): "webhook:write",
        }
        for (path, method), scope in expected_scopes.items():
            self.assertEqual(
                self.webhook_spec["paths"][path][method]["x-required-scope"],
                scope,
            )

    def test_consumer_contract_version_and_authentication_boundaries(self) -> None:
        self.assertEqual(self.spec["openapi"], "3.1.0")
        self.assertEqual(self.spec["info"]["version"], "1.9.0")
        self.assertEqual(self.spec["security"], [{"bearerAuth": []}])
        self.assertEqual(
            self.spec["paths"]["/health/live"]["get"]["security"], []
        )
        self.assertEqual(
            self.spec["paths"]["/v1/ingestions"]["post"]["x-required-scope"],
            "ingestion:write",
        )
        expected_scopes = {
            ("/v1/ingestions", "post"): "ingestion:write",
            ("/v1/ingestions/{session_id}/content", "put"): "ingestion:write",
            ("/v1/ingestions/{session_id}/finalize", "post"): "ingestion:write",
            ("/v1/ingestions/{session_id}/erasure", "post"): "ingestion:erase",
            ("/v1/erasures/{erasure_id}", "get"): "ingestion:read",
            ("/v1/legal-holds", "post"): "operations:admin",
            ("/v1/legal-holds/{hold_id}", "get"): "operations:admin",
            ("/v1/legal-holds/{hold_id}/review", "post"): "operations:admin",
            ("/v1/legal-holds/{hold_id}/release", "post"): "operations:admin",
            ("/v1/ingestions/{session_id}", "get"): "ingestion:read",
            ("/v1/ingestions/{session_id}/result", "get"): "transcript:result:read",
            ("/v1/ingestions/{session_id}", "delete"): "ingestion:write",
            ("/v1/assets/{asset_id}", "get"): "ingestion:read",
            ("/v1/assets/search", "get"): "ingestion:read",
            ("/v1/transcripts/search", "get"): "transcript:read",
            ("/v1/retrieval/hybrid-search", "post"): "transcript:read",
            ("/v1/transcripts/{transcript_id}/index", "post"): "transcript:index",
            ("/v1/operations/ingestion/summary", "get"): "operations:read",
            ("/v1/transcripts/{transcript_id}/extractions", "post"): "transcript:extract",
            ("/v1/evidence/resolve", "post"): "transcript:read",
            ("/v1/extractions/{extraction_id}", "get"): "structured:read",
        }
        for (path, method), scope in expected_scopes.items():
            self.assertEqual(self.spec["paths"][path][method]["x-required-scope"], scope)

    def test_evidence_resolution_reuses_one_versioned_reference_contract(self) -> None:
        schemas = self.spec["components"]["schemas"]
        reference = schemas["EvidenceReference"]
        self.assertEqual(reference["properties"]["schema_version"]["const"], "1.0.0")
        self.assertEqual(reference["properties"]["start_char"]["description"][:7], "Inclusi")
        self.assertEqual(
            schemas["TranscriptSearchItem"]["properties"]["evidence_reference"]["$ref"],
            "#/components/schemas/EvidenceReference",
        )
        self.assertEqual(
            schemas["HybridSearchResponse"]["properties"]["items"]["items"]["properties"]["evidence_reference"]["$ref"],
            "#/components/schemas/EvidenceReference",
        )
        operation = self.spec["paths"]["/v1/evidence/resolve"]["post"]
        self.assertEqual(operation["x-required-scope"], "transcript:read")
        self.assertIn("410", operation["responses"])
        self.assertIn("422", operation["responses"])

    def test_hybrid_retrieval_contract_requires_immutable_generation_provenance(self) -> None:
        schemas = self.spec["components"]["schemas"]
        search = schemas["HybridSearchResponse"]
        self.assertIn("generations", search["required"])
        self.assertEqual(search["properties"]["generations"]["items"]["format"], "uuid")
        item = search["properties"]["items"]["items"]
        self.assertIn("generation_id", item["required"])
        self.assertEqual(item["properties"]["generation_id"]["format"], "uuid")
        indexed = schemas["TranscriptIndexResponse"]
        self.assertIn("generation_id", indexed["required"])
        self.assertEqual(indexed["properties"]["generation_id"]["format"], "uuid")

    def test_entity_filter_contract_is_versioned_bounded_and_rejects_unknown_attributes(self) -> None:
        schemas = self.spec["components"]["schemas"]
        entity_filter = schemas["EntityFilter"]
        self.assertEqual(entity_filter["properties"]["schema_version"]["const"], "1.0.0")
        self.assertFalse(entity_filter["additionalProperties"])
        for field, maximum in (("entity_ids", 50), ("entity_types", 20), ("names", 20), ("aliases", 20)):
            self.assertEqual(entity_filter["properties"][field]["maxItems"], maximum)
            self.assertEqual(entity_filter["properties"][field]["minItems"], 1)
            self.assertTrue(entity_filter["properties"][field]["uniqueItems"])
        request = schemas["HybridSearchRequest"]["properties"]["entity_filter"]
        self.assertEqual(request["$ref"], "#/components/schemas/EntityFilter")
        response = schemas["HybridSearchResponse"]
        self.assertIn("retrieval_mode", response["required"])
        self.assertEqual(response["properties"]["retrieval_mode"]["enum"], ["hybrid", "lexical"])
        item = response["properties"]["items"]["items"]
        self.assertEqual(item["properties"]["semantic_rank"]["type"], ["integer", "null"])

    def test_job_status_is_reachable_through_tenant_scoped_ingestion_status(self) -> None:
        status = self.spec["paths"]["/v1/ingestions/{session_id}"]["get"]
        schema = self.spec["components"]["schemas"]["IngestionStatus"]
        self.assertEqual(status["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
                         "#/components/schemas/IngestionStatus")
        self.assertIn("job", schema["properties"])
        self.assertIn("last_error_code", schema["properties"]["job"]["properties"])
        self.assertIn("failure", schema["properties"])
        self.assertEqual(schema["properties"]["state"]["enum"],
                         ["created", "receiving", "finalizing", "queued", "processing", "completed", "failed", "cancelled", "expired"])

    def test_nullable_response_fields_match_runtime_payloads(self) -> None:
        schemas = self.spec["components"]["schemas"]
        self.assertEqual(
            schemas["IngestionStatus"]["properties"]["job"]["properties"]["last_error_code"]["type"],
            ["string", "null"],
        )
        self.assertEqual(
            schemas["TranscriptSearchItem"]["properties"]["speaker_id"]["type"],
            ["string", "null"],
        )
        self.assertEqual(
            schemas["HybridSearchResponse"]["properties"]["items"]["items"]["properties"]["speaker_id"]["type"],
            ["string", "null"],
        )
        self.assertEqual(
            schemas["AssetMetadata"]["properties"]["retention_expires_at"]["type"],
            ["string", "null"],
        )

    def test_erasure_contract_separates_local_provider_backup_and_legal_hold_state(self) -> None:
        schemas = self.spec["components"]["schemas"]
        erasure = schemas["ErasureStatus"]["properties"]
        self.assertIn("local_state", erasure)
        self.assertIn("end_to_end_state", erasure)
        self.assertIn("provider_state", erasure)
        self.assertIn("provider_retention", erasure)
        self.assertIn("backup_retention", erasure)
        self.assertIn("legal_hold", erasure)
        self.assertIn("ProviderRetentionEvent", schemas)
        self.assertIn("BackupRetentionStatus", schemas)
        self.assertIn("LegalHoldStatus", schemas)
        self.assertIn("policy_opt_out_requested", erasure["provider_state"]["enum"])
        self.assertIn("retention_exception", erasure["end_to_end_state"]["enum"])

    def test_legal_hold_api_requires_privileged_scope_and_redacts_legal_reference(self) -> None:
        schemas = self.spec["components"]["schemas"]
        record = schemas["LegalHoldRecord"]
        self.assertIn("state", record["properties"])
        self.assertNotIn("reason_reference", record["properties"])
        self.assertNotIn("owner_actor_ref", record["properties"])
        self.assertEqual(
            self.spec["paths"]["/v1/legal-holds"]["post"]["x-required-scope"],
            "operations:admin",
        )
        self.assertEqual(
            schemas["LegalHoldStatus"]["properties"]["state"]["enum"],
            ["unknown", "active", "released", "expired", "not_required"],
        )
        self.assertEqual(
            schemas["LegalHoldStatus"]["properties"]["provider_state"]["enum"],
            ["unknown", "active", "released", "expired", "not_required"],
        )

    def test_legal_hold_deferral_is_a_documented_local_erasure_state(self) -> None:
        erasure = self.spec["components"]["schemas"]["ErasureStatus"]["properties"]
        self.assertIn("held", erasure["state"]["enum"])
        self.assertIn("held", erasure["local_state"]["enum"])
        self.assertIn("retention_exception", erasure["end_to_end_state"]["enum"])

    def test_public_response_schemas_do_not_expose_tenant_or_storage_internals(self) -> None:
        schemas = json.dumps(self.spec["components"]["schemas"])
        for forbidden in ('"tenant_id"', '"object_key"', '"staging_reference"', '"storage_path"', '"storage_key"'):
            self.assertNotIn(forbidden, schemas)
        self.assertIn("recorded_at", self.spec["components"]["schemas"]["AssetMetadata"]["properties"]["source"]["properties"])


    def test_external_orchestrator_execution_contract_matches_openapi(self) -> None:
        contract_path = ROOT / "docs" / "architecture" / "external-orchestrator-execution.md"
        contract = contract_path.read_text(encoding="utf-8")
        expected_operations = {
            ("POST", "/v1/ingestions"): ("createIngestion", "ingestion:write"),
            ("PUT", "/v1/ingestions/{session_id}/content"): ("uploadIngestionContent", "ingestion:write"),
            ("POST", "/v1/ingestions/{session_id}/finalize"): ("finalizeIngestion", "ingestion:write"),
            ("GET", "/v1/ingestions/{session_id}"): ("getIngestion", "ingestion:read"),
            ("GET", "/v1/ingestions/{session_id}/result"): ("getIngestionResult", "transcript:result:read"),
            ("DELETE", "/v1/ingestions/{session_id}"): ("cancelIngestion", "ingestion:write"),
            ("POST", "/v1/ingestions/{session_id}/erasure"): ("requestIngestionErasure", "ingestion:erase"),
            ("GET", "/v1/erasures/{erasure_id}"): ("getIngestionErasure", "ingestion:read"),
        }
        for (method, path), (operation_id, scope) in expected_operations.items():
            with self.subTest(method=method, path=path):
                operation = self.spec["paths"][path][method.lower()]
                self.assertEqual(operation["operationId"], operation_id)
                self.assertEqual(operation["x-required-scope"], scope)
                self.assertIn(path, contract)
                self.assertIn(f"`{operation_id}`", contract)
                self.assertIn(f"`{scope}`", contract)

        upload = self.spec["paths"]["/v1/ingestions/{session_id}/content"]["put"]
        self.assertIn("application/octet-stream", upload["requestBody"]["content"])
        self.assertIn("204", upload["responses"])
        finalize = self.spec["paths"]["/v1/ingestions/{session_id}/finalize"]["post"]
        self.assertIn("202", finalize["responses"])
        result = self.spec["paths"]["/v1/ingestions/{session_id}/result"]["get"]
        self.assertIn("immutable", result["description"].lower())
        self.assertIn("pin transcript_id and revision", result["description"])
        session_schema = self.spec["components"]["schemas"]["IngestionSession"]
        self.assertIn("upload_url", session_schema["required"])
        self.assertEqual(session_schema["properties"]["upload_url"]["format"], "uri-reference")
        self.assertIn("relative `upload_url`", contract)
        self.assertIn("not a presigned URL", contract)


if __name__ == "__main__":
    unittest.main()

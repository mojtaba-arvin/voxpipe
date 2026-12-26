PYTHON ?= python3

.PHONY: bootstrap check validate test go-check sdk-go-generate sdk-go-check-generated mcp-docs-check gold-check benchmark-retrieval

bootstrap:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install --disable-pip-version-check -r requirements-dev.txt

check: validate mcp-docs-check gold-check test

validate:
	$(PYTHON) scripts/validate_repo.py

test:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

mcp-docs-check:
	PYTHONPATH=src $(PYTHON) scripts/generate_mcp_docs.py --check

go-check:
	go mod tidy -diff
	@test -z "$(gofmt -l ./cmd ./internal ./sdk/go)"
	go vet ./...
	go test -race ./...
	$(MAKE) sdk-go-check-generated

gold-check:
	$(PYTHON) scripts/evaluate_persian_gold.py validate

benchmark-retrieval:
	PYTHONPATH=src $(PYTHON) scripts/benchmark_retrieval.py --confirm-disposable

sdk-go-generate:
	bash scripts/generate_go_sdk.sh --output-dir sdk/go/generated

# Generate into a temporary directory so the validation target never mutates
# tracked files; any contract/generator drift fails the check.
sdk-go-check-generated:
	@tmp=$$(mktemp -d); \
	  trap 'rm -rf "$$tmp"' EXIT; \
	  bash scripts/generate_go_sdk.sh --output-dir "$$tmp"; \
	  diff -ru sdk/go/generated "$$tmp"

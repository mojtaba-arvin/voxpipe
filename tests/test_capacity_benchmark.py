"""Tests for the bounded multi-tenant capacity benchmark."""
from __future__ import annotations

import copy
import json
import unittest
from unittest.mock import patch

from scripts.benchmark_capacity import (
    DEFAULT_MANIFEST,
    jain_fairness_index,
    load_manifest,
    run_benchmark,
    validate_manifest,
)


if __name__ == "__main__":
    unittest.main()

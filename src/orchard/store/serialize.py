"""Scan results as plain JSON-ready data, shared by the CLI and the service."""

from __future__ import annotations

import dataclasses

from orchard.store.scanner import FoundModel, ScanResult


def _model_dict(model: FoundModel) -> dict:
    return {**dataclasses.asdict(model), "path": str(model.path)}


def scan_to_dict(result: ScanResult) -> dict:
    return {
        "stores": [
            {
                "root": str(store.root),
                "status": store.status,
                "store_id": store.store_id,
                "models": [_model_dict(m) for m in store.models],
            }
            for store in result.stores
        ],
        "foreign": [_model_dict(m) for m in result.foreign],
    }

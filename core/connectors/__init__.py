"""Connector registry: each connector is a self-describing plugin (manifest + adapter)."""

_REGISTRY: dict[str, type] = {}


def register(connector_id: str):
    def decorator(cls):
        _REGISTRY[connector_id] = cls
        return cls

    return decorator


def get_connector(connector_id: str):
    return _REGISTRY[connector_id]

import importlib


def test_api_import_smoke():
    assert importlib.import_module("api")

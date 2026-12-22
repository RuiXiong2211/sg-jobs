import json
import threading
import urllib.error
import urllib.request

import pytest

import db
import logos
import server


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(logos, "LOGOS", tmp_path / "logos")
    monkeypatch.setattr(logos, "INDEX", tmp_path / "logos" / "index.json")


@pytest.fixture
def call(monkeypatch):
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    host = f"127.0.0.1:{httpd.server_port}"
    monkeypatch.setattr(server, "HOSTS", {host})
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def send(path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(f"http://{host}{path}", data=data, headers={"Content-Type": "application/json"} | (headers or {}))
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    yield send
    httpd.shutdown()
    httpd.server_close()

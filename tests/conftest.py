"""pytest only: keep every test away from the user's real saved matsne session.

`matsne_api` reads the session saved by `python matsne_api.py --login` from a per-user directory;
each test gets an empty temporary one instead (ORDO_STATE_DIR), so a developer's own login never
changes a test and no test ever writes outside its temp directory.  (Run as plain scripts, the test
modules that touch the session set ORDO_STATE_DIR themselves.)
"""

import pytest


@pytest.fixture(autouse=True)
def _isolated_ordo_state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ORDO_STATE_DIR", str(tmp_path / "ordo-state"))
    monkeypatch.setenv("ORDO_CREDENTIAL_STORE", "off")  # never read / write the real Windows Credential Manager

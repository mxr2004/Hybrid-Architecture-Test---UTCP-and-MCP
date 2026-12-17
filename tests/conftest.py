"""Never read or modify a developer's real environment store in tests.

Set before test modules import live_ui; inherited by spawned test processes.
"""
import os
import tempfile

_test_store = tempfile.TemporaryDirectory(prefix='praxis-test-store-')
os.environ['LIVE_ENVIRONMENTS_DIR'] = os.path.join(os.path.realpath(_test_store.name), 'environments')
# Never propagate real credentials into tests or their subprocesses.
for _key in list(os.environ):
    if (_key.upper() in ('GH_TOKEN', 'API_KEY') or
            _key.upper().endswith(('_API_KEY', '_TOKEN', '_SECRET', '_PASSWORD'))):
        os.environ.pop(_key, None)

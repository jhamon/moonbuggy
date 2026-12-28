from datetime import datetime

import pytest

from mod import add


# The three parameter shapes from issue #123, plus a timestamped param: the
# id the coverage pass records is gone by the time a mutant run re-imports
# this module in a fresh process.
@pytest.mark.parametrize("v", ["caf\xe9", "nul\x00byte", object()])
def test_v(v):
    assert add(1, 1) == 2


@pytest.mark.parametrize("t", [datetime.now().isoformat()])
def test_t(t):
    assert add(1, 1) == 2


def test_ok():
    assert add(1, 2) == 3

"""pytest plugin that records the node ids one collection resolved to.

Serves :func:`moonbuggy.runner._resolve_ids`: the serial path must know,
before it spends a run per mutant, which of the coverage map's node ids a
fresh pytest process can still resolve -- a stale parametrization or a
renamed test resolves to nothing, and handing that id to a mutant's run
exits 4 and reads SUSPICIOUS for tests that never got to run.

Reports come from :func:`pytest_collectreport` rather than the session's
``items``: when the run ends in a usage error -- the not-found signal this
plugin exists alongside -- ``perform_collect`` raises before it ever fills
``session.items``, but every collector's report already names what it
matched. Test items are the reports whose node id contains ``::``; a
directory or module node's id does not.

The ids travel out of band because pytest's terminal output does not list
them at all under ``-q`` once the run ends in that error. The parent sets
:data:`COLLECT_ENV_VAR` to a file path, and this plugin writes what it saw
there, usage error or not.

Deliberately plugin-by-hook-names: this module is loaded with
``-p moonbuggy.collectrec`` in a throwaway subprocess, and importing pytest
here would pay that import on every load of ``moonbuggy.collectrec`` for no
reason -- the same discipline ``killreason`` keeps.
"""

import json
import os

COLLECT_ENV_VAR = "MOONBUGGY_COLLECT_OUT"

_ids: list[str] = []


def pytest_collectreport(report: object) -> None:
    """Record the test items one collector matched, if any.

    Args:
        report: the pytest CollectReport whose ``result`` holds the nodes
            the collector produced.
    """
    for node in getattr(report, "result", None) or []:
        node_id = getattr(node, "nodeid", None)
        if node_id and "::" in node_id:
            _ids.append(node_id)


def pytest_collection_finish(session: object) -> None:
    """Write the recorded node ids where the parent can read them.

    Args:
        session: the pytest session; unused, the hook only marks the point
            where collection is over either way.
    """
    path = os.environ.get(COLLECT_ENV_VAR)
    if not path:
        return
    with open(path, "w") as handle:
        json.dump({"ids": sorted(set(_ids))}, handle)

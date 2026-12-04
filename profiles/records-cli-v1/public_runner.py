"""Report the trusted unittest result independently of the candidate's process output."""

import io
import json
import os
import unittest

# The public test invokes the CLI as a subprocess. Its output must never share
# the owner's JSON stream. The duplicated protocol descriptor is close-on-exec.
with os.fdopen(os.dup(1), "w", encoding="utf-8") as protocol, open(os.devnull, "w") as sink:
    os.dup2(sink.fileno(), 1)
    os.dup2(sink.fileno(), 2)
    suite = unittest.defaultTestLoader.discover("/snapshot/tests")
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream).run(suite)
    print(
        json.dumps(
            {
                "tests": result.testsRun,
                "errors": len(result.errors),
                "failures": len(result.failures),
                "diagnostic": stream.getvalue()[-2048:] if not result.wasSuccessful() else "",
            }
        ),
        file=protocol,
    )

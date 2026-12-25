# Real bugs, version 1

18 bugs that open-source Python libraries fixed in 2026, after the evaluated model was released, one per library. The
selection rule, the pinned commits, and the 43 candidates that were not usable, each with its reason, are in
[`cases.json`](cases.json). How a case is run is in [`../real_bugs.py`](../real_bugs.py).

What building the list already showed, before any model run:

| On the 18 usable bugs | Works without a `.cerberus.yml` |
| --- | --- |
| The automatic setup can run the project's tests | 14 of 18 |
| The one file the gate localizes from the issue is the file that needs the fix | 9 of 18 |

The gate refused some correct upstream fixes for reasons a user would meet too:

- marshmallow puts the current time into test names, so the regression check reports those tests as gone (3 candidates).
- Installing inflect writes `LICENSE` into the checkout, and the scope check counts that as part of the patch (3 candidates).

Other candidates failed because of how this list turns upstream tests into one file (inherited test methods, for example),
which says nothing about Cerberus. The issue text is only the subject line of the fix, and the failing upstream tests are
given to the agent. Someone reporting a new bug has neither a test nor a maintainer's wording.

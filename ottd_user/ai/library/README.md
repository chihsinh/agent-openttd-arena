# AI libraries

The Nutz Executor uses the same SuperLib and Pathfinder.Road versions as
RoadAI: SuperLib 13 and Pathfinder.Road 3. A headless dedicated server can't
download libraries from BaNaNaS on demand. The vendored archives are copied
into place by `agent/setup_arena.sh`:

| File | Library | Why |
|---|---|---|
| `5350524c-SuperLib-13.tar` | SuperLib v13 | RoadBuilder |
| `5046524f-Pathfinder.Road-3.tar` | Pathfinder.Road v3 | SuperLib v13 dependency |
| `4752412a-Graph.AyStar-4.tar` | Graph.AyStar v4 | A* graph search |
| `51554248-Queue.BinaryHeap-1.tar` | Queue.BinaryHeap v1 | priority queue (AyStar dependency) |

SuperLib 13 is marked **only for savegames** on BaNaNaS. Its archive is
vendored here so setup can install it even when it is unavailable in Content
Download. Pathfinder.Road v3, Graph.AyStar v4, and Queue.BinaryHeap v1 are
also bundled dependencies.

These are unmodified OpenTTD community releases from
https://bananas.openttd.org. To refresh them, run OpenTTD and copy the tars
from `<personal-dir>/content_download/ai/library/`.

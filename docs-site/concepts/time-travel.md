# Time travel

Query the graph as of a date:

```sql
valid_from <= :date AND (valid_to IS NULL OR valid_to > :date)
```

Edges count only when **both** endpoints are live. `codegraph graph --at` uses this rule.

The index represents first-parent Git snapshots from the oldest indexed tree.
Decision visibility uses the recorded timestamp and its linked source. ADR and
changelog extraction reads the checked-out documents. Earlier wording in a
document is available in Git, outside this snapshot query.

A regular merge can bring in commit messages from both parents. CodeGraph
keeps decisions from the merged commits as context and only uses indexed
first-parent snapshots for direct line bindings.

`codegraph diff` compares commit ancestry and reads the ADR and changelog
from each selected Git tree. It can distinguish commits with the same
timestamp. An ADR's status or rationale can therefore change between refs.

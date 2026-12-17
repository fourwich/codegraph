# Time travel

Query the graph as of a date:

```sql
valid_from <= :date AND (valid_to IS NULL OR valid_to >= :date)
```

Edges count only when **both** endpoints are live. `codegraph graph --at` uses this rule.

The index represents first-parent Git snapshots from the oldest indexed tree.
Decision visibility uses the recorded timestamp and its linked source. ADR and
changelog extraction reads the checked-out documents. Earlier wording in a
document is available in Git, outside this snapshot query.

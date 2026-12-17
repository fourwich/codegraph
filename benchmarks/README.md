# Benchmarks

## Goals

- 1000 files index < 30s
- 10000 files index < 5min
- `why` P99 < 50ms
- `graph --at` P99 < 200ms
- memory < 2GB for 10k files (working-tree mode)

## Run

```bash
python benchmarks/bench_index.py --files 1000
python benchmarks/bench_query.py --root . --iterations 200
```

The index benchmark generates the same Git revisions for a given file count. It
reports both revision IDs and JSON timings for a cold build, an unchanged rerun,
and a single-file edit. It uses a temporary repository for each run.

## Notes

Compare runs with the same file count, revision IDs, Python version, and hardware.

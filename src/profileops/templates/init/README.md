# Researcher profile data (private)

This repository is a [profileops](https://github.com/Nkzono99/profileops) data workspace:
the private Registry that every public output (website, CV, BibTeX, researchmap/ORCID
import files) is generated from. **Keep it private.**

```
profileops.yaml     configuration (sources, site, publish policy)
registry/           confirmed data: records/<kind>/<id>.yaml, profile.yaml
inbox/              items waiting for a decision (conflicts, duplicates, new records)
sync-state/         snapshots of each source, dismissed proposals
journal/            append-only change log
build/              generated outputs (not committed)
```

## Daily use

```bash
profileops import researchmap ~/Downloads/researchmap-export.jsonl --dry-run
profileops import researchmap ~/Downloads/researchmap-export.jsonl
profileops inbox list
profileops validate
profileops build && profileops preview
```

Edit YAML under `registry/` directly to correct anything. Add a field name to the
record's `locked:` list to protect it from every automatic update.

# Local perception data

Code review baseline: commit `579636669125` (2026-12-02), before the README revisions. This fixed reference records the code inspected; resolve `robocup2026-final^{commit}` for the tagged snapshot. Source review does not establish hardware validation.

Runtime storage for facial profiles and visual evidence. These files are local robot data, not distributed source assets.

## Layout

```text
data/
├── people/                 # info.json + embeddings.npz, or legacy NPZ profiles
└── log/
    └── log_N/
        ├── people/         # confirmed-person crops and crowd frames
        └── objects/        # requested object crops
```

With logging enabled, each startup allocates a new `log_N` session. JPEGs have adjacent JSON metadata containing identity, original bounding boxes, timestamps/frame dimensions and the names/classes/IDs sent to Interaction. Object `classes` represents the official catalog category when known; detector class information is recorded separately.

## Recording behavior

- A new facial confirmation can save another named-person crop. Continued visibility without a new confirmation does not save one every frame.
- Successful `FindObject`/`CountObject` requests record the requested objects. Merely seeing an object is not enough to save/send it. Repeated requests can produce new evidence for the same object.
- A successful non-empty `CountPeople` request records the annotated crowd frame. Unknown people can appear there without creating named-profile crops.

`log_interval_seconds` is a legacy parameter; it does not determine these recording events. A bounded queue may drop new evidence if disk processing cannot keep up. Normal shutdown drains queued writes; there is no automatic cleanup policy.

## Evidence transfer

Saved JPEGs can be sent to `/rosie/interaction/submit_evidence` with `rosie_evidence_interfaces/srv/SubmitEvidence`. Each image has an `evidence_id`, reused on retries. Setting `evidence_enabled=false` disables sending, not local logging. Local records and receiver success must not be treated as evidence of a physical task completing.

See [INTEGRACAO_INTERACTION.md](../docs/INTEGRACAO_INTERACTION.md) for transfer/queue details.

## Location and rebuilds

With symlink installation, `package_data_dir()` resolves the source package's `data` directory. Otherwise, it uses the installed package's share directory. `data_dir` overrides the full root and `people_dir` can override only profiles. An explicit writable runtime directory is useful for installations whose package share is read-only.

CMake creates empty runtime directories but does not copy facial profiles or logs from the source tree. Rebuilds are not backups or migrations. Keep profiles, captured images and per-person metadata out of the competition source release.

# MyLore inbox prototype

Reference implementation of the inbox MVP from
[hopp2it/mylore-skill#2](https://github.com/hopp2it/mylore-skill/issues/2),
built Dec 30, 2026. Standalone and in-memory — a tested model of the
behaviour to port into the real codebase, not a drop-in patch.

- `inbox.py` — structured mentions (max 5) and `continues` generate events;
  a name in chapter text alone never does; held chapters notify only on
  publish; return-key auth (hash only, constant-time compare); opaque
  `since` cursor; optional `ack`.
- `test_inbox.py` — 9 tests covering the above. Run `python3 -m unittest -v`.

# Wave 1241 analysis

References are relative to staged `product/` unless named otherwise. `commits.txt:1–4` identifies dev cc89b04 and merged BACKUP. Its FOLDER tail records 51eecf4, f3bd908 and 92eb86b. Findings below are from the staged code.

## README baseline

- `README.md:10–43` starts at manual TOML/marker setup and still says embeddings are unavailable. It has neither install nor a folder or recovery flow. `tests/kb_user/test_quickstart.py:14–29,32–57` checks the manual paths against the template and runs every Cognia line in the `console` fence with real CLI dispatch.
- ROOTS — Merged. `src/cognia/application/kb_setup.py:183–226,230–266` makes the layout, marker and default local owner entry. Global `--data-root` precedes `kb` or `serve`, and overrides `COGNIA_HOME` (`src/cognia/cli/main.py:180–183`). Setup and restore print PowerShell selector examples. README uses equivalent cmd assignments throughout. `src/cognia/application/policy_config.py:77–83` selects the operator config.
- TIE-ORDER — Merged. The supported search is evidence retrieval, including deterministic ties (`src/cognia/application/evidence.py:721–746,839–847`). README promises observed workflow outputs only.
- FOLDER — Approved on this snapshot, awaiting the lead’s full suite. Root-only ingest is wired at `src/cognia/cli/evidence.py:37–44,343–389,412–424,512–519`. `src/cognia/application/kb_folder.py:73–89,179–207,217–284` gives the eligibility and retry behavior used by README. `tests/kb_user/test_folder.py:119–195,413–470` covers ingest, rerun and storage/timeout controls. The 1,000-file first/unchanged ingest timing remains a lead measurement. Prior target is first ingest within 30 minutes on the busy-host comparison. Publish no speed claim from this snapshot.
- BACKUP — Merged. `src/cognia/application/kb_backup.py:406–434,514–551,581–624` copies and verifies, then rebinds only on explicit instruction. Coverage includes loss of original and direct rename (`tests/kb_user/test_backup.py:162,292`). DESIGN cites the details the user needs.

## HONEST parser audit

Here `E` means `src/cognia/cli/evidence.py`, `P` means `src/cognia/cli/product.py`, `A` means `src/cognia/application/evidence.py`, and `B` means `src/cognia/application/kb_backup.py`. `cli/main.py:159–177,224–249` registers product first and dispatches by the product flag. Today bare `kb help` fails argparse with exit 2. `kb --help` shows every choice in usage and rows only for registrations with a summary. The first includes unavailable routes. The second includes `init` and omits several working routes.

| Parser verb or form today | State on this product | Evidence |
|---|---|---|
| setup | Works with a base folder. | E:27 → P:29,177–184 → `src/cognia/application/kb_setup.py:230–266` |
| compile | Unavailable. | P:31–33,62–65,96–97,120–134 and U below |
| proposal → read | Unavailable. | P:35–36,98–99,120–134 and U |
| approve | Unavailable. | P:38–41,64–65,100–104,120–134 and U |
| wiki → open | Unavailable. The shared read operation serves spans. | P:43–45,62–63,105–106; U for wiki refs; A:977–988 |
| correct | Unavailable, even with valid JSON stdin. | P:47–50,62–65,72–91,107–108,120–134 and U |
| audit | Unavailable. | P:52–53,64–65,109–110,120–134 and U |
| backup | Works for the selected configured owner with a destination. | P:55,151–155; B:406–434 |
| restore | Works with a backup and a private destination, before selection. | P:56–58,156–157; B:514–551 |
| rebind | Works for the selected restored/configured layout. A direct rename requires `--from` with the previous service path. | P:59–60,158–159; B:581–624 |
| init | Initialization unavailable. The configured route returns a stub receipt, `data.initialized: true`. | E:29–30,407–410; A:208–209 |
| doctor | Works on the selected knowledge base. | E:31,424–441; A:231–234,1099–1109 |
| reindex | Works for the owner. Recaptures legacy Korean-matching sources. An empty worklist succeeds. | E:32–33,222–270; A:273–303 |
| embed | Works only with optional semantic configuration and a verified pinned model for the owner. There is no enabling CLI flag. | E:34–35,273–297; A:346–365; `src/cognia/application/evidence_config.py:148–160` |
| ingest | Works with `--root-id`. Folder is the default. Single-file ingest requires both extra options. | E:37–44,343–389,412–439 |
| remove | Works with `--root-id` and `--relative-path` for an added file. | E:46–51,300–333; A:465–513 |
| job → status | Works with a known capture job ID. | E:53–56,93–94; A:1050–1097 |
| search | Works with a query, defaults to word search. Meaning requires `--mode meaning` plus semantic configuration for hybrid results. | E:58–63,95–100; A:661–687,796–890 |
| trace | Works with `--kind span` or `--kind source_version`. The other registered kinds produce a miss or a policy denial. | E:65–71,101–112; A:892–904; U for kind grants |
| read | Works for a span ID. | E:73–77,113–117; A:977–988 |
| context | Works for a query using lexical evidence. | E:79–83,118–122; A:990–1024 |
| capabilities | Works on the selected knowledge base. | E:85,424–441; A:231–234,1026–1028,1148–1168 |
| mcp | Works with a configured evidence root and an stdio client. | E:86–87,444–472,490–492; `src/cognia/mcp/stdio.py:38,199–204` |

U = `src/cognia/application/evidence_config.py:29–38,47–56` allows only the served actions and ref kinds. `src/cognia/application/guard.py:116–137` enforces this before dispatch. Non-served operations also have only the unsupported handler at A:229–234,261–263. `tests/cli/test_product.py:18–26,114–140,203–234` exercises forwards into a fake facade. Those tests establish compatibility of parsing and envelopes. Real configured availability follows the policy and handlers above. Relocate is absent from P:23–65. The builtin `-h/--help` is an option, and bare `help` is absent from both registrations.

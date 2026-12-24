# Wave 1241 requirements

A person on one Windows PC can install from the supplied source, set up an empty private local folder, index and search their own text, make a backup, and restore and search it using README and CLI help. Target is staged `product/` at dev cc89b04 plus approved FOLDER. ROOTS, TIE-ORDER and BACKUP are merged.

## Open acceptance

| ID | Required outcome | Acceptance |
|---|---|---|
| H3 / README L7 | Give exact cmd instructions for install, automatic setup, folder and single-file ingest, search, local web, read-only stdio MCP, backup, restore, rebind, direct rename and upgrade. | Preserve the existing manual `console` example and its run-through. Validate each new `bat` Cognia command and MCP `json` args against the real parser. Run the documented setup-to-restored-hit commands on invented data using isolated private folders. Explain outputs, skip/missing behavior, optional meaning search and unencrypted retained history. |
| H1 / HONEST L6 | `kb help` and `kb --help` show the same working commands, including prerequisites and supported forms where they matter. | Summaries and usage come from the final parser registration. The init receipt and unavailable product routes stay callable by existing clients and stay out of both the usage list and help rows. |
| H2 / HONEST L6 | Prove every listed command has a working example. | Drive actual CLI dispatch on a configured owner home, using invented text and deterministic offline model data. Require command-specific success, clean output as applicable, and no `DENIED` or `UNSUPPORTED_CAPABILITY` for any positive example. A newly listed verb with no example fails the test. |

Retain parser compatibility, CKS validation, authorization, private-folder qualification, redaction, retained history and verified copy behavior. No dependencies or changes to storage, retrieval quality, contracts, web or MCP behavior in these lanes. Meaning-search quality measurement remains open.

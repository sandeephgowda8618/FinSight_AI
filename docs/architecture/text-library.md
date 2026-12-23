# Private document library and local research

Apply the 29 numbered migrations and open Documents in a workspace. Start with synthetic files only. Development and test uploads accept UTF-8 TXT, Markdown, CSV and, when the parser is available, text-based PDF. Markdown is displayed as text. Production disables uploads, local embedding and quote selection. Set APP_ENV explicitly in deployment. There is no malware scanner or OCR.

## Try a version change

Upload a text file containing “Quarterly revenue increased to 120 million dollars.” Search for revenue and open its source identifiers. Under Manage document, rename it and save a replacement CSV with a header and one data row. Versions can preview either revision. Search now uses only the new content. A failed replacement rolls back without deactivating the original.

CSV requires a nonempty unique header with at most 64 columns, consistent row widths and at most 1024 data records. Each record is converted to labeled text, with row numbers excluding the header. Text files use form feeds for pages. Extracted page and character locations refer to the decoded text, not original PDF byte offsets. API offsets are zero-based and end-exclusive. UI positions are one-based and inclusive.

PDF support uses Poppler pdftotext with stdin, a ten-second timeout, a CPU limit and a 2 MiB extracted output limit. The parser runs through sandbox-exec on macOS or bubblewrap with a read-only system tree and isolated namespaces on Linux. PDF support needs a working isolation runtime. There is no unsandboxed fallback. Only the macOS path has been exercised locally. Image-only and unreadable PDFs fail when no usable text is extracted.

DOCUMENT_MAX_BYTES defaults to 262144 and accepts 1 through 1048576. Input is size-checked during streaming. Accepted content becomes up to 1024 excerpts of 1200 characters each, without crossing page or CSV record boundaries. Metadata, extracted text, content fingerprints, excerpts and audit event commit together. Original files are not retained. A matching SHA-256 fingerprint inside the same owner and workspace returns the existing active document. Previously superseded content is rejected on resubmission. Historical text remains stored for owner preview.

## Optional semantic search

Keyword retrieval requires only PostgreSQL. For vector retrieval install pgvector for the target PostgreSQL server and run the optional script after the numbered migrations, with the intended development database selected. The database operator needs extension installation rights. The normal migration runner does not enable extensions.

```sh
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f apps/api/migrations/optional/vector.sql
```

Use a trusted loopback Ollama instance with cloud functionality disabled. Configure OLLAMA_BASE_URL such as http://127.0.0.1:11434 and OLLAMA_EMBED_MODEL with an installed embedding-capable tag. Restart the API after changing the environment. Use Administration to activate a local chat model for quote selection. No weights are downloaded by the application. The integration fixture uses llama3.1:latest for both operations. This validates the interface and provides no general ranking-quality guarantee.

Select Index for semantic search on the current version. The UI queues up to 1,024 excerpts for the [background indexing worker](document-indexing.md). A changed version needs its own indexing pass. Vectors are keyed by workspace and a profile covering origin, model tag, model digest and chunk policy. Vector dimensions are checked. Search uses exact cosine distance over authorized active excerpts only. A different model profile requires reindexing. Superseded vectors are excluded from retrieval and retained with their versions. No global nearest-neighbor results are sent to the model.

Choose Semantic to retrieve up to five nearby passages. Ask local model for a quote passes the question and at most five authorized excerpts to the configured chat model as untrusted data. Keyword questions use a ranked term match. The model selects one verbatim passage. It receives no tools. The API verifies the selected quote against its source and rechecks current membership, ownership and active version before returning it. Unsupported answers produce no_evidence. Exact text matching establishes provenance only. Review the context before relying on its relevance. Use [Research](research-conversations.md) for saved threads and evidence briefs.

## API

All routes use /api/v1/documents and require workspace_id, a session and active workspace membership. Owners alone can view their documents. Workspace permission checks are independent of the application's platform role.

| Route | Behavior |
|---|---|
| GET /capabilities | Environment, formats, byte limit and available research modes |
| POST collection | documents.create. Send raw bytes with X-Document-Name percent-encoded and the matching text/plain, text/markdown, text/csv or application/pdf media type. To replace, also supply document_id and expected_version as query parameters. Requires documents.manage and returns 409 for stale revisions. |
| GET collection | documents.read. Lists active metadata in batches of 25 with optional offset |
| GET or PATCH /{id} | Read metadata or change title, publisher, category and tags with documents.manage |
| GET /{id}/versions | Metadata for owner-visible revisions in descending order |
| GET /{id}/chunks | Preview using optional version number and offset. Defaults to current version. |
| POST /search | documents.read and documents.search. Send query up to 160 characters. Returns up to 25 excerpts containing all terms. |
| POST /{id}/reindex | documents.read and documents.reindex. Generate and persist vectors for the active version. |
| POST /semantic-search | Read and search permissions. Send query up to 500 characters. |
| POST /ask | Read and search permissions. Send query and optional semantic boolean. Returns source-linked quote or no_evidence. |

## Verification

The standard test runner uses a temporary database. For a machine with pgvector and the existing local Llama tag, run the focused check below. The check starts and stops its own isolated database and loopback Ollama service. It does not configure the application's database. For the full suite add --research to scripts/check_local.py.

```sh
.venv/bin/python scripts/check_research.py
```

See [retrieval evaluation](document-indexing.md#reproducible-evaluation) for measured synthetic checks. DOCX, OCR, retention and deletion workflows, sharing and broader relevance evaluation remain open.

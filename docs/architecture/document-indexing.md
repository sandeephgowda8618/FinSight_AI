# Background indexing, hybrid retrieval and evidence checks

This is the local document research component in [phase 2](../requirements/component-phases.md). Apply the 29 numbered migrations. Follow [library setup](text-library.md) for the optional pgvector script and local Ollama settings. Use the same database, environment, model tag and loopback origin for the API and worker. Keep production uploads and local inference disabled.

## Operator walkthrough

1. Upload a synthetic, supported document through Documents. Keyword matching works as soon as extraction commits. The upload cap, parser limits and 1,024 excerpt limit still apply. Use a TXT file with 35 short sections separated by form feeds for a multi-batch example.
2. Start the worker from the repository root in a separate shell with the same application configuration.

   ```sh
   . .venv/bin/activate
   cd apps/api
   python -m app.operations --watch
   ```

3. Select Index for semantic search. Progress is displayed per version and refreshed while work is pending. If queued work does not move, check the worker and its database connection. You can leave the page and reopen it. Without --watch the worker drains work that is currently eligible and exits.
4. Cancel while a batch is running to discard unpublished work. Retry indexing starts a fresh job on the current version. Use Rebuild semantic index after changing models. An embedding failure never removes the text or the previous complete embeddings.
5. In Find evidence, choose a file format or a document from the current library page. Search all private documents by leaving the document filter at its default. Hybrid blends term matches with vector neighbors. Inspect the separate rank contributions. In Research, use Inspect source to verify a quote in its original excerpt. A replaced source becomes unavailable upon revalidation.

## Job guarantees and failure handling

The API creates an execution and a PostgreSQL background job for the owner, workspace and active version. A partial unique index prevents concurrent queued jobs for a version. The worker claims one batch using FOR UPDATE SKIP LOCKED. A running lease expires after three minutes. The lease timestamp must still match when the worker writes results. Cancellation or a newer claim prevents an older result from committing.

At most four excerpts enter a local embedding request, with a 45-second provider timeout. Database locks are released during inference. The worker checks permissions, active ownership, version and vector storage before reading and before committing. The model fingerprint includes the origin, tag, digest and chunking policy. Changing it between batches fails the build. The first successful batch establishes dimensions and creates the document index job. Until then status lives on the background job.

Unpublished vectors use document_embedding_stage, a job-scoped PostgreSQL table outside retrieval queries. No document text is copied into job payloads. The last batch validates the count, upserts every vector, removes staging rows and marks completion in one transaction. This keeps interrupted builds invisible. Failed and cancelled builds clear staging. Previously published versions remain stored under the existing retention policy. Search joins active, authorized versions only.

Transient provider errors retry after 30 seconds, up to three failures including abandoned leases. Permission loss, version or model changes and unexpected indexing errors stop the build. Error codes omit source text and prompts. A cancelled in-flight HTTP call can finish before discard. The worker also services diagnostics and schedules, so a slow model can delay the next poll. Multiple worker processes can claim separate jobs.

## API additions

Use the existing session and workspace_id under /api/v1/documents. Indexing requires documents.read and documents.reindex. Search and source inspection require documents.read and documents.search.

| Request | Behavior |
| --- | --- |
| POST /{id}/reindex?background=true | Queue the active version and return job_id and status. Requests without background remain synchronous for up to 32 excerpts and automatically queue longer inputs |
| GET /{id}/index-jobs | Last ten jobs for this owner and document. Includes version, state, progress, error code and timestamps |
| POST /{id}/index-jobs/{job_id}/cancel | Cancel pending work or return the existing terminal state |
| POST /{id}/retry-processing?job_id=… | Start over after failure or cancellation on the same active version |
| POST /hybrid-search | Query with optional document_id and mime_type. Return up to five ranked excerpts |
| GET /{id}/chunks/{chunk_id} | Read the exact currently authorized excerpt or return 404 |

Keyword, semantic and model selection requests also accept document_id and mime_type. Set hybrid to true on questions or conversation messages. Hybrid uses reciprocal rank fusion with a constant of 60 and up to 25 candidates from each channel. Each contribution is 1 / (60 + one-based rank). Conversations retain at most one passage per document. Hybrid requires a configured semantic service. A document without vectors can still appear through the keyword channel. No relevance probability is implied.

Quote spans use Unicode character offsets in extracted text, zero-based and end-exclusive on the API. The UI and text reports use one-based inclusive positions. Model-selected quotes must have one unambiguous exact occurrence. Boundary checks catch partial words and common truncated numeric tokens. A verbatim quote can still omit relevant context or fail to answer the question.

## Reproducible evaluation

Run `.venv/bin/python scripts/check_research.py` on an isolated pgvector-capable PostgreSQL installation with an existing local llama3.1:latest model. The script creates a disposable database and private Ollama listener. The standard local runner covers keyword and permission behavior without pgvector.

| Fixture | Observed local result on 2026-12-21 |
| --- | --- |
| Six known keyword targets, one per document with a distractor page | 6 of 6 correct documents, pages and texts at rank 1. Two absent terms returned no hits |
| 35 synthetic pages, 9 real embedding batches, target pages 2, 17, 26 and 35 | Hybrid ranks 1, 1, 1, 1. Recall at 5 and mean reciprocal rank at 5 both 1.0 |
| 37 excerpts with controlled vectors and real PostgreSQL vector storage | No partial search records. Cancellation and model drift discarded staging. Prior 37 published vectors survived |
| 1,024 synthetic pages and one over-limit upload | Last page retrievable by keyword. Over-limit input rejected |

These checks use synthetic text and distinctive query terms. They do not estimate general relevance, financial correctness or production throughput. The 1,024-page boundary check exercises keyword indexing only. Evaluate broader labeled examples, ambiguous questions, phrasing changes and real-world formats before making a quality claim.

# Analyst collections and calculations

Apply migrations through 0029. Use the [private library](text-library.md) and [synthetic daily prices](market-watchlists.md). The workflow runs locally. No external connector or order submission is involved.

## Reproduce the workflow

1. Upload two sample documents that mention margin. In **Manage document**, set a publisher, category and comma-separated tags. Save the details. Search by keyword and tag to check that the intended document matches.
2. In Research, open **Manage collections**. Choose one document, enter a name and save. Start a conversation. Check the selected evidence collection before sending a question about margin. The optional tag narrows it further. Inspect a quote and its highlighted source.
3. Open **Market calculations**. Choose the comparison template for that response, DEMOA and Price return. Use 5 and 6 January 2026. The two synthetic closes are 100 and 105.25 USD. Expect 5.25%. Closing price range gives 5.25 USD over the same dates.
4. Save a research report. The calculation, assumptions and quoted passages travel together. Feedback remains private to the thread. Replace a source and reopen the brief. Its old quotes should be unavailable. The stored numeric calculation stays tied to the original market snapshot.
5. Remove all members from the collection and regenerate the original question. An empty collection yields no evidence. Editing membership affects future retrieval. It does not revoke ownership or erase earlier evidence.

## Access and storage

A collection belongs to one user and workspace. It groups document IDs, so the active revision follows replacements. Collection membership cannot grant access. Every passage must also meet the owner, active version and indexed-document checks. Keyword, semantic and hybrid retrieval intersect the collection, document ID, tag and MIME filters before ranking. Model selection checks filtered sources again. Saved reports and conversation history check active versions and exact quotes again on read.

The built-in market-calculation-v1 template runs one calculation. The evidence-comparison-v1 template additionally checks a completed document response from the same active thread and attaches its current citations. The latter rejects stale, absent and cross-thread evidence. The user selects the tool and parameters. Neither the model nor document text can invoke tools or supply prices. The excerpts are context and do not establish a causal link to price changes.

Both tools require two distinct ordered observation dates from a reconciled synthetic snapshot. Price return is 100 × (last close / first close − 1) in percentage points. Closing price range is the highest minus the lowest close in USD, including both endpoints. Decimal outputs preserve the input range, first and last close, extrema, observation count, formula, units, version and snapshot ID. The UI rounds to six decimal places. Raw closes exclude fees and dividends. The report contains the stored decimal result.

Migration 0028 adds research_collections, research_collection_documents, tool_registry, workspace_tool_policies and tool_invocations. The registry includes only price-return and close-range. Workspace policies can disable them. Unknown, high-impact and non-read-only overrides are unavailable. No arbitrary SQL, code execution or model-directed routing is supported.

## HTTP contracts

Use a signed-in session and workspace_id under /api/v1.

- PATCH /documents/{id} takes title and optional publisher, document_type and tags. Up to 12 tags of 40 characters each. Tags are normalized to lowercase. Omitting an optional field preserves the stored value.
- GET /research/collections lists private collections. POST accepts name, optional description and documents (up to 100 unique document UUIDs). PATCH /research/collections/{id} replaces those fields and requires the exact updated_at from the latest read. Reload after a 409. Writes require documents.manage.
- Search and conversation prompts accept optional collection_id and tag. Regeneration retains these filters. Changing the form affects new questions only.
- GET /analysis/tools lists available calculations. POST /analysis/tools/{tool_code}/execute accepts conversation_id, reference (fresh UUID), symbol, start, end and optionally evidence_message_id. Repeat the same inputs and reference after an uncertain response. Reusing a reference for different inputs returns 409. Calculation messages cannot be regenerated through the model.
- Tool use requires documents.read, conversations.write, market.read, analysis.tools.read and analysis.tools.execute. Attaching evidence also requires conversations.read and documents.search. History and reports containing calculations require ongoing market and tool read access.
- POST /analysis/feedback accepts message_id, rating and an optional comment up to 1,000 characters. Each user has one current rating and comment per response. Changing the rating replaces prior feedback. Issue reports are private records and do not send external messages.

# Private research conversations and evidence briefs

Apply all 29 numbered migrations. In Documents, add two synthetic files with different statements about the same topic. Follow the [library setup](text-library.md) for optional semantic retrieval and local model selection. In Research, select the same workspace, start a conversation and ask about that topic. Check each quote against the named version and page or CSV row. Regenerate to compare attempts. Mark the result helpful or flag an issue.

Save a brief, reopen it and download the text. Archive the conversation and reopen the saved brief. Archiving removes the conversation from active history and retains messages and run records. It does not erase data. Replacing a document makes its old citations unavailable in history and subsequent exports. Previously downloaded files stay on the recipient's device.

## API

Use the signed-in session and workspace_id query parameter on every route under /api/v1. Conversations and reports are private to the owner within an active workspace. The caller needs the corresponding workspace permissions.

| Method and path | Behavior |
| --- | --- |
| POST /conversations | Create with title |
| GET /conversations | List active threads |
| GET /conversations/{id} | Read history and attempts with currently visible citations |
| PATCH /conversations/{id} | Rename with title |
| DELETE /conversations/{id} | Archive and cancel pending generation |
| POST /conversations/{id}/messages | Send query with optional semantic boolean and mode of excerpts (default) or model |
| POST /conversations/{id}/messages/{answer_id}/regenerate | Retry a previous question and retain the earlier attempt |
| POST /conversations/{id}/generation/stop | Mark pending generation cancelled |
| POST /analysis/feedback | Send message_id, an optional comment and a rating of helpful, unhelpful or report_issue |
| POST /reports | Save title and conversation_id. Returns 422 if there is no current evidence |
| GET /reports and GET /reports/{id} | List and open saved briefs |
| POST /reports/{id}/exports | Download [text, printable HTML, CSV or JSON](report-controls.md) |

Generation and regeneration return newline-delimited JSON. Read started, then zero or more citation events, then completed, failed or cancelled. Refresh history after interruption to check the stored result. Only one generation can run per conversation. Stop prevents acceptance of further results. An in-flight local model call may finish before the stream closes.

Retrieval ranks the best passage per eligible document and considers up to four documents. The optional model uses limited previous-question context to select exact quotes. The stream delivers verified passages, without token streaming or narrative synthesis. A matching quote can still be irrelevant. Use Inspect source to open the authorized passage with a highlighted quote. [Hybrid search](document-indexing.md) combines keyword and semantic rankings. Check relevance before relying on an answer.

See [analyst workflows](analyst.md) for collection filters and calculations. Briefs capture questions with evidence or calculations from the latest completed attempt per question. Downloads recheck source visibility. Server PDF rendering, report sharing, retention schedules and production model activation remain open. Privacy export and deletion require operator review. A brief download is separate from a privacy request.

BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS chunk_embeddings (
    chunk_embedding_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_chunk_id UUID NOT NULL REFERENCES document_chunks(document_chunk_id) ON DELETE CASCADE,
    knowledge_index_id UUID NOT NULL REFERENCES knowledge_indexes(knowledge_index_id) ON DELETE CASCADE,
    embedding vector NOT NULL,
    embedding_dimension INTEGER NOT NULL CHECK (embedding_dimension > 0),
    embedding_model_key VARCHAR(160) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_chunk_id, knowledge_index_id),
    CHECK (vector_dims(embedding) = embedding_dimension)
);
-- For performant ANN search, create an HNSW index whose vector dimension matches the configured index.
-- Example for a 768-dimensional index: CREATE INDEX ... USING hnsw ((embedding::vector(768)) vector_cosine_ops);

COMMIT;

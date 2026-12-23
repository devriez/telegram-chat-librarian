-- Keep existing embeddings while allowing rows for models of other dimensions.
ALTER TABLE message_embeddings ALTER COLUMN embedding TYPE vector;

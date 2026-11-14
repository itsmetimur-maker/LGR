-- v0.4: provenance and bibliographic metadata for external knowledge sources
ALTER TABLE kb_docs ADD COLUMN source_type TEXT NOT NULL DEFAULT 'document';
ALTER TABLE kb_docs ADD COLUMN author TEXT NOT NULL DEFAULT '';
ALTER TABLE kb_docs ADD COLUMN year TEXT NOT NULL DEFAULT '';
ALTER TABLE kb_docs ADD COLUMN url TEXT NOT NULL DEFAULT '';
ALTER TABLE kb_docs ADD COLUMN notes TEXT NOT NULL DEFAULT '';

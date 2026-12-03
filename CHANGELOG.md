# Changelog

## 0.1.0

- Register the `odps` SQLGlot dialect for MaxCompute.
- Parse and generate supported MaxCompute queries, DDL, and DML, including partition writes and shared-source multi-inserts.
- Classify standalone statements and submitted SQL scripts. Keep ordered `SET` configuration in the script AST.

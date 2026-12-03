# Changelog

## 0.2.0

- Preserve generated columns, bounded string types, object tables, and managed Iceberg table definitions.
- Parse Iceberg partition changes, table options, snapshot references, and nested column changes in `ALTER TABLE`.
- Preserve typed script variables, `IF` branches, `BEGIN ... END` blocks, and SQL function bodies.
- Preserve optimizer hints, colon-qualified function names, and expressions in `CLUSTER BY`.

## 0.1.0

- Register the `odps` SQLGlot dialect for MaxCompute.
- Parse and generate supported MaxCompute queries, DDL, and DML, including partition writes and shared-source multi-inserts.
- Classify standalone statements and submitted SQL scripts. Keep ordered `SET` configuration in the script AST.

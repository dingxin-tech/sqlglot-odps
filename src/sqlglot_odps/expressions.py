from sqlglot import exp


class OdpsCreate(exp.Create):
    arg_types = {
        **exp.Create.arg_types,
        "native_definition": False,
        "secure": False,
        "return_variable": False,
        "model_version": False,
        "model_input": False,
        "schedule": False,
        "task_properties": False,
        "task_comment": False,
        "task_condition": False,
        "index_properties": False,
    }


class DescribeModel(exp.Describe):
    arg_types = {**exp.Describe.arg_types, "version": False}


class IcebergConnection(exp.Property):
    arg_types = {"this": True}


class TableOptions(exp.Property):
    arg_types = {"expressions": True, "kind": False}


class ExternalTableResource(exp.Property):
    arg_types = {"this": True}


class TableShards(exp.Property):
    arg_types = {"this": True, "lifecycle": False}


class ViewResources(exp.Property):
    arg_types = {"expressions": True}


class DisableViewRewrite(exp.Property):
    arg_types = {}


class PartitionProperties(exp.Property):
    arg_types = {"expressions": True}


class PartitionFields(exp.Expression):
    arg_types = {"kind": True, "expressions": True, "replacement": False}


class ChangeColumns(exp.Expression):
    arg_types = {"expressions": True}


class DropOptions(exp.Expression):
    arg_types = {"expressions": True}


class CompoundStatement(exp.Expression):
    arg_types = {"expressions": False}


class VariableDeclaration(exp.Expression):
    arg_types = {
        "this": True,
        "kind": False,
        "expression": False,
        "default": False,
        "comment": False,
    }


class RebuildIndex(exp.Expression):
    arg_types = {"this": False, "kind": False, "auto": False}


class SnapshotReference(exp.Expression):
    arg_types = {
        "this": True,
        "kind": True,
        "action": True,
        "exists": False,
        "version": False,
        "retain_days": False,
        "min_snapshots": False,
        "snapshot_days": False,
    }

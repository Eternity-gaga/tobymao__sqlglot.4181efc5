from sqlglot import exp
from sqlglot.helper import ensure_list, subclasses
from sqlglot.optimizer.scope import Scope, traverse_scope
from sqlglot.schema import ensure_schema


def annotate_types(expression, schema=None, annotators=None, coerces_to=None):
    """
    Recursively infer & annotate types in an expression syntax tree against a schema.
    Assumes that we've already executed the optimizer's qualify_columns step.

    Example:
        >>> import sqlglot
        >>> schema = {"y": {"cola": "SMALLINT"}}
        >>> sql = "SELECT x.cola + 2.5 AS cola FROM (SELECT y.cola AS cola FROM y AS y) AS x"
        >>> annotated_expr = annotate_types(sqlglot.parse_one(sql), schema=schema)
        >>> annotated_expr.expressions[0].type.this  # Get the type of "x.cola + 2.5 AS cola"
        <Type.DOUBLE: 'DOUBLE'>

    Args:
        expression (sqlglot.Expression): Expression to annotate.
        schema (dict|sqlglot.optimizer.Schema): Database schema.
        annotators (dict): Maps expression type to corresponding annotation function.
        coerces_to (dict): Maps expression type to set of types that it can be coerced into.
    Returns:
        sqlglot.Expression: expression annotated with types
    """

    schema = ensure_schema(schema)

    return TypeAnnotator(schema, annotators, coerces_to).annotate(expression)


class TypeAnnotator:
    # ... (keep existing class variables unchanged)

    def __init__(self, schema=None, annotators=None, coerces_to=None):
        self.schema = schema or {}
        self.annotators = {**self.ANNOTATORS, **(annotators or {})}
        self.coerces_to = {**self.COERCES_TO, **(coerces_to or {})}

    def annotate(self, expression):
        if isinstance(expression, self.TRAVERSABLES):
            for scope in traverse_scope(expression):
                for select in scope.selects:
                    self._maybe_annotate(select)
                for column in scope.columns:
                    if column.table in scope.sources:
                        column_type = self.schema.get_column_type(column)
                        if column_type:
                            self._annotate_with_type(column, column_type)
        else:
            self._maybe_annotate(expression)
        return expression

    def _maybe_annotate(self, expression):
        if not hasattr(expression, 'type'):
            annotator = self.annotators.get(expression.__class__)
            if annotator:
                annotator(self, expression)
            self._annotate_args(expression)

    def _annotate_args(self, expression):
        for value in expression.args.values():
            for expr in ensure_list(value):
                if isinstance(expr, exp.Expression):
                    self._maybe_annotate(expr)

    def _maybe_coerce(self, type1, type2):
        if type1 == type2:
            return True
        return type2 in self.coerces_to.get(type1, set())

    def _annotate_binary(self, expression):
        left = expression.this
        right = expression.expression

        self._maybe_annotate(left)
        self._maybe_annotate(right)

        if hasattr(left, 'type') and hasattr(right, 'type'):
            if self._maybe_coerce(left.type.this, right.type.this):
                expression.type = right.type.copy()
            elif self._maybe_coerce(right.type.this, left.type.this):
                expression.type = left.type.copy()

    def _annotate_unary(self, expression):
        self._maybe_annotate(expression.this)
        if hasattr(expression.this, 'type'):
            expression.type = expression.this.type.copy()

    def _annotate_literal(self, expression):
        if expression.is_string:
            expression.type = exp.DataType.build("VARCHAR")
        elif expression.is_int:
            expression.type = exp.DataType.build("INT")
        elif expression.is_number:
            expression.type = exp.DataType.build("DOUBLE")
        elif expression.is_boolean:
            expression.type = exp.DataType.build("BOOLEAN")

    def _annotate_with_type(self, expression, target_type):
        if isinstance(target_type, exp.DataType):
            expression.type = target_type.copy()
        else:
            expression.type = exp.DataType.build(target_type)
        self._annotate_args(expression)

    def _annotate_by_args(self, expression, *args, promote=False):
        types = []
        for arg in args:
            for expr in ensure_list(expression.args.get(arg)):
                self._maybe_annotate(expr)
                if hasattr(expr, 'type'):
                    types.append(expr.type.this)

        if types:
            if promote:
                for i in range(len(types) - 1):
                    if not self._maybe_coerce(types[i], types[i + 1]):
                        types[i + 1] = types[i]
            expression.type = exp.DataType.build(types[-1] if types else exp.DataType.Type.UNKNOWN)

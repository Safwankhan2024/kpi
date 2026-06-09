from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any


class SafeKPIEvaluator:
    def evaluate(self, logic: dict[str, Any], values: dict[str, Any]) -> Decimal | None:
        if not logic:
            return None

        try:
            return self._evaluate_node(logic, values)
        except (InvalidOperation, KeyError, TypeError, ValueError, ZeroDivisionError):
            return None

    def _evaluate_node(self, node: dict[str, Any], values: dict[str, Any]) -> Decimal:
        operation = node.get("op")

        if operation == "const":
            return self._to_decimal(node["value"])

        if operation == "field":
            return self._to_decimal(values[node["name"]])

        if operation in {"add", "sum"}:
            operands = [self._evaluate_node(child, values) for child in node.get("operands", [])]
            return sum(operands, Decimal("0"))

        if operation in {"mul", "product"}:
            result = Decimal("1")
            for child in node.get("operands", []):
                result *= self._evaluate_node(child, values)
            return result

        if operation == "sub":
            return self._evaluate_node(node["left"], values) - self._evaluate_node(
                node["right"], values
            )

        if operation == "div":
            numerator = self._evaluate_node(node["left"], values)
            denominator = self._evaluate_node(node["right"], values)
            if denominator == 0:
                raise ZeroDivisionError("Division by zero is not allowed.")
            return numerator / denominator

        if operation == "avg":
            operands = [self._evaluate_node(child, values) for child in node.get("operands", [])]
            if not operands:
                raise ValueError("Average requires at least one operand.")
            return sum(operands, Decimal("0")) / Decimal(len(operands))

        if operation == "min":
            operands = [self._evaluate_node(child, values) for child in node.get("operands", [])]
            return min(operands)

        if operation == "max":
            operands = [self._evaluate_node(child, values) for child in node.get("operands", [])]
            return max(operands)

        raise ValueError(f"Unsupported operation: {operation}")

    @staticmethod
    def _to_decimal(value: Any) -> Decimal:
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))

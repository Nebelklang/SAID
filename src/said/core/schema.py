"""Small shared validator for the structural schemas bundled with SAID."""

import re


def validate_shape(value, rule, path, errors, *, definitions=None):
    if "$ref" in rule:
        rule = definitions[rule["$ref"].split("/")[-1]]
    if "oneOf" in rule and isinstance(value, dict):
        matches = sum(all(key in value for key in option["required"]) for option in rule["oneOf"])
        if matches != 1:
            errors.append(f"{path}: expected exactly one alternative")
    types = {"object": dict, "array": list, "string": str, "boolean": bool,
             "integer": int, "number": (int, float), "null": type(None)}
    expected = rule.get("type")
    if expected:
        choices = expected if isinstance(expected, list) else [expected]
        if not any(isinstance(value, types[t]) and not (isinstance(value, bool) and t in ("integer", "number")) for t in choices):
            errors.append(f"{path}: expected {' or '.join(choices)}")
            return
    if "enum" in rule and value not in rule["enum"]:
        errors.append(f"{path}: value is not permitted")
    if isinstance(value, dict):
        properties = rule.get("properties", {})
        for key in rule.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: required")
        for key, child in value.items():
            if "propertyNames" in rule:
                validate_shape(key, rule["propertyNames"], path + ".<key>", errors, definitions=definitions)
            child_rule = properties.get(key, rule.get("additionalProperties", {}))
            if child_rule is False:
                errors.append(f"{path}.{key}: unknown field")
            elif isinstance(child_rule, dict):
                validate_shape(child, child_rule, f"{path}.{key}", errors, definitions=definitions)
    elif isinstance(value, list):
        if len(value) < rule.get("minItems", 0):
            errors.append(f"{path}: too few items")
        if len(value) > rule.get("maxItems", len(value)):
            errors.append(f"{path}: too many items")
        for index, child in enumerate(value):
            validate_shape(child, rule.get("items", {}), f"{path}[{index}]", errors, definitions=definitions)
    elif isinstance(value, str):
        if (len(value) < rule.get("minLength", 0) or len(value) > rule.get("maxLength", len(value))
                or ("pattern" in rule and not re.fullmatch(rule["pattern"], value))):
            errors.append(f"{path}: invalid string")
    elif type(value) in (int, float):
        if not rule.get("minimum", value) <= value <= rule.get("maximum", value):
            errors.append(f"{path}: number out of range")

"""Small closed schemas for the journey-only tool gate."""

from ...domain import DomainError


def text_arg(description="", *, values=()):
    schema = {"type": "string", "minLength": 1, "maxLength": 128}
    if description:
        schema["description"] = description
    if values:
        schema["enum"] = list(values)
    return schema


def numeric(kind, low, high):
    return {"type": kind, "minimum": low, "maximum": high}


def operation(description, parameters=None, required=(), *, mode="read"):
    return {"description": description, "parameters": parameters or {}, "required": list(required),
            "mode": mode}


def validate(spec, args):
    fields = spec["parameters"]
    if (not isinstance(args, dict) or set(args) - fields.keys()
            or set(spec["required"]) - args.keys()):
        raise DomainError("invalid_args", "参数包含未声明字段或缺少必填字段。")
    for key, value in args.items():
        field = fields[key]
        kind = field["type"]
        if kind == "string":
            valid = (isinstance(value, str) and bool(value.strip())
                     and len(value) <= field["maxLength"]
                     and ("enum" not in field or value in field["enum"]))
        elif kind == "boolean":
            valid = type(value) is bool
        else:
            types = (int,) if kind == "integer" else (int, float)
            valid = type(value) in types and field["minimum"] <= value <= field["maximum"]
        if not valid:
            raise DomainError("invalid_args", f"参数 {key} 的类型或取值超出声明范围。")


BOOL = {"type": "boolean"}
ID = text_arg("从本次模拟服务返回的稳定编号。")
CITY = text_arg(values=("杭州", "宁波", "上海"))

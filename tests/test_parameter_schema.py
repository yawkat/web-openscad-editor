import json
import types

import model
from generate import json_for_script


def param(definition):
    return model.Parameter(definition, types.SimpleNamespace(name=definition["group"]))


def test_parameter_schema_maps_definitions():
    params = [
        param({"name": "Text", "group": "Label", "type": "string", "initial": "Bob",
               "caption": "Name on the plate"}),
        param({"name": "Base_size", "group": "Base", "type": "string", "initial": "32mm",
               "options": [{"name": "25 mm", "value": "25mm"}, {"name": "32 mm", "value": "32mm"}]}),
        param({"name": "width", "group": "Model", "type": "number", "initial": 60,
               "min": 10, "max": 140, "step": 0.5}),
        param({"name": "size", "group": "Model", "type": "number", "initial": [80, 50],
               "min": 1, "max": 200}),
        param({"name": "holes", "group": "Model", "type": "number", "initial": 4,
               "options": [{"name": 2, "value": 2}, {"name": 4, "value": 4}]}),
        param({"name": "lid.show", "group": "Lid", "type": "boolean", "initial": True}),
    ]

    schema = model.parameter_schema(params)

    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    props = schema["properties"]
    assert list(props) == ["Text", "Base_size", "width", "size", "holes", "lid.show"]
    assert props["Text"] == {
        "type": "string", "default": "Bob", "description": "Name on the plate",
        "x-group": "Label", "x-order": 0,
    }
    assert props["Base_size"] == {
        "type": "string",
        "oneOf": [{"const": "25mm", "title": "25 mm"}, {"const": "32mm", "title": "32 mm"}],
        "default": "32mm", "x-group": "Base", "x-order": 1,
    }
    assert props["width"] == {
        "type": "number", "minimum": 10, "maximum": 140, "x-step": 0.5,
        "default": 60, "x-group": "Model", "x-order": 2,
    }
    assert props["size"] == {
        "type": "array",
        "items": {"type": "number", "minimum": 1, "maximum": 200},
        "minItems": 2, "maxItems": 2,
        "default": [80, 50], "x-group": "Model", "x-order": 3,
    }
    assert props["holes"]["oneOf"] == [{"const": 2, "title": "2"}, {"const": 4, "title": "4"}]
    assert props["lid.show"] == {"type": "boolean", "default": True, "x-group": "Lid", "x-order": 5}


def test_json_for_script_cannot_end_the_script():
    value = {"caption": "</script><script>alert(1)</script> & more"}

    text = json_for_script(value)

    assert "<" not in text and ">" not in text and "&" not in text
    assert json.loads(text) == value


def test_cadquery_integers_and_exclusive_bounds():
    params = [
        param({"name": "count", "group": "Model", "type": "number", "initial": 3,
               "min": 0, "exclusive-min": True, "max": 10, "step": 1, "integer": True}),
        param({"name": "ratio", "group": "Model", "type": "number", "initial": 0.5,
               "min": 0, "max": 1, "exclusive-max": True}),
    ]

    props = model.parameter_schema(params)["properties"]

    assert props["count"]["type"] == "integer"
    assert props["count"]["exclusiveMinimum"] == 0 and "minimum" not in props["count"]
    assert props["count"]["maximum"] == 10
    assert props["ratio"]["type"] == "number"
    assert props["ratio"]["minimum"] == 0
    assert props["ratio"]["exclusiveMaximum"] == 1 and "maximum" not in props["ratio"]


def test_default_values_match_the_editor():
    assert model.default_value({"type": "boolean", "initial": 1}) is True
    assert model.default_value({"type": "string", "initial": 'say "hi" \\ </script>'}) == 'say "hi" \\ </script>'
    assert model.default_value({"type": "number", "initial": [1, 2]}) == [1, 2]

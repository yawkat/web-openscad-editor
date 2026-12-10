import fnmatch
import hashlib
import typing
import abc
import os
import pydantic

import config_generated

ParamSet = typing.Sequence[typing.Mapping[str, typing.Any]]

class ParamsLoader(abc.ABC):
    @abc.abstractmethod
    def load_json(self, declared_path: str) -> ParamSet:
        pass

    @abc.abstractmethod
    def load_scad(self, declared_path: str) -> ParamSet:
        pass

    def load_cadquery(self, declared_path: str) -> ParamSet:
        """Parameters of a CadQuery model (see cadquery_schema.py)."""
        raise NotImplementedError("This loader does not support CadQuery models")

    def load_and_merge(self, config: config_generated.ModelItem) -> ParamSet:
        combined = []

        def add(param, origin):
            param = dict(param)
            # if a parameter exists twice, drop the first one, but keep that default value.
            for i, existing in enumerate(combined):
                if existing["name"] == param["name"]:
                    combined.pop(i)
                    param["initial"] = existing["initial"]
                    break
            param["origin"] = origin
            combined.append(param)
        def add_all(params, origin):
            for p in params:
                add(p, origin)

        if model_runtime(config) == config_generated.Runtime.cadquery:
            if config.additional_params or config.additional_params_scad:
                raise RuntimeError(
                    f"additional-params and additional-params-scad are not supported for CadQuery models ('{config.file}'). "
                    "Share parameters by importing a common Pydantic model instead."
                )
            add_all(self.load_cadquery(config.file), "own")
        else:
            add_all(self.load_scad(config.file), "own")
        for path in config.additional_params:
            add_all(self.load_json(path), "additional")
        for path in config.additional_params_scad:
            add_all(self.load_scad(path), "additional")

        return combined

def model_runtime(config: config_generated.ModelConfig) -> config_generated.Runtime:
    runtime = config.runtime
    if runtime is None:
        return config_generated.Runtime.openscad
    runtime = config_generated.Runtime(runtime)
    if runtime.value is None:
        return config_generated.Runtime.openscad
    return runtime


class Parameter:
    def __init__(self, definition: typing.Mapping[str, typing.Any], group: "GroupInfo"):
        self.definition = definition
        self.group = group
        self.metadata = config_generated.ParamMetadata()

    @property
    def name(self):
        return self.definition["name"]


def default_value(definition: typing.Mapping[str, typing.Any]) -> typing.Any:
    """A parameter's default, as the editor uses it."""
    if definition["type"] == "boolean":
        return bool(definition["initial"])
    return definition["initial"]


def parameter_schema(params: typing.Sequence[Parameter]) -> dict:
    """JSON Schema of a model's parameters, for the scripting API.

    The properties are keyed by the names that the API takes (dotted for
    nested CadQuery parameters), in sidebar order. Ranges become
    ``minimum``/``maximum`` (exclusive, and ``integer``, where a CadQuery
    model says so); the step is only an annotation (``x-step``),
    since OpenSCAD accepts values between steps and ``multipleOf`` is
    unreliable for fractions. ``x-group`` names the tab and ``x-order`` is
    the position, for names that JavaScript would reorder (e.g. "1").
    """
    properties: dict[str, typing.Any] = {}
    for order, param in enumerate(params):
        definition = param.definition
        initial = definition["initial"]
        value_schema: dict[str, typing.Any] = {}
        kind = definition["type"]
        is_vector = kind == "number" and isinstance(initial, list)
        value_schema["type"] = kind if kind in ("number", "string", "boolean") else "string"
        if kind == "number" and definition.get("integer"):
            # Only CadQuery models know that a number must be whole
            value_schema["type"] = "integer"
        if "options" in definition:
            value_schema["oneOf"] = [
                {"const": option["value"], "title": str(option["name"])}
                for option in definition["options"]
            ]
        if "min" in definition:
            key = "exclusiveMinimum" if definition.get("exclusive-min") else "minimum"
            value_schema[key] = definition["min"]
        if "max" in definition:
            key = "exclusiveMaximum" if definition.get("exclusive-max") else "maximum"
            value_schema[key] = definition["max"]
        if "step" in definition:
            value_schema["x-step"] = definition["step"]

        if is_vector:
            prop = {
                "type": "array",
                "items": value_schema,
                "minItems": len(initial),
                "maxItems": len(initial),
            }
        else:
            prop = value_schema
        prop["default"] = default_value(definition)
        if definition.get("caption"):
            prop["description"] = definition["caption"]
        prop["x-group"] = param.group.name
        prop["x-order"] = order
        properties[param.name] = prop
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }

def extend_merge[T: pydantic.BaseModel](base_t: T, add_t: T) -> T:
    def merge_value(base, add):
        if base is None:
            return add
        if add is None:
            return base
        if isinstance(base, list):
            return base + add
        if isinstance(base, dict):
            return merge_dict(base, add)
        return add

    def merge_dict(base, add):
        result = {}
        for key, value in base.items():
            if key in add:
                result[key] = merge_value(value, add[key])
            else:
                result[key] = value
        for key, value in add.items():
            if key not in base:
                result[key] = value
        return result

    return add_t.model_validate(merge_dict(base_t.model_dump(by_alias=True), add_t.model_dump(by_alias=True)))


class ScadContext:
    def __init__(
            self,
            config: config_generated.ModelItem,
            loader: ParamsLoader,
    ):
        self.config = config
        self.html_file = self.name() + ".html"
        self.link = self.html_file
        self.relative: str = ""  # Set later in main()
        self.worker_script_name: str = ""  # Set later in main()
        self.script_urls: typing.List[str] = []  # Set later in main()

        definitions = loader.load_and_merge(config)
        groups = {}
        self.params = [
            Parameter(
                definition,
                groups.setdefault(definition["group"], GroupInfo(self, definition["group"]))
            ) for definition in definitions]
        for key, meta in config.param_metadata.items():
            any_match = False
            for candidate in self.params:
                if fnmatch.fnmatch(candidate.name, key):
                    candidate.metadata = extend_merge(candidate.metadata, meta)
                    any_match = True
            if not any_match and meta.require_present:
                raise RuntimeError(f"Parameter metadata '{key}' not found in scad files for '{self.config.file}'. If this is intentional, add require_present=false to the metadata.")

    def name(self):
        return os.path.splitext(os.path.basename(self.config.file))[0]

    def parameter_schema(self) -> dict:
        return parameter_schema(self.params)

    def default_customization(self) -> dict:
        return {param.name: default_value(param.definition) for param in self.params}

    @property
    def runtime(self) -> config_generated.Runtime:
        return model_runtime(self.config)

    def group(self, name: str) -> "GroupInfo":
        return GroupInfo(self, name)

class GroupInfo:
    def __init__(self, context: ScadContext, name: str):
        self.name = name
        self.config = context.config.tab_metadata.get(name, config_generated.TabMetadata())
        self.id = hashlib.sha256(name.encode("utf-8")).hexdigest()

    def __eq__(self, other):
        return self.name == other.name

def flatten_model_configs(config: config_generated.WebOpenscadEditorConfiguration) -> typing.List[config_generated.ModelItem]:
    templates = {}

    def apply_template[T: config_generated.ModelConfig](cfg: T) -> T:
        merged = cfg
        for tpl_name in reversed(cfg.template):
            template = templates.get(tpl_name)
            if template is None:
                if tpl_name == "default":
                    continue
                raise RuntimeError(f"Template '{tpl_name}' not found (did you declare them in the right order?)")
            merged = extend_merge(template, merged)
        return merged

    for name, cfg in config.model_template.items():
        if name == "default" and len(templates) != 0:
            raise RuntimeError("Default template must be declared first (or not at all)")
        templates[name] = apply_template(cfg)
    return [apply_template(cfg) for cfg in config.model]

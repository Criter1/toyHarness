"""Fixed wire schemas; loading changes conversation/state, never the cached prefix."""

import copy
import hashlib
import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator


def schema(name, description, properties, required=()):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": list(required),
                "additionalProperties": False,
            },
        },
    }


STRING = {"type": "string"}
META_TOOLS = [
    schema(
        "search_tools",
        "Find available coding tools by name or task; returns short metadata.",
        {"query": STRING},
        ["query"],
    ),
    schema(
        "load_tool",
        "Load a tool's versioned schema before invoking it.",
        {"name": STRING},
        ["name"],
    ),
    schema(
        "invoke_tool",
        "Invoke a loaded tool with arguments matching its loaded schema.",
        {"name": STRING, "arguments": {"type": "object"}},
        ["name", "arguments"],
    ),
]
SKILL_TOOLS = [
    schema(
        "search_skills",
        "Find concise coding workflows by task or name.",
        {"query": STRING},
        ["query"],
    ),
    schema(
        "load_skill",
        "Load a workflow and its required tool schemas into this conversation.",
        {"name": STRING},
        ["name"],
    ),
]
BASH = schema(
    "bash", "Execute a shell command in the task repository.", {"command": STRING}, ["command"]
)


def version(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def error(code, message):
    return {"isError": True, "error": {"code": code, "message": message, "retryable": False}}


class ToolRegistry:
    def __init__(self, config, sandbox, emit=None):
        self.config, self.sandbox = config, sandbox
        self.subagent_manager = None
        self.metadata_limit = min(config.tools.max_output_bytes, 16384)
        self.emit = emit or (lambda event: None)
        self.catalog = {"bash": BASH["function"]}
        if config.features.pi_tools:
            entries = json.loads(Path(config.tools.catalog_path).read_text())["tools"]
            if not isinstance(entries, list):
                raise ValueError("Tool catalog must contain a tools list")
            self.catalog = {}
            for entry in entries:
                self._validate_entry(entry, kind="tool")
                if entry["name"] in self.catalog:
                    raise ValueError(f"Duplicate tool: {entry['name']}")
                self.catalog[entry["name"]] = entry
        self.skills = {}
        if config.features.skills:
            for path in sorted(Path(config.tools.skills_dir).glob("*.json")):
                entry = json.loads(path.read_text())
                self._validate_entry(entry, kind="skill")
                if entry["name"] in self.skills:
                    raise ValueError(f"Duplicate skill: {entry['name']}")
                self.skills[entry["name"]] = entry
        for entry in self.catalog.values():
            self._check_metadata(self._tool_payload(entry))
        for entry in self.skills.values():
            self._check_metadata(self._skill_payload(entry))
        self.direct_tools = (
            {name for name in ("bash", "read", "edit", "write") if name in self.catalog}
            if config.features.dynamic_loading
            else set(self.catalog)
        )
        self.loaded_tools = set(self.direct_tools)
        self.loaded_skills = set()
        self._schemas = [
            {
                "type": "function",
                "function": {key: entry[key] for key in ("name", "description", "parameters")},
            }
            for name, entry in self.catalog.items()
            if name in self.direct_tools
        ]
        if config.features.dynamic_loading:
            self._schemas.extend(copy.deepcopy(META_TOOLS))
        if config.features.skills:
            self._schemas.extend(copy.deepcopy(SKILL_TOOLS))
        if config.features.subagents:
            from loola_agent.agent.subagents import SCHEMAS

            self._schemas.extend(copy.deepcopy(SCHEMAS))
        if config.features.strict_tool_calls:

            def close_declared_objects(value):
                if isinstance(value, dict):
                    if value.get("type") == "object" and "properties" in value:
                        value["additionalProperties"] = False
                    for item in value.values():
                        close_declared_objects(item)
                elif isinstance(value, list):
                    for item in value:
                        close_declared_objects(item)

            self._schemas = copy.deepcopy(self._schemas)
            for tool in self._schemas:
                function = tool["function"]
                if function["name"] == "invoke_tool":
                    function["description"] = (
                        "Invoke a loaded tool. Pass its arguments as a JSON-encoded object in arguments_json."
                    )
                    function["parameters"] = {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "enum": sorted(self.catalog)},
                            "arguments_json": {
                                "type": "string",
                                "description": "JSON-encoded object matching the loaded tool schema.",
                            },
                        },
                        "required": ["name", "arguments_json"],
                        "additionalProperties": False,
                    }
                elif function["name"] == "load_tool":
                    function["parameters"]["properties"]["name"]["enum"] = sorted(self.catalog)
                tool["function"]["strict"] = True
                close_declared_objects(tool["function"]["parameters"])
        self._validators = {
            entry["function"]["name"]: Draft202012Validator(entry["function"]["parameters"])
            for entry in self._schemas
        }
        self._tool_validators = {
            name: Draft202012Validator(entry["parameters"]) for name, entry in self.catalog.items()
        }

    @staticmethod
    def _validate_entry(entry, *, kind):
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid {kind} manifest: expected object")  # noqa: TRY004
        for key in ("name", "description"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise ValueError(f"Invalid {kind} manifest: {key} must be a nonempty string")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", entry["name"]):
            raise ValueError(f"Invalid {kind} manifest: unsupported name")
        if kind == "skill":
            if not isinstance(entry.get("instructions"), str):
                raise ValueError("Invalid skill manifest: instructions must be a string")
            required = entry.get("tools")
            if (
                not isinstance(required, list)
                or any(not isinstance(name, str) for name in required)
                or len(required) != len(set(required))
            ):
                raise ValueError("Invalid skill manifest: tools must be a list of unique names")
        else:
            parameters = entry.get("parameters")
            if not isinstance(parameters, dict) or parameters.get("type") != "object":
                raise ValueError("Invalid tool manifest: parameters must be an object schema")
            Draft202012Validator.check_schema(parameters)
            guidelines = entry.get("promptGuidelines", [])
            if not isinstance(guidelines, list) or any(not isinstance(g, str) for g in guidelines):
                raise ValueError("Invalid tool manifest: promptGuidelines must be strings")

    def _check_metadata(self, payload):
        if len(json.dumps(payload, ensure_ascii=False).encode()) > self.metadata_limit:
            raise ValueError(f"Tool/skill metadata exceeds {self.metadata_limit} byte limit")
        return payload

    @staticmethod
    def _tool_payload(entry):
        return {"tool": copy.deepcopy(entry), "version": version(entry)}

    def _skill_payload(self, entry):
        return {
            "skill": copy.deepcopy(entry),
            "version": version(entry),
            "loaded_tools": [
                self._tool_payload(self.catalog[n]) for n in entry["tools"] if n in self.catalog
            ],
            "unavailable_tools": [n for n in entry["tools"] if n not in self.catalog],
            "fallback": "Use bash for unavailable operations.",
        }

    @property
    def schemas(self):
        return copy.deepcopy(self._schemas)

    @property
    def system_instructions(self):
        parts = []
        if self.config.features.dynamic_loading:
            parts.append(
                "The core tools " + ", ".join(sorted(self.direct_tools)) + " are always available "
                "directly; call them by name without discovery or loading. For additional operations, "
                "use search_tools, load_tool, then invoke_tool. Loading never adds a new direct tool "
                "name to the wire schemas; invoke additional operations through invoke_tool."
            )
        if self.config.features.strict_tool_calls and self.config.features.dynamic_loading:
            parts.append(
                "For invoke_tool, supply name and arguments_json, a JSON-encoded object matching the loaded tool schema."
            )
        if self.config.features.skills:
            parts.append(
                "Use search_skills and load_skill for relevant coding workflows. "
                "Loaded skills and schemas can be reloaded after context eviction."
            )
        if self.config.features.pi_tools:
            parts.extend(
                g
                for n, t in self.catalog.items()
                if n in self.direct_tools
                for g in t.get("promptGuidelines", [])
            )
        return "\n".join(parts)

    def checkpoint(self):
        return {
            "tools": {n: version(self.catalog[n]) for n in sorted(self.loaded_tools)},
            "skills": {n: version(self.skills[n]) for n in sorted(self.loaded_skills)},
        }

    def restore(self, state):
        if not isinstance(state, dict) or set(state) != {"tools", "skills"}:
            raise ValueError("Invalid registry checkpoint envelope")
        if any(not isinstance(state[kind], dict) for kind in ("tools", "skills")):
            raise ValueError("Registry checkpoint state must contain version maps")
        for kind, catalog in (("tools", self.catalog), ("skills", self.skills)):
            for name, digest in state.get(kind, {}).items():
                if name not in catalog or version(catalog[name]) != digest:
                    raise ValueError(f"Checkpoint {kind} version mismatch: {name}")
        for name in state["skills"]:
            dependencies = set(self.skills[name]["tools"]) & self.catalog.keys()
            if not dependencies <= state["tools"].keys():
                raise ValueError(f"Checkpoint skill dependencies missing: {name}")
        if not self.direct_tools <= state["tools"].keys():
            raise ValueError("Checkpoint omits permanently available tools")
        self.loaded_tools = set(state.get("tools", {}))
        self.loaded_skills = set(state.get("skills", {}))

    def _normalize_wire(self, name, args):
        """Only normalize already-exposed wire capabilities; never expand the gate."""
        changes = []
        canonical = name.lower() if isinstance(name, str) else name
        if canonical in self._validators and canonical != name:
            changes.append({"field": "tool_name", "from": name, "to": canonical})
            name = canonical
        if name not in self._validators or not isinstance(args, dict):
            return name, args, changes, None
        args = copy.deepcopy(args)
        if name in {"read", "edit", "write"} and "file_path" in args:
            if "path" in args and args["path"] != args["file_path"]:
                return (
                    name,
                    args,
                    changes,
                    error(
                        "argument_conflict",
                        "Conflicting $.file_path and $.path values; provide one unambiguous path.",
                    ),
                )
            args["path"] = args.pop("file_path")
            changes.append({"field": "file_path", "to": "path"})
        if name == "read":
            for field in ("offset", "limit"):
                value = args.get(field)
                if (
                    isinstance(value, str)
                    and re.fullmatch(r"[1-9][0-9]*", value)
                    and len(value) <= 15
                ):
                    args[field] = int(value)
                    changes.append({"field": field, "from_type": "string", "to_type": "integer"})
        return name, args, changes, None

    def _invalid_arguments(self, validator, args, invalid):
        if not self.config.features.tool_compatibility:
            return error("invalid_arguments", invalid.message[:1000])
        schema = validator.schema
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        expected = ", ".join(
            f"{key}:{properties.get(key, {}).get('type', 'any')}" for key in required
        )
        field = "$" + "".join("." + str(part) for part in invalid.absolute_path)
        if invalid.validator == "required" and isinstance(args, dict):
            missing = next((key for key in required if key not in args), None)
            if missing:
                field += "." + missing
        types = ", ".join(
            f"{key}:{value.get('type', 'any')}" for key, value in list(properties.items())[:12]
        )
        message = f"Invalid field {field[:150]}. Required: {expected[:250] or 'none'}. Fields: {types[:350]}. {invalid.message[:300]}"
        return error("invalid_arguments", message[:1100])

    def _invoke_arguments(self, args):
        if not self.config.features.strict_tool_calls:
            return args["arguments"], None
        try:
            decoded = json.loads(args["arguments_json"])
        except (ValueError, TypeError, KeyError):
            return None, error(
                "invalid_arguments", "arguments_json must contain valid JSON encoding an object."
            )
        if not isinstance(decoded, dict):
            return None, error(
                "invalid_arguments",
                "arguments_json must encode an object, not a list, scalar or null.",
            )
        return decoded, None

    def is_mutating(self, name, args):
        if self.config.features.tool_compatibility:
            name, args, _, conflict = self._normalize_wire(name, args)
            if conflict:
                return False
        if name not in self._validators:
            return False
        if self.config.features.tool_compatibility or self.config.features.strict_tool_calls:
            if next(self._validators[name].iter_errors(args), None):
                return False
            if name == "invoke_tool":
                target = args["name"]
                decoded, invalid = self._invoke_arguments(args)
                if (
                    invalid
                    or target not in self.loaded_tools
                    or target not in self._tool_validators
                ):
                    return False
                if next(self._tool_validators[target].iter_errors(decoded), None):
                    return False
        if name == "invoke_tool":
            name = args.get("name") if isinstance(args, dict) else None
        return name in {"bash", "edit", "write"}

    def _search(self, catalog, query):
        terms = set(re.findall(r"\w+", query.lower()))
        ranked = []
        for name, entry in catalog.items():
            text = (name + " " + entry["description"]).lower()
            score = sum(term in text for term in terms)
            if score or not terms:
                ranked.append((-score, name, entry["description"].split(".")[0][:240]))
        results = []
        for _, name, description in sorted(ranked)[:10]:
            candidate = results + [{"name": name, "description": description}]
            # Account for the outer tools/skills response envelope as well.
            if (
                len(json.dumps({"skills": candidate}, ensure_ascii=False).encode())
                > self.metadata_limit
            ):
                break
            results = candidate
        return results

    def _load_tool(self, name):
        if name not in self.catalog:
            return error(
                "unknown_tool", "Unknown tool; use search_tools to discover available names."
            )
        self.loaded_tools.add(name)
        entry = self.catalog[name]
        self.emit({"type": "tool_loaded", "name": name, "version": version(entry)})
        return self._check_metadata(self._tool_payload(entry))

    def dispatch(self, name, args, remaining_seconds=None):
        if self.config.features.tool_compatibility:
            name, args, changes, conflict = self._normalize_wire(name, args)
            if conflict:
                self.emit(
                    {
                        "type": "tool_normalization_rejected",
                        "reason": "argument_conflict",
                        "name": name,
                    }
                )
                return conflict
        else:
            changes = []
        if name not in self._validators:
            if self.config.features.tool_compatibility:
                available = ", ".join(sorted(self._validators))
                hint = (
                    " For additional operations call load_tool then invoke_tool; loading does not expose a direct wire name."
                    if self.config.features.dynamic_loading
                    else ""
                )
                return error(
                    "unknown_tool",
                    ("Unknown wire tool. Available exact names: " + available + "." + hint)[:1100],
                )
            return error("unknown_tool", "Unknown wire tool. Use an exposed tool schema.")
        invalid = next(self._validators[name].iter_errors(args), None)
        if invalid:
            return self._invalid_arguments(self._validators[name], args, invalid)
        if changes:
            self.emit({"type": "tool_normalization", "name": name, "changes": changes})
        if name in {"spawn_agent", "agent_result"}:
            if self.subagent_manager is None:
                return error("subagents_unavailable", "Subagent manager is not initialized.")
            return self.subagent_manager.dispatch(name, args, remaining_seconds)
        if name == "search_tools":
            return {"tools": self._search(self.catalog, args["query"])}
        if name == "load_tool":
            return self._load_tool(args["name"])
        if name == "search_skills":
            return {"skills": self._search(self.skills, args["query"])}
        if name == "load_skill":
            entry = self.skills.get(args["name"])
            if entry is None:
                return error("unknown_skill", "Unknown skill; use search_skills.")
            available = [n for n in entry["tools"] if n in self.catalog]
            self.loaded_skills.add(entry["name"])
            self.emit({"type": "skill_loaded", "name": entry["name"], "version": version(entry)})
            for tool_name in available:
                self._load_tool(tool_name)
            return self._check_metadata(self._skill_payload(entry))
        if name == "invoke_tool":
            decoded, invalid = self._invoke_arguments(args)
            if invalid:
                return invalid
            name, args = args["name"], decoded
            if name not in self.catalog:
                return error("unknown_tool", "Unknown tool; use search_tools.")
            if name not in self.loaded_tools:
                return error("tool_not_loaded", f"Call load_tool with name={name!r} first.")
        invalid = next(self._tool_validators[name].iter_errors(args), None)
        if invalid:
            return self._invalid_arguments(self._tool_validators[name], args, invalid)
        if self.config.features.pi_tools:
            limits = {}
            if self.config.features.tool_output_truncation:
                limits = {
                    "max_output_bytes": self.config.tools.max_output_bytes,
                    "max_output_lines": self.config.tools.max_output_lines,
                }
            return self.sandbox.invoke_pi(name, args, remaining_seconds=remaining_seconds, **limits)
        return self.sandbox.execute(args["command"], remaining_seconds)

"""Native action definitions and validation for Legacy Guidance."""

import json
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class Destination:
    type: str
    name: Optional[str] = None


@dataclass(frozen=True)
class OrganizationPlan:
    original_instruction: str
    scope: str
    destinations: Tuple[Destination, ...]


ACTION_INSTRUCTIONS = """
Legacy has access to explicitly registered abilities.

Respond normally to ordinary conversation.

Use organize_memories when the user explicitly requests
organization of their memories into journals or archives.

Preserve the complete intended scope, including people,
places, objects, relationships, dates, themes, experiences,
conditions and exclusions.

Do not restrict memory organization to literal keywords.

Resolve references using available conversation context.
If a material reference cannot be resolved, ask for
clarification instead of invoking an action.

Do not invent destination names.

Do not invoke an organization action for deletion,
hypothetical requests or unsupported operations.

Never claim an action has completed unless execution
results confirm that it has completed.
""".strip()


ORGANIZE_MEMORIES_TOOL = {
    "type": "function",
    "function": {
        "name": "organize_memories",
        "description": (
            "Prepare an explicitly requested memory "
            "organization operation."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "scope": {
                    "type": "string",
                    "description": (
                        "Complete memory selection criteria, "
                        "including all conditions and exclusions."
                    )
                },
                "destinations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "type": {
                                "type": "string",
                                "enum": ["journal", "archive"]
                            },
                            "name": {
                                "type": "string",
                                "description": (
                                    "Requested name or empty "
                                    "when unspecified."
                                )
                            }
                        },
                        "required": ["type", "name"],
                        "additionalProperties": False
                    }
                }
            },
            "required": ["scope", "destinations"],
            "additionalProperties": False
        }
    }
}


ACTION_REGISTRY = {
    "organize_memories": ORGANIZE_MEMORIES_TOOL
}


def available_tools():
    """Return registered native model tools."""
    return list(ACTION_REGISTRY.values())


def parse_organization_plan(arguments, original_instruction):
    """Validate model arguments without executing an action."""

    if not isinstance(original_instruction, str):
        raise ValueError("Invalid original instruction.")

    if not original_instruction.strip():
        raise ValueError("Missing original instruction.")

    if isinstance(arguments, str):
        arguments = json.loads(arguments)

    if not isinstance(arguments, dict):
        raise ValueError("Expected an argument object.")

    if set(arguments) != {"scope", "destinations"}:
        raise ValueError("Unexpected argument fields.")

    scope = arguments["scope"]

    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("Missing memory selection scope.")

    raw_destinations = arguments["destinations"]

    if not isinstance(raw_destinations, list):
        raise ValueError("Invalid destination collection.")

    if not raw_destinations:
        raise ValueError("At least one destination is required.")

    destinations = []
    seen = set()

    for item in raw_destinations:

        if not isinstance(item, dict):
            raise ValueError("Invalid destination object.")

        if set(item) != {"type", "name"}:
            raise ValueError("Unexpected destination fields.")

        destination_type = item["type"]
        name = item["name"]

        if destination_type not in ("journal", "archive"):
            raise ValueError("Unsupported destination type.")

        if not isinstance(name, str):
            raise ValueError("Invalid destination name.")

        name = name.strip() or None

        key = (
            destination_type,
            name.casefold() if name else None
        )

        if key in seen:
            continue

        seen.add(key)

        destinations.append(
            Destination(
                type=destination_type,
                name=name
            )
        )

    return OrganizationPlan(
        original_instruction=original_instruction,
        scope=scope.strip(),
        destinations=tuple(destinations)
    )


def parse_action(function_name, arguments, original_instruction):
    """Dispatch only registered and supported action types."""

    if function_name not in ACTION_REGISTRY:
        raise ValueError("Unsupported action: " + function_name)

    if function_name == "organize_memories":
        return parse_organization_plan(
            arguments,
            original_instruction
        )

    raise ValueError("No validator registered for action.")

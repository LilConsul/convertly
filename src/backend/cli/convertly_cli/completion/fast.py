"""Answer a Tab from the cached catalog, before Click and the app are imported.

`answer` walks the words the way Click's completion does (`_resolve_context`,
`_resolve_incomplete`) and the way `DefaultGroup` and `ConvertCommand` parse them, using only
the catalog (`catalog.build`), format detection and the standard library. Whenever a case is not
certain it returns None, and the full Click path answers instead; the parity tests in
`tests/completion/test_fast.py` hold the two to the same output.
"""

from typing import TYPE_CHECKING, Any, cast

from convertly_cli.common.detection import detect_source
from convertly_cli.completion import cache
from convertly_cli.completion.words import SHELLS, Item, format_items, read_args
from convertly_core.formats import normalize_format

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

type Param = dict[str, Any]  # one entry of the catalog's `params` lists (`catalog._param`)

# What `DefaultGroup` runs for a bare FILE; repeated here because the app is too heavy to import
# on a Tab, and a test keeps the two equal.
DEFAULT_COMMAND = "convert"


class Unsure(Exception):  # noqa: N818 - a signal to fall back, not an error
    """The fast path cannot be sure of Click's answer; the full path must answer."""


class Scope:
    """The command being completed and what its words gave, like Click's resolved context.

    A plain class, not a dataclass: importing `dataclasses` costs ~70 ms of a Windows Tab.
    """

    def __init__(
        self, params: list[Param], subcommands: dict[str, Any] | None = None, *, root: bool = False
    ) -> None:
        self.params = params
        self.subcommands = subcommands  # set when completing a group's command name
        self.root = root  # the `convertly` group, which also offers paths
        self.given: set[str] = set()  # params given on the line
        self.values: dict[str, str] = {}  # argument name -> its (first) word
        self.repeated: set[str] = set()  # arguments given more than one word (`nargs=-1`)


def answer(instruction: str, env: Mapping[str, str]) -> str | None:
    """What Click would print for `instruction` (e.g. "bash_complete"), or None to let Click answer."""
    try:
        return _answer(instruction, env)
    except Exception:  # noqa: BLE001 - process boundary: any doubt means the full path answers
        return None


def _answer(instruction: str, env: Mapping[str, str]) -> str | None:
    shell, _, mode = instruction.partition("_")
    if mode != "complete" or shell not in SHELLS:
        return None
    data = cache.read(env)
    if data is None:
        return None
    args, incomplete = read_args(shell, env)
    try:
        items = _complete(data, args, incomplete)
    except Unsure:
        return None
    return format_items(shell, items)


def _complete(data: cache.Catalog, args: list[str], incomplete: str) -> list[Item]:
    # bash splits `--opt=value` at "=" (COMP_WORDBREAKS), so "=" can arrive as a word of its
    # own; other shells pass `--opt=val` whole and Click splits it. Both cases fall back.
    if incomplete == "=" or (incomplete.startswith("-") and "=" in incomplete):
        raise Unsure
    scope = _resolve(data, args)
    if scope.subcommands is not None:
        return _group_items(scope, incomplete)
    if incomplete.startswith("-"):
        return _option_names(scope, incomplete)
    param = _value_param(scope, args)
    if param is not None:
        return _values(data, scope, param, incomplete)
    return _option_names(scope, incomplete)


# --- Which command, and what its words gave --------------------------------------------------


def _flags(params: Iterable[Param]) -> dict[str, Param]:
    return {name: p for p in params for name in (*p["opts"], *p["secondary"])}


def _resolve(data: cache.Catalog, args: list[str]) -> Scope:
    """The scope Click resolves `args` to: the root group, a group, or a command with its words."""
    commands: dict[str, Any] = data["commands"]
    if not args:
        return Scope(data["group_params"], commands, root=True)
    first = args[0]
    if first in commands:
        name, rest = first, args[1:]
    elif first in _flags(data["group_params"]):
        raise Unsure  # a group option before the command
    else:
        name, rest = DEFAULT_COMMAND, args
    entry = commands[name]
    if "subcommands" in entry:
        if not rest:
            return Scope(entry["params"], entry["subcommands"])
        if rest[0] not in entry["subcommands"]:
            raise Unsure
        entry, rest = entry["subcommands"][rest[0]], rest[1:]
        if "subcommands" in entry:
            raise Unsure
    if name == DEFAULT_COMMAND:
        return _parse(_convert_params(data, entry["params"], rest), rest)
    return _parse(entry["params"], rest)


def _convert_params(data: cache.Catalog, params: list[Param], words: list[str]) -> list[Param]:
    """`convert`'s params, plus the converter's once FILE and `--to` name a pair (`ConvertCommand`).

    Several FILEs or `-r` make a batch, which `ConvertCommand` parses without converter options.
    """
    every = [*params, *(p for opts in data["converters"].values() for p in opts)]
    scan = _parse(every, words, lenient=True)
    if "files" in scan.repeated or "recursive" in scan.given:
        return params
    source = detect_source(scan.values.get("files"))
    target = scan.values.get("target")
    if source is None or target is None:
        return params
    try:
        converter = data["pairs"].get(source, {}).get(normalize_format(target))
    except ValueError:
        return params
    return params if converter is None else [*params, *data["converters"][converter]]


def _parse(params: list[Param], words: list[str], *, lenient: bool = False) -> Scope:
    """Walk `words` like Click's parser: which params were given, and the arguments' words.

    `lenient` only finds FILE and the target (the pre-scan); it skips what it does not know.
    """
    flags = _flags(params)
    arguments = [p for p in params if p["argument"]]
    scope = Scope(params)
    i = 0
    while i < len(words):
        word = words[i]
        i += 1
        if _is_option_like(word):
            i = _take_option(flags, scope, words, i, lenient=lenient)
        elif arguments:
            _take_argument(arguments, scope, word)
        elif not lenient:
            raise Unsure  # an extra word: Click's handling depends on the command
    if any(p["dims"] for p in params if p["name"] in scope.given):
        raise Unsure  # `join_dimensions` rejoins values the shell split
    return scope


def _take_argument(arguments: list[Param], scope: Scope, word: str) -> None:
    """Give `word` to the first argument still open; one with `nargs=-1` stays open for more."""
    argument = arguments[0]
    name = argument["name"]
    if argument["nargs"] != -1:
        arguments.pop(0)
    if name in scope.given:
        scope.repeated.add(name)
        return
    scope.given.add(name)
    scope.values[name] = word


def _take_option(
    flags: dict[str, Param], scope: Scope, words: list[str], i: int, *, lenient: bool
) -> int:
    """Record the option just read (`words[i - 1]`); return the index of the next word to read."""
    word = words[i - 1]
    if word == "--":
        raise Unsure
    name, eq, attached = word.partition("=") if word.startswith("--") else (word, "", "")
    param = flags.get(name)
    if param is None or param["nargs"] != 1:
        if lenient:
            return i
        raise Unsure  # an unknown option, or a short cluster like -tjpg
    if eq:
        if not param["value"]:
            raise Unsure
        scope.given.add(param["name"])
        scope.values[param["name"]] = attached
        return i
    if not param["value"]:
        scope.given.add(param["name"])
        return i
    if i < len(words) and not (param["optional"] and _is_option_like(words[i])):
        scope.given.add(param["name"])
        scope.values[param["name"]] = words[i]
        return i + 1
    if param["optional"]:
        scope.given.add(param["name"])  # `-t` alone: Click gives it its flag value
    # A required value is missing: Click's resilient parse drops the option, so it is not given.
    return i


def _is_option_like(word: str) -> bool:
    """Click's test: a prefix character and more; a bare "-" is a value."""
    return len(word) > 1 and word.startswith("-")


# --- What the word under the cursor completes to ----------------------------------------------


def _value_param(scope: Scope, args: list[str]) -> Param | None:
    """The option whose value is being typed, else the first argument still missing (Click's order)."""
    last = args[-1] if args else ""
    for p in scope.params:
        if not p["argument"] and p["value"] and last in p["opts"]:
            return p
    for p in scope.params:
        if p["argument"] and (p["nargs"] == -1 or p["name"] not in scope.given):
            return p
    return None


def _matching(
    values: Iterable[str], incomplete: str, helps: Mapping[str, str] | None = None
) -> list[Item]:
    """`values._matching`: sorted, unique, starting with the lowercased word."""
    typed = incomplete.lower()
    found = helps or {}
    return [Item(v, help=found.get(v)) for v in sorted(set(values)) if v.startswith(typed)]


# The value lists that are names from the catalog, matched like `values._matching`.
_NAMES: dict[str, Callable[[cache.Catalog], list[str]]] = {
    "formats": lambda data: list(data["format_names"]),
    "categories": lambda data: data["categories"],
    "converters": lambda data: data["converter_names"],
    "query": lambda data: [*data["format_names"], *data["categories"], *data["converter_names"]],
    "none": lambda _data: [],  # a value with Click's default completion: nothing to offer
}


def _values(data: cache.Catalog, scope: Scope, param: Param, incomplete: str) -> list[Item]:
    """The values `param` offers, as its `shell_complete` callback or Click type would."""
    kind = param["complete"]
    if kind == "targets":
        return _targets(data, scope, incomplete)
    if kind in {"file", "dir"}:
        return [Item(incomplete, kind)]
    if kind == "choices":
        return [Item(c) for c in param["choices"] if c.startswith(incomplete)]
    if kind not in _NAMES:
        raise Unsure
    items = _matching(_NAMES[kind](data), incomplete)
    return [*items, Item(incomplete, "file")] if kind == "query" else items


def _targets(data: cache.Catalog, scope: Scope, incomplete: str) -> list[Item]:
    """`values.targets`: what FILE can become, with the converter as help, or every target."""
    source = detect_source(scope.values.get("files"))
    if source is None:
        return _matching(data["all_targets"], incomplete)
    found = cast("dict[str, str]", data["targets"].get(source, {}))  # narrows Any for strict ty
    return _matching(found, incomplete, found)


def _option_names(scope: Scope, incomplete: str) -> list[Item]:
    """Click's `Command.shell_complete`: option names, except ones already given."""
    if not incomplete or incomplete[0].isalnum():
        return []  # Click offers option names only once the word starts with "-"
    return [
        Item(name, help=p["help"])
        for p in scope.params
        if not p["argument"] and not p["hidden"] and (p["multiple"] or p["name"] not in scope.given)
        for name in (*p["opts"], *p["secondary"])
        if name.startswith(incomplete)
    ]


def _group_items(scope: Scope, incomplete: str) -> list[Item]:
    """Click's `Group.shell_complete`, plus paths for the root (`DefaultGroup`)."""
    subcommands = scope.subcommands or {}
    items = [
        Item(name, help=entry["help"])
        for name, entry in subcommands.items()
        if name.startswith(incomplete) and not entry["hidden"]
    ]
    items.extend(_option_names(scope, incomplete))
    if scope.root and not incomplete.startswith("-"):
        items.append(Item(incomplete, "file"))
    return items

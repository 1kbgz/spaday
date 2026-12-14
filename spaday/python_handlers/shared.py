"""Single-event-loop, in-memory ownership and validation for mounted model methods."""

from copy import deepcopy
from inspect import Parameter, isawaitable, ismethod, signature
from typing import get_args, get_origin

from pydantic import BaseModel, ValidationError

_BOARD = "board"
_CONNECTED = f"{_BOARD}.connected"
_COMMANDS = "/command/"
_IDENTITY = "/identity"


class Conflict(Exception):
    """The client must review the current state before submitting another edit."""


class UnknownCommand(Exception):
    """The resource or method was not registered."""


class InvalidArguments(Exception):
    """Form fields do not match the mounted method."""


class Reject(Exception):
    """Reject a proposed edit with public messages for the named fields."""

    def __init__(self, message=None, /, **fields):
        self.issues = [{"path": [field], "code": "rejected", "message": text} for field, text in fields.items()]
        if message:
            self.issues.insert(0, {"path": [], "code": "rejected", "message": message})

    @classmethod
    def from_validation(cls, error, message, *, model, args):
        rejection = cls()
        for issue in error.errors(include_input=False, include_context=False, include_url=False):
            path, code = _public_path(issue["loc"], model, args), issue["type"]
            text = message(path, code) if message else "Invalid value."
            rejection.issues.append({"path": path, "code": code, "message": text})
        return rejection


def _check_key(key):
    if not isinstance(key, str) or not key or "." in key:
        raise ValueError("Resource keys must be nonempty strings without dots")


def _command_signature(handler):
    # Forms can only submit fields explicitly named by the handler.
    sig = signature(handler)
    fields = []
    for param in sig.parameters.values():
        if param.kind == Parameter.POSITIONAL_ONLY:
            raise TypeError(f"Command field {param.name!r} cannot be positional-only")
        if param.kind in (Parameter.POSITIONAL_OR_KEYWORD, Parameter.KEYWORD_ONLY):
            fields.append(param)
    return sig.replace(parameters=fields)


def _public_path(location, model, args):
    # Pydantic locations can include input values, e.g. dictionary keys.
    if not location:
        return []
    if location[0] in args:
        return [location[0]]
    if not isinstance(model, BaseModel) or location[0] not in deepcopy(model).snapshot():
        return []
    schema = type(model)
    path = []
    for part in location:
        if isinstance(schema, type) and issubclass(schema, BaseModel):
            fields = schema.model_fields
            field = next((field for name, field in fields.items() if part in (name, field.validation_alias) and not field.exclude), None)
            if field is None:
                break
            schema = field.annotation
        elif get_origin(schema) is list and isinstance(part, int) and get_args(schema):
            schema = get_args(schema)[0]
        elif isinstance(part, int) and (get_origin(schema) is tuple or isinstance(schema, type) and issubclass(schema, tuple)):
            path.append(part)
            break
        else:
            break
        path.append(part)
    return path


def _input(value):
    # Public serializers can omit fields, and nested model instances can skip validation.
    if isinstance(value, BaseModel):
        if type(value).__private_attributes__:
            raise TypeError("Shared Pydantic models cannot use PrivateAttr. Use a field excluded from snapshot() instead.")
        if type(value).__pydantic_root_model__:
            return _input(value.root)
        data = {}
        for name, field in type(value).model_fields.items():
            alias = field.validation_alias if type(value).model_config.get("validate_by_alias", True) else None
            key = name if alias is None else alias
            if not isinstance(key, str) or key in data:
                raise TypeError("Shared models require distinct, simple field aliases")
            if hasattr(value, name):
                data[key] = _input(getattr(value, name))
        if value.model_extra:
            if data.keys() & value.model_extra.keys():
                raise TypeError("Extra fields cannot overwrite a shared model's validation alias")
            data.update(_input(value.model_extra))
        return data
    if isinstance(value, dict):
        return {key: _input(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_input(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_input(item) for item in value)
    return value


class Shared:
    """Keep independent copies per authenticated owner and resource key.

    Methods edit a draft. Only snapshot() crosses the wire. After any async work,
    recheck the original session, permissions and revision before publishing.
    """

    def __init__(self, models, *, owner, write, relative=(), validate=None, message=None):
        for key, model in models.items():
            _check_key(key)
            if isinstance(model, BaseModel):
                _input(model)
        self._models = deepcopy(models)
        self.owner = owner
        self.write = write
        self._relative = relative
        self._validate = validate
        self._message = message
        self._records = {}

    def bind(self, mount, key):
        reference = mount.model(key, deepcopy(self._models[key]))
        mount._shared[key] = self
        return reference

    def snapshot(self, session, key):
        if key not in self._models:
            raise UnknownCommand("Unknown resource")
        model, revision = self._records.get((self.owner(session), key), (self._models[key], 0))
        return dict(deepcopy(model).snapshot(), revision=revision)

    def snapshots(self, session):
        """Return just the public, revisioned state for this session's owner."""
        return {key: self.snapshot(session, key) for key in self._models}

    async def apply(self, mount, handler, *, session, current, args, revision, guard=None):
        """Run a registered method and return the committed snapshot and private result.

        current() returns the live authenticated session. The optional synchronous
        guard() must return True at commit, e.g. while a booking ID is unused.
        """
        owner = self.owner(session)

        def authorize():
            if current() is not session or self.owner(session) != owner or self.write(session) is not True:
                raise PermissionError

        authorize()
        key = mount.command_key(handler)
        if key not in self._models or mount._shared.get(key, self) is not self:
            raise UnknownCommand("Unknown resource")
        record = self._records.get((owner, key))
        model, version = record or (self._models[key], 0)
        draft = deepcopy(model)
        try:
            callback = mount.resolve(handler, draft)
        except ValueError as error:
            raise UnknownCommand("Unknown handler") from error
        if not ismethod(callback):
            raise UnknownCommand("Expected a model method")
        if not isinstance(args, dict) or not all(isinstance(v, str) for v in args.values()):
            raise InvalidArguments("Invalid arguments")
        try:
            _command_signature(callback).bind(**args)
        except TypeError as error:
            raise InvalidArguments("Invalid arguments") from error
        if type(revision) is not int or (version != revision and callback.__func__ not in self._relative):
            raise Conflict

        def check():
            authorize()
            if self._records.get((owner, key)) is not record:
                raise Conflict

        try:
            result = callback(**args)
            if isawaitable(result):
                result = await result
                check()
            if isinstance(draft, BaseModel):
                draft = type(draft).model_validate(_input(draft))
            # Detach before yielding. The handler may still hold references to its draft.
            candidate = deepcopy(draft)
            if self._validate:
                validation = self._validate(deepcopy(candidate))
                if isawaitable(validation):
                    await validation
        except (ValidationError, Reject) as error:
            check()
            if isinstance(error, Reject):
                raise
            raise Reject.from_validation(error, self._message, model=model, args=args) from error

        check()
        snapshot = dict(deepcopy(candidate).snapshot(), revision=version + 1)
        if guard is not None and guard() is not True:
            raise Conflict
        self._records[owner, key] = (candidate, version + 1)
        return snapshot, result

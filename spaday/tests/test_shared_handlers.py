import asyncio
from types import SimpleNamespace
from typing import NamedTuple

import pytest
from pydantic import BaseModel, Field, PositiveInt, PrivateAttr, RootModel, model_validator

from spaday import element
from spaday.python_handlers import Conflict, InvalidArguments, Mount, Reject, Shared, UnknownCommand


class Notes:
    def __init__(self):
        self.lines = []

    def append(self, text):
        self.lines.append(text)
        return self.lines

    def snapshot(self):
        return {"lines": self.lines}


def editor(model, validate=None):
    notes = Shared({"note": model}, owner=lambda user: user.team, write=lambda user: user.editor, validate=validate)
    mount = Mount()
    note = notes.bind(mount, "note")
    panel = element("article", mount("button").on("click", note.append))
    mount.page(mount.resource(panel, key="note", source="board.note", commands="/edit/"))
    return notes, mount


def test_shared_methods_only_commit_validated_copies_for_one_owner():
    def validate(note):
        if "invalid" in note.lines:
            raise Reject(text="Choose another title.")
        note.lines.clear()

    notes, mount = editor(Notes(), validate)
    user = SimpleNamespace(team="a", editor=True)
    reader = SimpleNamespace(team="a", editor=False)
    other = SimpleNamespace(team="b", editor=True)

    def append(user, text, revision=0):
        return asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": text}, revision=revision))

    published, result = append(user, "first")
    result.append("second")
    assert published == {"lines": ["first"], "revision": 1}
    published["lines"].clear()
    with pytest.raises(PermissionError):
        append(reader, "forbidden", 1)
    with pytest.raises(Conflict):
        append(user, "stale")
    with pytest.raises(Reject) as rejected:
        append(user, "invalid", 1)
    assert rejected.value.issues == [{"path": ["text"], "code": "rejected", "message": "Choose another title."}]
    assert notes.snapshot(reader, "note") == {"lines": ["first"], "revision": 1}
    assert notes.snapshot(other, "note") == {"lines": [], "revision": 0}


def test_nested_pydantic_edits_use_validation_fields_and_keep_errors_public():
    class Line(BaseModel):
        text: str = Field(min_length=3, alias="title")
        internal: int = Field(exclude=True)

    class Document(BaseModel):
        lines: list[Line]

        async def append(self, text):
            self.lines[0].text = text
            self.lines[0].internal += 1
            return self.lines[0].internal

        def snapshot(self):
            return {"lines": [line.text for line in self.lines]}

    notes, mount = editor(Document(lines=[Line(title="first", internal=5)]))
    user = SimpleNamespace(team="a", editor=True)

    def append(text):
        return asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": text}, revision=0))

    with pytest.raises(Reject) as rejected:
        append("xx")
    assert rejected.value.issues == [{"path": ["lines", 0, "title"], "code": "string_too_short", "message": "Invalid value."}]
    assert notes.snapshot(user, "note") == {"lines": ["first"], "revision": 0}
    assert append("valid") == ({"lines": ["valid"], "revision": 1}, 6)


def test_root_model_validates_the_full_edit_and_preserves_extra_fields():
    class Line(BaseModel, extra="allow"):
        text: str

    class Document(RootModel[list[Line]]):
        def append(self, text):
            self.root.append(Line(text=text))

        @model_validator(mode="after")
        def unique(self):
            if len({line.text for line in self.root}) != len(self.root):
                raise ValueError("private validation detail")
            return self

        def snapshot(self):
            return {"lines": self.model_dump()}

    notes, mount = editor(Document.model_validate([{"text": "one", "color": "red"}]))
    user = SimpleNamespace(team="a", editor=True)

    def append(text):
        return asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": text}, revision=0))

    with pytest.raises(Reject) as error:
        append("one")
    assert error.value.issues == [{"path": [], "code": "value_error", "message": "Invalid value."}]
    assert append("two")[0] == {"lines": [{"text": "one", "color": "red"}, {"text": "two"}], "revision": 1}


def test_shared_commands_are_scoped_to_the_original_collection_and_receiver():
    user = SimpleNamespace(team="a", editor=True)
    notes, mount = editor(Notes())
    other, _ = editor(Notes())
    with pytest.raises(UnknownCommand, match="resource"):
        notes.snapshot(user, "missing")
    with pytest.raises(UnknownCommand, match="resource"):
        asyncio.run(other.apply(mount, "note.append", session=user, current=lambda: user, args={"text": "wrong"}, revision=0))
    assert other.snapshot(user, "note") == {"lines": [], "revision": 0}


def test_rejection_can_explain_both_the_order_and_an_individual_field():
    def validate(note):
        raise Reject("Cannot save this note.", text="Choose another title.")

    notes, mount = editor(Notes(), validate)
    user = SimpleNamespace(team="a", editor=True)
    with pytest.raises(Reject) as error:
        asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": "draft"}, revision=0))
    assert error.value.issues == [
        {"path": [], "code": "rejected", "message": "Cannot save this note."},
        {"path": ["text"], "code": "rejected", "message": "Choose another title."},
    ]
    assert notes.snapshot(user, "note") == {"lines": [], "revision": 0}


@pytest.mark.parametrize("change", ["revoke", "move", "replace"])
@pytest.mark.parametrize("reject", [False, True])
def test_authority_is_rechecked_after_async_validation(change, reject):
    user = SimpleNamespace(team="a", editor=True)
    active = user

    async def validate(note):
        nonlocal active
        await asyncio.sleep(0)
        if change == "revoke":
            user.editor = False
        elif change == "move":
            user.team = "b"
        else:
            active = SimpleNamespace(team="a", editor=True)
        if reject:
            raise Reject(text="Visible only to editors.")

    notes, mount = editor(Notes(), validate)
    with pytest.raises(PermissionError):
        asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: active, args={"text": "private"}, revision=0))
    for team in ("a", "b"):
        assert notes.snapshot(SimpleNamespace(team=team), "note") == {"lines": [], "revision": 0}


def test_dotted_keys_cannot_target_a_different_resource():
    with pytest.raises(ValueError, match="dot"):
        Shared({"note": Notes(), "note.detail": Notes()}, owner=lambda user: user.team, write=lambda user: user.editor)
    mount = Mount()
    with pytest.raises(ValueError, match="dot"):
        mount.model("note.detail", Notes())
    with pytest.raises(ValueError, match="dot"):
        mount.resource(element("section"), key="note.detail")


def test_handler_cannot_change_the_candidate_during_async_validation():
    class Deferred(Notes):
        def append(self, text):
            super().append(text)
            asyncio.get_running_loop().call_soon(self.lines.append, "too late")

    async def validate(note):
        await asyncio.sleep(0)
        assert note.lines == ["submitted"]

    notes, mount = editor(Deferred(), validate)
    user = SimpleNamespace(team="a", editor=True)
    published, _ = asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": "submitted"}, revision=0))
    assert published == notes.snapshot(user, "note") == {"lines": ["submitted"], "revision": 1}


def test_duplicate_validation_aliases_cannot_overwrite_shared_edits():
    class Document(BaseModel):
        title: str
        original: str = Field(alias="title")

    document = Document.model_validate({"title": "first"})
    with pytest.raises(TypeError, match="distinct"):
        Shared({"note": document}, owner=lambda user: user.team, write=lambda user: user.editor)


def test_extra_fields_cannot_overwrite_a_validation_alias():
    class Document(BaseModel, extra="allow"):
        title: str = Field(alias="name")

    document = Document(name="first").model_copy(update={"name": "extra"})
    with pytest.raises(TypeError, match="alias"):
        Shared({"note": document}, owner=lambda user: user.team, write=lambda user: user.editor)


def test_private_attributes_cannot_be_silently_reset_on_commit():
    class Audit(BaseModel):
        _log: list[str] = PrivateAttr(default_factory=list)

    class Container(BaseModel):
        audit: list[Audit]

    for model in (Audit(), Container(audit=[Audit()])):
        with pytest.raises(TypeError, match="PrivateAttr"):
            Shared({"note": model}, owner=lambda user: user.team, write=lambda user: user.editor)


def test_pydantic_errors_exclude_mapping_keys_and_hidden_fields():
    class Document(BaseModel):
        counts: dict[str, PositiveInt]
        internal: PositiveInt = Field(exclude=True)

        def append(self, text):
            self.counts[text] = -1
            self.internal = -1

        def snapshot(self):
            return {"counts": len(self.counts)}

    notes, mount = editor(Document(counts={}, internal=1))
    user = SimpleNamespace(team="a", editor=True)
    with pytest.raises(Reject) as rejection:
        asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": "private guest"}, revision=0))
    assert [issue["path"] for issue in rejection.value.issues] == [["counts"], []]
    assert "private guest" not in str(rejection.value.issues)
    assert notes.snapshot(user, "note") == {"counts": 0, "revision": 0}


def test_mapped_commands_use_only_the_mounted_receiver_and_server_allowlist():
    prototype = Notes()
    notes = Shared({"note": prototype, "other": Notes()}, owner=lambda user: user.team, write=lambda user: user.editor)
    mount = Mount(server={prototype.append: "other.add", prototype.snapshot: "hidden"})
    panel = element("article", mount("button").on("click", prototype.append))
    mount.page(mount.resource(panel, key="note", source="board.note", commands="/edit/"))
    user = SimpleNamespace(team="a", editor=True)
    asyncio.run(notes.apply(mount, "other.add", session=user, current=lambda: user, args={"text": "ok"}, revision=0))
    assert notes.snapshot(user, "note") == {"lines": ["ok"], "revision": 1}
    assert notes.snapshot(user, "other") == {"lines": [], "revision": 0}
    for name in ("hidden", "note.append"):
        with pytest.raises(UnknownCommand):
            asyncio.run(notes.apply(mount, name, session=user, current=lambda: user, args={}, revision=1))
    browser = Mount(browser={prototype.append: "browser"})
    button = browser("button").on("click", prototype.append)
    browser.page(browser.resource(element("article", button), key="note", source="board.note", commands="/edit/"))
    with pytest.raises(ValueError, match="Unknown handler"):
        browser.resolve("browser", prototype)


def test_defaults_apply_to_missing_controls_and_preserve_empty_inputs():
    class Default(Notes):
        def append(self, text, *, suffix="!"):
            self.lines.append(text + suffix)

    notes, mount = editor(Default())
    user = SimpleNamespace(team="a", editor=True)

    def send(args, revision=0):
        return asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args=args, revision=revision))

    for invalid in ({}, {"text": "a", "extra": "b"}, {"text": "a", "suffix": None}):
        with pytest.raises(InvalidArguments):
            send(invalid)
    assert send({"text": "a"})[0]["lines"] == ["a!"]
    assert send({"text": "b", "suffix": ""}, 1)[0]["lines"] == ["a!", "b"]


def test_unexpected_async_errors_propagate_without_publishing():
    user = SimpleNamespace(team="a", editor=True)

    async def validate(note):
        await asyncio.sleep(0)
        user.editor = False
        raise TypeError("application error")

    notes, mount = editor(Notes(), validate)
    with pytest.raises(TypeError, match="application error"):
        asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": "draft"}, revision=0))
    assert notes.snapshot(user, "note") == {"lines": [], "revision": 0}


def test_variadic_parameters_never_become_form_fields_or_allowed_arguments():
    class Flexible(Notes):
        def append(self, text, *items, suffix="!", **extra):
            assert not items and not extra
            self.lines.append(text + suffix)

    model = Flexible()
    notes, mount = editor(model)
    binding = mount("button").on("click", model.append).events["click"]
    assert binding["params"] == ["text", "suffix"]
    assert binding["optional"] == ["suffix"]
    user = SimpleNamespace(team="a", editor=True)
    for name in ("items", "extra", "other"):
        with pytest.raises(InvalidArguments):
            asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": "ok", name: "no"}, revision=0))
    published, _ = asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": "ok"}, revision=0))
    assert published["lines"] == ["ok!"]


def test_positional_only_commands_fail_when_binding():
    def send(text, /):
        return text

    with pytest.raises(TypeError, match="positional-only"):
        Mount()("button").on("click", send)


def test_pydantic_named_tuple_fields_round_trip_and_validate_on_commit():
    class Point(NamedTuple):
        x: PositiveInt
        y: PositiveInt

    class Document(BaseModel):
        point: Point

        def append(self, text):
            self.point = Point(int(text), self.point.y)

        def snapshot(self):
            return {"point": [self.point.x, self.point.y]}

    notes, mount = editor(Document(point=Point(1, 2)))
    user = SimpleNamespace(team="a", editor=True)

    def move(text):
        return asyncio.run(notes.apply(mount, "note.append", session=user, current=lambda: user, args={"text": text}, revision=0))

    with pytest.raises(Reject) as rejection:
        move("-1")
    assert rejection.value.issues[0]["path"] == ["point", 0]
    assert notes.snapshot(user, "note") == {"point": [1, 2], "revision": 0}
    assert move("3")[0] == {"point": [3, 2], "revision": 1}

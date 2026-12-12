from pathlib import Path

from spaday import ComponentPackage, SetField, element, event_prop

from .record_components import RecordPicker

root = Path(__file__).parent
package = ComponentPackage("record-picker", root / "assets", (("css", "picker.css"), ("js", "picker.js")), components=(RecordPicker,))


def page():
    return element(
        "main",
        RecordPicker(record_id="ops").on(RecordPicker.Events.record_selected, SetField("selected", event_prop("detail.id"))),
        element("output").bind("textContent", "selected"),
    )
